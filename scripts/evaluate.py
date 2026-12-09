#!/usr/bin/env python3
"""Baseline vs improved evaluation on the SAME labelled items. Writes docs/eval_report.md and outputs/eval.json.

  python scripts/evaluate.py            # offline (no API key): quality + compute latency measured; LLM cost from real prompt sizes
  python scripts/evaluate.py --runs 7   # more latency runs

Systems
  BASELINE  literal keyword retrieval (BM25-style term counts over raw text) + "met if the term appears anywhere" gate,
            ranked by term count. Its LLM-read-everything variant is costed from the real prompts it would send; its quality
            is NOT measured without an API key (we refuse to fake an LLM).
  IMPROVED  hybrid retrieval (ontology BM25 + LSA, RRF, unknown-safe filters) -> trained must-have classifier gate
            (+ exact rules for years/location/services) -> 7-dimension score -> shortlist; LLM only on top-15 evidence.
Ground truth: data/labels/labels.json. If items are not human-reviewed they are rule-DRAFT labels (circular for rule-like
systems); the report states the reviewed count at the top.
"""
import argparse, hashlib, json, math, os, pathlib, platform, statistics, sys, time
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense import rules, classifier as C, strategy as strat
from hiresense.retrieval import Retriever
from hiresense.classifier import Assessor
from hiresense.scoring import build_shortlist
from hiresense.brief import rule_parse
from hiresense.llm import LLM
from hiresense.classifier import load_cases, to_profile

ap = argparse.ArgumentParser(); ap.add_argument("--runs", type=int, default=5); args = ap.parse_args()
P = {p["id"]: p for p in json.loads((ROOT / "data/profiles.json").read_text())}
S = json.loads((ROOT / "data/brief_specs.json").read_text())
BR = {b["id"]: b for b in json.loads((ROOT / "data/briefs.json").read_text())}
ASOF = (ROOT / "data/asof.txt").read_text().strip(); ASOF_M = rules.parse_asof(ASOF)
doc = json.loads((ROOT / "data/labels/labels.json").read_text()); items = doc["items"]
reviewed = sum(i["reviewed"] for i in items)
for bid in {i["brief"] for i in items}:  # same split rule as label_helper.finalize
    if any(i["split"] is None for i in items if i["brief"] == bid):
        grp = sorted([i for i in items if i["brief"] == bid], key=lambda i: hashlib.sha1(f"{bid}:{i['profile']}".encode()).hexdigest())
        for k, it in enumerate(grp): it["split"] = "heldout" if k < 10 else "train"
R = Retriever(list(P.values()) + [to_profile(c) for c in load_cases()], ASOF)   # (stress profiles only feed classifier features)
Rm = Retriever(list(P.values()), ASOF)                                          # the real search index
clf = C.MustHaveClassifier.load()
A_imp, A_rules = Assessor(Rm, ASOF, clf, True), Assessor(Rm, ASOF, None, False)
PRICE_IN, PRICE_OUT = float(os.getenv("EVAL_PRICE_IN", "0.15")), float(os.getenv("EVAL_PRICE_OUT", "0.60"))   # USD / 1M tokens (ASSUMPTION)
tok = lambda s: max(1, len(s) // 4)
CL = ["met", "not_met", "unknown"]


# ----------------------------------------------------------------------------- baseline pieces
def blob(p): return json.dumps(p).lower()

def lit_count(p, skills): b = blob(p); return sum(b.count(s.lower()) for s in skills)

def lit_search(spec, k):
    sk = [a for m in strat.skill_list(spec) for a in m["any"]]
    sc = sorted(((lit_count(p, sk), pid) for pid, p in P.items()), key=lambda x: -x[0])
    return [pid for c, pid in sc if c > 0][:k]

def base_assess(p, spec):
    out = []
    for m in spec["must"]:
        if m["type"] == "skill_any":
            hit = [a for a in m["any"] if a in blob(p)]
            out.append({"must": m["id"], "verdict": "met" if hit else "not_met", "quote": None, "source": None})
        elif m["type"] == "years":
            y = p.get("years_experience")                       # trusts the claimed number
            out.append({"must": m["id"], "verdict": "unknown" if y is None else ("met" if m["min"] <= y <= m["max"] else "not_met"), "quote": None, "source": None})
        else:
            v, q, s = rules.assess_must(p, m, ASOF_M); out.append({"must": m["id"], "verdict": v, "quote": q, "source": s})
    return out

def status(v):
    vs = [x["verdict"] for x in v]
    return "qualified" if all(x == "met" for x in vs) else ("provisional" if "not_met" not in vs else "excluded")


# ----------------------------------------------------------------------------- metrics
def ndcg(rels_in_rank_order, all_rels, k=10):
    dcg = sum((2 ** r - 1) / math.log2(i + 2) for i, r in enumerate(rels_in_rank_order[:k]))
    ideal = sum((2 ** r - 1) / math.log2(i + 2) for i, r in enumerate(sorted(all_rels, reverse=True)[:k]))
    return dcg / ideal if ideal else float("nan")

def grounded(p, quote):
    if not quote: return False
    text = " ".join([p.get("summary") or "", p.get("title") or "", " ".join(p.get("skills") or [])] + [j.get("description", "") for j in p.get("jobs") or []])
    return quote.strip().lower() in text.lower()

def evaluate_split(which):
    sel = [i for i in items if which == "all" or i["split"] == which]
    res = {"baseline": {"acc": [], "skill_acc": [], "false_met": 0, "n": 0, "ndcg": [], "viol": 0, "short": 0, "ground": [0, 0]},
           "rules_gate": {"acc": [], "skill_acc": [], "false_met": 0, "n": 0, "ndcg": [], "viol": 0, "short": 0, "ground": [0, 0]},
           "improved": {"acc": [], "skill_acc": [], "false_met": 0, "n": 0, "ndcg": [], "viol": 0, "short": 0, "ground": [0, 0]}}
    for bid in S:
        its = [i for i in sel if i["brief"] == bid]; spec = S[bid]
        if not its: continue
        sysout = {"baseline": {}, "rules_gate": {}, "improved": {}}
        for it in its:
            p = P[it["profile"]]
            sysout["baseline"][it["profile"]] = base_assess(p, spec)
            sysout["rules_gate"][it["profile"]] = A_rules.assess(Rm.read_profile(p["id"]), spec)
            sysout["improved"][it["profile"]] = A_imp.assess(Rm.read_profile(p["id"]), spec)
        for name, vm in sysout.items():
            r = res[name]
            for it in its:
                gold = {v["must"]: v["verdict"] for v in it["verdicts"]}
                for v in vm[it["profile"]]:
                    ok = v["verdict"] == gold[v["must"]]
                    r["acc"].append(ok); r["n"] += 1
                    if next(m for m in spec["must"] if m["id"] == v["must"])["type"] == "skill_any": r["skill_acc"].append(ok)
                    if v["verdict"] == "met" and gold[v["must"]] != "met": r["false_met"] += 1
                    mtype = next(m for m in spec["must"] if m["id"] == v["must"])["type"]
                    if v["verdict"] == "met" and mtype in ("skill_any", "regex"):   # years/city quotes are derived values, not verbatim text
                        v = {**v, "quote": v.get("quote") or ""}
                        r["ground"][1] += 1; r["ground"][0] += grounded(P[it["profile"]], v["quote"])
            # ranking over the labelled pool + top-5 shortlist
            rank = {"qualified": 2, "provisional": 1, "excluded": 0}
            if name == "baseline":
                key = lambda it: (rank[status(vm[it["profile"]])], lit_count(P[it["profile"]], [a for m in strat.skill_list(spec) for a in m["any"]]))
            else:
                from hiresense import scoring
                def key(it, vm=vm):
                    v = vm[it["profile"]]; st = status(v)
                    w = scoring.score_candidate(P[it["profile"]], spec, ASOF)["weighted"] if st != "excluded" else 0
                    return (rank[st], w)
            order = sorted(its, key=key, reverse=True)
            r["ndcg"].append(ndcg([i["relevance"] for i in order], [i["relevance"] for i in its]))
            short = [i for i in order if status(vm[i["profile"]]) == "qualified"][:5]
            r["short"] += len(short); r["viol"] += sum(i["overall"] == "excluded" for i in short)
    out = {}
    for name, r in res.items():
        out[name] = {"verdict_acc": float(np.mean(r["acc"])), "skill_verdict_acc": float(np.mean(r["skill_acc"])), "false_met": r["false_met"], "n_verdicts": r["n"],
                     "ndcg@10": float(np.nanmean(r["ndcg"])), "shortlisted": r["short"], "constraint_violations": r["viol"],
                     "quote_grounded": (f"{r['ground'][0]}/{r['ground'][1]}" if r["ground"][1] else "n/a")}
    return out


def retrieval_eval():
    rows = {}
    for bid, spec in S.items():
        silver = {pid: rules.overall(rules.assess(p, spec, ASOF))[1] for pid, p in P.items()}
        rel = {i for i, g in silver.items() if g >= 2}
        lab_rel = {i["profile"] for i in items if i["brief"] == bid and i["relevance"] >= 2}
        sk = [m["any"][0] for m in strat.skill_list(spec)]
        for name, fn in {"baseline": lambda: lit_search(spec, 50),
                         "improved": lambda: [h.id for h in Rm.search(sk, filters=strat.filters_from(spec), k=50)]}.items():
            got = set(fn())
            rows.setdefault(name, []).append({"brief": bid, "R@50_silver": len(rel & got) / len(rel) if rel else float("nan"),
                                              "R@50_labelled_relevant": len(lab_rel & got) / len(lab_rel) if lab_rel else float("nan")})
    return {n: {k: float(np.nanmean([r[k] for r in v])) for k in ("R@50_silver", "R@50_labelled_relevant")} for n, v in rows.items()}


def parse_eval():
    def norm(m):
        if m["type"] == "skill_any": return ("skill", tuple(sorted(m["any"])))
        if m["type"] == "years": return ("years", m["min"], m["max"])
        if m["type"] == "location_any": return ("loc", tuple(sorted(set(a for a in m["any"] if a != "bangalore"))))
        return (m["type"],)
    out = {}
    for bid, spec in S.items():
        got = {norm(m) for m in rule_parse(BR[bid]["text"])["spec"]["must"]}
        gold = {norm(m) for m in spec["must"]}
        q = rule_parse(BR[bid]["text"])["questions"]
        out[bid] = {"exact": got == gold, "clarifying_questions": len(q), "missing": [list(x) for x in gold - got], "extra": [list(x) for x in got - gold]}
    return out


def pipeline_improved(bid, llm=None):
    spec = S[bid]; sk = [m["any"][0] for m in strat.skill_list(spec)]
    cand = [h.id for h in Rm.search(sk, filters=strat.filters_from(spec), k=50)]
    return build_shortlist(cand, Rm, A_imp, spec, ASOF, BR[bid]["text"], llm=llm)

def pipeline_baseline_gate(bid):
    spec = S[bid]; cand = lit_search(spec, 50)
    sl = [pid for pid in cand if status(base_assess(P[pid], spec)) == "qualified"][:5]
    return sl


def cost_eval():
    """LLM-read-everything baseline vs improved (LLM only on top-15 evidence), from REAL prompt sizes."""
    rows = {}
    sys_prompt = "You are a recruiter. For each must-have return met/not_met/unknown with an exact quote. JSON only."
    for bid, spec in S.items():
        cand = lit_search(spec, 50)
        musts = json.dumps([m["label"] for m in spec["must"]])
        tin = sum(tok(sys_prompt + musts + json.dumps(P[c])) for c in cand); tout = 60 * len(cand) + 40 * len(spec["must"]) * len(cand) // 2
        llm = LLM(mode="mock", handler=lambda s, u: '{"project_depth": 3, "impact": 3}', max_calls=100)
        pipeline_improved(bid, llm=llm)
        rows[bid] = {"baseline_calls": len(cand), "baseline_tokens_in": tin, "baseline_tokens_out": tout,
                     "baseline_cost": tin * PRICE_IN / 1e6 + tout * PRICE_OUT / 1e6,
                     "improved_calls": llm.usage.calls, "improved_tokens_in": llm.usage.tokens_in, "improved_tokens_out": llm.usage.tokens_out,
                     "improved_cost": llm.usage.tokens_in * PRICE_IN / 1e6 + llm.usage.tokens_out * PRICE_OUT / 1e6}
    tot = lambda k: sum(r[k] for r in rows.values())
    agg = {k: tot(k) for k in next(iter(rows.values()))}
    agg["cost_reduction"] = 1 - agg["improved_cost"] / agg["baseline_cost"] if agg["baseline_cost"] else float("nan")
    agg["token_reduction"] = 1 - (agg["improved_tokens_in"] + agg["improved_tokens_out"]) / (agg["baseline_tokens_in"] + agg["baseline_tokens_out"])
    return rows, agg


def latency_eval(runs):
    lat = {"baseline_gate": [], "improved": []}
    for _ in range(runs):
        for bid in S:
            t = time.perf_counter(); pipeline_baseline_gate(bid); lat["baseline_gate"].append((time.perf_counter() - t) * 1000)
            t = time.perf_counter(); pipeline_improved(bid); lat["improved"].append((time.perf_counter() - t) * 1000)
    q = lambda xs: {"median_ms": round(statistics.median(xs), 1), "p95_ms": round(float(np.percentile(xs, 95)), 1), "samples": len(xs)}
    return {k: q(v) for k, v in lat.items()}


def stress_eval():
    X, y = None, None
    out = {}
    for split in ("test1", "test2"):
        cs = load_cases(split); X, y = C.pairs_from_cases(cs, R, ASOF)
        lit = np.array([0 if c["skill"] in c["text"].lower() else 1 for c in cs])
        rul = np.array([CL.index(rules.assess_must(to_profile(c), {"type": "skill_any", "any": [c["skill"]]}, ASOF_M)[0]) for c in cs])
        cl = np.array([CL.index(v) for v in clf.decide(clf.predict_proba(X))])
        out[split] = {n: {"acc": float((p == y).mean()), "false_met": int(((p == 0) & (y != 0)).sum())} for n, p in [("baseline_literal", lit), ("rules", rul), ("classifier", cl)]} | {"n": len(y)}
    return out


# ----------------------------------------------------------------------------- run
t0 = time.time()
E = {"heldout": evaluate_split("heldout"), "all": evaluate_split("all")}
RET, PARSE = retrieval_eval(), parse_eval()
COST_ROWS, COST = cost_eval()
LAT = latency_eval(args.runs)
STRESS = stress_eval()
meta = {"labels_reviewed": f"{reviewed}/{len(items)}", "heldout_items": sum(i["split"] == "heldout" for i in items), "total_items": len(items),
        "latency_runs": args.runs, "python": platform.python_version(), "cpu_count": os.cpu_count(), "machine": platform.machine(),
        "retriever": Rm.embedder["name"], "llm": "none (offline); LLM cost from real prompt sizes with mock handler", "price_usd_per_1M": {"in": PRICE_IN, "out": PRICE_OUT},
        "asof": ASOF, "tokens_estimated_as": "len(text)//4", "wall_seconds": round(time.time() - t0, 1)}
(ROOT / "outputs").mkdir(exist_ok=True)
(ROOT / "outputs/eval.json").write_text(json.dumps({"meta": meta, "quality": E, "retrieval": RET, "parse": PARSE, "cost": COST, "cost_by_brief": COST_ROWS, "latency": LAT, "stress": STRESS}, indent=1, default=str))

f = lambda x: f"{x:.3f}" if isinstance(x, float) else str(x)
H, A = E["heldout"], E["all"]
md = [f"# Evaluation report\n",
      f"**Labels reviewed: {meta['labels_reviewed']}, by {doc.get('review', {}).get('reviewer', 'nobody')} ({doc.get('review', {}).get('overrides', 0)} verdict overrides of the draft).** "
      "The reviewer is an AI working from the same rubric and rules, not an independent human, so numbers for rule-like systems stay optimistic/circular; the independent stress set below is the honest check.",
      f"\nHeld-out = {meta['heldout_items']} of {meta['total_items']} labelled profiles (10 per brief; never used to pick the model, tau or features). Retrieval index: {meta['retriever']}. As-of {ASOF}.\n",
      "## 1. Quality (same labelled items, held-out)\n",
      "| Metric | Baseline (literal) | Rules gate | Improved (classifier gate + score) |", "|---|---|---|---|"]
for k, lab in [("verdict_acc", "Must-have verdict accuracy (all types)"), ("skill_verdict_acc", "Skill must-have accuracy"), ("false_met", "False 'met' (count)"), ("ndcg@10", "Ranking nDCG@10 (labelled pool)"),
               ("constraint_violations", "Constraint violations in top-5 shortlist"), ("quote_grounded", "Skill 'met' verdicts whose quote is verbatim in the profile (grounded/total)")]:
    md.append(f"| {lab} | {f(H['baseline'][k])} | {f(H['rules_gate'][k])} | {f(H['improved'][k])} |")
md += [f"\nAll 150 labelled items: improved skill accuracy {f(A['improved']['skill_verdict_acc'])}, false-met {A['improved']['false_met']}, violations {A['improved']['constraint_violations']}; baseline skill accuracy {f(A['baseline']['skill_verdict_acc'])}, false-met {A['baseline']['false_met']}, violations {A['baseline']['constraint_violations']}.\n",
       "## 2. Independent stress cases (hand-written, truth not from rules)\n", "| Set | n | Baseline literal | Rule assessor | Trained classifier |", "|---|---|---|---|---|"]
for s, v in STRESS.items():
    md.append(f"| {s} | {v['n']} | acc {v['baseline_literal']['acc']:.2f}, false-met {v['baseline_literal']['false_met']} | acc {v['rules']['acc']:.2f}, false-met {v['rules']['false_met']} | acc {v['classifier']['acc']:.2f}, false-met {v['classifier']['false_met']} |")
md += ["\n`test2` was written before the fix and never inspected; `test1` was visible while debugging (dev-exposed). Small n: treat as indicative.\n",
       "## 3. Retrieval (top-50, mean over 5 briefs)\n", "| System | Recall@50 vs silver (whole corpus) | Recall@50 of labelled-relevant |", "|---|---|---|"]
for n, v in RET.items(): md.append(f"| {n} | {f(v['R@50_silver'])} | {f(v['R@50_labelled_relevant'])} |")
md += ["\n## 4. Brief understanding (rule parser vs gold requirements)\n", "| Brief | exact match | clarifying questions asked | missing | extra |", "|---|---|---|---|---|"]
for b, v in PARSE.items(): md.append(f"| {b} | {v['exact']} | {v['clarifying_questions']} | {v['missing']} | {v['extra']} |")
md.append("\nB2 is vague by design: the parser cannot invent requirements, so it asks questions (the miss is expected before clarification). B5 asks one location question; the gold spec has no location requirement.")
md += ["\n## 5. Model calls, tokens, cost (all 5 briefs, 50 retrieved candidates each)\n",
       f"Prices are an ASSUMPTION (${PRICE_IN}/1M in, ${PRICE_OUT}/1M out); input tokens are estimated as chars/4 from the REAL prompts each system would send; baseline output tokens are an assumed ~60 per candidate plus ~20 per requirement. No LLM was called; the quality of an LLM-read-everything baseline is **not measured** (needs an API key; run with `LLM_MODE=live`).\n",
       "| | LLM-reads-every-candidate baseline | Improved (LLM only refines top-15 evidence) |", "|---|---|---|",
       f"| LLM calls | {COST['baseline_calls']} | {COST['improved_calls']} (0 in offline mode) |",
       f"| Tokens in / out | {COST['baseline_tokens_in']:,} / {COST['baseline_tokens_out']:,} | {COST['improved_tokens_in']:,} / {COST['improved_tokens_out']:,} |",
       f"| Cost (USD, assumed prices) | {COST['baseline_cost']:.4f} | {COST['improved_cost']:.4f} |",
       f"| **Reduction** | | **cost {COST['cost_reduction']:.1%}, tokens {COST['token_reduction']:.1%}** |",
       "\n## 6. Latency (compute only, LLM network time excluded)\n", f"Runs: {args.runs} x 5 briefs = {LAT['improved']['samples']} samples per system; warm index; single process; {meta['cpu_count']} CPU cores; Python {meta['python']}; offline.\n",
       "| Pipeline (retrieve -> gate -> score -> shortlist) | median ms | P95 ms |", "|---|---|---|"]
for k, v in LAT.items(): md.append(f"| {k} | {v['median_ms']} | {v['p95_ms']} |")
md += ["\n## 7. Reading these numbers honestly\n",
       "- Baseline 'literal' accepts any mention as proof; its false-met count shows why that fails on messy data.",
       "- The rules gate equals the draft-label logic, so on draft labels it scores ~1.0 by construction. The classifier's value shows on the stress sets, not here.",
       "- Cost/latency baseline is a costed projection from real prompt sizes, not a measured LLM run.",
       "- Threshold 0.60 and scoring weights were chosen from planted-candidate score distributions, not from the held-out labels.",
       "- Synthetic data: templated language makes every system look easier than real resumes would."]
(ROOT / "docs/eval_report.md").write_text("\n".join(md))
print("\n".join(md))
