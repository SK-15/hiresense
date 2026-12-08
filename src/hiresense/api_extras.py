"""Read-only endpoints that feed the web UI: sample briefs, the agent graph, documentation, evaluation results.

Nothing here touches sessions. The one action, re-running the evaluation, starts a fixed local script (no user input).
"""
from __future__ import annotations
import json, pathlib, subprocess, sys, threading, time

from fastapi import APIRouter, HTTPException, Request

ROOT = pathlib.Path(__file__).resolve().parents[2]
DOCS = {  # allowlist: name -> file (user input never becomes a path)
    "decisions": "docs/decisions.md", "engineering_note": "docs/engineering_note.md", "eval_report": "docs/eval_report.md",
    "failures": "docs/failures.md", "rubric": "docs/rubric.md", "scoring_calibration": "docs/scoring_calibration.md",
    "readme": "README.md", "plan": "PLAN.md",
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
