"""Unit tests: chunking, jobs parsing, safety rails, retries. Offline."""
import asyncio
import os

os.environ.setdefault("LLM_PROVIDER", "mock")

import pytest

from app import config, jobs
from app.agent import location_matches, seniority_filter
from app.kb_chunker import MAX_TOKENS, chunk_markdown
from app.llm import BudgetExhausted, LLMClient, LLMResult, LLMUnavailable, RateLimiter
from app.resume import scrub

KB = (config.BASE_DIR / "kb_source.md").read_text(encoding="utf-8")

SAMPLE_RESUME_TOOL = """Here are jobs matching your resume's skills and experience:

1. **AI Automation Engineer** at DataBeat
   Experience: 0-3 yrs | Location: Hyderabad, India | India | Skills: Python, SQL, LangChain, FastAPI, LangGraph
   Apply: https://alumnx.com/jobs/7896e8d9
"""
SAMPLE_MATCH_TOOL = """Here are your top 4 job matches based on your resume:

1. **AI Automation Engineer**
   Mode: office | Location: Hyderabad, India | India | Experience: 0-3 yrs
   Match: 69%
   Apply: https://alumnx.com/jobs/7896e8d9

2. **AI Architect / AI Lead (Agentic AI & GenAI)**
   Mode: hybrid | Location: Bengaluru, India | Experience: 12+ yrs
   Match: 62%
   Apply: https://alumnx.com/jobs/19156a00
"""


# --- chunking
def test_chunks_have_unique_ids_breadcrumbs_and_sane_sizes():
    cs = chunk_markdown(KB)
    assert len(cs) == 40 and len({c.id for c in cs}) == len(cs)
    assert all(c.text.startswith("[") and "]" in c.text.splitlines()[0] for c in cs)
    assert max(c.tokens for c in cs) <= MAX_TOKENS + 20
    assert not any("base64" in c.body or "[image" in c.body for c in cs)


def test_split_tables_repeat_their_header_row():
    parts = [c for c in chunk_markdown(KB) if "Curriculum, week by week" in c.section]
    assert len(parts) == 2
    assert all(p.body.lstrip().startswith("| Week |") for p in parts)
    weeks = [l.split("|")[1].strip() for p in parts for l in p.body.splitlines()
             if l.startswith("| Week ") and l.split("|")[1].strip() != "Week"]
    assert weeks == ["Week 1", "Week 2", "Week 3", "Week 4", "Week 5", "Week 6"]  # each week exactly once


def test_fee_table_row_stays_whole():
    c = next(c for c in chunk_markdown(KB) if "₹25,000" in c.body and "Placement Support" in c.body)
    row = next(l for l in c.body.splitlines() if "₹25,000" in l)
    assert "Placement" in row and "GST" in row


# --- jobs parsing and safety
def test_parses_both_portal_formats_and_merges_duplicates():
    merged = jobs.dedupe(jobs.parse_jobs_text(SAMPLE_RESUME_TOOL) + jobs.parse_jobs_text(SAMPLE_MATCH_TOOL))
    assert len(merged) == 2
    a = next(j for j in merged if j.id == "7896e8d9")
    assert (a.company, a.portal_match, a.min_years) == ("DataBeat", 69, 0)
    assert a.location == "Hyderabad, India" and "LangGraph" in a.skills
    assert next(j for j in merged if j.id == "19156a00").min_years == 12


def test_post_job_is_blocked_in_code():
    assert "post_job" not in config.ALLOWED_MCP_TOOLS
    with pytest.raises(jobs.ToolNotAllowed):
        asyncio.run(jobs.MCPJobs("https://example.invalid/mcp/secret")._call("post_job", {}))


def test_seniority_filter_drops_roles_far_above_the_candidate():
    js = jobs.parse_jobs_text(SAMPLE_MATCH_TOOL)
    kept, dropped = seniority_filter(js, {"years_experience": 1})
    assert [j.id for j in kept] == ["7896e8d9"] and dropped == 1
    kept, dropped = seniority_filter(js, {"years_experience": 11})
    assert dropped == 0


def test_city_aliases():
    assert location_matches("Bengaluru, India", "Bangalore")
    assert location_matches("Gurugram, India", "gurgaon")
    assert not location_matches("Hyderabad, India", "Bengaluru")


def test_resume_scrub_removes_name_email_phone_links():
    out = scrub("Priya Sharma\npriya.s@mail.com | +91-9876543210 | github.com/priyas\nPython developer, 2 years.")
    for pii in ("Priya", "Sharma", "priya.s@mail.com", "9876543210", "github.com/priyas"):
        assert pii not in out
    assert "Python developer" in out


# --- reliability
class Flaky:
    """Fails with the given errors, then succeeds."""
    name = "flaky"

    def __init__(self, errors):
        self.errors, self.calls = list(errors), 0

    async def generate(self, **kw):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return LLMResult(text="ok", input_tokens=10, output_tokens=2)


class HttpErr(Exception):
    def __init__(self, code, msg=""):
        super().__init__(f"{code} {msg}")
        self.code = code


async def _no_sleep(_):
    return None


def _client(provider):
    return LLMClient(provider=provider, limiter=RateLimiter(1000), sleep=_no_sleep)


def test_retries_busy_errors_then_succeeds():
    p = Flaky([HttpErr(503, "UNAVAILABLE"), HttpErr(502)])
    res = asyncio.run(_client(p).generate(None, conversation_id=None, message_id=None, stage="t", system="s",
                                          messages=[{"role": "user", "text": "hi"}]))
    assert res.text == "ok" and p.calls == 3


def test_gives_a_friendly_error_when_still_busy():
    p = Flaky([HttpErr(503)] * 5)
    with pytest.raises(LLMUnavailable, match="busy"):
        asyncio.run(_client(p).generate(None, conversation_id=None, message_id=None, stage="t", system="s",
                                        messages=[{"role": "user", "text": "hi"}]))


def test_budget_exhaustion_is_not_retried():
    p = Flaky([HttpErr(429, "Monthly budget used up")])
    with pytest.raises(BudgetExhausted):
        asyncio.run(_client(p).generate(None, conversation_id=None, message_id=None, stage="t", system="s",
                                        messages=[{"role": "user", "text": "hi"}]))
    assert p.calls == 1


def test_rate_limiter_fails_fast_instead_of_hanging():
    async def go():
        lim = RateLimiter(2, max_wait_s=1)
        await lim.acquire()
        await lim.acquire()
        with pytest.raises(LLMUnavailable):
            await lim.acquire()
    asyncio.run(go())


def test_name_before_separators_is_scrubbed():
    out = scrub("Jane Doe | Backend Engineer | Pune\nJane built APIs at Acme. Contact: jane@x.io")
    assert "Jane" not in out and "Doe" not in out and "Backend Engineer" in out
