.PHONY: install lint format typecheck imports test test-cov up down run migrate revision seed ingest discover-boards schedule-install schedule-remove schedule-status schedule-run-now check-profile resume-report fit-report prepare judge draft llm-smoke llm-spend docker-build clean

install:
	pip install -e ".[dev]"

lint:
	ruff check app tests scripts

format:
	ruff format app tests scripts

typecheck:
	mypy

imports:
	lint-imports

test:
	pytest

test-cov:
	pytest --cov --cov-report=term-missing

up:
	docker compose up -d postgres

down:
	docker compose down

run:
	uvicorn app.main:app --reload

migrate:
	alembic upgrade head

revision:
	alembic revision --autogenerate -m "$(m)"

seed:
	python -m scripts.seed_sources

ingest:
	python -m scripts.run_ingestion $(s)

discover-boards:
	python -m scripts.discover_boards $(a)

# The scheduled discovery run (launchd, every 4 h) - run these from the venv.
schedule-install:
	python -m scripts.schedule install

schedule-remove:
	python -m scripts.schedule remove

schedule-status:
	python -m scripts.schedule status

schedule-run-now:
	python -m scripts.schedule run-now

check-profile:
	python -m scripts.check_profile

resume-report:
	python -m scripts.resume_choice_report $(a)

fit-report:
	python -m scripts.fit_report $(a)

prepare:
	python -m scripts.prepare $(a)

judge:
	python -m scripts.judge $(a)

draft:
	python -m scripts.draft $(a)

llm-smoke:
	python -m scripts.llm_smoke

llm-spend:
	python -m scripts.llm_smoke --spend

docker-build:
	docker build -f docker/Dockerfile -t tortoiseandhire:local .

clean:
	find . -type d -name "__pycache__" -exec rm -rf {} +
	rm -rf .pytest_cache .mypy_cache .ruff_cache htmlcov .coverage
