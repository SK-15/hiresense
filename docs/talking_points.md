# Talking points (2-minute version, then details)

## The pitch in 4 sentences
1. It is a recruiter assistant: brief in, up to 5 evidence-backed candidates out, a human approves before anything is saved.
2. Code decides, the LLM only helps at the edges. Every must-have gets met / not met / unknown with a quote, so a recruiter can check it.
3. A small trained model judges skills instead of an LLM reading every profile: about 28 calls instead of 250, and it works with no API key.
4. I measured it, including where it fails and where my own idea (NLI) did not help.

## Decisions and why (say these in this order)
| Decision | Why, in one line |
|---|---|
| Must-haves are a hard gate, then a score | A weighted 80% can pass someone with no Kafka. The gate says which requirement failed. |
| "Unknown" is a real answer | A false "met" wastes a recruiter's time; unknown asks a human instead of guessing. |
| Code is the spine, LLM at the edges | Testable, cheap, safe against prompt injection, runs with no key. |
| Small trained classifier for skills, exact code for years / city | Learn what is fuzzy, never learn what is exact. Abstains to unknown when unsure. |
| Fixed menu of search moves | Real adaptation you can see in traces, and it always stops. |
| Four human gates, approval token to save | A flag can be faked by any client; a server-made token cannot. |
| Adjacent skills never count as "met" | Pulsar is not Kafka. Relaxing a requirement is a separate human approval. |
| Threshold 60%, not 80% | Qualified people scored 67-85; 80% found nobody on two briefs. |
| SQLite + LangGraph checkpoints, no Postgres / vector DB / Next.js | Brief says small and runnable in 10 minutes. Big stack is in the 10M design only. |
| NLI: built, measured, kept opt-in | It did not beat the base model on unseen cases, so default stays simple. |

## The NLI story (they will ask)
- Plan said "use a pretrained NLI model". I built it: DeBERTa-v3 reads a profile sentence plus "the candidate has hands-on experience with X".
- Alone it scored 21-43%: the claim is strict, so most sentences are "neutral".
- As 3 extra features: same accuracy on one stress set (93%), worse on the other (79%, one false "met"). It costs about 18 ms per sentence and needs torch.
- So: default off (`HS_NLI=1` to turn on). Reporting a negative result honestly is the point.

## The failure story (assignment asks for one)
Years filter dropped good candidates whose claimed years were inflated: recall 0.82 -> 1.00 after trusting computed years. Others: F2 negated evidence judged "met" (false "met" 5 -> 0), F3 duplicate-request cache swallowed an approval, F4 a broken model burned 21 calls (now 6).

## Be upfront about limits
- Data is synthetic. Labels were reviewed by an AI after I tuned, not a human before tuning (the assignment asks for before).
- No live LLM run yet; those paths are only tested with mock models.
- Rule-like systems score ~100% on my labels by construction; the 28 hand-written stress cases are the honest check (small).
- The 98% cost cut is a projection from real prompt sizes, not a measured LLM run.
- One request at a time; the 10M-profile / 1,000-user design is on paper.

## Assessment checklist (from the assignment: how they score)
| Area | Weight | Where we are | Gap |
|---|---|---|---|
| Architecture and systems thinking | 20% | LangGraph with checkpoints, 4 gates, MCP + HTTP, 10M design in the engineering note | Scale is paper-only |
| Applied AI | 20% | Trained classifier + abstain, NLI measured, baseline and ablations, why-not-LLM-only | Labels not independent; stress sets small |
| Agentic adaptability | 15% | 4 strategy moves, 2+ changes shown per brief, stop conditions, scenarios, feedback | Tool choice is a fixed mapping; LLM policy untested live |
| Evaluation | 15% | Held-out third, baseline vs improved, cost/tokens/latency with runs, one explained failure | Baseline LLM quality not measured; held-out is circular |
| Decision quality | 10% | `docs/decisions.md` with alternatives rejected, Steps tab | none big |
| Context and efficiency | 10% | 98% projected token cut, top-15 evidence only, injection-clean context | projection only |
| Safety | 5% | Injection stripped and tested, approval token, budgets, circuit breaker, job-relevant signals only | none big |
| Code and MCP | 5% | MCP server + independent client, 81 tests, one command | Agent default is in-process, MCP optional |
