CONFIG ?= baseline
CONCURRENCY ?= 1
export CONFIG
LAB = DB_NAME=nimbus_lab docker compose -p mlops-hw3-lab

.PHONY: env models up seed health down test dev eval load lab

env:
	python3 tools/env.py

models:
	bash tools/local_models.sh up

up: env
	docker compose up --build --wait

seed:
	docker compose exec -T agent python -m nimbus.seed

health:
	docker compose exec -T agent python -m nimbus.client health

down:
	docker compose down
	$(LAB) down

lab: env
	$(LAB) build
	$(LAB) up --wait domain

test: lab
	$(LAB) run --rm -T agent python -m pytest -q

dev eval: lab
	$(LAB) run --rm -T agent python -m tools.evaluate $@ $(CASES)

load: lab
	$(LAB) run --rm -T agent python -m tools.evaluate load $(CONCURRENCY)
