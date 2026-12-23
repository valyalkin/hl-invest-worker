# Every target goes through `uv run`: the project's .venv and the locked versions, never the PATH's.
.PHONY: install check lint format typecheck test test-unit run sync-schema hooks image record-eodhd record-edgar record-frankfurter class-conversions

# src/ is the import root: config, error, model, repository, runner and service are top-level packages.
export PYTHONPATH := src

# The backend owns the schema; tests build their database from a copy of its Flyway migrations.
BACKEND_DIR ?= ../hl-invest-backend

install:            ## create .venv and install exactly what uv.lock says
	uv sync --locked

check: lint typecheck test   ## the gate: run before reporting any change finished

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff check --fix .
	uv run ruff format .

typecheck:
	uv run mypy

test:               ## unit + integration (needs Docker), then the per-package coverage floor
	uv run pytest
	uv run python -m scripts.coverage_gate

test-unit:          ## no Docker, no network
	uv run pytest -m "not integration" --no-cov

run:                ## run one job against the database in .env: make run JOB=heartbeat
	cd src && set -a && { [ ! -f ../.env ] || . ../.env; } && set +a && uv run python -m main run $(JOB)

record-eodhd:       ## operator only: re-record tests/fixtures/eodhd (~960 calls; EODHD_API_TOKEN exported): make record-eodhd ARGS="--latest 2026-12-18"
	EODHD_MODE=live uv run python -m scripts.record_eodhd $(ARGS)

record-frankfurter: ## re-record tests/fixtures/frankfurter (one public request, no key): make record-frankfurter ARGS="--to 2026-12-18"
	uv run python -m scripts.record_frankfurter $(ARGS)

record-edgar:       ## operator only: re-record tests/fixtures/edgar (SEC_USER_AGENT exported)
	uv run python -m scripts.record_edgar $(ARGS)

class-conversions:  ## operator only: print a 10-K's class conversion rates (SEC_USER_AGENT exported): make class-conversions ARGS="<cik> <accession>"
	uv run python -m scripts.class_conversions $(ARGS)

sync-schema:        ## copy the backend's Flyway migrations into schema/migrations
	rm -f schema/migrations/*.sql
	cp $(BACKEND_DIR)/src/main/resources/db/migration/*.sql schema/migrations/

hooks:
	git config core.hooksPath githooks

IMAGE ?= hl-invest-worker:local
image:
	docker build $(if $(UV_IMAGE),--build-arg UV_IMAGE=$(UV_IMAGE)) -t $(IMAGE) .
