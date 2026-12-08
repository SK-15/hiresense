# Evaluation report

**Labels reviewed: 150/150, by claude-ai (author-delegated) (7 verdict overrides of the draft).** The reviewer is an AI working from the same rubric and rules, not an independent human, so numbers for rule-like systems stay optimistic/circular; the independent stress set below is the honest check.

Held-out = 50 of 150 labelled profiles (10 per brief; never used to pick the model, tau or features). Retrieval index: lsa64. As-of 2026-12.

## 1. Quality (same labelled items, held-out)

| Metric | Baseline (literal) | Rules gate | Improved (classifier gate + score) |
|---|---|---|---|
| Must-have verdict accuracy (all types) | 0.844 | 1.000 | 1.000 |
| Skill must-have accuracy | 0.807 | 1.000 | 1.000 |
| False 'met' (count) | 30 | 0 | 0 |
| Ranking nDCG@10 (labelled pool) | 0.967 | 0.999 | 0.999 |
| Constraint violations in top-5 shortlist | 0 | 0 | 0 |
| Skill 'met' verdicts whose quote is verbatim in the profile (grounded/total) | 2/83 | 54/54 | 54/54 |

All 150 labelled items: improved skill accuracy 1.000, false-met 0, violations 0; baseline skill accuracy 0.813, false-met 93, violations 0.

## 2. Independent stress cases (hand-written, truth not from rules)

| Set | n | Baseline literal | Rule assessor | Trained classifier |
|---|---|---|---|---|
| test1 | 14 | acc 0.50, false-met 7 | acc 0.64, false-met 5 | acc 0.93, false-met 0 |
| test2 | 14 | acc 0.50, false-met 6 | acc 0.64, false-met 5 | acc 0.93, false-met 0 |

`test2` was written before the fix and never inspected; `test1` was visible while debugging (dev-exposed). Small n: treat as indicative.

## 3. Retrieval (top-50, mean over 5 briefs)

| System | Recall@50 vs silver (whole corpus) | Recall@50 of labelled-relevant |
|---|---|---|
| baseline | 0.774 | 0.769 |
| improved | 0.824 | 0.829 |

## 4. Brief understanding (rule parser vs gold requirements)

| Brief | exact match | clarifying questions asked | missing | extra |
|---|---|---|---|---|
| B1_clear | True | 0 | [] | [] |
| B2_vague | False | 4 | [['skill', ('c#', 'go', 'java', 'kotlin', 'node.js', 'python', 'ruby', 'scala')], ['years', 3, 40]] | [] |
| B3_complex | True | 0 | [] | [] |
| B4_hard | True | 0 | [] | [] |
| B5_transferable | True | 1 | [] | [] |

B2 is vague by design: the parser cannot invent requirements, so it asks questions (the miss is expected before clarification). B5 asks one location question; the gold spec has no location requirement.

## 5. Model calls, tokens, cost (all 5 briefs, 50 retrieved candidates each)

Prices are an ASSUMPTION ($0.15/1M in, $0.6/1M out); input tokens are estimated as chars/4 from the REAL prompts each system would send; baseline output tokens are an assumed ~60 per candidate plus ~20 per requirement. No LLM was called; the quality of an LLM-read-everything baseline is **not measured** (needs an API key; run with `LLM_MODE=live`).

| | LLM-reads-every-candidate baseline | Improved (LLM only refines top-15 evidence) |
|---|---|---|
| LLM calls | 250 | 28 (0 in offline mode) |
| Tokens in / out | 116,733 / 40,000 | 3,916 / 224 |
| Cost (USD, assumed prices) | 0.0415 | 0.0007 |
| **Reduction** | | **cost 98.3%, tokens 97.4%** |

## 6. Latency (compute only, LLM network time excluded)

Runs: 5 x 5 briefs = 25 samples per system; warm index; single process; 16 CPU cores; Python 3.13.12; offline.

| Pipeline (retrieve -> gate -> score -> shortlist) | median ms | P95 ms |
|---|---|---|
| baseline_gate | 6.2 | 7.7 |
| improved | 161.1 | 319.4 |

## 7. Reading these numbers honestly

- Baseline 'literal' accepts any mention as proof; its false-met count shows why that fails on messy data.
- The rules gate equals the draft-label logic, so on draft labels it scores ~1.0 by construction. The classifier's value shows on the stress sets, not here.
- Cost/latency baseline is a costed projection from real prompt sizes, not a measured LLM run.
- Threshold 0.60 and scoring weights were chosen from planted-candidate score distributions, not from the held-out labels.
- Synthetic data: templated language makes every system look easier than real resumes would.