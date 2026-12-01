PYTHON ?= python

.PHONY: demo test lint refresh smoke down
demo:
	docker compose up --build --wait
test:
	$(PYTHON) -m pytest
lint:
	$(PYTHON) -m ruff check .
	$(PYTHON) -m ruff format --check .
refresh:
	docker compose run --rm --no-deps bootstrap tcg refresh
smoke:
	$(PYTHON) scripts/smoke_test.py
down:
	docker compose down

