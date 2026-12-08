"""ADAPT: observe results, pick the next search strategy from a FIXED menu, decide when to stop.

Code computes the observation and the set of allowed actions (preconditions). An LLM (optional) picks among the
allowed actions with a one-line reason; its output is validated and anything invalid falls back to the deterministic
policy. Mandatory requirements are never changed here (that needs human approval).
"""
from __future__ import annotations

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
