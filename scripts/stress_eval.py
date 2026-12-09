#!/usr/bin/env python3
"""Evaluate rules / literal / classifier on independent stress cases (data/stress_cases.json)."""
import json, pathlib, sys
import numpy as np
from sklearn.metrics import accuracy_score, f1_score
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import classifier as C, rules
from hiresense.classifier import load_cases, to_profile
from hiresense.retrieval import Retriever

ASOF = (ROOT / "data/asof.txt").read_text().strip()
P = json.loads((ROOT / "data/profiles.json").read_text())
cases = load_cases(next((a[2:] for a in sys.argv if a.startswith("--s=")), "test2")) if "--dev" not in sys.argv else load_cases("dev")
R = Retriever(P + [to_profile(c) for c in load_cases()], ASOF)
X, y = C.pairs_from_cases(cases, R, ASOF)

def rep(name, pred, show=False):
    fm = int(((pred == 0) & (y != 0)).sum())
    print(f"  {name:32s} acc={accuracy_score(y, pred):.3f} macroF1={f1_score(y, pred, average='macro', labels=[0,1,2], zero_division=0):.3f} false_met={fm}/{len(y)}")
    if show:
        for c, p in zip(cases, pred):
            if p != C.CLASSES.index(c["truth"]): print(f"     x {c['id']} truth={c['truth']:8s} pred={C.CLASSES[p]:8s} | {c['skill']}: {c['text'][:70]}")

print(f"stress {'DEV' if '--dev' in sys.argv else 'TEST'} cases: {len(y)}")
lit = np.array([0 if c["skill"] in c["text"].lower() else 1 for c in cases])
rul = np.array([C.CLASSES.index(rules.assess_must(to_profile(c), {"type": "skill_any", "any": [c["skill"]]}, rules.parse_asof(ASOF))[0]) for c in cases])
rep("literal keyword", lit); rep("rule assessor", rul, show="-v" in sys.argv)
clf = C.MustHaveClassifier.load()
rep(f"trained classifier (tau={clf.tau})", np.array([C.CLASSES.index(v) for v in clf.decide(clf.predict_proba(X))]), show="-v" in sys.argv)
