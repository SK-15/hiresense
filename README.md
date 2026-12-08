# HireSense: agentic AI shortlist service

A small Python service that works like a technical recruiter: it takes a hiring brief, searches and assesses candidates, adapts its search from what it observes, and recommends a shortlist for **human approval**. No credentials are stored in this repo.

- Design, state, model choices, scale plan, limitations: [docs/engineering_note.md](docs/engineering_note.md)
- Results and honest caveats: [docs/eval_report.md](docs/eval_report.md)
- Failures found and fixed: [docs/failures.md](docs/failures.md)
- Labelling rubric: [docs/rubric.md](docs/rubric.md) · scoring calibration: [docs/scoring_calibration.md](docs/scoring_calibration.md)
- Outputs and traces for all five briefs: [outputs/](outputs/) (start with [outputs/SUMMARY.md](outputs/SUMMARY.md))

**AI tools disclosure:** built with Claude Code (Anthropic). I can explain and change any part live.

## Setup (about 5 minutes, Python 3.11+)

```bash
make setup      # creates .venv and installs dependencies
make test       # trains the classifier if needed, then runs all tests (one command)
```

No API key is needed. The whole system, including the tests and the demo, runs offline with a rule-based brief parser and a deterministic strategy policy. To use a real model, copy `.env.example` to `.env` and set an OpenAI-compatible endpoint:

```bash
export LLM_MODE=live
export LLM_BASE_URL=https://api.openai.com/v1   # any OpenAI-compatible server (Ollama, vLLM, a free tier, ...)
export LLM_MODEL=gpt-4o-mini
export LLM_API_KEY=...                           # your own key
```

Without those variables the LLM is simply not used (0 calls). Optional limits: `LLM_MAX_CALLS`, `LLM_MAX_TOKENS`, `LLM_PRICE_IN`/`LLM_PRICE_OUT` (USD per 1M tokens, for cost in traces).

## The web UI (easiest way to see everything)

```bash
make ui         # then open http://localhost:8000
```

| Tab | What you can do |
|---|---|
| **Run** | pick one of the five sample briefs (or write your own), start a session and walk through the human gates: answer clarifying questions, approve the plan, review the shortlist with verbatim evidence for every must-have, send feedback (reject / pin / reweight), approve a requirement change, approve and save. Shows the strategy timeline and the trace log. |
| **Graph** | the compiled LangGraph, drawn from the graph object itself, with your session's path highlighted and the node waiting for you pulsing |
| **Decisions** | every design decision with the alternative we rejected and why |
| **Evaluation** | baseline vs improved: stress cases, cost, latency, retrieval, parsing; a button re-runs the evaluation |
| **Docs** | engineering note, failures fixed, rubric, scoring calibration, README |

The UI is a static page served by the same FastAPI app (`src/hiresense/ui/`, no build step). It is meant for local use: bind it to localhost, do not expose it publicly.

## Run it

```bash
make demo       # all five briefs end to end with a scripted recruiter -> outputs/
make eval       # baseline vs improved evaluation -> docs/eval_report.md
make ui         # web UI + HTTP API on http://localhost:8000  (API docs at /docs)
make mcp-demo   # independent MCP client (uses only the mcp SDK) against the MCP server
```

Run the agent over MCP instead of in-process: `HS_TOOLS=mcp make api`.

### HTTP flow (curl)

```bash
SID=$(curl -s -X POST :8000/sessions -H 'content-type: application/json' \
  -d '{"brief":"Senior backend engineer in Bengaluru, 5-8 years, strong Java and Kafka, preferably product engineering experience, with experience building scalable distributed systems."}' | jq -r .session_id)
curl -s :8000/sessions/$SID                                   # inspect: status + the pending question
curl -s -X POST :8000/sessions/$SID/plan -H 'content-type: application/json' -d '{"approved":true}'
curl -s :8000/sessions/$SID/result                            # shortlist, provisional, excluded, evidence, strategy history
curl -s -X POST :8000/sessions/$SID/refine -H 'content-type: application/json' \
  -d '{"feedback":{"reject":[{"id":"P0252","reason":"needs_more_depth"}]}}'
curl -s -X POST :8000/sessions/$SID/approve -H 'content-type: application/json' -d '{}'   # the only path to saving
curl -s :8000/sessions/$SID/traces                            # actions, inputs, outputs, decisions, tokens, cost, timing
```

| Endpoint | Purpose |
|---|---|
| `POST /sessions` | start (idempotent with `idempotency_key`) |
| `GET /sessions/{id}` | inspect status and the pending human question |
| `POST /sessions/{id}/clarify` | answer clarifying questions, or `{"skip": true}` |
| `POST /sessions/{id}/plan` | approve or reject the plan (optionally edit requirements) |
| `POST /sessions/{id}/refine` | recruiter feedback; may propose adopting a relaxed scenario |
| `POST /sessions/{id}/requirement-change` | approve or decline a **mandatory requirement change** |
| `POST /sessions/{id}/approve` / `reject` | decide on the shortlist |
| `GET /sessions/{id}/result` / `traces` | results and trace log |

Wrong-state calls return 409, unknown sessions 404, invalid input 422. Every action accepts an optional `request_id` for safe retries.

### MCP tools

`search_profiles`, `read_profile`, `coverage`, `save_shortlist`, `saved_shortlists` (stdio: `PYTHONPATH=src python -m hiresense.mcp_server`). `save_shortlist` is refused without an approval token that only the human-approve step can mint.

## Human control, in code
- Saving requires an approved review; the save tool verifies a server-minted token for that exact session and shortlist.
- Changing a must-have (including adopting a relaxed scenario) requires a separate approval.
- Plan approval comes before the first search.

## Layout
```
data/        profiles.json (285 synthetic), briefs.json (5), brief_specs.json (gold requirements), labels/labels.json (150), stress_cases.json, asof.txt
scripts/     generate_data.py  label_helper.py  train_classifier.py  evaluate.py  run_all_briefs.py  mcp_client_demo.py  eval_retrieval.py  eval_gate.py  stress_eval.py
src/hiresense/  agent.py (LangGraph)  api.py  api_extras.py  ui/  mcp_server.py  mcp_client.py  tools.py  store.py  brief.py  strategy.py  feedback.py
                scenarios.py  retrieval.py  features.py  classifier.py  rules.py  assess.py  scoring.py  shortlist.py  ontology.py  sanitize.py  llm.py
tests/       70+ tests, one command: make test
docs/        decisions.md  engineering_note.md  eval_report.md  failures.md  rubric.md  scoring_calibration.md
outputs/     per-brief results, traces, transcripts; failure-recovery demos; eval.json
```

## Data
Fully synthetic and script-generated (`scripts/generate_data.py`, seed 42, no LLM, no network): 285 profiles with the messy cases the assignment lists (missing fields, contradictory dates, inconsistent terms, unsupported claims, ambiguous titles, stale experience, misleading descriptions, adjacent skills, prompt injection). As-of date: **2026-12** (`data/asof.txt`). Regenerate with `make data` (this changes ids and invalidates labels, so don't do it casually).

## Labels
`data/labels/labels.json`: 30 profiles per brief (150), split fixed by hash (10 per brief held out). Drafted by rules, then **reviewed by an AI reviewer (Claude), not a human**: 7 verdicts overridden, all years rules (`python3 scripts/label_helper.py stats`, `docs/rubric.md` section 4). They are therefore not independent of the rules; a human second review is the right next step: `python3 scripts/label_helper.py review B1_clear`, then `finalize`, delete `models/`, `make eval`.

## Known limitations
See the engineering note, section 8. Short version: synthetic data, unreviewed labels, no live-LLM run, a planned pretrained NLI feature not implemented, and a single agent lock.
