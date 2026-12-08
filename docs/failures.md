# Failure analysis log

## F1: Year filter dropped valid candidates (retrieval)
- **Symptom:** B1 hybrid+filters recall@50 fell to 0.82 (hybrid without filters: 1.00). Two relevant candidates (P0189, P0109) vanished.
- **Cause:** filter used the claimed `years_experience`. Both profiles had inflated claimed years (14.7 vs 7.7 computed from jobs; 4.7 vs 0.7), so a "known violation" was inferred from an untrustworthy field. The rubric treats such profiles as `unknown`, not `not_met`.
- **Fix:** `Retriever._trusted_years`: use computed years from job dates; if dates are contradictory or claimed vs computed differ by > 2.5 years, treat years as unknown and keep the candidate.
- **Measured impact (mean over 5 briefs, hybrid+filters):** recall@50 0.81 -> 0.84; B1 recall@50 0.82 -> 1.00. Regression test: `test_filters_keep_unknown_years`.

## F2: Must-have verdict said "met" for negated or merely-learning evidence (classifier)
- **Symptom:** on independent hand-written stress cases (`data/stress_cases.json`, truth not produced by the rules) the rule assessor *and* a classifier trained on rule-derived labels both scored 64% accuracy with **5/14 false "met"** (e.g. "Never written Java professionally", "Currently reading about Flink", "no Rust involved").
- **Cause:** both only recognised a short list of weak-context phrases. Negation and learning/observing/hobby phrasing was invisible, and labels derived from the same rules could not teach the model otherwise. The 100% held-out score on rule-derived labels was circular and hid this.
- **Fix:** two general cue features (`n_neg_sents`, `n_learn_sents`) plus 20 hand-written dev stress cases added to the training set. Final model abstains to `unknown` below tau.
- **Measured impact** (unseen `test2`, n=14, written before the fix and never inspected): accuracy 0.64 -> 0.93, macro-F1 0.61 -> 0.93, false "met" 5 -> 0. Rule baseline unchanged at 0.64 / 5. `test1` (n=14) was visible while debugging and is reported but not relied on.
- **Caveats:** n is small; I wrote both the cues and the test cases, so phrasing overlaps in spirit. A pretrained NLI model (DeBERTa-v3 MNLI) is the planned next feature for broader paraphrase coverage; it needs `pip install -e ".[ml]"`.

## F3: Duplicate-request detection swallowed a legitimate approval (agent)
- **Symptom:** in the hard-brief run, approving the requirement change did nothing; the session stayed "awaiting_review" with the old requirements.
- **Cause:** the derived idempotency key was a hash of (session, payload). `{"approved": true}` for the requirement change was byte-identical to the earlier plan approval, so it was returned from the request cache as a "duplicate" and the graph never resumed.
- **Fix:** the derived key now binds the payload to the pending question (`interrupt type` + step count). Explicit client `request_id` values still dedupe exactly.
- **Impact:** hard-brief adoption flow works (P0276 enters the shortlist after approval). Regression tests: `test_identical_answers_to_different_questions_not_confused`, `test_duplicate_start_and_resume_are_idempotent`.

## F4: A broken model burned the call budget (reliability)
- **Symptom:** with a model that returns non-JSON, one B1 session made **21 LLM calls** (3 attempts for the brief parse, then 3 per strategy decision and per refinement), all wasted.
- **Cause:** retries were per call; nothing remembered that the model was unusable.
- **Fix:** circuit breaker in `LLM.chat_json`: after 2 consecutive failed calls it stops calling the model and the pipeline uses the rule parser / deterministic policy.
- **Measured impact:** 21 -> 6 calls for the same session, identical shortlist (`outputs/failure_recovery/summary.json`, `test_malformed_llm_output_falls_back_and_circuit_opens`).
