PY ?= .venv/bin/python
MODEL = models/must_have_clf.joblib
.PHONY: setup data train test demo eval api ui mcp-demo nli
setup:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
data:
	$(PY) scripts/generate_data.py
$(MODEL): data/labels/labels.json data/stress_cases.json
	PYTHONPATH=src $(PY) scripts/train_classifier.py
train: $(MODEL)
test: $(MODEL)
	$(PY) -m pytest -q
demo: $(MODEL)
	PYTHONPATH=src $(PY) scripts/run_all_briefs.py
eval: $(MODEL)
	PYTHONPATH=src $(PY) scripts/evaluate.py
api ui: $(MODEL)
	PYTHONPATH=src .venv/bin/uvicorn hiresense.api:app --host 127.0.0.1 --port 8000
mcp-demo:
	$(PY) scripts/mcp_client_demo.py
nli: $(MODEL)   # optional: needs `pip install torch transformers`; trains the +NLI model and compares it
	PYTHONPATH=src $(PY) scripts/train_classifier.py --nli
	PYTHONPATH=src $(PY) scripts/nli_eval.py
