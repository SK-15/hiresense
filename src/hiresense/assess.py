"""GATE: per-requirement verdicts for a candidate and overall status.

skill_any -> trained classifier (falls back to rules if no model); everything else -> exact rules.
Status: qualified (all met) | provisional (no not_met, some unknown) | excluded (any not_met).
"""
from __future__ import annotations
from . import rules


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
