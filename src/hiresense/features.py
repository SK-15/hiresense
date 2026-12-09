"""Feature extraction for the must-have classifier: (skill-requirement, profile) -> numeric vector.

Raw evidence counts and signals only; the met / not_met / unknown decision is learned, not coded here.
"""
from __future__ import annotations
import re
import numpy as np
from . import ontology as ont, rules
from .nli import FEATURES as NLI_FEATURES
from .ontology import split_sentences, is_injection

FEATURES = [
    "n_strong_sents", "n_weak_sents", "n_jobs_strong", "n_jobs_any",
    "months_since_strong", "months_since_any", "months_strong_total",
    "in_skills_list", "in_summary", "in_title",
    "bad_dates_profile", "bad_dates_mention_job", "has_jobs", "years_mismatch",
    "injection_flag", "mention_ratio",
    "bm25_job", "bm25_prof", "dense_job", "adjacent_in_jobs", "n_aliases_hit_distinct",
    "n_neg_sents", "n_learn_sents",
]

# general cue lexicons (negation; learning / observing / hobby / intent) - not tuned to any single case
NEG = re.compile(r"\b(not|no|never|none|nothing|without|zero|n't|yet)\b", re.I)
LEARN = re.compile(r"\b(read(ing)?|stud(y|ied|ying)|learn(ing|ed)?|interested|keen|familiar|attend(ed)?|workshop|tutorial|shadow(ed)?|watch(ed)?|"
                   r"sat in|hobby(ist)?|side project|explor(e|ing)|lunch-and-learn|blog|certification|demos?|wants?|plans?|may be|prepare)\b", re.I)
CAP = 120.0
ALL_FEATURES = FEATURES + NLI_FEATURES   # NLI columns are 0 unless an NLI model is passed to extract()


def extract(profile: dict, skills: list[str], asof: str, sig: dict | None = None, idx: int | None = None, nli=None) -> dict:
    asof_m = rules.parse_asof(asof)
    jobs = profile.get("jobs") or []
    f = {k: 0.0 for k in ALL_FEATURES}
    evidence = []      # sentences that mention the skill (premises for the NLI model)
    f["months_since_strong"] = f["months_since_any"] = CAP
    f["has_jobs"] = float(bool(jobs))
    f["bad_dates_profile"] = float(rules.has_bad_dates(profile, asof_m))
    comp, claimed = rules.computed_years(profile, asof_m), profile.get("years_experience")
    f["years_mismatch"] = float(comp is not None and claimed is not None and abs(comp - claimed) > rules.YEARS_MISMATCH)
    adj = {a for s in skills for a in ont.adjacent(s)}
    total_s = 0
    aliases_hit = set()
    for j in jobs:
        raw = j.get("description", "")
        iv = rules.job_interval(j, asof_m)
        sents = split_sentences(raw)
        f["injection_flag"] = max(f["injection_flag"], float(any(is_injection(x) for x in sents)))
        sents = [x for x in sents if not is_injection(x)]
        total_s += len(sents)
        strong = weak = 0
        for x in sents:
            if any(ont.mentions(x, s) for s in skills):
                evidence.append(x)
                if rules.WEAK.search(x): weak += 1
                else: strong += 1
                if NEG.search(x): f["n_neg_sents"] += 1
                if LEARN.search(x): f["n_learn_sents"] += 1
                for s in skills:
                    for a in ont.aliases(s):
                        if ont.mentions(x, a): aliases_hit.add(a)
            if any(ont.mentions(x, a) for a in adj): f["adjacent_in_jobs"] = 1.0
        f["n_strong_sents"] += strong; f["n_weak_sents"] += weak
        if strong or weak:
            f["n_jobs_any"] += 1
            if iv is None: f["bad_dates_mention_job"] = 1.0
            else:
                f["months_since_any"] = min(f["months_since_any"], max(0, asof_m - iv[1]))
        if strong:
            f["n_jobs_strong"] += 1
            if iv is not None:
                f["months_since_strong"] = min(f["months_since_strong"], max(0, asof_m - iv[1]))
                f["months_strong_total"] += iv[1] - iv[0]
    f["months_since_strong"] = min(f["months_since_strong"], CAP)
    f["months_since_any"] = min(f["months_since_any"], CAP)
    f["months_strong_total"] = min(f["months_strong_total"], 240.0)
    f["mention_ratio"] = (f["n_strong_sents"] + f["n_weak_sents"]) / max(1, total_s)
    f["in_skills_list"] = float(any(ont.mentions(sk, s) for sk in (profile.get("skills") or []) for s in skills))
    f["in_summary"] = float(any(ont.mentions(profile.get("summary") or "", s) for s in skills))
    f["in_title"] = float(any(ont.mentions(profile.get("title") or "", s) for s in skills))
    f["n_aliases_hit_distinct"] = float(len(aliases_hit))
    if sig is not None and idx is not None:
        f["bm25_job"], f["bm25_prof"], f["dense_job"] = float(sig["bm25_job"][idx]), float(sig["bm25_prof"][idx]), float(sig["dense_job"][idx])
    if nli is not None:
        f.update(nli.score(evidence, skills))
    return f


def vector(f: dict, names=FEATURES) -> np.ndarray:
    return np.array([f[k] for k in names], dtype=np.float32)
