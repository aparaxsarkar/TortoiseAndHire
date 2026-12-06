.PHONY: install lint format typecheck imports test test-cov up down run migrate revision seed ingest discover-boards schedule-install schedule-remove schedule-status schedule-run-now cycle-install cycle-remove cycle-status cycle-run-now apply-schedule-install apply-schedule-remove apply-schedule-status apply-schedule-run-now apply-schedule-check check-profile resume-report fit-report prepare judge judge-eval draft cover review apply fill-report llm-smoke llm-spend docker-build clean

# Every target runs the project's own Python (CLAUDE.md: the venv at
# ~/.venvs/tortoiseandhire, made by uv), so `make ...` works in a fresh terminal
# without activating anything - macOS's own python3 is 3.9 and has none of the
# dependencies. Where that venv doesn't exist, the tools on PATH are used.
VENV ?= $(HOME)/.venvs/tortoiseandhire
ifneq ($(wildcard $(VENV)/bin/python),)
BIN := $(VENV)/bin/
else
BIN :=
endif
PYTHON := $(BIN)python
UV ?= $(or $(shell command -v uv 2>/dev/null),$(HOME)/.local/bin/uv)

install:
	$(UV) pip install --python $(PYTHON) -e ".[dev]"

lint:
	$(BIN)ruff check app tests scripts

format:
	$(BIN)ruff format app tests scripts

typecheck:
	$(BIN)mypy

imports:
	$(BIN)lint-imports

test:
	$(BIN)pytest

test-cov:
	$(BIN)pytest --cov --cov-report=term-missing

up:
	docker compose up -d postgres

down:
	docker compose down

run:
	$(BIN)uvicorn app.main:app --reload

migrate:
	$(BIN)alembic upgrade head

revision:
	$(BIN)alembic revision --autogenerate -m "$(m)"

seed:
	$(PYTHON) -m scripts.seed_sources

ingest:
	$(PYTHON) -m scripts.run_ingestion $(s)

discover-boards:
	$(PYTHON) -m scripts.discover_boards $(a)

# The scheduled cycle (launchd, at 0, 4, 8, 12, 16, 20): discovery, then apply when it is done. This is
# the one to use; installing it removes the two separate agents below. Run these from the venv.
cycle-install:
	$(PYTHON) -m scripts.schedule install --agent cycle $(a)

cycle-remove:
	$(PYTHON) -m scripts.schedule remove --agent cycle

cycle-status:
	$(PYTHON) -m scripts.schedule status --agent cycle

cycle-run-now:
	$(PYTHON) -m scripts.schedule run-now --agent cycle

# The separate discovery run (launchd, every 4 h) - run these from the venv.
schedule-install:
	$(PYTHON) -m scripts.schedule install

schedule-remove:
	$(PYTHON) -m scripts.schedule remove

schedule-status:
	$(PYTHON) -m scripts.schedule status

schedule-run-now:
	$(PYTHON) -m scripts.schedule run-now

# The scheduled apply worker (roadmap 3.7): `make apply-schedule-install a="--hours 0-23 --every 4"`.
# `apply-schedule-check` proves launchd can run it (reads everything, fills nothing).
apply-schedule-install:
	$(PYTHON) -m scripts.schedule install --agent apply $(a)

apply-schedule-remove:
	$(PYTHON) -m scripts.schedule remove --agent apply

apply-schedule-status:
	$(PYTHON) -m scripts.schedule status --agent apply

apply-schedule-run-now:
	$(PYTHON) -m scripts.schedule run-now --agent apply

apply-schedule-check:
	$(PYTHON) -m scripts.schedule check

check-profile:
	$(PYTHON) -m scripts.check_profile

resume-report:
	$(PYTHON) -m scripts.resume_choice_report $(a)

fit-report:
	$(PYTHON) -m scripts.fit_report $(a)

prepare:
	$(PYTHON) -m scripts.prepare $(a)

judge:
	$(PYTHON) -m scripts.judge $(a)

draft:
	$(PYTHON) -m scripts.draft $(a)

review:
	$(PYTHON) -m scripts.review $(a)

judge-eval:
	$(PYTHON) -m scripts.judge_eval $(a)

apply:
	$(PYTHON) -m scripts.apply $(a)

cover:
	$(PYTHON) -m scripts.cover $(a)

fill-report:
	$(PYTHON) -m scripts.fill_report $(a)

llm-smoke:
	$(PYTHON) -m scripts.llm_smoke

llm-spend:
	$(PYTHON) -m scripts.llm_smoke --spend

docker-build:
	docker build -f docker/Dockerfile -t tortoiseandhire:local .

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
