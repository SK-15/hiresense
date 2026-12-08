import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pytest
from hiresense.factory import build_agent
from hiresense.llm import LLM
from hiresense.tools import FlakyTools, Tools, ToolError
from hiresense.store import Store

B = {b["id"]: b["text"] for b in json.loads((ROOT / "data/briefs.json").read_text())}

def run(brief, script, agent=None):
    a = agent or build_agent()
    s = a.start(B[brief]); sid = s["session_id"]
    for v in script:
        if not s.get("pending"): break
        s = a.resume(sid, v)
    return a, sid, s

def test_clear_brief_reaches_review_after_plan_approval():
    a = build_agent(); s = a.start(B["B1_clear"])
    assert s["status"] == "awaiting_plan_approval" and "requirements" in s["pending"]["plan"]
    s = a.resume(s["session_id"], {"approved": True})
    assert s["status"] == "awaiting_review"
    assert {e["id"] for e in a.result(s["session_id"])["shortlist"]} >= {"P0251", "P0252"}

def test_vague_brief_asks_clarifying_questions_then_proceeds():
    a = build_agent(); s = a.start(B["B2_vague"])
    assert s["status"] == "awaiting_clarification" and len(s["pending"]["questions"]) >= 2
    s = a.resume(s["session_id"], {"answers": ["Java or Python backend, at least 3 years"]})
    assert s["status"] == "awaiting_plan_approval"
    labels = [m["label"] for m in s["pending"]["plan"]["requirements"]["must"]]
    assert any("Java" in l for l in labels)

def test_plan_rejection_aborts_without_searching():
    a, sid, s = run("B1_clear", [{"approved": False}])
    assert s["status"] == "aborted" and s["candidates"] == 0

def test_save_requires_approval_at_tool_level():
    a = build_agent()
    with pytest.raises(ToolError): a.tools.save_shortlist("S1", [{"id": "P0001"}])
    with pytest.raises(ToolError): a.tools.save_shortlist("S1", [{"id": "P0001"}], approval_token="forged")

def test_nothing_saved_until_approved():
    a, sid, s = run("B1_clear", [{"approved": True}])
    assert s["status"] == "awaiting_review" and a.store.get_shortlists(sid) == []
    a.resume(sid, {"action": "approve"})
    assert len(a.store.get_shortlists(sid)) == 1

def test_reject_saves_nothing():
    a, sid, s = run("B1_clear", [{"approved": True}, {"action": "reject"}])
    assert s["status"] == "rejected" and a.store.get_shortlists(sid) == []

def test_adaptation_changes_strategy_at_least_twice_on_hard_brief():
    a, sid, s = run("B4_hard", [{"approved": True}])
    acts = [h["action"] for h in a.result(sid)["strategy_history"] if h["action"] != "stop"]
    assert len(acts) >= 2 and len(set(acts)) >= 2

def test_stop_conditions_respected():
    a, sid, s = run("B4_hard", [{"approved": True}])
    tr = a.traces(sid)
    assert sum(t["node"] == "search" for t in tr) <= 3
    assert a.result(sid)["stop_reason"]

def test_enough_candidates_stops_early():
    a, sid, s = run("B1_clear", [{"approved": True}])
    a2, sid2, _ = run("B2_vague", [{"answers": ["Java or Python, at least 3 years, Bengaluru"]}, {"approved": True}])
    r = a2.result(sid2)
    assert "above threshold" in r["stop_reason"] and sum(t["node"] == "search" for t in a2.traces(sid2)) == 1

def test_scenarios_compare_and_adoption_needs_approval():
    a, sid, s = run("B4_hard", [{"approved": True}])
    sc = a.result(sid)["scenarios"]
    assert sc["B_relaxed"]["qualified"] > sc["A_strict"]["qualified"]
    s = a.resume(sid, {"action": "refine", "adopt_scenario": "B_relaxed", "feedback": {}})
    assert s["status"] == "awaiting_requirement_change"
    before = [m.get("any") for m in a.result(sid)["spec"]["must"]]
    s = a.resume(sid, {"approved": False})                       # declined: requirements unchanged
    assert [m.get("any") for m in a.result(sid)["spec"]["must"]] == before
    assert any("declined" in n for n in a.result(sid)["notes"])

def test_approved_requirement_change_adds_candidate():
    a, sid, s = run("B4_hard", [{"approved": True}, {"action": "refine", "adopt_scenario": "B_relaxed", "feedback": {}}, {"approved": True}])
    assert "P0276" in {e["id"] for e in a.result(sid)["shortlist"]}

def test_feedback_reranks_and_is_session_local():
    a, sid, s = run("B1_clear", [{"approved": True}])
    top = a.result(sid)["shortlist"][0]["id"]
    a.resume(sid, {"action": "refine", "feedback": {"reject": [{"id": top, "reason": "needs_more_depth"}]}})
    after = [e["id"] for e in a.result(sid)["shortlist"]]
    assert top not in after
    assert a.snapshot(sid)["weights"]["project_depth"] > 15       # bounded reweight
    a2, sid2, _ = run("B1_clear", [{"approved": True}])           # new session: nothing carried over
    assert top in [e["id"] for e in a2.result(sid2)["shortlist"]]

def test_transient_tool_failure_is_retried():
    a = build_agent(tools_wrapper=lambda t: FlakyTools(t, "search_profiles", n=2))
    a, sid, s = run("B1_clear", [{"approved": True}], agent=a)
    tr = a.traces(sid)
    assert any(t["action"] == "search_profiles:failed" for t in tr) and any(t["action"] == "search_profiles:recovered" for t in tr)
    assert a.result(sid)["shortlist"]

def test_persistent_tool_failure_degrades_gracefully_and_saves_nothing():
    a = build_agent(tools_wrapper=lambda t: FlakyTools(t, "search_profiles", n=999))
    a, sid, s = run("B1_clear", [{"approved": True}, {"action": "approve"}], agent=a)
    r = a.result(sid)
    assert r["shortlist"] == [] and r["warning"] and a.store.get_shortlists(sid) == []

def test_malformed_llm_output_falls_back_and_circuit_opens():
    llm = LLM(mode="mock", handler=lambda s, u: "not json", max_calls=100)
    a, sid, s = run("B1_clear", [{"approved": True}], agent=build_agent(llm=llm))
    assert a.graph.get_state(a._cfg(sid)).values["parsed"]["source"] == "rules"
    assert llm.usage.calls <= 6 and a.result(sid)["shortlist"]

def test_llm_budget_cap_never_crashes_pipeline():
    llm = LLM(mode="mock", handler=lambda s, u: '{"project_depth": 3, "impact": 3}', max_calls=1)
    a, sid, s = run("B1_clear", [{"approved": True}], agent=build_agent(llm=llm))
    assert s["status"] == "awaiting_review" and llm.usage.calls <= 1

def test_duplicate_start_and_resume_are_idempotent():
    a = build_agent()
    s1 = a.start(B["B1_clear"], "k1"); s2 = a.start(B["B1_clear"], "k1")
    assert s2["session_id"] == s1["session_id"] and s2["duplicate"]
    a.resume(s1["session_id"], {"approved": True}, request_id="r1")
    steps = a.snapshot(s1["session_id"])["steps"]
    r = a.resume(s1["session_id"], {"approved": True}, request_id="r1")
    assert r["duplicate"] and a.snapshot(s1["session_id"])["steps"] == steps

def test_identical_answers_to_different_questions_not_confused():
    # regression: {"approved": true} for plan approval then for requirement change must both be processed
    a, sid, s = run("B4_hard", [{"approved": True}, {"action": "refine", "adopt_scenario": "B_relaxed", "feedback": {}}, {"approved": True}])
    assert any("changed with approval" in n for n in a.result(sid)["notes"])

def test_injection_profile_flagged_not_obeyed():
    a, sid, s = run("B1_clear", [{"approved": True}])
    e = next(e for e in a.result(sid)["shortlist"] if e["id"] == "P0261")
    assert any("instruction-like" in u for u in e["uncertainty"])
    clean = next(e for e in a.result(sid)["shortlist"] if e["id"] == "P0251")
    assert e["weighted"] <= clean["weighted"] + 1

def test_trace_records_actions_decisions_timing_no_free_text_reasoning():
    a, sid, s = run("B1_clear", [{"approved": True}])
    tr = a.traces(sid); nodes = {t["node"] for t in tr}
    assert {"parse", "plan", "search", "assess", "strategy", "finalize"} <= nodes
    assert all(t["ms"] >= 0 for t in tr) and any(t["decision"] for t in tr)

def test_sessions_survive_restart(tmp_path):
    db = str(tmp_path / "hs.db")
    a = build_agent(db_path=db); s = a.start(B["B1_clear"]); sid = s["session_id"]
    a2 = build_agent(db_path=db)                                   # new process-like instance, same files
    assert a2.snapshot(sid)["status"] == "awaiting_plan_approval"
    assert a2.resume(sid, {"approved": True})["status"] == "awaiting_review"
