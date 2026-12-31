"""Jobs retrieval from the Alumnx Jobs MCP server, with a code-level allow-list and an offline mock.

Probed on 2026-12-31 (backend/scripts/probe_mcp.py). The server exposes six tools; this agent may
call only the four read-only ones below. post_job creates a real submission, so it is blocked here,
in code, not just in the prompt.

Results come back as Markdown text, not structured data, in two shapes:

    1. **AI Automation Engineer** at DataBeat
       Experience: 0-3 yrs | Location: Hyderabad, India | India | Skills: Python, SQL, LangGraph
       Apply: https://alumnx.com/jobs/7896e8d9

    2. **Senior AI Engineer**
       Mode: office | Location: Hyderabad, India | Experience: 7+ yrs
       Match: 62%
       Apply: https://alumnx.com/jobs/6d47c2c5

`parse_jobs_text` turns either shape into Job objects. The job id is the slug in the apply link,
which is stable across tools, so results from different searches de-duplicate cleanly.
"""
import re
from dataclasses import asdict, dataclass, field

from . import config


class ToolNotAllowed(Exception):
    pass


@dataclass
class Job:
    id: str
    title: str
    company: str = ""
    location: str = ""
    experience: str = ""          # as written by the portal: "Fresher", "0-3 yrs", "7+ yrs"
    mode: str = ""                # office | hybrid | remote
    skills: list = field(default_factory=list)
    portal_match: int | None = None   # match_jobs' own % score, when present
    url: str = ""

    def dict(self):
        return asdict(self)

    @property
    def min_years(self) -> int | None:
        """Lower bound of the experience requirement, for seniority filtering."""
        e = self.experience.lower()
        if not e:
            return None
        if "fresher" in e:
            return 0
        m = re.search(r"(\d+)", e)
        return int(m.group(1)) if m else None


_ITEM_START = re.compile(r"^\s*\d+\.\s+\*\*(?P<title>.+?)\*\*(?:\s+at\s+(?P<company>.+?))?\s*$")
_URL = re.compile(r"https?://\S+")


def parse_jobs_text(text: str) -> list[Job]:
    jobs: list[Job] = []
    cur: dict | None = None

    def flush():
        if cur and cur.get("url"):
            slug = cur["url"].rstrip("/").rsplit("/", 1)[-1]
            jobs.append(Job(id=slug, title=cur["title"], company=cur.get("company", ""),
                            location=cur.get("location", ""), experience=cur.get("experience", ""),
                            mode=cur.get("mode", ""), skills=cur.get("skills", []),
                            portal_match=cur.get("match"), url=cur["url"]))

    for line in text.splitlines():
        m = _ITEM_START.match(line)
        if m:
            flush()
            cur = {"title": m.group("title").strip(), "company": (m.group("company") or "").strip()}
            continue
        if cur is None:
            continue
        s = line.strip()
        if s.lower().startswith("apply:"):
            u = _URL.search(s)
            if u:
                cur["url"] = u.group(0).rstrip(").,")
        elif s.lower().startswith("match:"):
            n = re.search(r"(\d+)", s)
            cur["match"] = int(n.group(1)) if n else None
        elif "|" in s or ":" in s:
            # "Experience: 0-3 yrs | Location: Hyderabad, India | India | Skills: a, b"
            key = None
            for part in [p.strip() for p in s.split("|")]:
                if ":" in part:
                    key, val = [x.strip() for x in part.split(":", 1)]
                    key = key.lower()
                else:
                    val = part  # continuation of the previous field (e.g. a second location)
                if key == "location":
                    cur["location"] = (cur.get("location", "") + (", " if cur.get("location") else "") + val)
                elif key == "experience":
                    cur["experience"] = val
                elif key == "mode":
                    cur["mode"] = val
                elif key == "skills":
                    cur["skills"] = [x.strip() for x in val.split(",") if x.strip()][:8]
    flush()
    # tidy duplicated country fragments like "Hyderabad, India, India"
    for j in jobs:
        parts = []
        for p in [x.strip() for x in j.location.split(",")]:
            if p and p not in parts:
                parts.append(p)
        j.location = ", ".join(parts)
    return jobs


def dedupe(jobs: list[Job]) -> list[Job]:
    """Same job from two searches -> keep one, merging the richer fields (company, skills, match)."""
    by_id: dict[str, Job] = {}
    for j in jobs:
        k = j.id or j.url or f"{j.title}|{j.company}".lower()
        if k not in by_id:
            by_id[k] = j
            continue
        a = by_id[k]
        a.company = a.company or j.company
        a.skills = a.skills or j.skills
        a.experience = a.experience or j.experience
        a.mode = a.mode or j.mode
        a.portal_match = a.portal_match if a.portal_match is not None else j.portal_match
    return list(by_id.values())


def _open_transport(url: str):
    """The MCP SDK renamed its HTTP client (streamablehttp_client -> streamable_http_client) and
    changed what it yields. Support both so a dependency bump can't silently break job search."""
    try:
        from mcp.client.streamable_http import streamable_http_client as new_client
        return new_client(url)
    except ImportError:
        from mcp.client.streamable_http import streamablehttp_client as old_client
        return old_client(url)


class MCPJobs:
    """Opens a short-lived MCP session per call. The URL is personal: it never leaves this object
    and is never logged."""

    def __init__(self, url: str, timeout_s: float = 25.0):
        self._url = url
        self._timeout = timeout_s

    async def _call(self, tool: str, args: dict) -> list[Job]:
        if tool not in config.ALLOWED_MCP_TOOLS:
            raise ToolNotAllowed(tool)
        import asyncio

        from mcp import ClientSession

        async def run():
            async with _open_transport(self._url) as streams:
                async with ClientSession(streams[0], streams[1]) as session:
                    await session.initialize()
                    res = await session.call_tool(tool, args)
                    if getattr(res, "is_error", getattr(res, "isError", False)):
                        return []
                    text = "\n".join(getattr(b, "text", "") or "" for b in res.content)
                    return parse_jobs_text(text)

        return await asyncio.wait_for(run(), timeout=self._timeout)

    async def by_keyword(self, keyword: str, top_n: int = 10) -> list[Job]:
        return await self._call("search_jobs_by_keyword", {"keyword": keyword[:80], "topN": top_n})

    async def by_resume(self, resume_text: str, top_n: int = 15) -> list[Job]:
        return await self._call("search_jobs_by_resume", {"resumeText": resume_text[:8000], "topN": top_n})

    async def match(self, resume_text: str, top_n: int = 10) -> list[Job]:
        return await self._call("match_jobs", {"resumeText": resume_text[:8000], "topN": top_n})


MOCK_TEXT = """Here are jobs matching your resume's skills and experience:

1. **AI Automation Engineer** at DataBeat
   Experience: 0-3 yrs | Location: Hyderabad, India | Skills: Python, SQL, LangChain, FastAPI, LangGraph
   Apply: https://alumnx.com/jobs/mock0001

2. **Forward Deployed Engineer – Agentic AI** at PRISM
   Experience: Fresher | Location: Gurugram, India | Skills: Python, LangChain, LangGraph, Google ADK
   Apply: https://alumnx.com/jobs/mock0002

3. **Associate Agentic Application Developer** at Qualcomm
   Experience: 0-2 yrs | Location: Bengaluru, India | Skills: Python, pytest, LangGraph, MCP
   Apply: https://alumnx.com/jobs/mock0003

4. **Senior AI Engineer** at Tradl
   Experience: 7+ yrs | Location: Hyderabad, India | Skills: Python, LLMs, Kubernetes
   Apply: https://alumnx.com/jobs/mock0004

5. **Frontend Developer** at Pi-Labs
   Experience: 1-3 yrs | Location: Remote | Skills: React, TypeScript, CSS
   Apply: https://alumnx.com/jobs/mock0005

6. **Cloud Security Engineer** at EPAM
   Experience: 0-2 yrs | Location: Bengaluru, India | Skills: AWS, IAM, Terraform, Security
   Apply: https://alumnx.com/jobs/mock0006
"""


class MockJobs:
    """Offline stand-in that returns the real portal format, so the parser is exercised too."""

    def _all(self):
        return parse_jobs_text(MOCK_TEXT)

    async def by_keyword(self, keyword: str, top_n: int = 10) -> list[Job]:
        k = keyword.lower()
        return [j for j in self._all() if k in (j.title + " " + " ".join(j.skills)).lower()][:top_n]

    async def by_resume(self, resume_text: str, top_n: int = 15) -> list[Job]:
        t = resume_text.lower()
        hits = [j for j in self._all() if any(s.lower() in t for s in j.skills)]
        return hits[:top_n]

    async def match(self, resume_text: str, top_n: int = 10) -> list[Job]:
        return self._all()[:top_n]


def get_jobs_client():
    if config.JOBS_PROVIDER == "mcp" and config.ALUMNX_MCP_URL:
        return MCPJobs(config.ALUMNX_MCP_URL)
    return MockJobs()
