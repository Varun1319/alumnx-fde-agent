"""Lists the Alumnx Jobs MCP tools and runs one keyword search. Read-only; never calls post_job.
Usage: cd backend && ALUMNX_MCP_URL=... python scripts/probe_mcp.py
"""
import asyncio, json, os, sys
sys.path.insert(0, ".")
from mcp import ClientSession
from app.jobs import _open_transport, parse_jobs_text


async def main():
    async with _open_transport(os.environ["ALUMNX_MCP_URL"]) as streams:
        async with ClientSession(streams[0], streams[1]) as s:
            await s.initialize()
            for t in (await s.list_tools()).tools:
                schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", None)
                print(f"{t.name}: {json.dumps((schema or {}).get('properties', {}))[:160]}")
            res = await s.call_tool("search_jobs_by_keyword", {"keyword": "AI Engineer", "topN": 3})
            text = "\n".join(getattr(b, "text", "") or "" for b in res.content)
            for j in parse_jobs_text(text):
                print(j.dict())

asyncio.run(main())
