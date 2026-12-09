# Decisions we took, and why

How the design evolved, then one entry per decision: what we chose, what we rejected, and the price we pay.

## How the design evolved

| Step | Design | What was wrong or missing |
|---|---|---|
| 1. First sketch | input -> planner -> search (MCP or RAG) <-> evaluate (score + threshold) -> answer | A fixed loop, no approval gates, no per-requirement evidence, no stop conditions, no safety, no scenarios or feedback. One score cannot say which must-have failed. |
| 2. Second sketch | adds human loops, 3-loop stop, 7-dimension weighted score, NLI classifier | A weighted 80% can pass someone with no Kafka (must-haves must be a hard gate); "everything above 80%" conflicts with "up to five"; the LLM would score every candidate (cost); Postgres and a Next.js app break "10 minutes, no UI". |
| 3. Built | gate first, then score; adaptive strategy menu; four human gates; trained classifier; SQLite + LangGraph checkpoints; MCP + HTTP + a small UI | See the decisions below. |

## Decisions

### D1. Must-haves are a hard gate, not part of the weighted score
- **Chosen:** every must-have is judged `met`, `not_met` or `unknown` with a verbatim quote and its source field. All met -> qualified; no failure but unknowns -> provisional; any failure -> excluded. Only qualified candidates are ranked by the weighted score.
- **Rejected:** a single weighted score with an 80% cutoff.
- **Why:** the assignment defines "qualified" as every must-have met, and a score hides which requirement failed. A weighted sum can also reward a candidate who is strong everywhere except the one skill that matters.
- **Cost:** more code, and every verdict needs evidence extraction.

### D2. "Unknown" is a first-class outcome
- **Chosen:** missing, weak, stale or contradictory evidence gives `unknown`, and unknowns are listed separately as provisional. When the model is not confident it abstains to `unknown`.
- **Rejected:** forcing yes/no.
- **Why:** a false "met" is the expensive mistake (a recruiter wastes time or a real candidate is excluded for the wrong reason). Unknown asks a human instead of guessing.

### D3. Deterministic spine, LLM at the edges
- **Chosen:** code owns state, filters, verdicts, scoring, thresholds, budgets and gates. The LLM only parses the brief, picks the next strategy from a fixed menu, and optionally refines two scoring dimensions for the top 15.
- **Rejected:** an LLM agent that calls tools freely and judges every candidate.
- **Why:** testable, cheap, and safe against prompt injection. Every LLM output is validated and has a deterministic fallback, so the system works with no model at all.
- **Cost:** less flexible than a free-form agent. The adaptive behaviour is real but bounded by the strategy menu.

### D4. A fixed strategy menu with preconditions
- **Chosen:** `reorder_rarest_first`, `widen`, `expand_synonyms`, `stop`. Code computes the observation (coverage per requirement, candidates, qualified count, new candidates, steps left) and which actions are allowed. The LLM, if present, picks among the allowed ones.
- **Rejected:** letting the LLM write queries freely.
- **Why:** demonstrable adaptation (the traces show the strategy changing and why) with guaranteed termination. Stop conditions: five or more candidates above threshold, three loops, step budget, or no new candidates.

### D5. Four human gates, enforced in code
- **Chosen:** clarify, plan approval, review (approve / reject / refine), requirement change. Saving needs an approval token that only the approve path mints; the save tool verifies it for that exact session and shortlist.
- **Rejected:** a boolean `approved` flag on the save call.
- **Why:** a flag can be set by any client. A server-side token cannot be forged by an MCP client. Changing a must-have is a separate approval so a recruiter cannot approve a shortlist and silently change the requirements.

### D6. Scenario comparison instead of silently relaxing
- **Chosen:** for a hard brief the agent evaluates relaxing each requirement with adjacent skills, shows strict vs best-relaxed side by side with per-candidate trade-offs, and asks before adopting.
- **Rejected:** quietly widening "Pulsar" to "Kafka" to fill the list.
- **Why:** it answers the assignment's "compare two searches", and respects human control over mandatory requirements.

### D7. One trained model, kept small
- **Chosen:** a gradient-boosted classifier over 23 evidence features (counts of strong, weak, negated and learning-only mentions, recency, duration, list-only, date problems, similarity signals) for skill requirements. Years, location, services-only and regex checks stay exact code.
- **Rejected:** LLM-only assessment, and BART/DeBERTa NLI for everything.
- **Why:** an LLM reading every candidate costs about 250 calls and 157k tokens for five briefs versus about 28 calls and 4k tokens. A small model is fast, calibrated and abstains. Exact fields should not be learned.
- **NLI:** built (`nli.py`, `make nli`) and measured: alone 21-43%, as features no better than the base model on unseen stress cases, so it is opt-in (`HS_NLI=1`). See the Steps tab.

### D8. Retrieval: ontology BM25 + LSA, fused
- **Chosen:** per-skill BM25 over ontology-canonical tokens (so `k8s` = Kubernetes), usage in a job weighted above a skills-list mention, weak-context chunks down-weighted, LSA for semantic similarity, reciprocal-rank fusion, filters that drop only on a *known* violation.
- **Rejected:** a vector database (Chroma/FAISS) for 285 profiles, and neural embeddings as a hard dependency.
- **Why:** runs offline in seconds with no downloads. A neural embedder can be plugged in with `HS_EMBED_MODEL`. The vector store matters at 10M profiles, which is a design topic, not a prototype need.

### D9. Adjacent skills never count as "met"
- **Chosen:** Pulsar is not Kafka. Adjacent skills widen search and appear as trade-offs, but only an approved requirement change turns them into a match.
- **Why:** otherwise "transferable skills" silently becomes "wrong skills".

### D10. Injection is data, not instructions
- **Chosen:** instruction-like sentences are stripped before indexing, features and scoring; the profile is flagged in the result; an injected profile scores the same as its clean twin (tested). Prompts mark profile text as data.
- **Rejected:** asking the model to "ignore malicious text".

### D11. Only job-relevant signals
- **Chosen:** no name, age proxies or school prestige in any score. City is used only if the brief states a location. Education has no data in the profile schema, so it is left empty and its weight renormalised across the other dimensions, and reported.
- **Rejected:** imputing a neutral education score.

### D12. SQLite and LangGraph checkpoints, no Postgres, no Next.js
- **Chosen:** SQLite for sessions, traces, approvals and shortlists; the LangGraph SQLite checkpointer for paused sessions (they survive a restart); FastAPI plus a small static page for the UI.
- **Rejected:** Postgres + Chroma + Next.js.
- **Why:** the brief says keep it small, no UI or deployment needed, runnable in about 10 minutes with no credentials. Postgres, a vector DB and sharding appear in the 10M design.

### D13. Threshold 60%, not 80%
- **Chosen:** "enough strong candidates" means 60% or higher; it only decides when to stop searching, not who qualifies.
- **Why:** truly qualified candidates scored 67-85. At 80%, two briefs would report no strong candidates and burn all three loops. See `docs/appendix.md`.

### D14. Evaluate honestly, including against ourselves
- **Chosen:** hand-written stress cases whose truth is not produced by the rules, a held-out third of labels, a costed baseline, and a failure log with measured fixes.
- **Why:** labels drafted by the same rules make rule-like systems look perfect. The stress cases showed the first classifier had 5 false "met" on 14 cases and the final one has 0.
- **Disclosed:** the 150 labels were reviewed by an AI reviewer working from the same rubric, not a human; a second human reviewer is still the right next step.

### D15. Failures are measured, fixed and kept as tests
Four real bugs were found and fixed with regression tests: the year filter dropping valid candidates (F1), negated or learning-only evidence judged "met" (F2), a duplicate-request cache swallowing a legitimate approval (F3), and a broken model burning 21 calls (F4, now 6 via a circuit breaker). See `docs/appendix.md`.

## Where to find things

| I want to see... | Look at |
|---|---|
| the agent graph and gates | `src/hiresense/agent.py` (nodes) and the Graph tab |
| how a brief becomes requirements | `brief.py` |
| how a must-have gets a verdict | `features.py`, `classifier.py`, `rules.py`, `assess.py` |
| how candidates are scored and ranked | `scoring.py`, `shortlist.py` |
| how the search adapts | `strategy.py`, `scenarios.py`, `feedback.py` |
| tool layer and approval gate | `tools.py`, `mcp_server.py`, `store.py` |
| HTTP API and UI | `api.py`, `api_extras.py`, `ui/` |
| evaluation | `scripts/evaluate.py`, `docs/eval_report.md` |
