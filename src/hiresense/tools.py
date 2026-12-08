"""Tool layer shared by the in-process agent and the MCP server (identical semantics, JSON-friendly dicts).

Human control: save_shortlist REFUSES unless approved=True. The graph only passes approved=True after a human approval resume.
"""
from __future__ import annotations
import hashlib, json
from .retrieval import Retriever


class ToolError(RuntimeError): ...


class Tools:
    def __init__(self, retriever: Retriever, store):
        self.R, self.store = retriever, store

    def search_profiles(self, skills: list[str], text: str = "", expand: str = "none", filters: dict | None = None,
                        k: int = 20, exclude: list[str] | None = None, mode: str = "hybrid") -> list[dict]:
        hits = self.R.search(skills, text=text, expand=expand, filters=filters, k=k, exclude=set(exclude or []), mode=mode)
        return [h.to_dict() for h in hits]

    def read_profile(self, profile_id: str) -> dict:
        p = self.R.read_profile(profile_id)
        if p is None: raise ToolError(f"unknown profile {profile_id}")
        return p

    def coverage(self, skills: list[str]) -> dict:
        return self.R.coverage(skills)

    @staticmethod
    def shortlist_hash(shortlist: list[dict]) -> str:
        return hashlib.sha1(json.dumps([e["id"] for e in shortlist]).encode()).hexdigest()

    def save_shortlist(self, session_id: str, shortlist: list[dict], approval_token: str = "", idempotency_key: str | None = None) -> dict:
        """Persist a shortlist. REQUIRES a human-approval token minted by the approve path for exactly this session + shortlist.
        A client cannot approve for itself: passing a flag is not enough."""
        if not shortlist:
            raise ToolError("refusing to save an empty shortlist")
        h = self.shortlist_hash(shortlist)
        if not self.store.verify_approval(approval_token, session_id, h):
            raise ToolError("save_shortlist requires a valid human approval token for this session and shortlist")
        key = idempotency_key or hashlib.sha1((session_id + h).encode()).hexdigest()
        created, payload = self.store.save_shortlist(key, session_id, {"session_id": session_id, "shortlist": shortlist})
        return {"saved": created, "duplicate": not created, "idempotency_key": key, "count": len(payload["shortlist"])}

    def saved_shortlists(self, session_id: str) -> list[dict]:
        return self.store.get_shortlists(session_id)


class FlakyTools:
    """Failure injection for tests/demos: first `n` calls to `method` raise, then recover."""
    def __init__(self, inner, method: str, n: int = 1, exc=ConnectionError("tool unavailable")):
        self.inner, self.method, self.left, self.exc = inner, method, n, exc

    def __getattr__(self, name):
        fn = getattr(self.inner, name)
        if name != self.method: return fn
        def wrapper(*a, **k):
            if self.left > 0:
                self.left -= 1; raise self.exc
            return fn(*a, **k)
        return wrapper
