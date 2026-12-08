"""Scenario comparison for hard-to-fill briefs: strict search vs the best single relaxation.

Each skill requirement is relaxed one at a time (its adjacent skills are added), every variant is pushed through the
same gate and scoring as the strict search, and the variant that unlocks the most NEW qualified candidates wins.
This only EXPLORES. Adopting the relaxed requirement is a mandatory-requirement change and needs human approval.
"""
from __future__ import annotations
import copy
from typing import Callable

from . import ontology as ont, strategy as strat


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
    for must in strat.skill_list(spec):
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
