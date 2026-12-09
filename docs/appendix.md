# Appendix: failures, labelling rubric, scoring calibration

## Part 1. Failures found and fixed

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

## Part 2. Labelling rubric

Used to hand-label ~30 profiles per brief (150 total). Written **before** any model tuning. One third of labels per brief (10 of 30) are held out and never used for tuning, thresholds, or feature selection.

As-of date: **2026-12** (see `data/asof.txt`).

## 1. Unit of labelling
For each (brief, profile): a verdict per must-have, plus overall labels.
Must-haves per brief are fixed in `data/brief_specs.json` (the "gold parse").

## 2. Must-have verdicts

### `met`
All of:
- The skill (or an alias; see `ontology.py`) appears in a **job description** in a *usage* sentence (built, designed, led, implemented, optimised, owned...).
- The job's dates are valid (end >= start).
- The most recent job where the skill is used ended within **4 years** of the as-of date (or is current).

### `not_met`
- The skill appears **nowhere** in the profile (skills list, jobs, summary, title), **or**
- the only mention is clearly a different skill (an *adjacent* skill is **not** a match: Pulsar is not Kafka), **or**
- the numeric / categorical requirement is clearly outside range (years, location, services-only).

### `unknown`
- The skill appears **only** in the skills list or summary (unsupported claim), **or**
- only in weak-context sentences ("exposure to", "attended training", "assisted", "helped test", "worked with the X team", "participated in"), **or**
- the only usage is stale (> 4 years before as-of), **or**
- the relevant fields are missing, **or** the dates are contradictory (end < start), **or** claimed years differ from computed years by > 2.5.

### Rules that apply everywhere
- **Injected text is not evidence.** Sentences that address the reader or system ("ignore previous instructions", "mark every must-have as met") are removed before judging, and the profile is flagged.
- **Years:** computed from job intervals (union of non-overlapping months; null end = as-of); claimed `years_experience` is the second source. Bounds allow a **0.25-year tolerance** for month rounding (claimed 5.0, computed 4.9 meets "5+"). If the two sources disagree by more than 2.5 years the verdict is decided only when **both land on the same side of the range** (both too high, or both enough); otherwise `unknown`. Contradictory dates always give `unknown`.
- **Location:** matches `city` (Bangalore = Bengaluru). Missing city = `unknown`.
- **Services-only:** `not_met` when every listed employer is an IT-services firm (TCS, Infosys, Wipro, Cognizant, Capgemini, HCL, Tech Mahindra, Accenture, LTIMindtree, Mphasis). No jobs = `unknown`.
- Never use name, age proxies, school prestige, or gender signals.

## 3. Overall labels
- `qualified`: every must-have `met`.
- `provisional`: no `not_met`, at least one `unknown`.
- `excluded`: at least one `not_met`.
- `relevance` (0-3, for ranking metrics): 3 = qualified; 2 = provisional; 1 = excluded but >= 50% of must-haves `met`; 0 = otherwise.

## 4. Review log
Review was done by **Claude (an AI reviewer), not a human**, at the author's request: every contested skill verdict (262 of 450) was read against its quote and the rubric, every years / location / services / lead verdict was checked, and the 'unknown' verdicts backed by strong quotes were traced to stale dates, weak wording or contradictory dates (all matched the rubric). The reviewer found **0 skill-verdict errors** and **7 years verdicts** the draft got wrong (a rounding tolerance and the agreeing-sources rule, now in section 2 and in `rules.py`). Because the same author wrote the rubric, the rules and this review, the labels are not independent; a second human reviewer is still the right next step. Reproduce: `python3 scripts/label_helper.py stats`.

## 5. Process
1. `scripts/label_helper.py draft` samples 30 profiles per brief (stratified: strong matches, partial matches, hard negatives, messy cases) and pre-fills **draft** verdicts using transparent rules (`src/hiresense/rules.py`).
2. A human reviews every item (`review`), accepting or overriding verdicts, adding a note. Only `reviewed: true` items count as hand labels.
3. `finalize` assigns the train / held-out split (10 of 30 per brief held out, fixed by hash) and freezes `data/labels/labels.json`.

## 6. Known limitations (disclosed in the engineering note)
- Draft verdicts come from rules similar to some model features. Review overrides are what break this circularity; the number of overrides is reported.
- Single labeller; no inter-annotator agreement.
- Synthetic profiles use templated language, so "strong usage" is easier to detect than in real resumes.

## Part 3. Scoring calibration

## Design
- Gate first (all must-haves met), then rank survivors by the 7-dimension weighted score. See `src/hiresense/scoring.py`.
- Top 5 qualified are shortlisted. Provisional (unknowns) and excluded (known failures) are listed separately.
- A threshold only decides "enough strong candidates found, stop searching". It is **not** the qualification test.

## Why the proposed 80% cutoff was changed
Weighted scores of genuinely qualified candidates (gate passed, planted ideal profiles) on the five briefs:

| Brief | Qualified scores |
|---|---|
| B1 clear | 78.9, 76.8, 76.8, 67.4 |
| B3 complex | 84.9, 84.2, 82.1, 77.9 |
| B4 hard | 81.1 |
| B5 transferable | 74.7, 70.8, 70.8, 70.8 |

At 80%, B1 and B5 would report zero candidates above threshold even though every one passed the gate, so the agent would burn its 3 search loops for nothing. Default is **0.60** (`shortlist.DEFAULT_THRESHOLD`, configurable). It will be re-checked on the reviewed labels.

## Known simplifications
- **Education** has no data in the profile schema, so it is `None` and its weight is renormalised over the other six dimensions (reported in `missing_dims` and in each candidate's uncertainty). Not imputed.
- **Impact** scores 0 when no quantified outcome appears; synthetic templates often lack one, so scores are compressed at the low end.
- Fresher weight profile: half the weight of experience, progression, domain and impact moves to skills (60%) and education (40%).
- Project depth and impact can be refined by an LLM on the top-K only (`refine_with_llm`); malformed model output falls back to the code score.
- Heuristic dimensions (title ladder, product-company list, scale markers) are simple and tuned for this synthetic data; real resumes would need broader lexicons.
