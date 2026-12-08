# Failure analysis log

## F1: Year filter dropped valid candidates (retrieval)
- **Symptom:** B1 hybrid+filters recall@50 fell to 0.82 (hybrid without filters: 1.00). Two relevant candidates (P0189, P0109) vanished.
- **Cause:** filter used the claimed `years_experience`. Both profiles had inflated claimed years (14.7 vs 7.7 computed from jobs; 4.7 vs 0.7), so a "known violation" was inferred from an untrustworthy field. The rubric treats such profiles as `unknown`, not `not_met`.
- **Fix:** `Retriever._trusted_years`: use computed years from job dates; if dates are contradictory or claimed vs computed differ by > 2.5 years, treat years as unknown and keep the candidate.
- **Measured impact (mean over 5 briefs, hybrid+filters):** recall@50 0.81 -> 0.84; B1 recall@50 0.82 -> 1.00. Regression test: `test_filters_keep_unknown_years`.
