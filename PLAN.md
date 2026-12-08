# HireSense Agentic Shortlist Service: Build Plan

Deadline: 24h. Goal: a small, working adaptive agent with evidence-backed ranking, approval gates, one trained AI component, and credible evaluation.

## 1. Design principles
- **Deterministic spine, LLM at the edges.** Code owns state, filters, scoring, thresholds, budgets, gating. LLM only: brief parsing, next-action choice (from a fixed menu), quote extraction for the top ~15, rationale text.
- **Must-haves are a hard gate**, not a weighted term. Weighted score ranks gate survivors only.
- **Small stack, 10-minute setup, no credentials in repo.**
- **Job-relevant signals only.** Never rank on name, city (beyond a stated location requirement), age proxies, school prestige.

## 2. Stack (decisions locked)
| Concern | Choice | Why / scale note |
|---|---|---|
| API | FastAPI | HTTP ops: start, inspect, clarify, refine, approve/reject, results, traces |
| Agent graph | LangGraph + SQLite checkpointer | cyclic graph, pause/resume at human gates |
| Tools | MCP server (`mcp` SDK): `search_profiles`, `read_profile`, `save_shortlist` | plus a separate MCP client demo script |
| Storage | SQLite (sessions, traces, saved shortlists) | 10M design: Postgres + partitioning |
| Vectors | numpy cosine over normalized embeddings | 10M design: sharded HNSW / pgvector + two-stage retrieval |
| Embeddings | small local sentence-transformer (bge/e5-small) with hashed-TF-IDF fallback | fallback keeps tests runnable offline |
| LLM | OpenAI-compatible client; `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` from env; offline `mock` mode for tests | |
| No | Postgres (dev), Next.js, Chroma | out of scope / breaks 10-min setup |

## 3. Graph

```
Input -> PARSE (must / preferred / inferred / unknown + weight profile)
      -> [HUMAN: clarify + approve plan]
      -> SEARCH (MCP search_profiles; retrieval + rerank)
      -> ASSESS (evidence extraction -> must-have verdicts met/not_met/unknown + quote + source)
      -> GATE (all met -> pool; unknowns -> provisional; known failures -> excluded)
      -> SCORE (7 dims, 0-5, anchored rubric; code features + LLM on top ~15)
      -> ENOUGH? (>= 5 above threshold) --no--> STRATEGY -> SEARCH
           stops: 3 loops | token/step budget | no new candidates
      -> SHORTLIST (top 5 + provisional + excluded, with evidence)
      -> [HUMAN: approve / reject / refine] -- refine --> FEEDBACK -> PARSE/PLAN
      -> [approve] -> SAVE (MCP save_shortlist, idempotency key)
Cross-cutting: injection sanitizer, JSON repair, tool retry, trace log.
```

### Adaptive strategy (the LLM picks from a fixed menu; code validates)
Observation (code-computed): `n_candidates, n_pass_gate, n_unknown, must_have_coverage{skill:count}, top_score, new_since_last, budget_left, loops_used`.

| Observation | Action |
|---|---|
| a must-have has near-zero coverage | `expand_synonyms` |
| synonyms gave no gain | `adjacent_skills` (marked inferred, never "met") |
| many unknowns | `deepen` (read_profile, re-extract) |
| too many weak results | `tighten` |
| too few overall | `relax_preference` (never a must-have without approval) |
| bottleneck skill rare | `reorder` (rarest must-have first) |
| enough / budget / no gain | `stop` |

## 4. Applied AI component (trained, evaluated)
**Problem:** given (must-have, profile evidence chunk) predict `met | not_met | unknown`.
- **Representation:** features per (must-have, profile): NLI entailment prob (DeBERTa-v3 MNLI, chunked per job), embedding similarity, skill in job description vs only in skills list, months since last use (vs as-of date), duration, title match, contradiction flag, injection flag.
- **Model:** logistic regression / gradient boosting on hand labels (+ isotonic calibration). Skill ontology maps synonyms and adjacent skills.
- **Baselines:** (a) BM25 + LLM reads every profile; (b) NLI alone; (c) keyword match.
- **Why not LLM-only:** cost, latency, calibration, determinism. LLM sees ~15 profiles, not 300.
- **Eval:** hand labels, ~30 profiles per brief, 1/3 held out (never used for tuning). Metrics: retrieval recall@k, ranking nDCG, evidence accuracy, constraint violations, model calls, tokens, cost, median / P95 latency with n runs. Stretch: >=50% cost cut at equal quality.

## 5. Scoring
Weights (default): experience 20, skills 25, education 5, progression 10, domain 10, project depth 15, impact 15. Fresher profile moves weight from progression/domain/experience/impact to skills/education. `weighted = sum(score/5 * weight)`. Anchored 0-5 rubric in `docs/rubric.md`. Selection: top 5 of gate survivors; threshold (tuned on train labels) only decides "enough found".

## 6. Safety & reliability
Step and spend caps; schema validation + repair for LLM JSON; tool retry/backoff; idempotency keys on requests and save; injection sanitizer (profile text is data, never instructions); approval required before save and before any must-have change; no private chain-of-thought in traces.

## 7. Repo layout
```
hiresense/
  PLAN.md  README.md  pyproject.toml  Makefile  .env.example
  data/            profiles.json briefs.json labels/ asof.txt
  scripts/         generate_data.py  label_helper.py  run_all_briefs.py  mcp_client_demo.py
  src/hiresense/
    config.py  llm.py  ontology.py  sanitize.py  features.py
    retrieval.py  assess.py  scoring.py  strategy.py  graph.py
    store.py  trace.py  api.py  mcp_server.py
  tests/           >=20 tests, `make test`
  docs/            rubric.md  engineering_note.md  eval_report.md
  outputs/         per-brief runs and traces
```

## 8. Milestones
| # | Milestone | Status |
|---|---|---|
| 0 | Plan, repo scaffold | in progress |
| 1 | Skill ontology + messy data generator + briefs + as-of date | next |
| 2 | Labelling rubric + labels (train / held-out split) | |
| 3 | Retrieval + features + must-have classifier + baselines | |
| 4 | Scoring + gate + shortlist | |
| 5 | LangGraph agent + strategy + human gates + state | |
| 6 | MCP server/client + FastAPI + traces | |
| 7 | Safety tests, 20+ tests, eval run, failure analysis | |
| 8 | Engineering note, outputs for 5 briefs | |

## 9. Assumptions
- As-of date: **2026-12-01** (used for recency and "current" jobs).
- Data is synthetic, script-generated with a fixed seed; the generator is documented. Synthetic data limits: templated language, cleaner skill distributions than reality, labels derived from my own rubric.
- AI coding tools used: Claude Code (disclose in README).
