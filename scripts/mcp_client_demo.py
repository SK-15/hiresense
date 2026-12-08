#!/usr/bin/env python3
"""INDEPENDENT MCP client: uses only the `mcp` SDK (no hiresense imports). Spawns the server over stdio, lists tools,
searches, reads a profile, and shows that saving without a human-approval token is refused.

    python scripts/mcp_client_demo.py
"""
import asyncio, json, os, pathlib, sys, tempfile
from mcp import ClientSession
from mcp.client.stdio import stdio_client, StdioServerParameters

ROOT = pathlib.Path(__file__).resolve().parent.parent


async def main():
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "HS_DB": os.path.join(tempfile.mkdtemp(), "demo.db")}
    params = StdioServerParameters(command=sys.executable, args=["-m", "hiresense.mcp_server"], env=env)
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as s:
            await s.initialize()
            tools = (await s.list_tools()).tools
            print("TOOLS:", [t.name for t in tools])

            async def call(name, **a):
                res = await s.call_tool(name, a)
                text = "".join(getattr(c, "text", "") for c in res.content)
                return res.isError, (res.structuredContent if res.structuredContent is not None else json.loads(text) if not res.isError else text)

            err, out = await call("search_profiles", skills=["java", "kafka", "distributed systems"], k=3,
                                  filters={"city_any": ["bengaluru", "bangalore"], "min_years": 5, "max_years": 8})
            hits = out["result"] if isinstance(out, dict) else out
            print("SEARCH top-3:", [(h["id"], h["matched"]) for h in hits])
            err, p = await call("read_profile", profile_id=hits[0]["id"])
            print("READ:", p["id"], p.get("title"), "| jobs:", len(p.get("jobs", [])))
            err, out = await call("read_profile", profile_id="NOPE")
            print("READ unknown id -> isError:", err)
            err, out = await call("save_shortlist", session_id="demo", shortlist=[{"id": hits[0]["id"]}])
            print("SAVE without approval -> isError:", err, "|", str(out)[:90])
            err, out = await call("save_shortlist", session_id="demo", shortlist=[{"id": hits[0]["id"]}], approval_token="forged-token")
            print("SAVE with forged token -> isError:", err)


asyncio.run(main())
