"""The agent: one LLM (Gemini 3.1 Flash-Lite) + a system prompt + three tools, in a short loop.

    user message -> [model -> tool call -> tool result]* (max 3 tools) -> model -> reply

Memory: the agent sees the last 3 user/assistant exchanges (final text only). Tool results live only
inside the turn that produced them; carrying them forward pushed one call to 2,858 input tokens in
testing. The full conversation is still stored, so users can reopen any chat.
"""
import json
import re

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import config, prompts
from . import resume as resume_mod
from .db import Conversation, LLMCall, Message, SentimentEval, now
from .jobs import Job, dedupe
from .llm import LLMUnavailable, parse_json

SENIOR_TITLE = re.compile(r"\b(senior|sr\.?|lead|principal|staff|architect|head|manager|director|vp)\b", re.I)


# ----------------------------------------------------------------------------- helpers
def conversation_tokens(db: Session, conv_id: str) -> int:
    return db.query(func.coalesce(func.sum(LLMCall.input_tokens + LLMCall.output_tokens), 0)) \
             .filter(LLMCall.conversation_id == conv_id).scalar() or 0


def save_message(db, conv, role, content, kind="text", payload=None, category=""):
    m = Message(conversation_id=conv.id, role=role, content=content, kind=kind, category=category,
                payload_json=json.dumps(payload) if payload is not None else "")
    db.add(m)
    conv.messages.append(m)
    conv.updated_at = now()  # keeps "recent chats" ordering correct
    db.commit()
    return m


def set_title(db, conv, text):
    if conv.title == "New chat":
        conv.title = text.strip().replace("\n", " ")[:42] or "New chat"
        db.commit()


def history_for_agent(conv: Conversation, before_id: int) -> list[dict]:
    """Last N exchanges as plain text. Job replies are summarised so the model knows what it showed."""
    out = []
    for m in [m for m in conv.messages if m.id < before_id][-2 * config.HISTORY_EXCHANGES:]:
        if m.role == "user":
            txt = f"(uploaded a resume: {(m.payload or {}).get('filename', 'file')})" if m.kind == "resume" else m.content
            out.append({"role": "user", "text": txt})
        else:
            txt = m.content
            jobs = (m.payload or {}).get("jobs") or []
            if jobs:
                txt += " [Showed jobs: " + "; ".join(f"{j['title']} ({j.get('company') or 'company n/a'})" for j in jobs[:5]) + "]"
            out.append({"role": "model", "text": txt})
    while out and out[0]["role"] != "user":  # Gemini wants history to start with a user turn
        out.pop(0)
    return out


CITY_ALIASES = [{"bengaluru", "bangalore"}, {"gurugram", "gurgaon"}, {"mumbai", "bombay"},
                {"chennai", "madras"}, {"kolkata", "calcutta"}]


def location_matches(job_location: str, wanted: str) -> bool:
    jl, w = job_location.lower(), wanted.lower().strip()
    if "remote" in w:
        return "remote" in jl
    names = next((group for group in CITY_ALIASES if w in group), {w})
    return any(n in jl for n in names)


def profile_text(profile: dict) -> str:
    """Stand-in for the resume when it is no longer in memory (we never store the resume itself)."""
    return (f"{profile.get('headline', '')}. {profile.get('years_experience', 0)} years experience "
            f"({profile.get('seniority', '')}). Target roles: {', '.join(profile.get('target_roles') or [])}. "
            f"Skills: {', '.join(profile.get('skills') or [])}. Domains: {', '.join(profile.get('domains') or [])}.")


def seniority_filter(jobs: list[Job], profile: dict) -> tuple[list[Job], int]:
    """Deterministic guard before the LLM re-rank: the portal's match_jobs ignores seniority (it
    suggested 12+ year roles for a 1-year candidate), so roles far above the candidate are dropped."""
    years = float(profile.get("years_experience") or 0)
    kept, dropped = [], 0
    for j in jobs:
        too_senior = (j.min_years is not None and j.min_years > years + config.SENIORITY_SLACK_YEARS) or \
                     (j.min_years is None and years < 3 and SENIOR_TITLE.search(j.title))
        if too_senior:
            dropped += 1
        else:
            kept.append(j)
    return kept, dropped


# ----------------------------------------------------------------------------- agent
class Agent:
    def __init__(self, llm, kb, jobs_client):
        self.llm, self.kb, self.jobs = llm, kb, jobs_client

    async def run_turn(self, db: Session, conv: Conversation, user_msg: Message, agent_input: str,
                       resume_text: str | None = None) -> tuple[str, dict]:
        """Returns (reply_text, payload). payload carries job cards and a tool trace for the UI."""
        ctx = {"db": db, "conv": conv, "msg": user_msg, "resume_text": resume_text, "jobs": None,
               "filtered": 0, "trace": []}
        messages = history_for_agent(conv, user_msg.id) + [{"role": "user", "text": agent_input}]
        tool_calls = 0
        for step in range(config.MAX_TOOL_STEPS + 1):
            allow_tools = tool_calls < config.MAX_TOOL_STEPS
            res = await self.llm.generate(db, conversation_id=conv.id, message_id=user_msg.id, stage="agent",
                                          system=prompts.AGENT_SYSTEM, messages=messages,
                                          tools=prompts.TOOLS if allow_tools else None)
            if not res.calls:
                text = res.text.strip()
                break
            messages.append({"role": "model", "calls": res.calls, "raw": res.raw})
            results = []
            for call in res.calls:
                tool_calls += 1
                out = await self._run_tool(call["name"], call.get("args") or {}, ctx) \
                    if tool_calls <= config.MAX_TOOL_STEPS else {"error": "tool limit reached; answer now"}
                results.append({"name": call["name"], "response": out})
            messages.append({"role": "tool", "results": results})
        else:
            text = ""
        if not text:  # model returned nothing (output cap or safety block): don't claim "not in KB"
            text = "Here's what I found." if ctx["jobs"] else \
                "Sorry, I couldn't put an answer together just now. Please try asking again."
        payload = {"trace": ctx["trace"]}
        if ctx["jobs"] is not None:
            payload["jobs"] = ctx["jobs"]
            payload["filtered_for_seniority"] = ctx["filtered"]
        return text, payload

    async def _run_tool(self, name: str, args: dict, ctx: dict) -> dict:
        db, conv, msg = ctx["db"], ctx["conv"], ctx["msg"]
        try:
            if name == "search_knowledge_base":
                out = await self.kb.search(db, self.llm, str(args.get("query", "")),
                                           conversation_id=conv.id, message_id=msg.id)
                ctx["trace"].append({"tool": name, "query": args.get("query"),
                                     "sections": [r["section"] for r in out["results"]]})
                return out
            if name == "search_jobs":
                kws = [str(k)[:60] for k in (args.get("keywords") or []) if str(k).strip()][:3]
                loc = str(args.get("location") or "").strip()[:40]
                ctx["trace"].append({"tool": name, "keywords": kws, **({"location": loc} if loc else {})})
                return await self._search_jobs(kws, loc, ctx)
            if name == "match_jobs_to_resume":
                ctx["trace"].append({"tool": name})
                return await self._match_resume(ctx)
            return {"error": f"unknown tool {name}"}
        except LLMUnavailable:
            raise
        except Exception as e:  # a failing tool should not kill the turn; tell the model instead
            ctx["trace"].append({"tool": name, "error": type(e).__name__})
            return {"error": "The jobs portal or search is unavailable right now. Tell the user to try again shortly."}

    async def _search_jobs(self, keywords: list[str], location: str, ctx: dict) -> dict:
        if not keywords:
            return {"error": "no keywords given"}
        found: list[Job] = []
        for k in keywords:
            found += await self.jobs.by_keyword(k, 15 if location else 8)
        found = dedupe(found)
        if location:  # the portal searches title/description only, so the city filter happens here
            found = [j for j in found if location_matches(j.location, location)]
            if not found:
                ctx["jobs"] = []
                return {"jobs": [], "count": 0, "note": f"no matching jobs in {location}"}
        profile = ctx["conv"].profile
        if profile and found:  # a saved resume makes keyword results personal too
            return await self._rank_and_store(found, profile, ctx)
        cards = [{**j.dict(), "score": None, "reason": "", "matched_skills": [], "gaps": []} for j in found[:8]]
        ctx["jobs"] = cards
        return {"jobs": [self._brief(c) for c in cards], "count": len(cards)}

    async def _match_resume(self, ctx: dict) -> dict:
        profile = ctx["conv"].profile
        if not profile:
            return {"error": "no resume saved for this chat"}
        text = ctx["resume_text"] or profile_text(profile)
        found: list[Job] = []
        found += await self.jobs.by_resume(text, 15)
        found += await self.jobs.match(text, 10)
        for k in (profile.get("search_keywords") or [])[:2]:
            found += await self.jobs.by_keyword(k, 6)
        return await self._rank_and_store(dedupe(found), profile, ctx)

    async def _rank_and_store(self, found: list[Job], profile: dict, ctx: dict) -> dict:
        kept, dropped = seniority_filter(found, profile)
        ctx["filtered"] = dropped
        kept = kept[:25]
        if not kept:
            ctx["jobs"] = []
            return {"jobs": [], "count": 0, "filtered_out_for_seniority": dropped}
        payload = {"profile": {k: profile.get(k) for k in ("headline", "seniority", "years_experience", "skills",
                                                           "domains", "target_roles")},
                   "jobs": [{"id": j.id, "title": j.title, "company": j.company, "location": j.location,
                             "experience": j.experience, "mode": j.mode, "skills": j.skills,
                             "portal_match": j.portal_match} for j in kept]}
        by_id = {j.id: j for j in kept}
        cards = []
        try:
            res = await self.llm.generate(ctx["db"], conversation_id=ctx["conv"].id, message_id=ctx["msg"].id,
                                          stage="rerank", system=prompts.RERANK_SYSTEM,
                                          messages=[{"role": "user", "text": json.dumps(payload)}],
                                          json_mode=True, max_output_tokens=1500)
            for r in parse_json(res.text).get("ranked", []):
                j = by_id.get(str(r.get("id")))
                if j:
                    cards.append({**j.dict(), "score": int(r.get("score") or 0),
                                  "reason": str(r.get("reason") or "")[:200],
                                  "matched_skills": list(r.get("matched_skills") or [])[:5],
                                  "gaps": list(r.get("gaps") or [])[:2]})
        except LLMUnavailable:
            raise
        except Exception:
            cards = []
        if cards:
            cards = sorted([c for c in cards if c["score"] >= config.MIN_FIT_SCORE], key=lambda c: -c["score"])
            cards = cards[:config.RERANK_REASONS_FOR]
        else:  # re-rank failed: fall back to portal order, still seniority-filtered
            cards = [{**j.dict(), "score": None, "reason": "", "matched_skills": [], "gaps": []} for j in kept[:8]]
        ctx["jobs"] = cards
        return {"jobs": [self._brief(c) for c in cards], "count": len(cards), "filtered_out_for_seniority": dropped}

    @staticmethod
    def _brief(c: dict) -> dict:
        """What the model sees: enough to write an intro line, small enough to stay cheap."""
        return {k: c[k] for k in ("title", "company", "experience", "score", "reason") if c.get(k) not in (None, "", [])}


# ----------------------------------------------------------------------------- entry points
async def handle_text(db: Session, agent: Agent, conv: Conversation, text: str):
    text = text.strip()[:config.MAX_MESSAGE_CHARS]
    user_msg = save_message(db, conv, "user", text)
    set_title(db, conv, text)
    if conversation_tokens(db, conv.id) > config.MAX_CONVERSATION_TOKENS:
        reply = save_message(db, conv, "assistant", "This conversation has reached its length limit. Please start a new chat.")
        return user_msg, reply
    reply_text, payload = await agent.run_turn(db, conv, user_msg, text)
    reply = save_message(db, conv, "assistant", reply_text, "jobs" if payload.get("jobs") is not None else "text", payload)
    return user_msg, reply


async def handle_resume(db: Session, agent: Agent, conv: Conversation, filename: str, data: bytes):
    """Raises resume.BadUpload for unreadable or disallowed files (the API turns that into a 400)."""
    import asyncio
    if conversation_tokens(db, conv.id) > config.MAX_CONVERSATION_TOKENS:
        raise resume_mod.BadUpload("This conversation has reached its length limit. Please start a new chat.")
    raw = await asyncio.to_thread(resume_mod.extract_text, filename, data)  # CPU-bound: keep the loop free
    clean = resume_mod.scrub(raw)
    del raw  # the original text is dropped here; only the scrubbed copy lives until the request ends
    # file names often contain the candidate's name ("Jane_Doe_CV.pdf"), so it is never stored or sent
    safe_name = "resume.pdf" if data[:5] == b"%PDF-" else "resume.docx"
    user_msg = save_message(db, conv, "user", f"📎 {safe_name}", "resume", {"filename": safe_name})
    set_title(db, conv, "Resume: " + safe_name)

    res = await agent.llm.generate(db, conversation_id=conv.id, message_id=user_msg.id, stage="resume_profile",
                                   system=prompts.PROFILE_SYSTEM, json_mode=True,
                                   messages=[{"role": "user", "text": f"<resume>\n{clean}\n</resume>"}])
    try:
        profile = parse_json(res.text)
        if not isinstance(profile, dict):
            raise ValueError
    except Exception:
        profile = {"skills": [], "search_keywords": [], "summary": "", "years_experience": 0}
    conv.profile_json = json.dumps(profile)
    db.commit()

    reply_text, payload = await agent.run_turn(
        db, conv, user_msg,
        f"I just uploaded my resume ({safe_name}). Please find jobs on the Alumnx portal that fit my profile.",
        resume_text=clean)
    payload["profile"] = {k: profile.get(k) for k in ("headline", "seniority", "years_experience", "skills")}
    reply = save_message(db, conv, "assistant", reply_text, "jobs", payload)
    return user_msg, reply


async def analyze_turn(db: Session, llm, conv_id: str):
    """Turn analyzer (AI-evaluated, source = ai): sentiment for the chat + category for the last user
    message. Runs in the background after each reply and never touches human feedback."""
    conv = db.get(Conversation, conv_id)
    if not conv:
        return
    users = [m for m in conv.messages if m.role == "user"]
    if not users:
        return
    transcript = "\n".join(f"{m.role.upper()}: {m.content[:300]}" for m in conv.messages[-8:])
    try:
        res = await llm.generate(db, conversation_id=conv_id, message_id=users[-1].id, stage="analyzer",
                                 system=prompts.ANALYZER_SYSTEM, json_mode=True, max_output_tokens=200,
                                 messages=[{"role": "user", "text": transcript}])
        r = parse_json(res.text)
        if not isinstance(r, dict):
            return
    except Exception:  # analytics must never break chat (busy model, bad JSON, ...)
        db.rollback()
        return
    sentiment = r.get("sentiment") if r.get("sentiment") in {"happy", "neutral", "not_happy"} else "neutral"
    category = r.get("category") if r.get("category") in config.CATEGORIES else "out_of_scope"
    if users[-1].kind == "resume":
        category = "jobs_and_resume"
    try:
        confidence = max(0.0, min(1.0, float(r.get("confidence", 0.5))))
    except (TypeError, ValueError):
        confidence = 0.5
    try:
        users[-1].category = category
        db.add(SentimentEval(conversation_id=conv_id, sentiment=sentiment, confidence=confidence,
                             reason=str(r.get("reason", ""))[:240], message_count=len(conv.messages)))
        db.commit()
    except Exception:  # e.g. the chat was deleted while the analyzer ran
        db.rollback()
