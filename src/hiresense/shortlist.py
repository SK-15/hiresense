"""SHORTLIST: gate -> score -> rank. Up to N qualified (all must-haves met), provisional (unknowns) listed separately,
known failures excluded with the failing requirement. Every verdict carries its quote and source."""
from __future__ import annotations
from . import scoring

DEFAULT_THRESHOLD = 0.60   # "enough strong candidates found" cutoff; calibrated in docs/scoring_calibration.md


def _entry(profile, verdicts, status, scored):
    unknown = [v["must"] for v in verdicts if v["verdict"] == "unknown"]
    failed = [v["must"] for v in verdicts if v["verdict"] == "not_met"]
    pmin = min((v["probs"]["met"] for v in verdicts if "probs" in v and v["verdict"] == "met"), default=None)
    top = sorted(((k, d["score"]) for k, d in scored["dims"].items() if d["score"] is not None), key=lambda x: -x[1])[:2]
    if status == "qualified":
        why = f"Meets all {len(verdicts)} must-haves with quoted evidence. Strongest: " + ", ".join(f"{k} {s:g}/5" for k, s in top) + "."
    elif status == "provisional":
        why = f"No must-have failed, but {len(unknown)} unverified: {', '.join(unknown)}. Needs recruiter check."
    else:
        why = f"Fails must-have(s): {', '.join(failed)}."
    unc = []
    if unknown: unc.append(f"unverified: {', '.join(unknown)}")
    if pmin is not None and pmin < 0.75: unc.append(f"lowest classifier confidence for a 'met' is {pmin:.2f}")
    if scored["missing_dims"]: unc.append("no data for: " + ", ".join(scored["missing_dims"]))
    if profile.get("_flagged_injection"): unc.append("profile contained instruction-like text (ignored)")
    return {"id": profile["id"], "name": profile.get("name"), "status": status, "weighted": scored["weighted"],
            "dims": {k: d["score"] for k, d in scored["dims"].items()}, "dim_notes": {k: d["note"] for k, d in scored["dims"].items()},
            "verdicts": verdicts, "rationale": why, "uncertainty": unc or ["none flagged"]}


def build_shortlist(pids, R, assessor, spec, asof, brief_text="", top_n=5, threshold=DEFAULT_THRESHOLD,
                    llm=None, refine_k=15, known_failures=frozenset(), weights=None):
    weights = weights or scoring.weights_for(spec, brief_text)
    buckets = {"qualified": [], "provisional": [], "excluded": []}
    for pid in pids:
        if pid in known_failures:
            continue
        p = R.read_profile(pid)
        if p is None:
            continue
        v = assessor.assess(p, spec)
        st = assessor.status(v)
        sc = scoring.score_candidate(p, spec, asof, weights) if st != "excluded" else {"dims": {}, "weighted": 0.0, "missing_dims": []}
        buckets[st].append((p, v, sc))
    buckets["qualified"].sort(key=lambda x: -x[2]["weighted"])
    if llm is not None:  # LLM refines only the top-K survivors, then re-rank
        for p, v, sc in buckets["qualified"][:refine_k]:
            scoring.refine_with_llm(llm, p, spec, sc, weights)
        buckets["qualified"].sort(key=lambda x: -x[2]["weighted"])
    buckets["provisional"].sort(key=lambda x: -x[2]["weighted"])
    out = {k: [_entry(p, v, k, sc) if k != "excluded" else
              {"id": p["id"], "status": "excluded", "failed": [x["must"] for x in v if x["verdict"] == "not_met"],
               "rationale": f"Fails must-have(s): {', '.join(x['must'] for x in v if x['verdict'] == 'not_met')}."}
              for p, v, sc in items] for k, items in buckets.items()}
    out["shortlist"] = out["qualified"][:top_n]
    out["n_above_threshold"] = sum(e["weighted"] / 100 >= threshold for e in out["qualified"])
    out["weights"] = weights
    out["assessed"] = len(pids)
    return out
