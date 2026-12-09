#!/usr/bin/env python3
"""Run all five briefs end-to-end with a SCRIPTED recruiter and write outputs/ (results, traces, transcripts).
Uses an LLM only if LLM_MODE=live with a key is configured; otherwise the deterministic rule parser / policy run (offline)."""
import json, os, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))
from hiresense.agent import build_agent
from hiresense.llm import LLM
from hiresense.tools import FlakyTools

OUT = ROOT / os.getenv("HS_OUT", "outputs"); OUT.mkdir(exist_ok=True)
BRIEFS = {b["id"]: b for b in json.loads((ROOT / "data/briefs.json").read_text())}
live = os.getenv("LLM_MODE") == "live" and os.getenv("LLM_API_KEY")
mk_llm = lambda: LLM(mode="live") if live else None
mode = "live LLM" if live else "offline (rules + deterministic policy, 0 LLM calls)"

def short(e): return {k: e[k] for k in ("id", "weighted", "rationale")}

def drive(brief_id, script, agent=None, tag=None):
    """script: list of resume values answering successive pending questions."""
    a = agent or build_agent(llm=mk_llm())
    log, t0 = [], time.perf_counter()
    snap = a.start(BRIEFS[brief_id]["text"]); sid = snap["session_id"]
    log.append({"event": "start", "status": snap["status"], "pending": snap["pending"]["type"] if snap["pending"] else None})
    snapshots = []
    for val in script:
        if not snap.get("pending"): break
        before = snap["pending"]
        if val.get("skip") and before["type"] != "clarify":   # a live model may ask no questions: skip the scripted clarify answer
            continue
        if before["type"] == "review": snapshots.append({"round": before["round"], "shortlist": before["shortlist"], "provisional": before["provisional"], "scenarios": before["scenarios"]})
        snap = a.resume(sid, val)
        log.append({"event": f"human:{before['type']}", "value": val, "status": snap["status"], "pending": snap["pending"]["type"] if snap["pending"] else None})
    res = a.result(sid); tr = a.traces(sid)
    d = OUT / (tag or brief_id); d.mkdir(exist_ok=True, parents=True)
    (d / "result.json").write_text(json.dumps(res, indent=1, default=str))
    (d / "trace.json").write_text(json.dumps(tr, indent=1, default=str))
    (d / "transcript.json").write_text(json.dumps({"brief": BRIEFS[brief_id]["text"], "mode": mode, "steps": log, "review_snapshots": snapshots}, indent=1, default=str))
    return a, sid, snap, res, tr, log, snapshots, time.perf_counter() - t0

summary = [f"# Run summary ({mode})\n"]
def row(b, snap, res, tr, secs, extra=""):
    llm_calls = sum(1 for t in tr if t["node"] == "llm")
    searches = [t["action"] for t in tr if t["node"] == "search"]
    summary.append(f"## {b}\n- final status: **{snap['status']}**; shortlist: {[e['id'] for e in res['shortlist']]}; provisional: {[e['id'] for e in res['provisional'][:5]]}\n"
                   f"- searches: {searches}; stop: {res.get('stop_reason')}; LLM calls: {llm_calls}; wall time {secs:.2f}s; trace rows {len(tr)}\n{extra}")

# B1 clear: plan approval, then simulated recruiter FEEDBACK (reject top pick for depth, like the 3rd), then approve
a, sid, snap, res, tr, log, snaps, secs = drive("B1_clear", [
    {"approved": True},
    {"action": "refine", "feedback": {"reject": [{"id": "P0252", "reason": "needs_more_depth"}], "like": ["P0258"]}},
    {"action": "approve"}])
before = [short(e) for e in snaps[0]["shortlist"]]; after = [short(e) for e in res["shortlist"]]
(OUT / "B1_clear" / "feedback_effect.json").write_text(json.dumps({"before": before, "after": after, "weights_before": snaps[0] and None, "notes": res["notes"],
    "note": "Session-local reranking: exclusions, a pin and a bounded weight change. No model parameters are updated and nothing persists to other sessions."}, indent=1))
row("B1_clear", snap, res, tr, secs, f"- feedback: before {[e['id'] for e in before]} -> after {[e['id'] for e in after]}; notes {res['notes']}\n")

# B2 vague: clarification
a, sid, snap, res, tr, log, snaps, secs = drive("B2_vague", [
    {"answers": ["Java or Python backend, at least 3 years, Bengaluru"]}, {"approved": True}, {"action": "approve"}])
row("B2_vague", snap, res, tr, secs, f"- clarification asked: {log[0]['pending']}; answers given; parsed requirements: {[m['label'] for m in res['spec']['must']]}\n")

# B3 complex
a, sid, snap, res, tr, log, snaps, secs = drive("B3_complex", [{"approved": True}, {"action": "approve"}])
row("B3_complex", snap, res, tr, secs)

# B4 hard-to-fill: adaptation + scenario comparison + approval-gated requirement change
a, sid, snap, res, tr, log, snaps, secs = drive("B4_hard", [
    {"approved": True}, {"action": "refine", "adopt_scenario": "B_relaxed", "feedback": {}}, {"approved": True}, {"action": "approve"}])
sc = snaps[0]["scenarios"]
row("B4_hard", snap, res, tr, secs, f"- adaptation: {[(h['loop'], h['action']) for h in res['strategy_history']]}\n- scenarios: strict qualified={sc['A_strict']['qualified']} vs relaxed qualified={sc['B_relaxed']['qualified']} ({sc['B_relaxed']['requirements_changed']['must']} + {sc['B_relaxed']['requirements_changed']['added_adjacent']}); adoption required explicit approval ({[l['event'] for l in log]})\n")

# B5 transferable
a, sid, snap, res, tr, log, snaps, secs = drive("B5_transferable", [{"skip": True}, {"approved": True}, {"action": "approve"}])
row("B5_transferable", snap, res, tr, secs, f"- assumptions surfaced in plan: {res['plan']['assumptions']}\n")

# Failure recovery demos (B1)
fr = {}
a = build_agent(tools_wrapper=lambda t: FlakyTools(t, "search_profiles", n=2))
_, sid, snap, res, tr, *_ = drive("B1_clear", [{"approved": True}, {"action": "approve"}], agent=a, tag="failure_recovery/transient_tool_failure")
fr["transient_tool_failure"] = {"failed_calls": sum(t["action"].endswith(":failed") for t in tr), "recovered": sum(t["action"].endswith(":recovered") for t in tr), "final_status": snap["status"], "shortlist": [e["id"] for e in res["shortlist"]]}
a = build_agent(tools_wrapper=lambda t: FlakyTools(t, "search_profiles", n=999))
_, sid, snap, res, tr, *_ = drive("B1_clear", [{"approved": True}, {"action": "approve"}], agent=a, tag="failure_recovery/search_tool_down")
fr["search_tool_down"] = {"final_status": snap["status"], "shortlist": [e["id"] for e in res["shortlist"]], "notes": res["notes"]}
garbage = LLM(mode="mock", handler=lambda s, u: "Sure! Here is my answer: not json at all", max_calls=40)
a = build_agent(llm=garbage)
_, sid, snap, res, tr, *_ = drive("B1_clear", [{"approved": True}, {"action": "approve"}], agent=a, tag="failure_recovery/malformed_llm_output")
fr["malformed_llm_output"] = {"llm_calls_attempted": garbage.usage.calls, "final_status": snap["status"], "parse_source": a.graph.get_state(a._cfg(sid)).values["parsed"]["source"], "shortlist": [e["id"] for e in res["shortlist"]]}
a = build_agent()
s1 = a.start(BRIEFS["B1_clear"]["text"], "dup-key"); s2 = a.start(BRIEFS["B1_clear"]["text"], "dup-key")
r1 = a.resume(s1["session_id"], {"approved": True}, request_id="req-1"); steps1 = a.snapshot(s1["session_id"])["steps"]; r2 = a.resume(s1["session_id"], {"approved": True}, request_id="req-1")
fr["duplicate_requests"] = {"same_session_on_duplicate_start": s1["session_id"] == s2["session_id"] and s2.get("duplicate", False), "duplicate_resume_flagged": r2.get("duplicate", False), "graph_not_rerun": a.snapshot(s1["session_id"])["steps"] == steps1}
a.resume(s1["session_id"], {"action": "approve"}); a.resume(s1["session_id"], {"action": "approve"})
fr["duplicate_requests"]["shortlists_saved"] = len(a.store.get_shortlists(s1["session_id"]))
(OUT / "failure_recovery").mkdir(exist_ok=True); (OUT / "failure_recovery" / "summary.json").write_text(json.dumps(fr, indent=1))
summary.append("## Failure recovery\n```json\n" + json.dumps(fr, indent=1) + "\n```\n")
(OUT / "SUMMARY.md").write_text("\n".join(summary))
print("\n".join(summary))
