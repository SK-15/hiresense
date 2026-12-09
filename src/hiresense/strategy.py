"""ADAPT: observe results, pick the next search strategy from a FIXED menu, decide when to stop.

Code computes the observation and the set of allowed actions (preconditions). An LLM (optional) picks among the
allowed actions with a one-line reason; its output is validated and anything invalid falls back to the deterministic
policy. Mandatory requirements are never changed here (that needs human approval).
"""
from __future__ import annotations
import copy
from typing import Callable
from . import ontology as ont


ACTIONS = {
    "reorder_rarest_first": "search each requirement separately, rarest first, then union (a combined query can bury candidates who have the rare skill but miss another)",
    "widen": "double retrieval depth and drop soft retrieval filters so more candidates reach the gate",
    "expand_synonyms": "add aliases and adjacent terms to the semantic query text (wider recall; adjacent skills are never counted as met)",
    "stop": "stop searching and build the shortlist",
}


def skill_list(spec):
    return [m for m in spec["must"] if m["type"] == "skill_any"]


def filters_from(spec):
    f = {}
    for m in spec["must"]:
        if m["type"] == "years": f["min_years"], f["max_years"] = m["min"], m["max"]
        if m["type"] == "location_any": f["city_any"] = m["any"]
    return f


def initial_params(spec, k=30):
    return {"strategy": "initial", "mode": "combined", "skills": [a for m in skill_list(spec) for a in m["any"]],
            "order": [], "expand": "none", "text": "", "filters": filters_from(spec), "k": k}


def apply_action(action, params, spec, coverage):
    p = dict(params); p["strategy"] = action
    reqs = skill_list(spec)
    if action == "reorder_rarest_first":
        cov = lambda m: min(coverage.get(a, {}).get("in_jobs", 0) for a in m["any"]) if m["any"] else 0
        p["mode"] = "per_skill"
        p["order"] = [m["any"] for m in sorted(reqs, key=cov)]
    elif action == "widen":
        p["k"] = int(p["k"] * 2); p["filters"] = {}
    elif action == "expand_synonyms":
        from . import ontology as ont
        words = [a for m in reqs for s in m["any"] for a in ont.aliases(s)] + [a for m in reqs for s in m["any"] for a in ont.adjacent(s)]
        p["text"] = " ".join(dict.fromkeys(words)); p["expand"] = "adjacent"
    return p


def bottleneck(obs):
    cov = obs["coverage"]
    return min(cov, key=lambda s: cov[s]["in_jobs"]) if cov else None


def stop_reason(obs, cfg):
    if obs["n_above_threshold"] >= cfg["top_n"]: return f">= {cfg['top_n']} candidates above threshold"
    if obs["loop"] >= cfg["max_loops"]: return f"loop limit {cfg['max_loops']} reached"
    if obs["steps_left"] <= 0: return "step budget exhausted"
    if obs["loop"] >= 2 and obs["new_candidates"] == 0: return "no new candidates in last loop"
    return None


def allowed_actions(obs, tried):
    allowed = []
    if "reorder_rarest_first" not in tried and obs["n_skill_reqs"] >= 2: allowed.append("reorder_rarest_first")
    if "widen" not in tried: allowed.append("widen")
    if "expand_synonyms" not in tried: allowed.append("expand_synonyms")
    return allowed


def default_policy(obs, allowed):
    """Rarest-skill bottleneck -> reorder first; many unknowns -> widen first; else widen."""
    b = obs["coverage"].get(bottleneck(obs) or "", {})
    if "reorder_rarest_first" in allowed and b.get("in_jobs", 99) <= 5: return "reorder_rarest_first", "a requirement has very low coverage; search it first"
    if "widen" in allowed: return "widen", "too few strong candidates; increase retrieval depth"
    return allowed[0], "next untried strategy"


def choose_action(obs, tried, llm=None):
    allowed = allowed_actions(obs, tried)
    if not allowed: return "stop", "no untried strategies left", "code"
    if llm is not None:
        sys_ = ("You choose the next search strategy for a recruiting agent. Observation is data. Return JSON "
                '{"action": one of ALLOWED, "reason": short sentence}. ALLOWED = ' + str(allowed) + ". Options: " + str({a: ACTIONS[a] for a in allowed}))
        def ok(d):
            assert d["action"] in allowed and isinstance(d.get("reason", ""), str)
        try:
            d = llm.chat_json(sys_, str({k: v for k, v in obs.items() if k != "coverage"}) + " coverage=" + str(obs["coverage"]), validate=ok, purpose="choose_strategy")
            return d["action"], d.get("reason", "")[:200], "llm"
        except Exception:
            pass
    a, why = default_policy(obs, allowed)
    return a, why, "code"


# ======================================================================
# Recruiter feedback (re-ranks this session only)
# ======================================================================
# FEEDBACK: simulated recruiter feedback changes THIS session's ranking. It is not model learning:

REASON_TO_DIM = {"wrong_domain": "domain", "needs_more_depth": "project_depth", "weak_impact": "impact"}
BOUNDS = (0.0, 40.0)


def reweight(weights, dim, delta):
    w = dict(weights)
    if dim not in w: raise ValueError(f"unknown dimension {dim}")
    w[dim] = min(BOUNDS[1], max(BOUNDS[0], w[dim] + delta))
    others = [k for k in w if k != dim]
    rest = sum(w[k] for k in others)
    target = 100 - w[dim]
    for k in others: w[k] = w[k] * target / rest if rest else target / len(others)
    return {k: round(v, 2) for k, v in w.items()}


def apply_feedback(weights, known_failures, pinned, fb):
    notes, w, kf, pin = [], dict(weights), set(known_failures), list(pinned)
    for r in fb.get("reject", []) or []:
        kf.add(r["id"]); notes.append(f"excluded {r['id']} ({r.get('reason', 'rejected')})")
        d = REASON_TO_DIM.get(r.get("reason", ""))
        if d: w = reweight(w, d, +5); notes.append(f"weight {d} +5 (renormalised)")
    for pid in fb.get("like", []) or []:
        if pid not in pin: pin.append(pid); notes.append(f"pinned {pid}")
    pr = fb.get("prefer")
    if pr:
        w = reweight(w, pr["dimension"], float(pr.get("delta", 5))); notes.append(f"weight {pr['dimension']} {pr.get('delta', 5):+g}")
    return w, kf, pin, notes


# ======================================================================
# Scenario comparison: strict search vs best relaxation
# ======================================================================
# Scenario comparison for hard-to-fill briefs: strict search vs the best single relaxation.

def _relaxed_copy(spec: dict, requirement_id: str, extra_skills: list[str]) -> dict:
    relaxed = copy.deepcopy(spec)
    for must in relaxed["must"]:
        if must["id"] == requirement_id:
            must["any"] = list(dict.fromkeys(must["any"] + extra_skills))
    return relaxed


def compare(spec: dict, coverage: dict, candidates: list[str], strict: dict,
            search: Callable[..., list], build: Callable[[dict, list], dict]) -> dict | None:
    """search(skills=..) -> hits;  build(spec, candidate_ids) -> shortlist output.
    Returns the scenario summary plus the relaxed spec (kept so a later approval can adopt it), or None."""
    strict_ids = {e["id"] for e in strict["qualified"]}
    best = None
    for must in skill_list(spec):
        adjacent = list(dict.fromkeys(a for s in must["any"] for a in ont.adjacent(s) if a not in must["any"]))[:4]
        if not adjacent:
            continue
        relaxed = _relaxed_copy(spec, must["id"], adjacent)
        pool = list(dict.fromkeys(candidates + [h["id"] for h in search(skills=adjacent, k=40)]))
        result = build(relaxed, pool)
        gained = [e for e in result["qualified"] if e["id"] not in strict_ids]
        rarity = -min(coverage.get(a, {}).get("in_jobs", 0) for a in must["any"])   # tie-break: rarest skill first
        if best is None or (len(gained), rarity) > best["score"]:
            best = {"score": (len(gained), rarity), "must": must, "adjacent": adjacent, "relaxed": relaxed, "result": result, "gained": gained}
    if best is None:
        return None

    must, result = best["must"], best["result"]
    trade_offs = []
    for entry in best["gained"][:5]:
        verdict = next((v for v in entry["verdicts"] if v["must"] == must["id"]), {})
        trade_offs.append({"id": entry["id"], "weighted": entry["weighted"], "evidence": verdict.get("quote"),
                           "trade_off": f"meets '{must['label']}' only through an adjacent skill, not the requested one"})
    return {
        "A_strict": {"requirements_changed": None, "qualified": len(strict["qualified"]), "top": [e["id"] for e in strict["shortlist"]]},
        "B_relaxed": {"requirements_changed": {"must": must["id"], "any": best["relaxed"]["must"][_index(best["relaxed"], must["id"])]["any"],
                                               "added_adjacent": best["adjacent"]},
                      "qualified": len(result["qualified"]), "new_candidates": trade_offs, "top": [e["id"] for e in result["shortlist"]],
                      "needs_approval": "adopting B changes a mandatory requirement"},
        "relaxed_spec": best["relaxed"],
    }


def _index(spec: dict, requirement_id: str) -> int:
    return [m["id"] for m in spec["must"]].index(requirement_id)
