#!/usr/bin/env python3
"""Train + evaluate the must-have classifier. Prints a report and writes docs/classifier_report.md.

Evaluation protocol (labels from data/labels/labels.json):
  * train / held-out split (10 of 30 profiles per brief held out; never used for model or tau selection)
  * leave-one-brief-out (LOBO): train on 4 briefs, test on the 5th, to check generalisation across skills
Model + threshold tau are chosen by cross-validation on TRAIN only.

Run twice: plain (23 features -> models/must_have_clf.joblib) and with `--nli` (+3 NLI features -> must_have_clf_nli.joblib).
"""
import json, pathlib, sys, time, hashlib
import numpy as np
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.linear_model import LogisticRegression
from sklearn.ensemble import GradientBoostingClassifier
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.metrics import f1_score, accuracy_score, confusion_matrix

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import classifier as C, rules
from hiresense.retrieval import Retriever
from hiresense.classifier import load_cases, to_profile

USE_NLI = "--nli" in sys.argv
NLI_MODEL = None
if USE_NLI:
    from hiresense.nli import NLI
    NLI_MODEL = NLI()
FEATS = C.F.ALL_FEATURES if USE_NLI else C.F.FEATURES
print("features:", len(FEATS), "(with NLI)" if USE_NLI else "(no NLI)")

P = {p["id"]: p for p in json.loads((ROOT / "data/profiles.json").read_text())}
S = json.loads((ROOT / "data/brief_specs.json").read_text())
ASOF = (ROOT / "data/asof.txt").read_text().strip()
doc = json.loads((ROOT / "data/labels/labels.json").read_text())
items = doc["items"]
reviewed = sum(i["reviewed"] for i in items)

# provisional split if not yet finalized (same rule as label_helper.finalize)
if any(i["split"] is None for i in items):
    for bid in {i["brief"] for i in items}:
        grp = sorted([i for i in items if i["brief"] == bid], key=lambda i: hashlib.sha1(f"{bid}:{i['profile']}".encode()).hexdigest())
        for k, it in enumerate(grp): it["split"] = "heldout" if k < 10 else "train"
    print("NOTE: labels not finalized; using provisional hash split (identical to finalize rule)")

R = Retriever(list(P.values()) + [to_profile(c) for c in load_cases()], ASOF)
Xtr, ytr, mtr = C.build_pairs(items, S, P, ASOF, R, "train", NLI_MODEL)
Xte, yte, mte = C.build_pairs(items, S, P, ASOF, R, "heldout", NLI_MODEL)
Xall, yall, mall = C.build_pairs(items, S, P, ASOF, R, None, NLI_MODEL)
Xdev, ydev = C.pairs_from_cases(load_cases("dev"), R, ASOF, NLI_MODEL)
Xtr_aug, ytr_aug = np.vstack([Xtr, Xdev]), np.concatenate([ytr, ydev])
print(f"pairs: train {len(ytr)}  heldout {len(yte)}  | reviewed items {reviewed}/{len(items)}")
print("class balance train (met/not_met/unknown):", np.bincount(ytr, minlength=3))


def false_met(y, pred):  # predicted met when truth is not met: the costly error
    return int(((pred == 0) & (y != 0)).sum())

def report(name, y, pred, extra=""):
    f1 = f1_score(y, pred, average="macro", labels=[0, 1, 2], zero_division=0)
    print(f"  {name:34s} acc={accuracy_score(y, pred):.3f} macroF1={f1:.3f} false_met={false_met(y, pred)}/{len(y)} {extra}")
    return {"name": name, "acc": accuracy_score(y, pred), "f1": f1, "false_met": false_met(y, pred), "n": len(y)}

models = {
    "logreg": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=1.0, max_iter=2000)),
    "logreg_C0.1": lambda: make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=2000)),
    "gbm": lambda: GradientBoostingClassifier(n_estimators=80, max_depth=2, random_state=0),
}

# ---- model + tau selection on TRAIN only (stratified CV; score = macroF1 - 0.5*false-met rate)
cv = StratifiedKFold(5, shuffle=True, random_state=0)
best = None
for name, mk in models.items():
    proba = cross_val_predict(mk(), Xtr, ytr, cv=cv, method="predict_proba")
    for tau in (0.5, 0.6, 0.7, 0.8):
        pred = np.where(proba.max(1) >= tau, proba.argmax(1), 2)
        score = f1_score(ytr, pred, average="macro", zero_division=0) - 0.5 * false_met(ytr, pred) / len(ytr)
        if best is None or score > best[0]: best = (score, name, tau)
print(f"selected on train CV: model={best[1]} tau={best[2]} (cv score {best[0]:.3f})")
_, mname, tau = best

# ---- baselines
def b_literal(profiles_meta):   # "met" iff skill string appears anywhere in profile
    out = []
    for m in profiles_meta:
        spec = next(x for x in S[m["brief"]]["must"] if x["id"] == m["must"])
        blob = json.dumps(P[m["profile"]]).lower()
        out.append(0 if any(a in blob for a in spec["any"]) else 1)
    return np.array(out)

def b_rules(profiles_meta):
    out = []
    for m in profiles_meta:
        spec = next(x for x in S[m["brief"]]["must"] if x["id"] == m["must"])
        v, _, _ = rules.assess_must(P[m["profile"]], spec, rules.parse_asof(ASOF))
        out.append(C.CLASSES.index(v))
    return np.array(out)

clf_noaug = C.MustHaveClassifier(models[mname]().fit(Xtr, ytr), tau)
clf_model = models[mname]().fit(Xtr_aug, ytr_aug)   # final: label-train + hand-written dev stress cases
clf = C.MustHaveClassifier(clf_model, tau)
t = time.perf_counter(); pred_te = np.array([C.CLASSES.index(v) for v in clf.decide(clf.predict_proba(Xte))]); ms = (time.perf_counter() - t) * 1000

print("\n== HELD-OUT (never used for tuning) ==")
res = [report("literal keyword anywhere", yte, b_literal(mte)),
       report("rule assessor (draft-label logic)", yte, b_rules(mte)),
       report(f"trained {mname} + abstain tau={tau}", yte, pred_te, f"[{ms:.1f}ms/{len(yte)} pairs, 0 LLM calls]")]
print("confusion (rows true met/not_met/unknown, cols pred):\n", confusion_matrix(yte, pred_te, labels=[0, 1, 2]))

print("\n== LEAVE-ONE-BRIEF-OUT (generalise to unseen skills) ==")
briefs = sorted({m["brief"] for m in mall})
lobo = []
for b in briefs:
    tr = np.array([m["brief"] != b for m in mall]); te = ~tr
    mdl = models[mname]().fit(Xall[tr], yall[tr])
    c2 = C.MustHaveClassifier(mdl, tau)
    pr = np.array([C.CLASSES.index(v) for v in c2.decide(c2.predict_proba(Xall[te]))])
    lobo.append(report(f"hold out {b}", yall[te], pr))
print(f"  mean macroF1 = {np.mean([r['f1'] for r in lobo]):.3f}, total false_met = {sum(r['false_met'] for r in lobo)}")

print("\n== INDEPENDENT STRESS (hand-written, truth not from rules) ==")
for split in ("test1", "test2"):
    cs = load_cases(split); Xs, ys = C.pairs_from_cases(cs, R, ASOF, NLI_MODEL)
    note = "(exposed while debugging)" if split == "test1" else "(written before the fix, never inspected)"
    print(f" {split} n={len(ys)} {note}")
    lit = np.array([0 if c["skill"] in c["text"].lower() else 1 for c in cs])
    rul = np.array([C.CLASSES.index(rules.assess_must(to_profile(c), {"type": "skill_any", "any": [c["skill"]]}, rules.parse_asof(ASOF))[0]) for c in cs])
    for nm, pr in [("literal keyword", lit), ("rule assessor", rul),
                   ("classifier (label-train only)", np.array([C.CLASSES.index(v) for v in clf_noaug.decide(clf_noaug.predict_proba(Xs))])),
                   ("classifier (+dev stress aug)", np.array([C.CLASSES.index(v) for v in clf.decide(clf.predict_proba(Xs))]))]:
        report(nm, ys, pr)

# final model on train+heldout is NOT used: keep the held-out clean. Save the train-only model.
path = C.NLI_MODEL_PATH if USE_NLI else C.MODEL_PATH
C.MustHaveClassifier(clf_model, tau, FEATS).save(path)
print("\nsaved", path)
if mname == "logreg" or mname.startswith("logreg"):
    lr = clf_model.named_steps["logisticregression"]
    from hiresense import features as F
    print("top |coef| for 'met':", sorted(zip(FEATS, lr.coef_[0].round(2)), key=lambda x: -abs(x[1]))[:6])
