.PHONY: setup data test
setup:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
data:
	.venv/bin/python scripts/generate_data.py
test:
	.venv/bin/pytest -q
