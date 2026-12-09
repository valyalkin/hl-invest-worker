# hl-invest-worker

The HL Invest scheduled job runner. A Python CLI, started by a Kubernetes CronJob, that runs one
job, records the run in Postgres and exits. It has **no HTTP interface**. The backend reads the
runs and shows them on the job status page.

Specs: [hl-investment-opportunity-spec](https://github.com/valyalkin/hl-investment-opportunity-spec),
feature `001-platform-foundation` (contract: `contracts/worker-cli.md`).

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
```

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

The worker reads `jobs` and writes only `job_runs`. A new job needs an entry in
`src/runner/registry.py` **and** a `jobs` row inserted by a backend migration.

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
