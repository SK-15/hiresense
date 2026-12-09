"""LangGraph agent: parse -> [clarify] -> plan -> [approve plan] -> (search -> assess -> strategy)* -> finalize
-> [review: approve / reject / refine] -> save.

Human gates (LangGraph interrupts, state checkpointed in SQLite so sessions survive restarts):
  clarify, plan_approval, review, requirement_change.   Saving requires an approved review; any change to a
  must-have requires an approved requirement_change.
Nodes that interrupt do nothing else first, so re-execution on resume has no duplicate side effects.
"""
from __future__ import annotations
import os, pathlib
from .retrieval import Retriever
from .store import Store
from .tools import Tools
from . import classifier as C

import copy, hashlib, json, sqlite3, threading, time, uuid
from typing import TypedDict, Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.errors import GraphInterrupt
from langgraph.graph import StateGraph, START, END
from langgraph.types import interrupt, Command

from . import scoring, strategy as strat
from .brief import parse_brief
from .classifier import Assessor
from .scoring import build_shortlist, DEFAULT_THRESHOLD
from .llm import BudgetExceeded
from .tools import ToolError

CFG = {"top_n": 5, "max_loops": 3, "max_steps": 60, "threshold": DEFAULT_THRESHOLD, "min_qualified": 3,
       "max_review_rounds": 3, "k": 30, "tool_retries": 2}


class State(TypedDict, total=False):
    sid: str
    brief: str
    answers: list
    clarified: bool
    plan_approved: bool
    parsed: dict
    spec: dict
    weights: dict
    questions: list
    params: dict
    tried: list
    loop: int
    steps: int
    candidates: list
    n_new: int
    obs: dict
    history: list
    route: str
    stop_reason: str
    known_failures: list
    pinned: list
    review_round: int
    review: dict
    pending_change: dict
    result: dict
    status: str
    notes: list


def _brief_summary(d, n=300):
    s = json.dumps(d, default=str)
    return s if len(s) <= n else s[:n] + "..."


class Agent:
    def __init__(self, retriever, store, tools, assessor: Assessor, asof: str, llm=None, cfg=None, checkpoint_path=None):
        self.R, self.store, self.tools, self.assessor, self.asof, self.llm = retriever, store, tools, assessor, asof, llm
        self.cfg = {**CFG, **(cfg or {})}
        self.lock = threading.RLock()
        self._sid = None
        if llm is not None:
            llm.on_call = lambda d: self.store.trace(self._sid, "llm", d["purpose"], out={"ok": d["ok"], "attempt": d["attempt"]},
                                                     tokens_in=d["tokens_in"], tokens_out=d["tokens_out"], cost=d["cost"], ms=d["ms"])
        ck = sqlite3.connect(checkpoint_path or (store.path + ".ckpt"), check_same_thread=False)
        self.graph = self._build().compile(checkpointer=SqliteSaver(ck))

    # ------------------------------------------------------------------ plumbing
    def _traced(self, name, fn):
        def run(state: State):
            sid = state["sid"]; self._sid = sid; t = time.perf_counter()
            try:
                out = fn(state) or {}
            except GraphInterrupt:
                self.store.trace(sid, name, "interrupt:awaiting_human", ms=(time.perf_counter() - t) * 1000)
                raise
            decision = out.pop("_decision", None); action = out.pop("_action", name)
            out["steps"] = state.get("steps", 0) + 1
            self.store.trace(sid, name, action, inp={"loop": state.get("loop", 0), "n_candidates": len(state.get("candidates", []))},
                             out={k: _brief_summary(v, 160) for k, v in out.items() if k in ("route", "status", "n_new", "stop_reason", "obs", "params")},
                             decision=decision, ms=(time.perf_counter() - t) * 1000)
            return out
        return run

    def _call(self, sid, name, **kw):
        """Tool call with retry + failure trace. Raises ToolError after retries."""
        last = None
        for attempt in range(self.cfg["tool_retries"] + 1):
            t = time.perf_counter()
            try:
                out = getattr(self.tools, name)(**kw)
                if attempt: self.store.trace(sid, "tool", f"{name}:recovered", out={"attempts": attempt + 1}, ms=(time.perf_counter() - t) * 1000)
                return out
            except Exception as e:
                last = e
                self.store.trace(sid, "tool", f"{name}:failed", inp={k: _brief_summary(v, 80) for k, v in kw.items()}, out={"error": str(e), "attempt": attempt + 1})
                time.sleep(0.02 * (attempt + 1))
        raise ToolError(f"{name} failed after retries: {last}")

    def _text(self, s): return (s["brief"] + " " + " ".join(s.get("answers", []))).strip()

    # ------------------------------------------------------------------ nodes
    def n_parse(self, s):
        text = self._text(s)
        parsed = parse_brief(text, self.llm)
        spec = s["spec"] if s.get("plan_approved") else parsed["spec"]
        qs = [] if s.get("clarified") else parsed["questions"]
        return {"parsed": parsed, "spec": spec, "questions": qs, "weights": s.get("weights") if s.get("plan_approved") else scoring.weights_for(spec, text),
                "known_failures": s.get("known_failures", []), "pinned": s.get("pinned", []), "notes": s.get("notes", []),
                "_decision": {"source": parsed["source"], "n_must": len(spec["must"]), "questions": len(qs)}}

    def n_clarify(self, s):
        val = interrupt({"type": "clarify", "questions": s["questions"], "unknowns": s["parsed"]["unknowns"]})
        ans = val.get("answers", []) if isinstance(val, dict) else []
        return {"answers": s.get("answers", []) + [a for a in ans if a], "clarified": True, "_decision": {"answers": len(ans), "skipped": not ans}}

    def n_plan(self, s):
        params = strat.initial_params(s["spec"], self.cfg["k"])
        plan = {"requirements": s["spec"], "inferred": s["parsed"]["inferred"], "assumptions": s["parsed"]["assumptions"],
                "unknowns": s["parsed"]["unknowns"], "weights": s["weights"], "first_search": {k: params[k] for k in ("mode", "skills", "filters", "k")},
                "strategy_menu": list(strat.ACTIONS), "stop_conditions": {"max_loops": self.cfg["max_loops"], "enough": f">= {self.cfg['top_n']} candidates above {self.cfg['threshold']:.0%}",
                                                                          "max_steps": self.cfg["max_steps"]}}
        return {"params": params, "tried": [], "loop": 0, "candidates": [], "history": [], "result": {"plan": plan}, "_decision": {"plan_ready": True}}

    def n_plan_approval(self, s):
        val = interrupt({"type": "plan_approval", "plan": s["result"]["plan"]})
        if not val.get("approved", False):
            return {"status": "aborted", "route": "end"}
        out = {"plan_approved": True, "route": "search", "_decision": {"approved": True}}
        edit = val.get("spec_edit")
        if edit:  # human-originated edit of requirements (this IS the approval of the requirements)
            spec = copy.deepcopy(s["spec"])
            spec["must"] = edit.get("must", spec["must"]); spec["preferred"] = edit.get("preferred", spec["preferred"])
            out["spec"] = spec; out["params"] = strat.initial_params(spec, self.cfg["k"]); out["_decision"]["edited"] = True
            out["weights"] = scoring.weights_for(spec, self._text(s))
        return out

    def n_search(self, s):
        sid, p, kf = s["sid"], s["params"], s.get("known_failures", [])
        found, notes = [], list(s.get("notes", []))
        try:
            if p["mode"] == "combined":
                hits = self._call(sid, "search_profiles", skills=p["skills"], text=p["text"], expand=p["expand"], filters=p["filters"] or None, k=p["k"], exclude=kf)
                found = [h["id"] for h in hits]
            else:
                per = max(15, p["k"] // max(1, len(p["order"])))
                for any_list in p["order"]:
                    hits = self._call(sid, "search_profiles", skills=any_list, expand=p["expand"], filters=p["filters"] or None, k=per, exclude=kf)
                    found += [h["id"] for h in hits]
        except ToolError as e:
            notes.append(f"search tool unavailable in loop {s.get('loop', 0) + 1}: continuing with candidates found so far")
        prev = s.get("candidates", [])
        merged = list(dict.fromkeys(prev + found))
        n_new = len(merged) - len(prev)
        return {"candidates": merged, "n_new": n_new, "loop": s.get("loop", 0) + 1, "notes": notes, "_action": f"search[{p['strategy']}]",
                "_decision": {"strategy": p["strategy"], "mode": p["mode"], "k": p["k"], "found": len(found), "new": n_new}}

    def _build_sl(self, s, llm=None, spec=None, pids=None):
        return build_shortlist(pids if pids is not None else s["candidates"], self.R, self.assessor, spec or s["spec"], self.asof, self._text(s),
                               top_n=self.cfg["top_n"], threshold=self.cfg["threshold"], llm=llm,
                               known_failures=frozenset(s.get("known_failures", [])), weights=s["weights"])

    def n_assess(self, s):
        out = self._build_sl(s)
        skills = [a for m in strat.skill_list(s["spec"]) for a in m["any"]]
        cov = self._call(s["sid"], "coverage", skills=skills) if skills else {}
        obs = {"loop": s["loop"], "n_candidates": len(s["candidates"]), "n_qualified": len(out["qualified"]), "n_provisional": len(out["provisional"]),
               "n_excluded": len(out["excluded"]), "n_above_threshold": out["n_above_threshold"], "new_candidates": s.get("n_new", 0),
               "n_skill_reqs": len(strat.skill_list(s["spec"])), "steps_left": self.cfg["max_steps"] - s.get("steps", 0) - 1,
               "top_score": out["shortlist"][0]["weighted"] if out["shortlist"] else 0, "coverage": cov}
        return {"obs": obs, "_decision": {k: v for k, v in obs.items() if k != "coverage"}}

    def n_strategy(self, s):
        obs, tried, hist = s["obs"], list(s.get("tried", [])), list(s.get("history", []))
        why = strat.stop_reason(obs, self.cfg)
        if why:
            hist.append({"loop": obs["loop"], "action": "stop", "reason": why, "by": "code", "observation": {k: v for k, v in obs.items() if k != "coverage"}})
            return {"route": "finalize", "stop_reason": why, "history": hist, "_action": "stop", "_decision": {"reason": why}}
        action, reason, by = strat.choose_action(obs, tried, self.llm)
        hist.append({"loop": obs["loop"], "action": action, "reason": reason, "by": by, "observation": {k: v for k, v in obs.items() if k != "coverage"}})
        if action == "stop":
            return {"route": "finalize", "stop_reason": reason, "history": hist, "_action": "stop", "_decision": {"reason": reason}}
        params = strat.apply_action(action, s["params"], s["spec"], obs["coverage"])
        return {"route": "search", "params": params, "tried": tried + [action], "history": hist, "_action": f"adapt:{action}", "_decision": {"action": action, "reason": reason, "by": by}}

    def _compact(self, e): return {k: e[k] for k in ("id", "name", "weighted", "rationale", "uncertainty") if k in e}

    def _scenarios(self, s, strict_out):
        """Strict-vs-relaxed comparison (logic in scenarios.py); tool failures simply mean no scenario is offered."""
        search = lambda **kw: self._call(s["sid"], "search_profiles", exclude=s.get("known_failures", []), **kw)
        try:
            return strat.compare(s["spec"], s["obs"]["coverage"], s["candidates"], strict_out, search,
                                     lambda spec, pids: self._build_sl(s, spec=spec, pids=pids))
        except ToolError:
            return None

    def n_finalize(self, s):
        try:
            out = self._build_sl(s, llm=self.llm)
        except BudgetExceeded:
            out = self._build_sl(s)
        sl = out["shortlist"]
        pins = [e for e in out["qualified"] if e["id"] in s.get("pinned", [])]
        if pins:
            rest = [e for e in out["qualified"] if e["id"] not in {p["id"] for p in pins}]
            sl = (pins + rest)[: self.cfg["top_n"]]
        scen = self._scenarios(s, out) if len(out["qualified"]) < self.cfg["min_qualified"] else None
        result = {"shortlist": sl, "provisional": out["provisional"][:10],
                  "excluded": [{"id": e["id"], "failed": e["failed"]} for e in out["excluded"][:15]], "n_excluded": len(out["excluded"]),
                  "scenarios": ({k: v for k, v in scen.items() if k != "relaxed_spec"} if scen else None), "_relaxed_spec": scen["relaxed_spec"] if scen else None,
                  "weights": out["weights"], "assessed": out["assessed"], "stop_reason": s.get("stop_reason"), "strategy_history": s.get("history", []),
                  "warning": (None if sl else "No qualified candidates in the shortlist." + (" The search tool was unavailable." if any("unavailable" in n for n in s.get("notes", [])) else "")),
                  "spec": s["spec"], "notes": s.get("notes", []), "plan": s["result"].get("plan"),
                  "llm_usage": ({"calls": self.llm.usage.calls, "tokens": self.llm.usage.tokens_in + self.llm.usage.tokens_out, "cost": round(self.llm.usage.cost, 6)} if self.llm else None)}
        return {"result": result, "status": "awaiting_review", "_decision": {"shortlist": [e["id"] for e in sl], "provisional": len(out["provisional"]), "scenarios": bool(scen)}}

    def n_review(self, s):
        r = s["result"]
        val = interrupt({"type": "review", "shortlist": [self._compact(e) for e in r["shortlist"]], "provisional": [self._compact(e) for e in r["provisional"][:5]],
                         "scenarios": r["scenarios"], "round": s.get("review_round", 0)})
        a = val.get("action")
        if a == "approve": route = "save"
        elif a == "reject": route = "end"
        elif a == "refine": route = "feedback"
        else: route = "review_again"
        return {"review": val, "route": route, "status": {"approve": "approved", "reject": "rejected"}.get(a, "awaiting_review"), "_decision": {"action": a}}

    def n_feedback(self, s):
        fb = s["review"].get("feedback", {}) or {}
        rr = s.get("review_round", 0) + 1
        w, kf, pin, notes = strat.apply_feedback(s["weights"], s.get("known_failures", []), s.get("pinned", []), fb)
        out = {"weights": w, "known_failures": sorted(kf), "pinned": pin, "review_round": rr, "notes": s.get("notes", []) + notes, "pending_change": None,
               "loop": 0, "tried": [], "params": strat.initial_params(s["spec"], self.cfg["k"]), "status": "refining", "route": "search"}
        if fb.get("change_must_have"):
            out["pending_change"] = {"kind": "edit_must_have", "edit": fb["change_must_have"]}
        elif s["review"].get("adopt_scenario") == "B_relaxed" and s["result"].get("_relaxed_spec"):
            out["pending_change"] = {"kind": "adopt_scenario", "spec": s["result"]["_relaxed_spec"], "summary": s["result"]["scenarios"]["B_relaxed"]["requirements_changed"]}
        if rr > self.cfg["max_review_rounds"]:
            out.update(route="end", status="max_review_rounds")
        elif out["pending_change"]:
            out["route"] = "requirement_change"
        return {**out, "_decision": {"feedback_applied": notes, "pending_change": bool(out["pending_change"])}}

    def n_requirement_change(self, s):
        ch = s["pending_change"]
        val = interrupt({"type": "requirement_change", "warning": "This changes a MANDATORY requirement and needs your explicit approval.", "change": ch})
        notes = list(s.get("notes", []))
        if not val.get("approved", False):
            notes.append("requirement change declined; requirements unchanged")
            return {"pending_change": None, "notes": notes, "route": "search", "_decision": {"approved": False}}
        spec = copy.deepcopy(s["spec"])
        if ch["kind"] == "adopt_scenario": spec = ch["spec"]
        else:
            e = ch["edit"]
            for m in spec["must"]:
                if m["id"] == e["id"]: m.update({k: v for k, v in e.items() if k != "id"})
        if ch["kind"] == "adopt_scenario":
            what = f"'{ch['summary']['must']}' now also accepts {', '.join(ch['summary']['added_adjacent'])}"
        else:
            what = f"'{ch['edit']['id']}' edited to " + ", ".join(f"{k}={v}" for k, v in ch["edit"].items() if k != "id")
        notes.append(f"requirement changed with approval: {what}")
        return {"spec": spec, "params": strat.initial_params(spec, self.cfg["k"]), "pending_change": None, "notes": notes, "route": "search",
                "_decision": {"approved": True}}

    def n_save(self, s):
        r = s["result"]
        if not r["shortlist"]:
            return {"status": "approved_nothing_to_save", "_decision": {"saved": False, "reason": "empty shortlist"}}
        # Reaching this node means a human chose "approve" at the review gate; only now is an approval token minted.
        h = hashlib.sha1(json.dumps([e["id"] for e in r["shortlist"]]).encode()).hexdigest()
        token = self.store.mint_approval(s["sid"], h)
        res = self._call(s["sid"], "save_shortlist", session_id=s["sid"], shortlist=r["shortlist"], approval_token=token)
        return {"status": "saved", "_decision": res}

    # ------------------------------------------------------------------ graph
    @staticmethod
    def _after_parse(s):
        if s.get("questions") and not s.get("clarified"):
            return "clarify"
        return "search" if s.get("plan_approved") else "plan"

    def _build(self):
        g = StateGraph(State)
        for name, fn in [("parse", self.n_parse), ("clarify", self.n_clarify), ("plan", self.n_plan), ("plan_approval", self.n_plan_approval),
                         ("search", self.n_search), ("assess", self.n_assess), ("strategy", self.n_strategy), ("finalize", self.n_finalize),
                         ("review", self.n_review), ("feedback", self.n_feedback), ("requirement_change", self.n_requirement_change), ("save", self.n_save)]:
            g.add_node(name, self._traced(name, fn))
        g.add_edge(START, "parse")
        # Conditional edges list their possible targets so the graph can be drawn (see /graph and the UI).
        g.add_conditional_edges("parse", self._after_parse, ["clarify", "plan", "search"])
        g.add_edge("clarify", "parse")
        g.add_edge("plan", "plan_approval")
        g.add_conditional_edges("plan_approval", lambda s: END if s.get("route") == "end" else "search", [END, "search"])
        g.add_edge("search", "assess")
        g.add_edge("assess", "strategy")
        g.add_conditional_edges("strategy", lambda s: "search" if s["route"] == "search" else "finalize", ["search", "finalize"])
        g.add_edge("finalize", "review")
        g.add_conditional_edges("review", lambda s: {"save": "save", "end": END, "feedback": "feedback"}.get(s["route"], "review"),
                                ["save", END, "feedback", "review"])
        g.add_conditional_edges("feedback", lambda s: {"end": END, "requirement_change": "requirement_change"}.get(s["route"], "search"),
                                [END, "requirement_change", "search"])
        g.add_edge("requirement_change", "search")
        g.add_edge("save", END)
        return g

    # ------------------------------------------------------------------ public API
    def _cfg(self, sid): return {"configurable": {"thread_id": sid}}

    def snapshot(self, sid) -> dict:
        snap = self.graph.get_state(self._cfg(sid))
        if not snap.values: return {"session_id": sid, "status": "unknown"}
        v = snap.values
        pending = None
        for t in snap.tasks:
            if t.interrupts: pending = t.interrupts[0].value; break
        status = {"clarify": "awaiting_clarification", "plan_approval": "awaiting_plan_approval", "review": "awaiting_review",
                  "requirement_change": "awaiting_requirement_change"}.get(pending["type"]) if pending else v.get("status", "running")
        return {"session_id": sid, "status": status, "pending": pending, "loop": v.get("loop", 0), "candidates": len(v.get("candidates", [])),
                "weights": v.get("weights"), "known_failures": v.get("known_failures", []), "notes": v.get("notes", []), "steps": v.get("steps", 0)}

    def start(self, brief: str, idempotency_key: str | None = None) -> dict:
        with self.lock:
            key = idempotency_key or hashlib.sha1(brief.encode()).hexdigest()
            existing = self.store.session_by_idem(key)
            if existing: return {**self.snapshot(existing), "duplicate": True}
            sid = "S" + uuid.uuid4().hex[:10]
            self.store.create_session(sid, key, brief)
            self._sid = sid
            self.graph.invoke({"sid": sid, "brief": brief, "answers": [], "steps": 0, "status": "running"}, self._cfg(sid))
            return self.snapshot(sid)

    def resume(self, sid: str, value: dict, request_id: str | None = None) -> dict:
        with self.lock:
            snap = self.snapshot(sid)
            # Derived key binds the payload to WHICH question is pending (type + step count), so an identical
            # answer to a later question (e.g. {"approved": true} twice) is not mistaken for a duplicate.
            pend = snap.get("pending") or {}
            rid = request_id or hashlib.sha1((sid + f"{pend.get('type')}:{snap.get('steps')}:" + json.dumps(value, sort_keys=True, default=str)).encode()).hexdigest()
            seen = self.store.seen_request(sid, rid)
            if seen is not None: return {**seen, "duplicate": True}
            if not snap.get("pending"):
                return {**snap, "error": f"session is {snap['status']}; nothing to resume"}
            self._sid = sid
            self.store.trace(sid, "human", f"resume:{snap['pending']['type']}", inp=value)
            self.graph.invoke(Command(resume=value), self._cfg(sid))
            out = self.snapshot(sid)
            self.store.remember_request(sid, rid, out)
            return out

    def result(self, sid):
        v = self.graph.get_state(self._cfg(sid)).values
        r = dict(v.get("result") or {}); r.pop("_relaxed_spec", None)
        return r

    def traces(self, sid): return self.store.traces(sid)


# ======================================================================
# Wiring: build_agent() assembles everything
# ======================================================================
# Wire everything together (used by scripts, API and MCP server).

ROOT = pathlib.Path(__file__).resolve().parents[2]


def load_data(data_dir=None):
    d = pathlib.Path(data_dir or os.getenv("HS_DATA", ROOT / "data"))
    profiles = json.loads((d / "profiles.json").read_text())
    asof = (d / "asof.txt").read_text().strip() if (d / "asof.txt").exists() else "2026-12"
    return profiles, asof


_RCACHE = {}


def build_agent(db_path=":memory:", llm=None, cfg=None, tools_wrapper=None, data_dir=None, use_classifier=True, tools_mode="local"):
    profiles, asof = load_data(data_dir)
    key = (str(data_dir), len(profiles), asof)
    R = _RCACHE.get(key) or _RCACHE.setdefault(key, Retriever(profiles, asof))  # index is read-only: safe to share
    clf = C.MustHaveClassifier.load() if use_classifier and C.MODEL_PATH.exists() else None
    if use_classifier and os.getenv("HS_NLI") == "1" and C.NLI_MODEL_PATH.exists():   # opt-in: needs torch + transformers
        from . import nli
        if nli.available():
            clf = C.MustHaveClassifier.load(C.NLI_MODEL_PATH, nli.NLI())
    store = Store(db_path)
    if tools_mode == "mcp":
        from .mcp_client import McpTools
        assert db_path != ":memory:", "MCP mode needs a file DB shared with the server process"
        tools = McpTools(db_path, str(data_dir) if data_dir else None)
    else:
        tools = Tools(R, store)
    if tools_wrapper: tools = tools_wrapper(tools)
    agent = Agent(R, store, tools, Assessor(R, asof, clf, clf is not None), asof, llm=llm, cfg=cfg,
                  checkpoint_path=None if db_path != ":memory:" else ":memory:")
    return agent
