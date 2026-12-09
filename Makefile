.PHONY: install setup test run seed screenshots-note
install:
	pip install -e ".[dev]"
setup:            ## synthetic data -> train -> SHAP additivity proof -> artifacts + model card
	python scripts/setup_explainability.py
test:
	python -m pytest
run:
	uvicorn fama_poc.app:get_app --factory --port 8000
seed:             ## needs `make run` in another terminal
	python scripts/seed_demo.py http://127.0.0.1:8000
