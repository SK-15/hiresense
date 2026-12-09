import json, pathlib, sys, asyncio, os
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
import pytest
from fastapi.testclient import TestClient
from hiresense.api import create_app
from hiresense.agent import build_agent

B = {b["id"]: b["text"] for b in json.loads((ROOT / "data/briefs.json").read_text())}

@pytest.fixture()
def client():
    with TestClient(create_app(build_agent())) as c:
        yield c

def start(c, brief="B1_clear", **kw):
    r = c.post("/sessions", json={"brief": B[brief], **kw}); assert r.status_code == 201; return r.json()

def test_full_http_flow_start_inspect_approve_results_traces(client):
    s = start(client); sid = s["session_id"]
    assert s["status"] == "awaiting_plan_approval"
    assert client.get(f"/sessions/{sid}").json()["pending"]["type"] == "plan_approval"
    assert client.post(f"/sessions/{sid}/plan", json={"approved": True}).json()["status"] == "awaiting_review"
    assert client.get(f"/sessions/{sid}/result").json()["saved"] == []        # nothing saved before approval
    r = client.post(f"/sessions/{sid}/approve", json={}).json(); assert r["status"] == "saved"
    res = client.get(f"/sessions/{sid}/result").json()
    assert len(res["saved"]) == 1 and res["saved"][0]["shortlist"]
    tr = client.get(f"/sessions/{sid}/traces").json()
    assert tr["count"] > 5 and tr["totals"]["ms"] > 0

def test_clarify_endpoint_for_vague_brief(client):
    s = start(client, "B2_vague"); sid = s["session_id"]
    assert s["status"] == "awaiting_clarification"
    r = client.post(f"/sessions/{sid}/clarify", json={"answers": ["Java or Python, at least 3 years, Bengaluru"]}).json()
    assert r["status"] == "awaiting_plan_approval"

def test_wrong_state_is_409_and_unknown_is_404(client):
    sid = start(client)["session_id"]
    assert client.post(f"/sessions/{sid}/approve", json={}).status_code == 409      # cannot approve before a shortlist exists
    assert client.post(f"/sessions/{sid}/clarify", json={"skip": True}).status_code == 409
    assert client.get("/sessions/nope").status_code == 404
    assert client.get("/sessions/nope/result").status_code == 404

def test_validation_rejects_bad_input(client):
    assert client.post("/sessions", json={"brief": "x"}).status_code == 422
    sid = start(client)["session_id"]
    client.post(f"/sessions/{sid}/plan", json={"approved": True})
    assert client.post(f"/sessions/{sid}/refine", json={"feedback": {"prefer": {"dimension": "salary", "delta": 5}}}).status_code == 422
    assert client.post(f"/sessions/{sid}/refine", json={"feedback": {"prefer": {"dimension": "domain", "delta": 500}}}).status_code == 422

def test_idempotent_start_and_request_id(client):
    a = start(client, idempotency_key="k"); b = start(client, idempotency_key="k")
    assert a["session_id"] == b["session_id"] and b["duplicate"]
    sid = a["session_id"]
    r1 = client.post(f"/sessions/{sid}/plan", json={"approved": True, "request_id": "x"}).json()
    r2 = client.post(f"/sessions/{sid}/plan", json={"approved": True, "request_id": "x"})
    assert r2.status_code in (200, 409)       # replay is either served from cache or rejected as out-of-state; never re-run
    assert client.get(f"/sessions/{sid}").json()["steps"] == r1["steps"]

def test_refine_changes_results_and_reject_flow(client):
    sid = start(client)["session_id"]; client.post(f"/sessions/{sid}/plan", json={"approved": True})
    top = client.get(f"/sessions/{sid}/result").json()["shortlist"][0]["id"]
    client.post(f"/sessions/{sid}/refine", json={"feedback": {"reject": [{"id": top, "reason": "weak_impact"}]}})
    assert top not in [e["id"] for e in client.get(f"/sessions/{sid}/result").json()["shortlist"]]
    assert client.post(f"/sessions/{sid}/reject", json={}).json()["status"] == "rejected"
    assert client.get(f"/sessions/{sid}/result").json()["saved"] == []

def test_requirement_change_needs_its_own_approval(client):
    sid = start(client, "B4_hard")["session_id"]; client.post(f"/sessions/{sid}/plan", json={"approved": True})
    r = client.post(f"/sessions/{sid}/refine", json={"adopt_scenario": "B_relaxed"}).json()
    assert r["status"] == "awaiting_requirement_change"
    assert client.post(f"/sessions/{sid}/approve", json={}).status_code == 409     # cannot skip the gate
    assert client.post(f"/sessions/{sid}/requirement-change", json={"approved": True}).json()["status"] == "awaiting_review"

# ---------------- MCP ----------------
def _run(coro): return asyncio.run(coro)

def test_mcp_server_tools_and_approval_gate(tmp_path):
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client, StdioServerParameters
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HS_DB": str(tmp_path / "m.db")}
    params = StdioServerParameters(command=sys.executable, args=["-m", "hiresense.mcp_server"], env=env)
    async def go():
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                names = {t.name for t in (await s.list_tools()).tools}
                hits = await s.call_tool("search_profiles", {"skills": ["kafka"], "k": 3})
                p = await s.call_tool("read_profile", {"profile_id": "P0251"})
                bad = await s.call_tool("save_shortlist", {"session_id": "x", "shortlist": [{"id": "P0251"}]})
                forged = await s.call_tool("save_shortlist", {"session_id": "x", "shortlist": [{"id": "P0251"}], "approval_token": "zzz"})
                return names, hits, p, bad, forged
    names, hits, p, bad, forged = _run(go())
    assert {"search_profiles", "read_profile", "save_shortlist"} <= names
    assert not hits.isError and not p.isError and bad.isError and forged.isError

def test_agent_runs_end_to_end_over_mcp_and_saves_via_mcp(tmp_path):
    a = build_agent(db_path=str(tmp_path / "e2e.db"), tools_mode="mcp")
    try:
        s = a.start(B["B1_clear"]); sid = s["session_id"]
        a.resume(sid, {"approved": True})
        assert a.resume(sid, {"action": "approve"})["status"] == "saved"
        assert len(a.tools.saved_shortlists(sid)) == 1           # read back through the MCP server
    finally:
        a.tools.close()


# ---------------- UI support endpoints ----------------
def test_ui_is_served_and_root_redirects(client):
    assert client.get("/ui/").status_code == 200 and "HireSense" in client.get("/ui/").text
    r = client.get("/", follow_redirects=False); assert r.status_code in (302, 307) and r.headers["location"] == "/ui/"
    assert client.get("/ui/app.js").status_code == 200

def test_graph_endpoint_matches_compiled_graph(client):
    g = client.get("/graph").json()
    ids = {n["id"] for n in g["nodes"]}
    assert {"parse", "plan_approval", "search", "assess", "strategy", "finalize", "review", "save"} <= ids
    gates = {n["id"] for n in g["nodes"] if n["gate"]}
    assert gates == {"clarify", "plan_approval", "review", "requirement_change"}
    assert {"from": "review", "to": "save", "conditional": True} in g["edges"]

def test_content_endpoint_is_an_allowlist(client):
    assert client.get("/content/decisions").json()["markdown"].startswith("# Decisions")
    assert client.get("/content/..%2F..%2Fetc%2Fpasswd").status_code == 404
    assert client.get("/content/not_a_doc").status_code == 404

def test_briefs_and_eval_endpoints(client):
    assert [b["kind"] for b in client.get("/briefs").json()] == ["clear", "vague", "complex", "hard_to_fill", "transferable"]
    e = client.get("/eval").json()
    assert {"quality", "stress", "cost", "latency", "meta"} <= set(e)
    assert client.get("/eval/status").json()["running"] in (True, False)

def test_health_reports_mode(client):
    h = client.get("/healthz").json()
    assert h["ok"] and h["llm"] is False


def test_data_endpoint_serves_allowlisted_datasets_only():
    from fastapi.testclient import TestClient
    c = TestClient(create_app(build_agent()))
    assert len(c.get("/data/profiles").json()) == 285
    assert len(c.get("/data/briefs").json()) == 5
    assert c.get("/data/../../etc/passwd").status_code == 404
    assert c.get("/data/secrets").status_code == 404
