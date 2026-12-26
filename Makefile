.PHONY: run test lint format check clean up down migrate seed

run:
	uvicorn src.api.main:app --reload --host 0.0.0.0 --port 8000

test:
	pytest tests/unit -v

test-all:
	docker compose --env-file data/homematch.env run --rm checks

up:
	docker compose --env-file data/homematch.env up -d --wait

down:
	docker compose --env-file data/homematch.env stop

migrate:
	python -m src.manage migrate

seed:
	python -m src.manage seed

sync-saleai:
	python -m src.manage sync_saleai

lint:
	ruff check src/ tests/

format:
	ruff format src/ tests/

check: lint format test

clean:
	find . -type d -name __pycache__ -exec rm -rf {} +
	find . -type d -name .pytest_cache -exec rm -rf {} +
	find . -type d -name .ruff_cache -exec rm -rf {} +
