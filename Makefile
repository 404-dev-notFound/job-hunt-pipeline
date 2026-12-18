# Quickstart shortcuts. Every target is a plain docker compose / python command,
# so Windows users without make can copy the command from here or docs/quickstart.md.
.PHONY: workspace up down logs ps build config test lint

workspace:
	mkdir -p workspace/cv workspace/applications

up: workspace
	docker compose up -d --wait

down:
	docker compose down

logs:
	docker compose logs -f --tail 100

ps:
	docker compose ps

build:
	docker compose build

config:
	docker compose config --quiet

test:
	python -m pytest tests
	cd backend && python -m pytest -m "not slow" --cov --cov-fail-under=88

lint:
	ruff check backend scripts tests
