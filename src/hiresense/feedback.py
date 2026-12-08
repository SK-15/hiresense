"""FEEDBACK: simulated recruiter feedback changes THIS session's ranking. It is not model learning:
no model parameters are updated and nothing carries over to other sessions.

Supported (validated) feedback:
  reject:  [{"id": "P0001", "reason": "wrong_domain|needs_more_depth|weak_impact|not_a_fit"}]  -> removed from future results; reason reweights
  like:    ["P0002"]                                                                      -> pinned to the top if still qualified
  prefer:  {"dimension": "domain", "delta": 5}                                            -> reweight (bounded, renormalised to 100)
  change_must_have: {"id": "years", "min": 6, "max": 8}                                   -> MANDATORY change: needs explicit approval
"""
from __future__ import annotations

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
