"""Synchronous MCP client adapter: lets the agent use the SAME tool interface over a real MCP stdio server."""
from __future__ import annotations
import asyncio, json, os, pathlib, sys, threading
from mcp import ClientSession
from mcp.client.stdio import stdio_client, StdioServerParameters
from .tools import ToolError

ROOT = pathlib.Path(__file__).resolve().parents[2]


class McpTools:
    def __init__(self, db_path: str, data_dir: str | None = None, timeout: float = 60.0):
        self.timeout = timeout
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(target=self.loop.run_forever, daemon=True); self.thread.start()
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HS_DB": db_path, **({"HS_DATA": data_dir} if data_dir else {})}
        self.params = StdioServerParameters(command=sys.executable, args=["-m", "hiresense.mcp_server"], env=env)
        self._ready = asyncio.run_coroutine_threadsafe(self._connect(), self.loop)
        self._ready.result(timeout=120)

    async def _connect(self):
        self._stop = asyncio.Event()
        started = asyncio.get_running_loop().create_future()

        async def runner():
            async with stdio_client(self.params) as (r, w):
                async with ClientSession(r, w) as sess:
                    await sess.initialize()
                    self.session = sess
                    started.set_result(True)
                    await self._stop.wait()
        self._task = asyncio.create_task(runner())
        await started

    def _call(self, name: str, **args):
        args = {k: v for k, v in args.items() if v is not None}
        res = asyncio.run_coroutine_threadsafe(self.session.call_tool(name, args), self.loop).result(timeout=self.timeout)
        text = "".join(getattr(c, "text", "") for c in res.content)
        if res.isError:
            raise ToolError(text or f"{name} failed")
        sc = res.structuredContent
        if sc is not None:
            return sc["result"] if set(sc) == {"result"} else sc
        return json.loads(text)

    def list_tools(self):
        res = asyncio.run_coroutine_threadsafe(self.session.list_tools(), self.loop).result(timeout=self.timeout)
        return [t.name for t in res.tools]

    # same surface as tools.Tools
    def search_profiles(self, **kw): return self._call("search_profiles", **kw)
    def read_profile(self, profile_id): return self._call("read_profile", profile_id=profile_id)
    def coverage(self, skills): return self._call("coverage", skills=skills)
    def save_shortlist(self, **kw): return self._call("save_shortlist", **kw)
    def saved_shortlists(self, session_id): return self._call("saved_shortlists", session_id=session_id)

    def close(self):
        async def stop():
            self._stop.set(); await self._task
        try:
            asyncio.run_coroutine_threadsafe(stop(), self.loop).result(timeout=10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
