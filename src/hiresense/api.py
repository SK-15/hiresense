"""HTTP API. Run:  PYTHONPATH=src uvicorn hiresense.api:app   (docs at /docs)

  POST /sessions                         start a session from a brief (idempotent via idempotency_key)
  GET  /sessions/{id}                    inspect: status, pending question, budget used
  POST /sessions/{id}/clarify            answer clarifying questions (or skip)
  POST /sessions/{id}/plan               approve / reject the plan (optionally edit requirements)
  POST /sessions/{id}/refine             send recruiter feedback (re-ranks; optionally propose a requirement change)
  POST /sessions/{id}/requirement-change approve / decline a MANDATORY requirement change
  POST /sessions/{id}/approve            approve the shortlist (the only path that can lead to saving)
  POST /sessions/{id}/reject             reject the shortlist
  GET  /sessions/{id}/result             shortlist, provisional, excluded, scenarios, strategy history
  GET  /sessions/{id}/traces             action / input / output / decision / tokens / cost / timing log
Web UI: /ui/  (served from src/hiresense/ui). Read-only helpers for it: /briefs /graph /content/{name} /eval /eval/run /eval/status.
Every action takes an optional request_id: a repeated request_id returns the first response without re-running anything.
"""
from __future__ import annotations
import json, subprocess, sys, threading, time
from fastapi import APIRouter

import os
from contextlib import asynccontextmanager
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
import pathlib
from pydantic import BaseModel, Field, field_validator

DIMS = ("experience", "skills", "education", "progression", "domain", "project_depth", "impact")


class StartIn(BaseModel):
    brief: str = Field(min_length=10, max_length=4000)
    idempotency_key: str | None = Field(default=None, max_length=128)


class ClarifyIn(BaseModel):
    answers: list[str] = Field(default_factory=list, max_length=10)
    skip: bool = False
    request_id: str | None = None


class SpecEdit(BaseModel):
    must: list[dict] | None = None
    preferred: list[str] | None = None


class PlanIn(BaseModel):
    approved: bool
    spec_edit: SpecEdit | None = None
    request_id: str | None = None


class Reject(BaseModel):
    id: str
    reason: Literal["wrong_domain", "needs_more_depth", "weak_impact", "not_a_fit"] = "not_a_fit"


class Prefer(BaseModel):
    dimension: str
    delta: float = Field(default=5, ge=-20, le=20)

    @field_validator("dimension")
    @classmethod
    def _dim(cls, v):
        if v not in DIMS: raise ValueError(f"dimension must be one of {DIMS}")
        return v


class Feedback(BaseModel):
    reject: list[Reject] = Field(default_factory=list, max_length=20)
    like: list[str] = Field(default_factory=list, max_length=20)
    prefer: Prefer | None = None
    change_must_have: dict | None = None


class RefineIn(BaseModel):
    feedback: Feedback = Field(default_factory=Feedback)
    adopt_scenario: Literal["B_relaxed"] | None = None
    request_id: str | None = None


class ApprovalIn(BaseModel):
    approved: bool = True
    request_id: str | None = None


class ActionIn(BaseModel):
    request_id: str | None = None


def _expect(agent, sid, kind):
    snap = agent.snapshot(sid)
    if snap["status"] == "unknown":
        raise HTTPException(404, f"unknown session {sid}")
    if not snap.get("pending") or snap["pending"]["type"] != kind:
        raise HTTPException(409, {"error": f"session is not waiting for '{kind}'", "status": snap["status"],
                                  "pending": (snap.get("pending") or {}).get("type")})
    return snap


def create_app(agent=None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        if agent is None:
            from .agent import build_agent
            from .llm import LLM
            live = os.getenv("LLM_MODE") == "live" and os.getenv("LLM_API_KEY")
            app.state.agent = build_agent(db_path=os.getenv("HS_DB", "hiresense.db"), llm=LLM(mode="live") if live else None,
                                          tools_mode=os.getenv("HS_TOOLS", "local"))
        else:
            app.state.agent = agent
        yield

    app = FastAPI(title="HireSense agentic shortlist service", lifespan=lifespan)
    app.include_router(router)
    app.mount("/ui", StaticFiles(directory=pathlib.Path(__file__).parent / "ui", html=True), name="ui")
    A = lambda r: r.app.state.agent

    @app.get("/", include_in_schema=False)
    def home(): return RedirectResponse("/ui/")

    @app.get("/healthz")
    def healthz(request: Request):
        agent = request.app.state.agent
        return {"ok": True, "llm": agent.llm is not None, "tools": type(agent.tools).__name__}

    @app.post("/sessions", status_code=201)
    def start(body: StartIn, request: Request):
        return A(request).start(body.brief, body.idempotency_key)

    @app.get("/sessions/{sid}")
    def inspect(sid: str, request: Request):
        snap = A(request).snapshot(sid)
        if snap["status"] == "unknown": raise HTTPException(404, f"unknown session {sid}")
        return snap

    @app.post("/sessions/{sid}/clarify")
    def clarify(sid: str, body: ClarifyIn, request: Request):
        _expect(A(request), sid, "clarify")
        return A(request).resume(sid, {"answers": [] if body.skip else body.answers}, body.request_id)

    @app.post("/sessions/{sid}/plan")
    def plan(sid: str, body: PlanIn, request: Request):
        _expect(A(request), sid, "plan_approval")
        v = {"approved": body.approved}
        if body.spec_edit: v["spec_edit"] = body.spec_edit.model_dump(exclude_none=True)
        return A(request).resume(sid, v, body.request_id)

    @app.post("/sessions/{sid}/refine")
    def refine(sid: str, body: RefineIn, request: Request):
        _expect(A(request), sid, "review")
        v = {"action": "refine", "feedback": body.feedback.model_dump(exclude_none=True)}
        if body.adopt_scenario: v["adopt_scenario"] = body.adopt_scenario
        return A(request).resume(sid, v, body.request_id)

    @app.post("/sessions/{sid}/requirement-change")
    def requirement_change(sid: str, body: ApprovalIn, request: Request):
        _expect(A(request), sid, "requirement_change")
        return A(request).resume(sid, {"approved": body.approved}, body.request_id)

    @app.post("/sessions/{sid}/approve")
    def approve(sid: str, body: ActionIn, request: Request):
        _expect(A(request), sid, "review")
        return A(request).resume(sid, {"action": "approve"}, body.request_id)

    @app.post("/sessions/{sid}/reject")
    def reject(sid: str, body: ActionIn, request: Request):
        _expect(A(request), sid, "review")
        return A(request).resume(sid, {"action": "reject"}, body.request_id)

    @app.get("/sessions/{sid}/result")
    def result(sid: str, request: Request):
        if A(request).snapshot(sid)["status"] == "unknown": raise HTTPException(404, f"unknown session {sid}")
        r = A(request).result(sid)
        r["saved"] = A(request).store.get_shortlists(sid)
        return r

    @app.get("/sessions/{sid}/traces")
    def traces(sid: str, request: Request):
        if A(request).snapshot(sid)["status"] == "unknown": raise HTTPException(404, f"unknown session {sid}")
        tr = A(request).traces(sid)
        return {"session_id": sid, "count": len(tr),
                "totals": {"tokens_in": sum(t["tokens_in"] or 0 for t in tr), "tokens_out": sum(t["tokens_out"] or 0 for t in tr),
                           "cost": round(sum(t["cost"] or 0 for t in tr), 6), "ms": round(sum(t["ms"] or 0 for t in tr), 1)},
                "traces": tr}

    return app




# ======================================================================
# Read-only endpoints that feed the web UI
# ======================================================================
# Read-only endpoints that feed the web UI: sample briefs, the agent graph, documentation, evaluation results.

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = {  # allowlist: name -> file (user input never becomes a path)
    "decisions": "docs/decisions.md", "engineering_note": "docs/engineering_note.md", "eval_report": "docs/eval_report.md",
    "appendix": "docs/appendix.md", "talking_points": "docs/talking_points.md", "solution": "docs/SOLUTION_EXPLAINED.md",
    "readme": "README.md",
}
router = APIRouter()
_eval_state = {"running": False, "started": None, "finished": None, "ok": None, "log": ""}


@router.get("/briefs")
def briefs():
    """The five sample briefs, with their kind (clear, vague, complex, hard_to_fill, transferable)."""
    return json.loads((ROOT / "data/briefs.json").read_text())


@router.get("/graph")
def graph(request: Request):
    """Nodes and edges of the compiled LangGraph, straight from the graph object so the picture cannot drift from the code."""
    g = request.app.state.agent.graph.get_graph()
    human_gates = {"clarify", "plan_approval", "review", "requirement_change"}
    return {"nodes": [{"id": n, "gate": n in human_gates} for n in g.nodes],
            "edges": [{"from": e.source, "to": e.target, "conditional": bool(e.conditional)} for e in g.edges]}


@router.get("/content/{name}")
def content(name: str):
    if name not in DOCS:
        raise HTTPException(404, f"unknown document {name}")
    path = ROOT / DOCS[name]
    return {"name": name, "markdown": path.read_text() if path.exists() else "(not found)"}


@router.get("/eval")
def eval_results():
    path = ROOT / "outputs/eval.json"
    if not path.exists():
        raise HTTPException(404, "no evaluation results yet; run the evaluation first")
    return json.loads(path.read_text())


DATA = {  # allowlist: name -> file under data/ (user input never becomes a path)
    "profiles": "profiles.json", "briefs": "briefs.json", "specs": "brief_specs.json",
    "labels": "labels/labels.json", "stress": "stress_cases.json", "meta": "generation_meta.json",
}


@router.get("/data/{name}")
def data_file(name: str):
    """Read-only view of the datasets we created, for the Data tab."""
    if name not in DATA:
        raise HTTPException(404, f"unknown dataset {name}")
    return json.loads((ROOT / "data" / DATA[name]).read_text())


@router.get("/nli")
def nli_results():
    """Result of scripts/nli_eval.py: does the NLI feature help? (404 until `make nli` has been run)"""
    path = ROOT / "outputs/nli_eval.json"
    if not path.exists():
        raise HTTPException(404, "run `make nli` first")
    return json.loads(path.read_text())


def _run_eval():
    _eval_state.update(running=True, started=time.time(), finished=None, ok=None, log="")
    try:
        proc = subprocess.run([sys.executable, str(ROOT / "scripts/evaluate.py"), "--runs", "3"], cwd=ROOT, capture_output=True, text=True, timeout=900,
                              env={**__import__("os").environ, "PYTHONPATH": str(ROOT / "src")})
        _eval_state.update(ok=proc.returncode == 0, log=(proc.stdout + proc.stderr)[-1500:])
    except Exception as e:  # timeout etc.
        _eval_state.update(ok=False, log=str(e))
    finally:
        _eval_state.update(running=False, finished=time.time())


@router.post("/eval/run", status_code=202)
def eval_run():
    if _eval_state["running"]:
        raise HTTPException(409, "evaluation already running")
    threading.Thread(target=_run_eval, daemon=True).start()
    return {"started": True}


@router.get("/eval/status")
def eval_status():
    return _eval_state


app = create_app()
