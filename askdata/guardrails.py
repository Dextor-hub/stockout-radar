"""Guardrails for running model- or rule-generated SQL against DuckDB.

The idea is simple: never trust the SQL string. Before anything runs we
parse it with sqlglot and only let through a single read-only SELECT that
touches tables on an allowlist. Then we cap the rows, run it on a read-only
connection with external file access switched off, and interrupt it if it
takes too long.
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field

import duckdb
import sqlglot
from sqlglot import exp

# sqlglot logs a warning when it falls back to a raw Command; we block those anyway.
logging.getLogger("sqlglot").setLevel(logging.ERROR)


class GuardrailError(ValueError):
    """Raised when a query is refused. The message says why."""


# Anything that reads files, the network, settings or other databases.
# DuckDB has a lot of these, so we block by name and by prefix.
BLOCKED_FUNCTIONS = {
    "glob", "getenv", "query", "query_table", "sniff_csv", "load", "install",
    "current_setting", "pragma", "duckdb_settings", "duckdb_extensions",
    "duckdb_secrets", "duckdb_databases", "system", "shell", "http_get",
    "http_post", "attach", "detach", "export_database", "import_database",
    "read_blob", "read_text", "parquet_scan", "parquet_metadata",
    "parquet_schema", "iceberg_scan", "delta_scan", "sqlite_scan",
    "postgres_scan", "mysql_scan", "copy", "checkpoint", "set_variable",
}
BLOCKED_PREFIXES = ("read_", "write_", "parquet_", "sqlite_", "postgres_",
                    "mysql_", "duckdb_", "pg_", "json_execute", "iceberg_",
                    "delta_", "st_read", "http")

# Statement-level node types that mean "this is not a plain read".
# sqlglot renames/adds node classes between versions, so look them up by name.
_BLOCKED_NODE_NAMES = (
    "Insert", "Update", "Delete", "Merge", "Create", "Drop", "Alter", "Command",
    "Copy", "Pragma", "Set", "Use", "Transaction", "Commit", "Rollback",
    "Attach", "Detach", "Describe", "Into", "Grant", "Revoke", "TruncateTable",
    "Install", "Load", "Export", "LoadData",
)
BLOCKED_NODES = tuple(getattr(exp, n) for n in _BLOCKED_NODE_NAMES if hasattr(exp, n))
BLOCKED_SCHEMAS = {"information_schema", "pg_catalog", "duckdb", "main_catalog"}


@dataclass
class GuardConfig:
    allowed_tables: list[str]          # "schema.table" names
    max_rows: int = 200
    timeout_s: float = 5.0
    dialect: str = "duckdb"


@dataclass
class QueryResult:
    sql: str                      # the SQL that actually ran (with LIMIT)
    columns: list[str]
    rows: list[tuple]
    elapsed_ms: float
    truncated: bool = False
    meta: dict = field(default_factory=dict)

    def to_records(self) -> list[dict]:
        return [dict(zip(self.columns, r)) for r in self.rows]


def _func_name(node: exp.Expression) -> str:
    if isinstance(node, exp.Anonymous):
        return str(node.this).lower()
    try:
        return node.sql_name().lower()
    except Exception:  # pragma: no cover - very old sqlglot
        return type(node).__name__.lower()


class Guard:
    """Validates SQL and runs it safely. One Guard per database file."""

    def __init__(self, db_path: str, config: GuardConfig):
        self.db_path = str(db_path)
        self.config = config
        self._allowed = {t.lower() for t in config.allowed_tables}
        # bare table name -> qualified, only when it is unambiguous
        bare: dict[str, list[str]] = {}
        for t in self._allowed:
            bare.setdefault(t.split(".")[-1], []).append(t)
        self._bare = {k: v[0] for k, v in bare.items() if len(v) == 1}

    # ---------- validation ----------
    def validate(self, sql: str) -> str:
        """Return a safe, LIMITed version of sql or raise GuardrailError."""
        if not sql or not sql.strip():
            raise GuardrailError("empty query")
        if len(sql) > 5000:
            raise GuardrailError("query too long")
        try:
            statements = [s for s in sqlglot.parse(sql, read=self.config.dialect) if s is not None]
        except sqlglot.errors.ParseError as e:
            raise GuardrailError(f"could not parse SQL: {str(e).splitlines()[0]}") from None
        if len(statements) != 1:
            raise GuardrailError("exactly one statement is allowed")
        tree = statements[0]

        if not isinstance(tree, (exp.Select, exp.Union, exp.Intersect, exp.Except)):
            raise GuardrailError(f"only SELECT queries are allowed (got {type(tree).__name__})")

        for node in tree.walk():
            if isinstance(node, BLOCKED_NODES):
                raise GuardrailError(f"{type(node).__name__} is not allowed")
            if isinstance(node, exp.Func):
                name = _func_name(node)
                if name in BLOCKED_FUNCTIONS or name.startswith(BLOCKED_PREFIXES):
                    raise GuardrailError(f"function {name}() is not allowed")

        cte_names = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
        for table in tree.find_all(exp.Table):
            # FROM 'file.csv' or FROM read_csv(...) come through as non-identifier tables
            if not isinstance(table.this, exp.Identifier):
                raise GuardrailError("table functions and file paths are not allowed")
            name = table.name.lower()
            db = (table.db or "").lower()
            if table.catalog:
                raise GuardrailError("cross-database references are not allowed")
            if db in BLOCKED_SCHEMAS:
                raise GuardrailError(f"schema {db} is not allowed")
            if not db and name in cte_names:
                continue
            qualified = f"{db}.{name}" if db else self._bare.get(name, name)
            if qualified not in self._allowed:
                raise GuardrailError(f"table {qualified} is not on the allowlist")

        return self._apply_limit(tree)

    def _apply_limit(self, tree: exp.Expression) -> str:
        cap = self.config.max_rows
        if isinstance(tree, exp.Select):
            limit = tree.args.get("limit")
            current = None
            if limit is not None:
                expr = limit.expression
                if isinstance(expr, exp.Literal) and expr.is_int:
                    current = int(expr.this)
                else:
                    raise GuardrailError("LIMIT must be a plain integer")
            if current is None or current > cap:
                tree = tree.limit(cap)
            return tree.sql(dialect=self.config.dialect)
        # set operations: wrap so the cap applies to the whole result
        inner = tree.sql(dialect=self.config.dialect)
        return f"SELECT * FROM ({inner}) AS _q LIMIT {cap}"

    # ---------- execution ----------
    def connect(self) -> duckdb.DuckDBPyConnection:
        con = duckdb.connect(self.db_path, read_only=True)
        try:
            con.execute("SET enable_external_access = false")
            con.execute("SET lock_configuration = true")
        except duckdb.InvalidInputException:
            # DuckDB reuses one database instance per file inside a process, so a
            # second Guard on the same file finds the settings already locked.
            # That is fine as long as they were locked in the safe state.
            ext = con.execute("SELECT current_setting('enable_external_access')").fetchone()[0]
            if ext:
                con.close()
                raise GuardrailError("database config is locked with external access on") from None
        return con

    def _cursor(self) -> duckdb.DuckDBPyConnection:
        # Opening the file costs 200+ ms on a slow laptop, so keep one locked-down
        # connection and hand out cursors (cheap, share its settings, one per query).
        with self._lock:
            if getattr(self, "_base", None) is None:
                self._base = self.connect()
            return self._base.cursor()

    def close(self) -> None:
        if getattr(self, "_base", None) is not None:
            self._base.close()
            self._base = None

    _lock = threading.Lock()

    def run(self, sql: str) -> QueryResult:
        safe_sql = self.validate(sql)
        con = self._cursor()
        timer = threading.Timer(self.config.timeout_s, con.interrupt)
        start = time.perf_counter()
        timer.start()
        try:
            cur = con.execute(safe_sql)
            columns = [d[0] for d in cur.description]
            rows = cur.fetchmany(self.config.max_rows + 1)
        except duckdb.InterruptException:
            raise GuardrailError(f"query timed out after {self.config.timeout_s}s") from None
        except duckdb.Error as e:
            raise GuardrailError(f"database error: {str(e).splitlines()[0]}") from None
        finally:
            timer.cancel()
            con.close()
        elapsed = (time.perf_counter() - start) * 1000
        truncated = len(rows) > self.config.max_rows
        return QueryResult(safe_sql, columns, rows[: self.config.max_rows], elapsed, truncated)
