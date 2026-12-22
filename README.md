# hl-invest-worker

The HL Invest scheduled job runner. A Python CLI, started by a Kubernetes CronJob, that runs one
job, records the run in Postgres and exits. It has **no HTTP interface**. The backend reads the
runs and shows them on the job status page.

Specs: [hl-investment-opportunity-spec](https://github.com/valyalkin/hl-investment-opportunity-spec),
features `001-platform-foundation` and `002-us-universe-fundamentals` (contract:
`contracts/worker-cli.md` in each).

| Job | Schedule (chart) | What it does |
|---|---|---|
| `heartbeat` | daily 06:00 UTC | Proves the pipeline runs end to end (001) |
| `universe-refresh` | Sunday 02:00 UTC | Builds the US company universe from SEC EDGAR: NYSE/Nasdaq 10-K filers with a public float of US$2B or more, classified by scorecard type (002) |
| `fundamentals-refresh` | Sunday 04:00 UTC | Loads annual financial facts for active companies whose latest 10-K, or the rules, changed; writes gaps and coverage (002) |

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

001's heartbeat reads `jobs` and writes only `job_runs`. The 002 jobs also write the universe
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

# EODHD (~960 of the 10,000 daily calls); export the key first: read -rs EODHD_API_TOKEN && export EODHD_API_TOKEN
make record-eodhd
```

The first rewrites `tests/fixtures/edgar/`, keeping only what the worker reads, and prints the
public-float counts. The second writes nothing and prints which large companies have no industry
code (the fund rule check). The script never writes the contact into a file; check `git diff`
anyway before committing. On macOS, a Python without system certificates needs
`SSL_CERT_FILE` pointing at a CA bundle (e.g. `certifi`).
