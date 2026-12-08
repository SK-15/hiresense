"""SQLite persistence: sessions, request idempotency, traces, approved shortlists."""
from __future__ import annotations
import json, sqlite3, threading, time, os

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY, idem_key TEXT UNIQUE, brief TEXT, created REAL);
CREATE TABLE IF NOT EXISTS requests(session_id TEXT, request_id TEXT, response TEXT, PRIMARY KEY(session_id, request_id));
CREATE TABLE IF NOT EXISTS traces(id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT, ts REAL, node TEXT, action TEXT,
  input TEXT, output TEXT, decision TEXT, tokens_in INTEGER, tokens_out INTEGER, cost REAL, ms REAL);
CREATE TABLE IF NOT EXISTS approvals(token TEXT PRIMARY KEY, session_id TEXT, shl_hash TEXT, created REAL);
CREATE TABLE IF NOT EXISTS shortlists(idem_key TEXT PRIMARY KEY, session_id TEXT, payload TEXT, created REAL);
"""


class Store:
    def __init__(self, path: str | None = None):
        self.path = path or os.getenv("HS_DB", "hiresense.db")
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.lock = threading.RLock()
        with self.lock:
            self.conn.executescript(SCHEMA); self.conn.commit()

    def _x(self, sql, args=()):
        with self.lock:
            cur = self.conn.execute(sql, args); self.conn.commit(); return cur

    # sessions
    def session_by_idem(self, key):
        r = self._x("SELECT id FROM sessions WHERE idem_key=?", (key,)).fetchone()
        return r[0] if r else None

    def create_session(self, sid, idem_key, brief):
        self._x("INSERT INTO sessions VALUES(?,?,?,?)", (sid, idem_key, brief, time.time()))

    # request idempotency
    def seen_request(self, sid, rid):
        r = self._x("SELECT response FROM requests WHERE session_id=? AND request_id=?", (sid, rid)).fetchone()
        return json.loads(r[0]) if r else None

    def remember_request(self, sid, rid, response):
        self._x("INSERT OR REPLACE INTO requests VALUES(?,?,?)", (sid, rid, json.dumps(response, default=str)))

    # traces (actions, inputs, outputs, decisions, tokens, cost, timing; never chain-of-thought)
    def trace(self, sid, node, action, inp=None, out=None, decision=None, tokens_in=0, tokens_out=0, cost=0.0, ms=0.0):
        j = lambda x: json.dumps(x, default=str)[:4000] if x is not None else None
        self._x("INSERT INTO traces(session_id,ts,node,action,input,output,decision,tokens_in,tokens_out,cost,ms) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (sid, time.time(), node, action, j(inp), j(out), j(decision), tokens_in, tokens_out, cost, round(ms, 2)))

    def traces(self, sid):
        cur = self._x("SELECT ts,node,action,input,output,decision,tokens_in,tokens_out,cost,ms FROM traces WHERE session_id=? ORDER BY id", (sid,))
        cols = ["ts", "node", "action", "input", "output", "decision", "tokens_in", "tokens_out", "cost", "ms"]
        out = []
        for r in cur.fetchall():
            d = dict(zip(cols, r))
            for k in ("input", "output", "decision"):
                d[k] = json.loads(d[k]) if d[k] else None
            out.append(d)
        return out

    # human approvals: only the approve path mints a token; save_shortlist verifies it (a client cannot self-approve)
    def mint_approval(self, sid, shl_hash):
        import secrets
        tok = secrets.token_urlsafe(18)
        self._x("INSERT INTO approvals VALUES(?,?,?,?)", (tok, sid, shl_hash, time.time()))
        return tok

    def verify_approval(self, token, sid, shl_hash) -> bool:
        r = self._x("SELECT 1 FROM approvals WHERE token=? AND session_id=? AND shl_hash=?", (token or "", sid, shl_hash)).fetchone()
        return bool(r)

    # approved shortlists
    def save_shortlist(self, idem_key, sid, payload):
        """Insert once. Returns (created, stored_payload)."""
        with self.lock:
            r = self.conn.execute("SELECT payload FROM shortlists WHERE idem_key=?", (idem_key,)).fetchone()
            if r: return False, json.loads(r[0])
            self.conn.execute("INSERT INTO shortlists VALUES(?,?,?,?)", (idem_key, sid, json.dumps(payload, default=str), time.time()))
            self.conn.commit(); return True, payload

    def get_shortlists(self, sid):
        return [json.loads(r[0]) for r in self._x("SELECT payload FROM shortlists WHERE session_id=?", (sid,)).fetchall()]
