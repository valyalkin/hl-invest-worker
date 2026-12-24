# hl-invest-worker

The HL Invest scheduled job runner. A Python CLI, started by a Kubernetes CronJob, that runs one
job, records the run in Postgres and exits. It has **no HTTP interface**. The backend reads the
runs and shows them on the job status page.

Specs: [hl-investment-opportunity-spec](https://github.com/valyalkin/hl-investment-opportunity-spec),
features `001-platform-foundation`, `002-us-universe-fundamentals` and `003-prices-fx` (contract:
`contracts/worker-cli.md` in each).

| Job | Schedule (chart) | What it does |
|---|---|---|
| `heartbeat` | daily 06:00 UTC | Proves the pipeline runs end to end (001) |
| `universe-refresh` | Sunday 02:00 UTC | Builds the US company universe from SEC EDGAR: NYSE/Nasdaq 10-K filers with a public float of US$2B or more, classified by scorecard type (002) |
| `fundamentals-refresh` | Sunday 04:00 UTC | Loads annual financial facts for active companies whose latest 10-K, or the rules, changed; writes gaps and coverage (002). Since 003 also reads per-class share counts for multi-class companies |
| `prices-daily` | Tue–Sat 01:30 UTC | Loads daily prices, splits and dividends from EODHD, then computes drawdown, typical daily traded value, market cap, enterprise value and per-listing price coverage (003) |
| `fx-daily` | Mon–Fri 17:00 UTC | Loads ECB reference rates (USD/CAD) from Frankfurter; free, no key (003) |

Since 003, `universe-refresh` uses `universe-rules.yaml` 2.0.0 when EODHD is available: every common
share class is a listing, size is market cap (admit at US$2B, drop after 12 months of weekly runs
below US$1B) and liquidity is the typical daily traded value (admit at US$10M, drop after 3 months
below). Without a key it falls back to 002's rules.

## Run it

The schema belongs to the backend, so start it first: in `../hl-invest-backend`, run
`./gradlew bootRun --args='--spring.profiles.active=local'`. That starts its compose Postgres,
and Flyway creates `jobs` and `job_runs`. Then:

```sh
make install                      # uv sync --locked
cp .env.example .env
# Compose publishes Postgres on a random host port. Find it, then set DATABASE_PORT to it and
# DATABASE_USERNAME / DATABASE_PASSWORD to hl_invest (the compose dev credentials):
docker compose --project-directory ../hl-invest-backend port postgres 5432
make run JOB=heartbeat            # = cd src && uv run python -m main run heartbeat
make run JOB=universe-refresh     # replay mode by default: recorded SEC responses, no network
make run JOB=fundamentals-refresh
make run JOB=fx-daily             # replay: tests/fixtures/frankfurter
make run JOB=prices-daily         # replay: tests/fixtures/eodhd, no calls spent
```

### SEC EDGAR

| Variable | Default | Meaning |
|---|---|---|
| `EDGAR_MODE` | `replay` | `replay` serves the recorded files in `tests/fixtures/edgar` and never calls the SEC; `live` calls it (the chart sets `live`) |
| `SEC_USER_AGENT` | none | Required when live: `"HL Invest <contact email>"`, as the SEC requires. A secret: in the cluster it comes from Vault (`kv/apps/hl-invest/worker`, key `sec_user_agent`). Never commit it, log it or put it in a fixture |
| `EDGAR_MAX_RPS` | `8` | Requests per second, at most 10 (SEC fair-access policy) |
| `EDGAR_MAX_IN_FLIGHT` | `4` | Concurrent requests |
| `EDGAR_FIXTURES_DIR` | `tests/fixtures/edgar` | Recorded responses for replay |
| `RULES_DIR` | `rules` | `universe-rules.yaml` and `fact-rules.yaml`; their versions are recorded on every run |

### EODHD prices and FX (003)

| Variable | Default | Meaning |
|---|---|---|
| `EODHD_MODE` | `replay` | `replay` serves `tests/fixtures/eodhd` and never calls EODHD; `live` calls it (the chart sets `live`) |
| `EODHD_API_TOKEN` | none | The operator's EODHD key. A secret: in the cluster it comes from Vault (`kv/apps/hl-invest/worker`, key `eodhd_api_token`). Never commit it, log it or put it in a fixture. Missing in `live`: the price jobs end `SUCCEEDED` with `NO_PROVIDER_KEY` and make no request |
| `EODHD_DAILY_CALL_BUDGET` | `9000` | Calls a day this worker may spend, at most 10,000 (the plan's limit; a higher value fails startup). The chart sets 9000 |
| `EODHD_CALL_RESERVE` | `300` | Left unspent by `prices-daily` for the weekly universe run |
| `EODHD_MAX_RPS` | `10` | Requests per second, at most 20 |
| `EODHD_FIXTURES_DIR` | `tests/fixtures/eodhd` | Recorded responses for replay |
| `FX_MODE` | `replay` | `replay` serves `tests/fixtures/frankfurter`; `live` calls Frankfurter (no key) |
| `FX_FIXTURES_DIR` | `tests/fixtures/frankfurter` | Recorded responses for replay |

**The call budget.** Every EODHD call is charged against the day's budget before it is sent, so a
call that would go over is never made. A run that reaches the budget stops cleanly, keeps what
finished and records `BUDGET_REACHED`; the next run continues. A bulk call (every US symbol for
one day) costs 100 calls, a per-symbol call 1. A normal day costs about 700 calls (the latest day
plus the last 5 days re-read for corrections, splits and dividends) whatever the universe size; a
day over half the budget records `OVER_HALF_BUDGET`. The first full history load costs 3 calls
per listing and takes one or two days. `market-rules.yaml` holds the history start, the
drawdown window and the share-class conversion rates; like the other rule files it is versioned.

Any `403` from the SEC is treated as a rate-limit block: the first pauses 10 minutes, a second
fails the run. The fact and universe rules are versioned files: change one, raise its `version`,
and the next `fundamentals-refresh` reloads every company under the new rules.

The compose database is disposable: its data lives in tmpfs, and it gets a new port when it
restarts. After `docker compose stop/start postgres`, restart the backend (it re-runs the
migrations) and update `DATABASE_PORT`.

`make run` and `uv run` start Python as a child process. To simulate a crash, `kill -9` the
`python -m main` process itself; killing the wrapper leaves the worker running.

| Exit code | Meaning |
|---|---|
| `0` | Succeeded, or skipped because the same job is already running |
| `1` | Failed (recorded as `FAILED` when the database was reachable) |
| `2` | Invalid configuration, bad arguments or an unknown job |
| `143` | Stopped by SIGTERM (recorded as `FAILED`, "Stopped by the platform") |

Logs are JSON lines on stdout: `job_run_started`, `job_run_finished`, `job_run_skipped`,
`orphan_runs_failed`, `job_run_not_started`.

## How a run works

1. Take a Postgres advisory lock for the job. If another run holds it, log `job_run_skipped` and exit 0.
2. Mark any `RUNNING` row left by a killed run `FAILED` ("Interrupted before finishing").
3. Insert a `RUNNING` row and commit it, so the status page shows the run while it runs.
4. Run the job, then mark the row `SUCCEEDED` with its counts or `FAILED` with a safe reason.

001's heartbeat reads `jobs` and writes only `job_runs`. The 003 jobs write the market data
(`price_bars`, `price_bar_revisions`, `corporate_actions`, `trading_days`, the market measures,
`price_coverage`, `fx_rates`); a price bar is changed only together with a revision copy, so
every received version stays. The 002 jobs also write the universe
(`companies`, `listings`, `listing_ticker_history`) and the facts (`filings`, `financial_facts`,
`fact_gaps`, `company_coverage`); `filings` and `financial_facts` are insert-only, so earlier
values stay for the point-in-time view (`tests/integration/test_table_access.py` enforces this).
A new job needs an entry in `src/runner/registry.py`, a `jobs` row inserted by a backend
migration, **and** an entry in hl-helm's `worker.jobs` list.

## Develop

```sh
make check          # ruff + ruff format --check + mypy --strict + pytest + coverage gates
make test-unit      # no Docker
make sync-schema    # copy the backend's migrations into schema/migrations (BACKEND_DIR=...)
make hooks          # pre-commit: lint, types, unit tests
```

The integration tests need Docker. They start Postgres 17 and apply `schema/migrations` with the
Flyway container, so they run on the backend's real schema. CI's `schema-drift` job fails when
`schema/migrations` differs from the backend's `main`.

Coverage gates: 90% line+branch overall and an 80% floor per package (`scripts/coverage_gate.py`).

### Recording SEC fixtures

Tests never call the SEC. To refresh the recorded responses (about 1,500 requests, 4 minutes),
run in your own shell with your own contact:

```sh
SEC_USER_AGENT="HL Invest <your email>" make record-edgar
SEC_USER_AGENT="HL Invest <your email>" make record-edgar ARGS=--report-exclusions

# 003: only the per-class share counts and the multi-class 10-K instances
SEC_USER_AGENT="HL Invest <your email>" make record-edgar ARGS=--only-003
SEC_USER_AGENT="HL Invest <your email>" make record-edgar ARGS=--only-003-diluted
# Print a 10-K's class conversion rates (writes nothing)
SEC_USER_AGENT="HL Invest <your email>" make class-conversions ARGS="<cik> <accession>"
```

### Recording EODHD and Frankfurter fixtures

Tests never call EODHD or Frankfurter. Recording EODHD costs about 960 of the 10,000 daily calls.
**Never commit the key**: export it in your own shell without echoing it, and unset it afterwards.
The recorder strips the key from every file name and body, and keeps only the call counter from
`/api/user`; a test fails if `api_token` appears anywhere in the fixtures.

```sh
read -rs EODHD_API_TOKEN && export EODHD_API_TOKEN
make record-eodhd                 # tests/fixtures/eodhd; prints the thin stock and calls spent
unset EODHD_API_TOKEN
make record-frankfurter           # tests/fixtures/frankfurter; one public request, no key
```

The first rewrites `tests/fixtures/edgar/`, keeping only what the worker reads, and prints the
public-float counts. The second writes nothing and prints which large companies have no industry
code (the fund rule check). The script never writes the contact into a file; check `git diff`
anyway before committing. On macOS, a Python without system certificates needs
`SSL_CERT_FILE` pointing at a CA bundle (e.g. `certifi`).
