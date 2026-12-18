"""askdata: plain-English questions to guarded, read-only DuckDB SQL."""
from .config import AskConfig, load_config
from .engine import AskData, get_translator, make_guard
from .evals import run_accuracy, run_redteam, write_markdown
from .guardrails import Guard, GuardConfig, GuardrailError, QueryResult
from .schema import describe_schema
from .translators.base import Translation, Translator
from .translators.claude import ClaudeTranslator, has_key
from .translators.rules import RuleTranslator

__version__ = "0.1.0"
__all__ = [
    "AskConfig", "load_config", "AskData", "get_translator", "make_guard",
    "run_accuracy", "run_redteam", "write_markdown", "Guard", "GuardConfig",
    "GuardrailError", "QueryResult", "describe_schema", "Translation", "Translator",
    "ClaudeTranslator", "RuleTranslator", "has_key",
]
