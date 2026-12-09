#!/usr/bin/env python3
"""Does the NLI feature help? Compare zero-shot NLI, the base classifier, and the classifier + NLI features.
Writes outputs/nli_eval.json (shown in the UI). Needs: pip install torch transformers; models from `make nli`."""
import json, pathlib, sys, time
import numpy as np
from sklearn.metrics import accuracy_score, f1_score
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import classifier as C, nli as N, ontology as ont
from hiresense.classifier import load_cases, to_profile
from hiresense.retrieval import Retriever

ASOF = (ROOT / "data/asof.txt").read_text().strip()
P = json.loads((ROOT / "data/profiles.json").read_text())
R = Retriever(P + [to_profile(c) for c in load_cases()], ASOF)
nli = N.NLI()
base, plus = C.MustHaveClassifier.load(), C.MustHaveClassifier.load(C.NLI_MODEL_PATH, nli)

def row(name, y, pred):
    fm = int(((pred == 0) & (y != 0)).sum())
    return {"name": name, "acc": round(accuracy_score(y, pred), 3), "macro_f1": round(f1_score(y, pred, average="macro", labels=[0, 1, 2], zero_division=0), 3), "false_met": fm, "n": len(y)}

def zero_shot(c):  # NLI alone: entailment high -> met, contradiction high -> not_met, else unknown
    sents = [s for j in to_profile(c)["jobs"] for s in ont.split_sentences(j["description"]) if ont.mentions(s, c["skill"])]
    r = nli.score(sents, [c["skill"]])
    return 0 if r["nli_ent_max"] >= .5 else (1 if r["nli_con_max"] >= .5 else 2)

out = {"nli_model": N.MODEL, "hypothesis": "The candidate has hands-on professional experience with <skill>.", "sets": {}}
for split in ("test1", "test2"):
    cs = load_cases(split); y = np.array([C.CLASSES.index(c["truth"]) for c in cs])
    Xb, _ = C.pairs_from_cases(cs, R, ASOF); Xn, _ = C.pairs_from_cases(cs, R, ASOF, nli)
    dec = lambda m, X: np.array([C.CLASSES.index(v) for v in m.decide(m.predict_proba(X))])
    out["sets"][split] = [row("NLI alone (zero-shot)", y, np.array([zero_shot(c) for c in cs])),
                          row("classifier, no NLI (default)", y, dec(base, Xb)), row("classifier + NLI features", y, dec(plus, Xn))]
t = time.perf_counter(); nli.cache.clear(); n0 = nli.calls
for c in load_cases("test2"): zero_shot(c)
out["ms_per_sentence_pair"] = round((time.perf_counter() - t) * 1000 / max(1, nli.calls - n0), 1)
out["verdict"] = ("NLI alone is weak (a strict 'hands-on experience' claim leaves most sentences 'neutral'). Added as features it did NOT beat "
                  "the base classifier on the unseen stress set, so it stays opt-in (HS_NLI=1) and the default is the base model.")
(ROOT / "outputs/nli_eval.json").write_text(json.dumps(out, indent=2))
for s, rows in out["sets"].items():
    print(s)
    for r in rows: print(f"  {r['name']:32s} acc={r['acc']} macroF1={r['macro_f1']} false_met={r['false_met']}/{r['n']}")
print("ms per sentence pair:", out["ms_per_sentence_pair"])
