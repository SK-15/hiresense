#!/usr/bin/env python3
"""End-to-end gate+score eval (no LLM): retrieve top-K -> gate -> score -> shortlist.
Metrics vs silver labels from the rule assessor over the WHOLE corpus (see caveat in docs)."""
import json, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import rules, classifier as C
from hiresense.retrieval import Retriever
from hiresense.classifier import Assessor
from hiresense.scoring import build_shortlist

P = json.loads((ROOT / "data/profiles.json").read_text()); S = json.loads((ROOT / "data/brief_specs.json").read_text())
B = {b["id"]: b for b in json.loads((ROOT / "data/briefs.json").read_text())}
ASOF = (ROOT / "data/asof.txt").read_text().strip()
R = Retriever(P, ASOF)
clf = C.MustHaveClassifier.load()
K = int(sys.argv[1]) if len(sys.argv) > 1 else 50
mk = {"rules-gate": Assessor(R, ASOF, None, False), "classifier-gate": Assessor(R, ASOF, clf, True)}

def filters_from(spec):
    f = {}
    for m in spec["must"]:
        if m["type"] == "years": f["min_years"], f["max_years"] = m["min"], m["max"]
        if m["type"] == "location_any": f["city_any"] = m["any"]
    return f

print(f"retrieve top-{K} -> gate -> score -> shortlist")
for b, spec in S.items():
    sk = [m["any"][0] for m in spec["must"] if m["type"] == "skill_any"]
    cand = [h.id for h in R.search(sk, filters=filters_from(spec), k=K)]
    truth = {p["id"]: rules.overall(rules.assess(p, spec, ASOF))[0] for p in P}
    n_q = sum(v == "qualified" for v in truth.values())
    print(f"\n{b}: silver qualified in corpus={n_q}")
    for name, a in mk.items():
        t = time.perf_counter(); out = build_shortlist(cand, R, a, spec, ASOF, B[b]["text"]); ms = (time.perf_counter() - t) * 1000
        sl = [e["id"] for e in out["shortlist"]]
        viol = sum(truth[i] == "excluded" for i in sl)          # shortlisted but truly fails a must-have
        found = len({e["id"] for e in out["qualified"]} & {i for i, v in truth.items() if v == "qualified"})
        print(f"  {name:16s} qualified={len(out['qualified']):2d} provisional={len(out['provisional']):2d} excluded={len(out['excluded']):2d} "
              f"shortlist={len(sl)} violations={viol} recall_of_silver_qualified={found}/{n_q}  {ms:.0f}ms  scores={[e['weighted'] for e in out['shortlist']]}")
