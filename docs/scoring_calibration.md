# Scoring and threshold calibration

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
