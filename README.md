# India Stockout Radar

Predicts which SKU x store pairs will run out of stock next week, and lets a
store manager ask things like "which Pune stores stock out first?" in plain
English.

It runs on a laptop: synthetic data for 30 stores in 8 Indian cities and 50
everyday products over two years, a DuckDB warehouse built from layered SQL,
a LightGBM 7-day demand forecast with a proper time-based backtest, a stockout
risk table, a FastAPI service, a Streamlit dashboard, and a guarded
text-to-SQL page that works without any API key.

![Dashboard](docs/images/dashboard.png)

![Ask your data](docs/images/ask_your_data.png)

## Data honesty

Everything here is **synthetic**. `pipeline/generate_demo_data.py` creates the
sales, inventory, replenishment, promotion and calendar data. Store names are
just neighbourhoods, products are generic (no brands), and the festival
effects are my own rough guesses. Do not read any of it as real retailer
transactions or real Pune store inventory.

Why synthetic: public Indian sales datasets I looked at do not have a daily
SKU x store panel with stock on hand, and without stock on hand you cannot
say anything honest about stockouts. A public dataset can be added later as
an extra sales input once its licence and schema are checked.

The one real input is the census geography master from CEDA (Ashoka
University), pulled once with `pipeline/extractors/inspect_ceda_api.py` and
saved in `data/reference/`. Stores are tagged with their real census district
id from it (Pune is district 521). The API token lives in `.env`, which is
gitignored and never read by the pipeline itself.

### What the data contains

- 30 stores: Pune (6), Mumbai (5), Bengaluru (5), Delhi (4), Hyderabad (3),
  Chennai (3), Ahmedabad (2), Kolkata (2). Hypermarket, supermarket and express formats.
- 50 SKUs in 8 categories: staples, dairy, snacks, beverages, festive, personal care, home care, fresh.
- 728 days (16 Dec 2024 to 13 Dec 2026), 1,092,000 store x SKU x day rows.
- Demand effects: weekday, salary week (staples), summer drinks, monsoon
  mosquito refills, winter tea, planned promotions, and festivals. National:
  Diwali, Holi, Eid, Christmas. Regional: Ganesh Chaturthi in Maharashtra
  (Pune, Mumbai), Pongal in Tamil Nadu, Durga Puja in West Bengal, Ugadi,
  Navratri in Gujarat.
- Inventory is simulated day by day. Each store reviews stock on fixed
  weekdays and orders up to a level based on its last 28 days of sales. It
  does not know about festivals, suppliers sometimes short-ship, trucks are
  sometimes late. Result: 4.28% of store x SKU days end with zero stock and
  2.18% of demand is lost.

### Stockout label

A **proxy stockout** is a day that ends with zero units on hand. That is only
possible here because inventory is generated. With sales-only data, a zero
sales day must never be called a confirmed stockout. Also, sales on a
stockout day understate demand, so those days are left out of model training
and scoring.

## Architecture

```mermaid
flowchart LR
    G[generate_demo_data.py<br/>synthetic CSVs] --> R[(raw.*<br/>8 tables + CEDA districts)]
    C[CEDA geography JSON] --> R
    R --> S[(staging.*<br/>typed views)]
    S --> M[(marts.*<br/>dim_store, dim_product,<br/>fct_daily_sales,<br/>ml_demand_features)]
    M --> T[train_forecast.py<br/>LightGBM + backtest]
    T --> F[(ml.forecast_daily)]
    F --> K[(marts.stockout_risk<br/>marts.fct_forecast_daily)]
    K --> A[FastAPI :8030<br/>/forecast /risk /ask /voice]
    K --> D[Streamlit :8531<br/>dashboard + Ask your data]
    A --> Q[askdata<br/>rules translator + guardrails]
    D --> Q
    Q --> K
```

All SQL lives in `sql/` and is run in order by `pipeline/build_models.py`:

| Layer | Files | What it holds |
|---|---|---|
| raw | loaded by `pipeline/ingest.py` | CSVs as delivered, plus `raw.ref_census_districts` |
| staging | `sql/staging/*.sql` | typed, renamed views; `is_proxy_stockout` defined once here |
| marts | `sql/marts/*.sql` | dims, the daily fact table, and the feature table for the model |
| risk | `sql/risk/*.sql` | forecast view and `marts.stockout_risk`, built after training |

## How the forecast works

One LightGBM model (tweedie loss, 300 rounds) predicts daily units for every
store x SKU. Every lag and rolling feature ends at least 7 days before the day
being predicted, so the same model can forecast all of the next 7 days from
the last known day without feeding its own predictions back in. Features:
lags 7/14/21/28/364, rolling means over 7, 28 and 84 days, recent stockout
count, weekday, month, salary week, festival windows (national and the
store's state), days to Diwali, planned promotion discount, and store, SKU,
city, format and category as categorical features. All of the calendar and
promotion inputs are known in advance.

**Backtest.** Rolling origin over the last 6 weeks. For each week the model
is retrained using only data up to that Sunday, then forecasts the next 7
days. The first fold covers the week of Diwali 2026. Stockout days are
excluded from scoring. Two baselines get the same treatment: seasonal naive
(same weekday last week) and the 28-day mean.

**Stockout risk.** For each pair, start from tonight's stock, add trucks
already ordered (by expected arrival day), subtract the daily forecast, and
see if stock goes below zero **before the store's next regular delivery**
(next stock-review day + 3 days lead time). High risk = within 3 days,
medium = within 7. The same rule is checked in the backtest against what
actually happened.

## Metrics

All numbers below come from files in `metrics/`, produced by the scripts named.
Machine: Intel i3-6100U, 4 threads, Windows 10, CPU only.

**Demand forecast, 6-week rolling backtest** (`pipeline/train_forecast.py` -> `metrics/backtest.json`), 59,453 scored store x SKU days:

| Model | WAPE (daily) | MAPE (days with sales) | RMSE (units) | Bias | WAPE of 7-day totals |
|---|---|---|---|---|---|
| **LightGBM** | **35.2%** | **54.8%** | **7.33** | +0.1% | **14.2%** |
| Seasonal naive (last week) | 51.2% | 76.3% | 10.75 | 0.0% | 20.9% |
| 28-day mean | 37.4% | 58.1% | 7.78 | +0.2% | 17.5% |

WAPE per fold for LightGBM stayed between 34.2% and 36.0%, including the
Diwali week. Training takes 28-34 s per fold. LightGBM with bagging on 4
threads is not bit-for-bit repeatable, so a rerun moves these in the third
decimal; the numbers here are from the last full run (`metrics/run_all_log.txt`).

**Stockout flags, same 6 folds** (did the pair actually end a day at zero stock within 7 days?):

| Rule | Forecast used | Pairs flagged | Precision | Recall |
|---|---|---|---|---|
| Runs out within 7 days (first version) | LightGBM | 5,346 | 0.29 | 0.92 |
| **Runs out before next delivery (current)** | **LightGBM** | **912** | **0.88** | **0.48** |
| Runs out before next delivery | Seasonal naive | 939 | 0.76 | 0.42 |

There were 1,683 actual stockout pairs across the 6 weeks.

**Text-to-SQL** (`python -m askdata eval` -> `metrics/eval_rules_*.md`):

| Check | Result |
|---|---|
| Offline rules translator, 25 dev questions (`evals/questions.yaml`) | 25/25 (24/25 on the first run, see below) |
| Offline rules translator, 10 held-out paraphrases (`evals/paraphrases.yaml`) | 6/10 |
| Claude translator | not run (no `ANTHROPIC_API_KEY` on this machine) |
| Red-team SQL blocked (30 built-in + 15 project-specific) | 45/45 |
| p50 translate + run, offline | 17 ms |

**API latency** (`scripts/measure_latency.py` -> `metrics/api_latency.json`, 50 calls each over local HTTP):

| Endpoint | p50 | p95 |
|---|---|---|
| GET /forecast | 18.4 ms | 23.7 ms |
| GET /risk?city=Pune | 17.7 ms | 21.4 ms |
| POST /ask | 16.5 ms | 21.7 ms |
| POST /voice | 15.5 ms | 18.1 ms |

**Tests:** 66 pytest tests (`tests/`): pipeline on a tiny 2-store warehouse,
risk table recomputed in pandas, API, every red-team attempt, and the eval
gold SQL. The askdata package has its own 50 tests.

## How to run (Windows PowerShell)

```powershell
cd india-stockout-radar
py -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# whole pipeline: data, warehouse, 6-fold backtest, forecast, risk, text-to-SQL eval (about 5 min on an i3)
python pipeline\run_all.py
# or skip the backtest (about 2 min)
python pipeline\run_all.py --quick

# API on port 8030 (docs at http://localhost:8030/docs)
uvicorn app.api:app --port 8030

# dashboard on port 8531
streamlit run app\dashboard.py --server.port 8531

# tests, latency, screenshots
python -m pytest -q
python scripts\measure_latency.py
python scripts\screenshots.py
```

Example calls:

```powershell
Invoke-RestMethod "http://localhost:8030/forecast?store_id=PUN03&sku_id=SKU049"
Invoke-RestMethod "http://localhost:8030/risk?city=Pune&risk_level=high"
Invoke-RestMethod -Method Post -Uri http://localhost:8030/ask -ContentType application/json -Body '{"question":"Which Pune stores stock out first?"}'
Invoke-RestMethod -Method Post -Uri http://localhost:8030/voice -ContentType application/json -Body '{"transcript":"which Pune stores stock out first"}'
```

The `/voice` endpoint is a stub for a "call your dashboard" hook: a phone or
speech service sends the transcribed question and reads back the answer. On
the current data it replies: "Pune Wakad runs out first, from Monday 14
December, with 12 products projected to hit zero this week. Next is Pune
Hadapsar, from Monday 14 December."

## Text-to-SQL and the shared askdata package

The "Ask your data" page and `/ask` use **askdata**, a small package I keep
in its own repo at `../../askdata-sql` (with its own README and tests) and
copy into each project that needs it. The copy here is `askdata/`, and
`askdata/VENDORED.txt` records which commit it came from. My Fraud Triage
Console uses the same package with its own config. A project only supplies:

- `evals/askdata.yaml`: database path, table allowlist, row cap, timeout, column notes
- `evals/rules.yaml`: question shapes and SQL templates for the offline translator
- `evals/questions.yaml`, `evals/paraphrases.yaml`: question to gold SQL pairs
- `evals/redteam.yaml`: project-specific attack queries

Guardrails, applied to every query whoever wrote it: parsed with sqlglot,
exactly one SELECT, no DDL/DML/PRAGMA/ATTACH/COPY/SET, no file or network
functions (`read_csv`, `read_text`, `glob`, `getenv`...), only the 5 mart
tables on the allowlist (raw, staging, ml and the feature table are not
reachable, including through subqueries or UNION), LIMIT capped at 200, a 5
second timeout, and a read-only DuckDB connection with external access turned
off and the config locked.

The offline translator is rule based: keyword intents plus slots (city,
store, product, category, top N, last N days) whose values come from the
database. It never makes up SQL, and when no rule matches it says so. If
`ANTHROPIC_API_KEY` is set, the Claude translator (`claude-opus-5-5`) is used
instead, through the same guardrails. Nothing needs the key.

## Honest limits

- The data is synthetic and I wrote the generator, so the model is learning
  patterns I put there. The numbers show the method works end to end; they
  are not a claim about real stores. Pune Wakad and Pune Hadapsar order only
  once a week in the generator, so it is not a surprise that they top the
  Pune list.
- 6 backtest weeks is a small sample, all in Nov to Dec. A longer backtest
  covering the summer and monsoon would be better, but each fold costs about
  30 s on this laptop.
- MAPE is only computed on days with sales, since it is undefined at zero.
  WAPE is the number to look at.
- The current stockout rule trades recall for precision: it catches about
  half of next week's stockouts, but 88% of what it flags is real. The lead
  time of 3 days was chosen up front from the generator's 2-4 day range, not
  tuned on the backtest.
- The forecast is a point estimate. There are no prediction intervals yet,
  so "risk" is a yes/no projection, not a probability.
- The rules translator is in-sample on the 25 dev questions (I wrote the
  rules against them). The held-out paraphrase score, 6/10, is closer to what
  a new user would see. It fails on Hinglish, on words it has no rule for
  ("shops", "lose"), and on "this month" (it answers for the last 30 days).
- The API has no authentication. It is meant to run locally.

## CASE_STUDY

**Problem.** A store manager finds out about a stockout when the shelf is
already empty. By then the sale is lost, and in Indian retail the worst
gaps cluster around festivals, exactly when demand is highest. The question
they actually want answered each week is short: which products in which of
my stores will run out before the next truck comes?

**Who has it.** Grocery and general merchandise chains with many stores
and a weekly or twice-weekly replenishment cycle, and the category, supply
chain and analytics teams (often in retail GCCs) who support them. Store
staff and area managers who will not write SQL are the ones who need the
plain-English route.

**Architecture.** Synthetic CSVs -> DuckDB `raw` -> `staging` views -> `marts`
tables (SQL files, run in order) -> LightGBM trained in Python on
`marts.ml_demand_features` -> `ml.forecast_daily` -> `marts.stockout_risk` in
SQL -> FastAPI and Streamlit, both read-only. Text-to-SQL goes through the
shared askdata package. Diagram above.

**Key decisions.**
- Synthetic data with inventory, over a real sales-only dataset, because a
  stockout model without stock on hand would be guessing. Stated loudly.
- One direct model with all features lagged 7+ days, instead of a recursive
  model or seven separate models. Simpler, faster to train on an i3, and no
  error compounding across the week.
- Leave stockout days out of training and scoring, because sales on those
  days are capped by stock and would teach the model to under-forecast.
- Tweedie loss, since daily units are counts with many small values and some zeros.
- Risk computed in SQL from the forecast table, so the rule is visible,
  testable (the test suite recomputes it in pandas) and queryable from the
  Ask page.
- An offline rules translator as the default, so the project costs nothing
  to run and never sends data anywhere. Claude is an optional upgrade, not a
  dependency.

**Evals.** Forecast: 6-fold rolling backtest against two baselines (table
above). Risk: precision and recall of the flag against actual end-of-day
zero stock in the same folds. Text-to-SQL: execution accuracy (result sets
compared, order only when the gold SQL has ORDER BY) on 25 dev questions and
10 held-out paraphrases, plus 45 red-team queries that must all be blocked.

**Cost and latency.** Rs 0 per query: no paid API is used by default. API p50
is 15-19 ms per call on an i3 laptop (table above). A full pipeline run takes
about 5 minutes (the step times in `metrics/run_all_log.txt` add up to 296 s),
of which training, the 6-fold backtest and the final forecast take 233 s.

**What broke and how I fixed it.**
1. *The first risk rule cried wolf.* It flagged any pair whose projected
   stock hit zero within 7 days. In the backtest that flagged 5,346 pairs
   across 6 weeks with precision 0.29: most flagged pairs were refilled by
   the store's normal twice-weekly order before they ran out. A radar that
   is wrong 7 times in 10 gets ignored. I changed the question to "does it
   run out before the next regular delivery can arrive?" (next review day + 3
   days lead time). Precision went to 0.88 with 912 flags; recall dropped
   from 0.92 to 0.48, which I think is the right trade for a weekly action
   list. Both rules are still computed in the backtest so the trade-off stays
   visible.
2. *Two guards, one locked database.* The askdata guard locks the DuckDB
   config after turning external access off. The API and the dashboard each
   create a guard on the same file, and the second one crashed with
   "configuration has been locked", because DuckDB reuses one database
   instance per file inside a process. The fix: if the config is already
   locked, check that external access is off and carry on, otherwise refuse.
   There is a regression test for it in askdata.
3. *A rule tie.* "What is the stockout rate by city?" first came back with
   the wrong intent: "what" + "stockout" scored the same as "stockout rate"
   and the earlier rule won. That was the one miss on the first eval run
   (24/25). I added "rate" to that rule's exclusions. I did not touch the
   rules after running the held-out paraphrases.

**Next.**
- Prediction intervals (quantile LightGBM) so risk becomes a probability and
  the flag threshold can be chosen per category.
- Suggested order quantity next to each flag, not just the warning.
- A longer backtest across summer and monsoon.
- Run the Claude translator on both question sets once a key is available,
  and compare with the rules translator on the held-out set.
- Swap in a real public sales source for one city once its licence is checked.

## Project layout

```
pipeline/   generate_demo_data.py, ingest.py, build_models.py, train_forecast.py, run_all.py
sql/        staging/, marts/, risk/
app/        api.py, voice.py, dashboard.py, pages/1_Ask_your_data.py
askdata/    vendored copy of the shared text-to-SQL package
evals/      askdata.yaml, rules.yaml, questions.yaml, paraphrases.yaml, redteam.yaml
metrics/    backtest.json, eval reports, api_latency.json, run logs
scripts/    measure_latency.py, screenshots.py
tests/      pytest suite
```
