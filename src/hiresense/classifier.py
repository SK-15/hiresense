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


def build_pairs(items, specs, profiles, asof, retriever, split=None):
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
            f = F.extract(p, m["any"], asof, sig_cache[key], idx[p["id"]])
            X.append(F.vector(f)); y.append(CLASSES.index(by_id[m["id"]]))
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
    def __init__(self, model, tau: float):
        self.model, self.tau = model, tau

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
        x = F.vector(F.extract(profile, spec_must["any"], asof, sig, i))[None]
        probs = self.predict_proba(x)[0]
        verdict = self.decide([probs])[0]
        strength, quote, src, _ = rules.skill_evidence(profile, spec_must["any"], rules.parse_asof(asof))
        return {"must": spec_must["id"], "verdict": verdict, "quote": quote if verdict != "not_met" else None,
                "source": src if verdict != "not_met" else None,
                "probs": {c: round(float(p), 3) for c, p in zip(CLASSES, probs)}}

    def save(self, path=MODEL_PATH):
        path.parent.mkdir(exist_ok=True)
        joblib.dump({"model": self.model, "tau": self.tau, "features": F.FEATURES}, path)

    @classmethod
    def load(cls, path=MODEL_PATH):
        # joblib uses pickle: only load the model file this repo trained itself (models/), never untrusted files.
        d = joblib.load(path)
        assert d["features"] == F.FEATURES, "feature set changed; retrain"
        return cls(d["model"], d["tau"])


def pairs_from_cases(cases, retriever, asof):
    """Feature pairs for independent stress cases (profiles must be in the retriever corpus)."""
    from .stress import to_profile
    idx = {pid: i for i, pid in enumerate(retriever.ids)}
    X, y = [], []
    for c in cases:
        sig = _merge_sig(retriever, [c["skill"]])
        X.append(F.vector(F.extract(to_profile(c), [c["skill"]], asof, sig, idx[c["id"]])))
        y.append(CLASSES.index(c["truth"]))
    return np.array(X), np.array(y)
