# Engineering note: HireSense agentic shortlist service

AI coding assistance: this repository was built with **Claude Code** (Anthropic) pair-programming. The author reviewed the design decisions and must be able to explain and change any part live. Nothing here was auto-generated without being read.

Status of honesty up front: no live LLM was run in this environment (no API key), the 150 evaluation labels were drafted by rules and then **reviewed by an AI reviewer (Claude, at the author's request), not an independent human** (7 verdicts overridden; see `docs/appendix.md` part 2), and the pretrained NLI feature was built and measured but did **not** beat the base classifier, so it is opt-in. Section 7 says what each of these means for the numbers.

---

## 1. Architecture

```mermaid
flowchart TD
  U[Recruiter / test script] -->|HTTP| API[FastAPI]
  API --> AG[LangGraph agent<br/>state in SQLite checkpoints]
  AG -->|tool calls| MCPC[MCP client]
  MCPC -.stdio.-> MCPS[MCP server<br/>search_profiles, read_profile,<br/>coverage, save_shortlist*]
  MCPS --> RET[Hybrid retrieval<br/>ontology BM25 + LSA + RRF]
  AG --> GATE[Gate: classifier + exact rules]
  GATE --> SC[7-dimension scoring]
  SC --> SL[Shortlist: qualified / provisional / excluded]
  AG -.optional.-> LLM[(OpenAI-compatible LLM<br/>parse, strategy pick, top-15 refine)]
  AG --> ST[(SQLite: sessions, traces,<br/>approvals, shortlists)]
  MCPS --> ST
```
`*` save_shortlist needs a human-approval token minted only by the approve path.

### Agent graph and human gates

```
parse -> [clarify] -> plan -> [plan_approval] -> search -> assess -> strategy --+--> search (adapt)
                                                                              +--> finalize -> [review] -> approve -> save
                                                                                                      -> reject  -> end
                                                                                                      -> refine  -> feedback -> [requirement_change?] -> search
[ ... ] = LangGraph interrupt: the graph stops, state is checkpointed, an HTTP call resumes it.
```

Adaptive loop. After each search, code computes an observation (candidates, qualified, above-threshold, new candidates, per-requirement coverage, steps left). Code computes which strategies are still allowed; the LLM (when available) picks one with a one-line reason, otherwise a deterministic policy does. The menu is fixed: `reorder_rarest_first`, `widen`, `expand_synonyms`, `stop`. Stop conditions: >= 5 candidates above threshold, 3 loops, step budget, or no new candidates. Mandatory requirements are never changed by this loop.

Scenario comparison. When fewer than 3 candidates qualify, each skill requirement is relaxed one at a time with its adjacent skills, every variant runs through the same gate and scoring, and the best one is shown next to the strict result (`A_strict` vs `B_relaxed`) with per-candidate trade-offs. Adopting it is a mandatory-requirement change and needs its own approval.

## 2. State design

- **LangGraph state** (JSON-only, checkpointed per step in SQLite, thread id = session id): brief, answers, parsed spec, weights, search params, tried strategies, loop and step counters, cumulative candidate ids, observation, strategy history, known failures, pinned ids, review round, result, status, notes. Sessions survive a process restart (tested).
- **SQLite tables:** `sessions` (idempotency key per brief), `requests` (idempotent resume responses), `traces`, `approvals` (human-approval tokens), `shortlists` (saved once per idempotency key).
- **Interrupt nodes do nothing before the interrupt**, so re-execution on resume has no duplicate side effects.
- **Duplicate handling:** start is idempotent by key; resume is idempotent by `request_id`; the derived key binds the payload to the pending question (see failure F3).
- **Budgets:** step cap (60), loop cap (3), LLM call and token caps, circuit breaker after 2 failed model calls (F4).

## 3. What the LLM decides, and what code decides

| Decision | Who | Notes |
|---|---|---|
| Turn the brief into must / preferred / inferred / unknown | LLM when available, else rule parser | Output schema-validated; invalid -> rules. A human approves the result before any search. |
| Which clarifying questions to ask | rule parser (LLM may add) | Asked only when a requirement is missing. |
| Next search strategy | LLM picks from code-computed allowed list, else deterministic policy | Invalid pick -> policy. |
| Retrieval, filters, ranking signals | code | Filters drop only on a known violation. |
| met / not_met / unknown per must-have | code: trained classifier (skills) + exact rules (years, location, services-only, regex) | Never the LLM. Unsure -> unknown. |
| Weighted score | code, except project depth and impact, which the LLM may refine for the top 15 only | Bad output -> code score kept. |
| Rationale and uncertainty text | code templates | Quotes are verbatim from the profile. |
| Save, change a must-have, abort | humans (approval gates); code enforces | Save needs an approval token minted by the approve path. |

## 4. Model and algorithm choices

- **Applied AI component: must-have classifier** (`classifier.py`, `features.py`).
  - **Problem:** given a skill requirement and a profile, predict met / not_met / unknown. Abstain to unknown below confidence tau.
  - **Representation:** 23 features: counts of strong, weak, negated and learning-only sentences mentioning the skill; recency and total duration of strong use; skills-list-only; contradictory dates; years mismatch; injection flag; BM25 and dense similarity; adjacent-skill presence.
  - **Model:** gradient boosting, chosen with tau by 5-fold CV on the training split only.
  - **Baselines:** literal keyword anywhere; the rule assessor (the draft-label logic).
  - **Why not LLM-only:** an LLM-reads-everything baseline costs about 250 calls and about 157k tokens for five briefs (projected from real prompt sizes); the classifier gate plus top-15 refinement needs about 28 calls and 4k tokens, with deterministic, abstaining behaviour. Cost reduction 98% under assumed prices; quality of an LLM baseline is **not measured** (no key).
- **Retrieval:** per-skill BM25 over ontology-canonicalised tokens (job text outweighs the skills list, weak-context chunks are down-weighted), LSA dense similarity (TF-IDF + SVD, 64 dims, fully offline), reciprocal-rank fusion. A sentence-transformers model can be plugged in with `HS_EMBED_MODEL` (untested).
- **Skill ontology** (`ontology.py`): ~55 skills with aliases and adjacent skills. Adjacent skills widen search but never count as "met" without an approved requirement change.
- **NLI (built, opt-in):** a pretrained DeBERTa-v3 NLI model scores profile sentences against "hands-on experience with X" (`nli.py`; `make nli`). Alone it reaches 21-43% on the stress cases; as 3 extra classifier features it matched the base model on one stress set (93%) and was worse on the other (79%, 1 false met), so the default stays the base classifier and NLI is enabled with `HS_NLI=1`. Cost: about 18 ms per sentence pair on CPU and a torch dependency.

## 5. Data and how it was generated
`scripts/generate_data.py` (seed 42, no LLM, no network) writes 285 profiles: 250 from archetype templates (Java/Python/Go backend, messaging, full-stack, frontend, data, ML, DevOps, .NET, freshers) plus 35 planted candidates written to give every brief qualified, provisional and near-miss cases. As-of date **2026-12**. Messy cases injected with fixed rates: missing fields, contradictory dates, overlapping jobs, inconsistent terms (`k8s`, `Apache Kafka`, `SpringBoot`), unsupported skill claims, ambiguous titles, stale experience, misleading descriptions (weak mentions repeated), inflated years, and prompt injection. `data/briefs.json` holds the five briefs (clear, vague, complex, hard-to-fill, transferable); `data/brief_specs.json` holds the gold requirements used for labelling.

## 6. Safety and reliability
- **Prompt injection:** instruction-like sentences are stripped before indexing, feature extraction and scoring, the profile is flagged in the result, and an injected profile scores the same as its clean twin (tested). The LLM prompts mark profile text as data.
- **Job-relevant signals only:** name, age proxies and school prestige are never used. City is used only when the brief states a location requirement. Education has no data in the profile schema, so it is left empty and its weight renormalised (reported), not imputed.
- **Human control:** save requires an approval token, minted only after a human approves; a client passing a flag or a forged token is refused (MCP and API tests). Changing a must-have requires an approved `requirement_change`.
- **Failure handling:** tool retry with backoff and failure traces; persistent search failure degrades to an empty, warned shortlist that cannot be saved; malformed LLM output retries then falls back; budgets and circuit breaker; duplicate requests are idempotent.
- **Traces** log node, action, inputs, outputs, decision, tokens, cost and timing. They do not contain model reasoning text.

## 7. Evaluation (full tables in `docs/eval_report.md`)
- **Labels:** 30 profiles per brief (150), sampled by stratum, with a written rubric (`docs/appendix.md`) and a split fixed by hash (10 per brief held out). **150 of 150 reviewed, by an AI reviewer working from the same rubric and rules** (0 skill verdicts changed, 7 years verdicts changed: a rounding tolerance and an agreeing-sources rule). The reviewer is not independent of the rule author, so rule-like systems still score ~1.0 on these labels by construction; a human second reviewer is the right next step.
- **What is therefore trustworthy:** (a) the independent stress sets (28 hand-written cases): baseline accuracy 0.50, rules 0.64, classifier 0.93 with 0 false "met" (n small; `test1` was seen while debugging, `test2` was not); (b) the literal baseline's 30 false "met" on held-out items; (c) projected cost and measured compute latency; (d) verbatim-quote grounding of every skill "met" (54 of 54).
- **Retrieval:** recall@50 0.774 (literal) vs 0.824 (improved) against rule-derived relevance over the whole corpus.
- **Latency:** improved pipeline median 161 ms, P95 319 ms (25 samples, warm, offline, 16 cores, LLM network time excluded); baseline gate 6 ms. The improved pipeline is slower; the point is cost and correctness.
- **Meaningful errors found and fixed** (`docs/appendix.md`): F1 year filter dropped valid candidates (recall 0.82 -> 1.00); F2 negated or learning-only evidence judged "met" (accuracy 0.64 -> 0.93, false-met 5 -> 0); F3 duplicate-request cache swallowed a legitimate approval; F4 a broken model burned 21 calls (-> 6).
- **Tuning discipline:** model and tau selected on the train split only; the 0.60 enough-found threshold and scoring weights were set from planted-candidate score distributions, not from held-out labels.

## 8. Limitations
- Synthetic, templated data is easier than real resumes; labels come from my own rubric; one AI reviewer, no human labeller and no agreement score.
- Several scoring dimensions are heuristics tuned to this data (title ladder, product-company list, scale and outcome markers). Impact scores are compressed low because templates rarely include quantified outcomes.
- The classifier's cue lexicons were written by me with the test categories in mind; generalisation to unseen phrasing is only partly evidenced.
- LLM code paths are covered by mock-handler tests only; no live-model run, so real parse, strategy and refine quality is unmeasured.
- One agent lock serialises requests; assessment reads profile text from a local index copy even in MCP mode.
- The rule parser handles these briefs; unusual phrasing relies on the LLM parser.

## 9. Design for 10 million profiles and 1,000 concurrent users (design only, not built or load-tested)

**Corpus.** 10M profiles x ~5 chunks = ~50M chunks.
- Store profiles in Postgres (JSONB) with raw documents in object storage; keep an embedding index in a hybrid search engine (OpenSearch/Elasticsearch kNN or Qdrant/pgvector) so BM25, ANN and structured filters run in one query.
- Embeddings: a 384-d neural model quantised (product quantisation or int8 HNSW) to roughly 50 bytes per vector, about 2.5 GB, sharded over 8-16 nodes with replicas.
- Canonical skill tokens are produced at index time by the ontology; location and years are indexed as pre-filter fields. Missing or untrustworthy values stay in, as today.
- Retrieval is staged: ANN + BM25 top ~500, cheap rerank to ~200, classifier and rules on those, LLM only on the top ~15.

**Precompute.** A feature store keyed by (profile, skill) holds the evidence features the classifier needs (strong and weak counts, recency, duration, flags). Gating becomes a lookup plus batch inference of a small model instead of re-reading text. Features refresh when a profile changes; the ontology is versioned so reindexing is deterministic.

**Sessions and concurrency.** Human gates mean most of 1,000 concurrent sessions are idle at any moment, so active compute is a small fraction.
- Stateless API pods behind a load balancer.
- Agent state in Postgres (LangGraph Postgres checkpointer) or Redis with a **per-session** lock instead of the global one.
- A queue and worker pool run graph steps asynchronously, with polling or server-sent events for status.
- MCP servers run as a separate scaled service with pooled connections.

**LLM load.** About 30 calls per session at most. Route through an LLM gateway with rate limits, per-tenant token budgets, retries, and caching keyed by content hash (brief parses, evidence-sentence scores). Batch the top-15 refinements. The circuit breaker is per model, not per session, at scale.

**Operations.** Traces to an OpenTelemetry pipeline and a columnar store; idempotency keys and approval tokens move to Postgres with unique constraints; shadow-evaluate classifier and ontology versions on the labelled set before rollout; audit log for approvals and requirement changes (append-only).

**Capacity sketch.** Measured: about 160 ms of compute per full search-assess-score pass on 285 profiles, warm. At scale that pass is dominated by ANN retrieval (tens of ms per shard) and batched classifier inference over a few hundred candidates; both scale horizontally. The binding constraint is LLM throughput and cost, which the staged design already minimises. None of this is measured.

## 10. Assumptions
- As-of date 2026-12; "recent" means used within 48 months.
- "Or similar" in a brief is read as adjacent systems from the ontology and shown as an assumption in the plan for approval.
- A vague brief gets clarifying questions; skipping them proceeds with stated assumptions and no invented requirements.
- A candidate is "qualified" only if every must-have is met with evidence; unknowns are listed as provisional, known failures excluded.
- The enough-found threshold is 60% (the proposed 80% would report zero strong candidates on two briefs; `docs/appendix.md`).
