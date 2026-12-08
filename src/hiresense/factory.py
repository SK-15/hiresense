"""Wire everything together (used by scripts, API and MCP server)."""
from __future__ import annotations
import json, pathlib, os
from .retrieval import Retriever
from .assess import Assessor
from .store import Store
from .tools import Tools
from .agent import Agent
from . import classifier as C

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
