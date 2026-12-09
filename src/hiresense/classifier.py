"""Must-have classifier: P(met | not_met | unknown) for skill requirements.

Learned from labelled (requirement, profile) pairs. Abstains to `unknown` when not confident,
so a false "met" (a constraint violation) is the costly error and is avoided by design.
Years / location / services-only / regex requirements stay deterministic code (exact, no learning needed).
"""
from __future__ import annotations
import json, pathlib
import numpy as np
import joblib
from . import features as F, rules

CLASSES = ["met", "not_met", "unknown"]
ROOT = pathlib.Path(__file__).resolve().parents[2]
MODEL_PATH = ROOT / "models" / "must_have_clf.joblib"
NLI_MODEL_PATH = ROOT / "models" / "must_have_clf_nli.joblib"   # same model, trained with the 3 NLI features added


def build_pairs(items, specs, profiles, asof, retriever, split=None, nli=None):
    """items: label items. Returns X, y, meta for skill_any requirements."""
    sig_cache, idx = {}, {pid: i for i, pid in enumerate(retriever.ids)}
    X, y, meta = [], [], []
    for it in items:
        if split and it.get("split") != split:
            continue
        p = profiles[it["profile"]]
        by_id = {v["must"]: v["verdict"] for v in it["verdicts"]}
        for m in specs[it["brief"]]["must"]:
            if m["type"] != "skill_any":
                continue
            key = tuple(m["any"])
            if key not in sig_cache:
                sig_cache[key] = _merge_sig(retriever, m["any"])
            f = F.extract(p, m["any"], asof, sig_cache[key], idx[p["id"]], nli)
            X.append(F.vector(f, F.ALL_FEATURES if nli else F.FEATURES)); y.append(CLASSES.index(by_id[m["id"]]))
            meta.append({"brief": it["brief"], "profile": p["id"], "must": m["id"]})
    return np.array(X), np.array(y), meta


def _merge_sig(R, skills):
    cache = R.__dict__.setdefault("_sig_cache", {})
    key = tuple(skills)
    if key not in cache:
        sigs = [R.pair_signals(s) for s in skills]
        cache[key] = {k: np.max([s[k] for s in sigs], axis=0) for k in sigs[0]}
    return cache[key]


class MustHaveClassifier:
    def __init__(self, model, tau: float, features=None, nli=None):
        self.model, self.tau = model, tau
        self.features = features or F.FEATURES
        self.nli = nli if len(self.features) > len(F.FEATURES) else None

    def predict_proba(self, X):
        return self.model.predict_proba(X)

    def decide(self, probs):
        """Confident met/not_met, else unknown. Returns verdict strings."""
        out = []
        for p in probs:
            k = int(np.argmax(p))
            out.append(CLASSES[k] if p[k] >= self.tau else "unknown")
        return out

    def assess(self, profile, spec_must, asof, retriever):
        """Verdict for one skill_any requirement, with probabilities and quote."""
        sig = _merge_sig(retriever, spec_must["any"])
        i = retriever.ids.index(profile["id"])
        x = F.vector(F.extract(profile, spec_must["any"], asof, sig, i, self.nli), self.features)[None]
        probs = self.predict_proba(x)[0]
        verdict = self.decide([probs])[0]
        strength, quote, src, _ = rules.skill_evidence(profile, spec_must["any"], rules.parse_asof(asof))
        return {"must": spec_must["id"], "verdict": verdict, "quote": quote if verdict != "not_met" else None,
                "source": src if verdict != "not_met" else None,
                "probs": {c: round(float(p), 3) for c, p in zip(CLASSES, probs)}}

    def save(self, path=MODEL_PATH):
        path.parent.mkdir(exist_ok=True)
        joblib.dump({"model": self.model, "tau": self.tau, "features": self.features}, path)

    @classmethod
    def load(cls, path=MODEL_PATH, nli=None):
        # joblib uses pickle: only load the model file this repo trained itself (models/), never untrusted files.
        d = joblib.load(path)
        assert d["features"] in (F.FEATURES, F.ALL_FEATURES), "feature set changed; retrain"
        return cls(d["model"], d["tau"], d["features"], nli)


def pairs_from_cases(cases, retriever, asof, nli=None):
    """Feature pairs for independent stress cases (profiles must be in the retriever corpus)."""
    idx = {pid: i for i, pid in enumerate(retriever.ids)}
    X, y = [], []
    for c in cases:
        sig = _merge_sig(retriever, [c["skill"]])
        X.append(F.vector(F.extract(to_profile(c), [c["skill"]], asof, sig, idx[c["id"]], nli), F.ALL_FEATURES if nli else F.FEATURES))
        y.append(CLASSES.index(c["truth"]))
    return np.array(X), np.array(y)


# ======================================================================
# Assessor: per-requirement verdicts and overall status
# ======================================================================
# GATE: per-requirement verdicts for a candidate and overall status.

class Assessor:
    def __init__(self, retriever, asof: str, classifier=None, use_classifier: bool = True):
        self.R, self.asof, self.clf = retriever, asof, classifier
        self.use_clf = use_classifier and classifier is not None
        self.asof_m = rules.parse_asof(asof)

    def assess(self, profile: dict, spec: dict) -> list[dict]:
        out = []
        for m in spec["must"]:
            if m["type"] == "skill_any" and self.use_clf:
                out.append(self.clf.assess(profile, m, self.asof, self.R))
            else:
                v, q, s = rules.assess_must(profile, m, self.asof_m)
                out.append({"must": m["id"], "verdict": v, "quote": q, "source": s})
        return out

    @staticmethod
    def status(verdicts: list[dict]) -> str:
        vs = [v["verdict"] for v in verdicts]
        if all(v == "met" for v in vs): return "qualified"
        return "provisional" if "not_met" not in vs else "excluded"


# ======================================================================
# Hand-written stress cases
# ======================================================================
# Independent, hand-written stress cases (data/stress_cases.json). Truth is the author's judgement,

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load_cases(split=None):
    cs = json.loads((ROOT / "data/stress_cases.json").read_text())
    return [c for c in cs if split is None or c["split"] == split]


def to_profile(c):
    ended = c["ended"]
    start = "2014-01" if ended else "2020-01"
    return {"id": c["id"], "city": "Bengaluru", "years_experience": 6, "title": "Software Engineer", "summary": "Software engineer.",
            "skills": [], "jobs": [{"company": "Acme Labs", "title": "Software Engineer", "start": start, "end": ended or None,
                                    "description": c["text"]}]}
