"""Offline stand-in for Gemini: lets the app, tests and a no-key demo exercise the whole agent loop
(tool calls, tool results, JSON stages, embeddings, token metering). It uses simple heuristics and
makes no claim to model quality; real quality is measured with scripts/eval_kb.py against Gemini."""
import hashlib
import json
import math
import re

from . import prompts
from .llm import LLMResult

DIM = 768
JOB_WORDS = ("job", "opening", "vacanc", "hiring", "position", "role")
GREETING = re.compile(r"\W*(hi|hello|hey|thanks|thank you|ok|okay|bye)\W*$", re.I)
SKILLS = ["python", "rust", "typescript", "react", "fastapi", "langgraph", "langchain", "rag", "mcp", "docker",
          "aws", "terraform", "sql", "postgresql", "kubernetes", "security", "llm", "pytest", "java", "go"]


def _tok(s) -> int:
    return max(1, len(str(s)) // 4)


def _embed(text: str):
    """Hashed bag-of-words: texts sharing words get similar vectors, which is enough for tests."""
    v = [0.0] * DIM
    for w in re.findall(r"[a-z0-9]{3,}", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % DIM] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class MockProvider:
    name = "mock"

    async def embed(self, *, model, text, task):
        return _embed(text)

    async def generate(self, *, model, system, messages, tools=None, json_mode=False, max_output_tokens=None):
        last = messages[-1]
        if system == prompts.AGENT_SYSTEM:
            out = self._agent(messages, tools)
        elif system == prompts.PROFILE_SYSTEM:
            out = self._profile(last["text"])
        elif system == prompts.RERANK_SYSTEM:
            out = self._rerank(last["text"])
        elif system == prompts.ANALYZER_SYSTEM:
            out = self._analyze(last["text"])
        else:
            out = LLMResult(text="{}")
        if isinstance(out, dict):
            out = LLMResult(text=json.dumps(out))
        out.input_tokens = _tok(system) + _tok(json.dumps([m.get("text") or m.get("results") or m.get("calls")
                                                           for m in messages], default=str))
        out.output_tokens = _tok(out.text or json.dumps(out.calls))
        return out

    # --- agent: decide a tool on a user turn, write a reply after tool results
    def _agent(self, messages, tools):
        last = messages[-1]
        if last["role"] == "tool":
            r = last["results"][0]
            resp = r["response"]
            if r["name"] == "search_knowledge_base":
                if not resp.get("results"):
                    return LLMResult(text=prompts.NOT_IN_KB)
                return LLMResult(text=resp["results"][0]["text"][:600])
            if "jobs" in resp:
                n, f = resp.get("count", 0), resp.get("filtered_out_for_seniority", 0)
                extra = f" I left out {f} roles that need much more experience." if f else ""
                return LLMResult(text=f"I found {n} jobs on the Alumnx portal that fit.{extra}" if n
                                 else "I couldn't find matching jobs right now.")
            return LLMResult(text="Please attach your resume with the paperclip (📎) and I'll match jobs to it.")
        text = last["text"]
        t = text.lower()
        if not tools or GREETING.match(text):
            return LLMResult(text="Hi! Ask me about Alumnx programs, or attach your resume for job matches.")
        if "uploaded my resume" in t or ("resume" in t and "job" in t):
            return LLMResult(calls=[{"name": "match_jobs_to_resume", "args": {}}])
        if any(w in t for w in JOB_WORDS):
            kws = [s for s in SKILLS if s in t] or [re.sub(r"\b(find|show|me|jobs?|openings?|for|any|roles?)\b", "", t).strip() or "engineer"]
            return LLMResult(calls=[{"name": "search_jobs", "args": {"keywords": kws[:3]}}])
        return LLMResult(calls=[{"name": "search_knowledge_base", "args": {"query": text}}])

    def _profile(self, text):
        t = text.lower()
        skills = [s for s in SKILLS if s in t]
        m = re.search(r"(\d+)\+?\s*years?", t)
        years = int(m.group(1)) if m else 1
        return {"headline": "Software Engineer", "seniority": "junior" if years < 3 else "mid",
                "years_experience": years, "skills": skills, "domains": skills[:3],
                "target_roles": ["AI Engineer", "Software Engineer"], "search_keywords": skills[:3] or ["engineer"],
                "summary": f"Engineer with {years} years of experience in {', '.join(skills[:3]) or 'software'}."}

    def _rerank(self, text):
        data = json.loads(text)
        skills = {s.lower() for s in data["profile"].get("skills") or []}
        ranked = []
        for j in data["jobs"]:
            have = {s.lower() for s in j.get("skills") or []} | set(re.findall(r"[a-z]+", j["title"].lower()))
            hits = sorted(skills & have)
            ranked.append({"id": j["id"], "score": min(95, 40 + 15 * len(hits)),
                           "reason": "Matches your skills: " + (", ".join(hits) or "general fit"),
                           "matched_skills": hits[:5], "gaps": []})
        return {"ranked": ranked}

    def _analyze(self, transcript):
        user_lines = [l[6:].lower() for l in transcript.splitlines() if l.startswith("USER: ")]
        t = " ".join(user_lines)
        last = user_lines[-1] if user_lines else ""
        neg = sum(w in t for w in ["useless", "wrong", "bad", "not helpful", "terrible", "annoying", "waste"])
        pos = sum(w in t for w in ["thanks", "thank you", "great", "perfect", "helpful", "awesome"])
        sentiment = "not_happy" if neg > pos else "happy" if pos > neg else "neutral"
        cat = ("jobs_and_resume" if any(w in last for w in JOB_WORDS + ("resume", "📎")) else
               "programs_and_fees" if any(w in last for w in ["fee", "cost", "price", "program", "accelerator"]) else
               "cohorts_and_schedule" if any(w in last for w in ["cohort", "start", "week", "schedule"]) else
               "founder_and_company" if any(w in last for w in ["vijender", "founder", "office"]) else
               "smalltalk" if GREETING.match(last) else "out_of_scope")
        return {"sentiment": sentiment, "confidence": 0.6, "category": cat, "reason": "keyword heuristic (mock)"}
