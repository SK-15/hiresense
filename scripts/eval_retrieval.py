#!/usr/bin/env python3
"""Retrieval evaluation. Relevance grades come from the rule assessor over ALL profiles ("silver"),
so recall is measurable over the whole corpus. Re-run against reviewed hand labels when available."""
import json, pathlib, sys, math, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import rules, ontology as ont
from hiresense.retrieval import Retriever

P = json.loads((ROOT / "data/profiles.json").read_text())
S = json.loads((ROOT / "data/brief_specs.json").read_text())
ASOF = (ROOT / "data/asof.txt").read_text().strip()
R = Retriever(P, ASOF)
print("embedder:", R.embedder["name"], "| chunks:", len(R.chunks))

def grades(spec): return {p["id"]: rules.overall(rules.assess(p, spec, ASOF))[1] for p in P}

def literal_baseline(skills, k):
    """Naive baseline: count literal query-term substrings in the raw profile JSON."""
    out = []
    for p in P:
        blob = json.dumps(p).lower()
        out.append((sum(blob.count(s.lower()) for s in skills), p["id"]))
    return [i for sc, i in sorted(out, key=lambda x: -x[0]) if sc > 0][:k]

def metrics(ranked, g, k_list=(10, 20, 50)):
    rel = {i for i, v in g.items() if v >= 2}
    m = {}
    top10 = ranked[:10]
    m["P@10"] = sum(g[i] >= 2 for i in top10) / 10
    for k in (20, 50):
        m[f"R@{k}"] = (len(rel & set(ranked[:k])) / len(rel)) if rel else float("nan")
    dcg = sum((2 ** g[i] - 1) / math.log2(r + 2) for r, i in enumerate(top10))
    ideal = sorted(g.values(), reverse=True)[:10]
    idcg = sum((2 ** v - 1) / math.log2(r + 2) for r, v in enumerate(ideal))
    m["nDCG@10"] = dcg / idcg if idcg else float("nan")
    return m

systems = {
  "literal-substr":   lambda sk, f: literal_baseline(sk, 50),
  "sparse(bm25+onto)": lambda sk, f: [h.id for h in R.search(sk, mode="sparse", k=50)],
  "dense(lsa)":        lambda sk, f: [h.id for h in R.search(sk, mode="dense", k=50)],
  "hybrid":            lambda sk, f: [h.id for h in R.search(sk, mode="hybrid", k=50)],
  "hybrid+filters":    lambda sk, f: [h.id for h in R.search(sk, mode="hybrid", filters=f, k=50)],
  "hybrid+adjacent":   lambda sk, f: [h.id for h in R.search(sk, mode="hybrid", expand="adjacent", filters=f, k=50)],
}
def filters_from(spec):
    f = {}
    for m in spec["must"]:
        if m["type"] == "years": f["min_years"], f["max_years"] = m["min"], m["max"]
        if m["type"] == "location_any": f["city_any"] = m["any"]
    return f

rows = []
for b, spec in S.items():
    sk = [a for m in spec["must"] if m["type"] == "skill_any" for a in m["any"][:1]]
    f = filters_from(spec); g = grades(spec)
    nrel = sum(v >= 2 for v in g.values())
    print(f"\n{b}  skills={sk}  relevant(qualified+provisional)={nrel}")
    for name, fn in systems.items():
        t = time.perf_counter(); ranked = fn(sk, f); ms = (time.perf_counter() - t) * 1000
        m = metrics(ranked, g); rows.append((b, name, m))
        print(f"  {name:20s} P@10={m['P@10']:.2f} R@20={m['R@20']:.2f} R@50={m['R@50']:.2f} nDCG@10={m['nDCG@10']:.2f}  {ms:5.1f}ms")
print("\nMEAN over briefs (nan skipped)")
for name in systems:
    ms = [m for b, n, m in rows if n == name]
    avg = lambda k: sum(x[k] for x in ms if x[k] == x[k]) / max(1, sum(x[k] == x[k] for x in ms))
    print(f"  {name:20s} P@10={avg('P@10'):.2f} R@20={avg('R@20'):.2f} R@50={avg('R@50'):.2f} nDCG@10={avg('nDCG@10'):.2f}")
