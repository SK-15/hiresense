# Labelling rubric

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
- **Years:** computed from job intervals (union of non-overlapping months; null end = as-of). Claimed `years_experience` is used only when jobs are missing. A large mismatch makes the verdict `unknown`.
- **Location:** matches `city` (Bangalore = Bengaluru). Missing city = `unknown`.
- **Services-only:** `not_met` when every listed employer is an IT-services firm (TCS, Infosys, Wipro, Cognizant, Capgemini, HCL, Tech Mahindra, Accenture, LTIMindtree, Mphasis). No jobs = `unknown`.
- Never use name, age proxies, school prestige, or gender signals.

## 3. Overall labels
- `qualified`: every must-have `met`.
- `provisional`: no `not_met`, at least one `unknown`.
- `excluded`: at least one `not_met`.
- `relevance` (0-3, for ranking metrics): 3 = qualified; 2 = provisional; 1 = excluded but >= 50% of must-haves `met`; 0 = otherwise.

## 4. Process
1. `scripts/label_helper.py draft` samples 30 profiles per brief (stratified: strong matches, partial matches, hard negatives, messy cases) and pre-fills **draft** verdicts using transparent rules (`src/hiresense/rules.py`).
2. A human reviews every item (`review`), accepting or overriding verdicts, adding a note. Only `reviewed: true` items count as hand labels.
3. `finalize` assigns the train / held-out split (10 of 30 per brief held out, fixed by hash) and freezes `data/labels/labels.json`.

## 5. Known limitations (disclosed in the engineering note)
- Draft verdicts come from rules similar to some model features. Review overrides are what break this circularity; the number of overrides is reported.
- Single labeller; no inter-annotator agreement.
- Synthetic profiles use templated language, so "strong usage" is easier to detect than in real resumes.
