"""LLM layer: provider interface (Gemini or offline mock), a shared rate limiter, retries, and metering.

Every model call in the app goes through `LLMClient.generate` or `LLMClient.embed`, which write one
row to `llm_calls` (stage, model, tokens, cost, latency). That single choke point is what makes the
per-query, per-stage and per-conversation cost numbers trustworthy.

Messages use a small provider-neutral format:
    {"role": "user",  "text": "..."}
    {"role": "model", "text": "..."}                                   # earlier final replies
    {"role": "model", "calls": [{"name", "args"}], "raw": <provider>}  # tool calls, this turn only
    {"role": "tool",  "results": [{"name", "response"}]}
`raw` keeps Gemini's original content so its thought signatures go back unchanged, which Gemini 3
models require for multi-step function calling.
"""
import asyncio
import math
import random
import re
import time
from collections import deque
from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from . import config
from .db import LLMCall


class LLMUnavailable(Exception):
    """The model could not answer (busy, rate limited, timed out). Message is safe to show users."""


class BudgetExhausted(LLMUnavailable):
    pass


@dataclass
class LLMResult:
    text: str = ""
    calls: list = field(default_factory=list)   # [{"name", "args"}]
    raw: object = None
    input_tokens: int = 0
    output_tokens: int = 0   # includes thinking tokens, which are billed as output
    cached_tokens: int = 0


def estimate_cost(model: str, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> float:
    base = model.replace("mock(", "").rstrip(")")
    p_in, p_out = config.PRICING.get(base, config.PRICING["gemini-3.1-flash-lite"])
    fresh = max(input_tokens - cached_tokens, 0)
    return (fresh * p_in + cached_tokens * p_in * config.CACHED_INPUT_FRACTION + output_tokens * p_out) / 1_000_000


def parse_json(text: str):
    """Tolerant JSON parse: strips code fences and surrounding prose."""
    import json
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.S)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        m = re.search(r"(\{.*\}|\[.*\])", text, flags=re.S)
        if m:
            return json.loads(m.group(1))
        raise


def normalise(v):
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


class RateLimiter:
    """Sliding-window limiter shared by every model call in this process. The Alumnx key allows 30
    requests a minute; queueing a request for a few seconds beats failing it with a 429."""

    def __init__(self, per_minute: int, max_wait_s: float = 20.0):
        self.per_minute, self.max_wait = per_minute, max_wait_s
        self.hits: deque = deque()
        self.lock = asyncio.Lock()

    async def acquire(self, patient: bool = False):
        """patient=True (startup ingestion) waits as long as needed instead of failing."""
        async with self.lock:
            while True:
                t = time.monotonic()
                while self.hits and t - self.hits[0] > 60:
                    self.hits.popleft()
                if len(self.hits) < self.per_minute:
                    self.hits.append(t)
                    return
                wait = 60 - (t - self.hits[0]) + 0.05
                if wait > self.max_wait and not patient:
                    raise LLMUnavailable("Lots of people are chatting right now. Please try again in a minute.")
                await asyncio.sleep(wait)


# ----------------------------------------------------------------------------- providers
class GeminiProvider:
    name = "gemini"

    def __init__(self):
        from google import genai
        opts = {"base_url": config.GEMINI_BASE_URL} if config.GEMINI_BASE_URL else None
        self.client = genai.Client(api_key=config.GEMINI_API_KEY, http_options=opts)

    def _contents(self, messages):
        from google.genai import types
        out = []
        for m in messages:
            if m["role"] == "user":
                out.append(types.Content(role="user", parts=[types.Part(text=m["text"])]))
            elif m["role"] == "model" and m.get("calls"):
                out.append(m.get("raw") or types.Content(role="model", parts=[
                    types.Part(function_call=types.FunctionCall(name=c["name"], args=c["args"])) for c in m["calls"]]))
            elif m["role"] == "model":
                out.append(types.Content(role="model", parts=[types.Part(text=m["text"])]))
            elif m["role"] == "tool":
                out.append(types.Content(role="user", parts=[
                    types.Part.from_function_response(name=r["name"], response=r["response"]) for r in m["results"]]))
        return out

    async def generate(self, *, model, system, messages, tools=None, json_mode=False, max_output_tokens=None):
        from google.genai import types
        kw = dict(system_instruction=system, temperature=0.2,
                  automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True))
        if model.startswith("gemini-3"):
            kw["thinking_config"] = types.ThinkingConfig(thinking_level="MINIMAL")  # thinking is billed as output
        if tools:
            kw["tools"] = [types.Tool(function_declarations=[types.FunctionDeclaration(**t) for t in tools])]
        if json_mode:
            kw["response_mime_type"] = "application/json"
        if max_output_tokens:
            kw["max_output_tokens"] = max_output_tokens
        resp = await self.client.aio.models.generate_content(
            model=model, contents=self._contents(messages), config=types.GenerateContentConfig(**kw))
        cand = resp.candidates[0].content if resp.candidates and resp.candidates[0].content else None
        parts = (cand.parts or []) if cand else []
        calls = [{"name": p.function_call.name, "args": dict(p.function_call.args or {})}
                 for p in parts if getattr(p, "function_call", None)]
        text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
        u = resp.usage_metadata
        return LLMResult(text=text, calls=calls, raw=cand if calls else None,
                         input_tokens=getattr(u, "prompt_token_count", 0) or 0,
                         output_tokens=(getattr(u, "candidates_token_count", 0) or 0) + (getattr(u, "thoughts_token_count", 0) or 0),
                         cached_tokens=getattr(u, "cached_content_token_count", 0) or 0)

    async def embed(self, *, model, text, task):
        from google.genai import types
        r = await self.client.aio.models.embed_content(
            model=model, contents=text,
            config=types.EmbedContentConfig(task_type=task, output_dimensionality=config.EMBED_DIMS))
        return r.embeddings[0].values


def _retryable(e: Exception):
    """Returns (retry?, user_message). Budget exhaustion is never retried."""
    msg = str(e)
    code = getattr(e, "code", None) or getattr(e, "status_code", None)
    if "budget" in msg.lower():
        return False, "The demo's monthly AI budget is used up. Please try again later."
    if isinstance(e, asyncio.TimeoutError):
        return True, "The AI service took too long to answer. Please try again."
    if code in (429, 500, 502, 503, 504) or any(s in msg for s in ("429", "502", "503", "UNAVAILABLE", "RESOURCE_EXHAUSTED")):
        return True, "The AI service is busy right now. Please try again in a moment."
    return False, "The AI service returned an error. Please try again."


class LLMClient:
    def __init__(self, provider=None, limiter: RateLimiter | None = None, sleep=asyncio.sleep):
        if provider is not None:
            self.provider = provider
        elif config.LLM_PROVIDER == "gemini":
            self.provider = GeminiProvider()
        else:
            from .mock_llm import MockProvider
            self.provider = MockProvider()
        # the mock has no real rate limit; the Alumnx key allows 30 requests a minute
        self.limiter = limiter or RateLimiter(10_000 if self.is_mock else config.GEMINI_RPM)
        self._sleep = sleep
        self._embed_cache: dict = {}

    @property
    def is_mock(self):
        return getattr(self.provider, "name", "") == "mock"

    async def _with_retries(self, fn, patient: bool = False):
        last_msg = "The AI service is unavailable. Please try again."
        for attempt in range(config.LLM_MAX_RETRIES):
            await self.limiter.acquire(patient=patient)
            try:
                return await asyncio.wait_for(fn(), timeout=config.LLM_TIMEOUT_S)
            except LLMUnavailable:
                raise
            except Exception as e:  # noqa: BLE001 - classified below
                retry, last_msg = _retryable(e)
                if not retry:
                    raise (BudgetExhausted if "budget" in last_msg else LLMUnavailable)(last_msg) from e
                if attempt < config.LLM_MAX_RETRIES - 1:
                    await self._sleep(2 ** (attempt + 1) + random.random())
        raise LLMUnavailable(last_msg)

    def _log(self, db, *, conversation_id, message_id, stage, model, i, o, c, t0):
        if db is None:
            return
        db.add(LLMCall(conversation_id=conversation_id, message_id=message_id, stage=stage,
                       model=f"mock({model})" if self.is_mock else model, input_tokens=i, output_tokens=o,
                       cached_tokens=c, cost_usd=estimate_cost(model, i, o, c),
                       latency_ms=int((time.perf_counter() - t0) * 1000)))
        db.commit()

    async def generate(self, db: Session | None, *, conversation_id, message_id, stage, system, messages,
                       tools=None, json_mode=False, max_output_tokens=None, model=None) -> LLMResult:
        model = model or config.MODEL
        t0 = time.perf_counter()
        res = await self._with_retries(lambda: self.provider.generate(
            model=model, system=system, messages=messages, tools=tools, json_mode=json_mode,
            max_output_tokens=max_output_tokens))
        self._log(db, conversation_id=conversation_id, message_id=message_id, stage=stage, model=model,
                  i=res.input_tokens, o=res.output_tokens, c=res.cached_tokens, t0=t0)
        return res

    async def embed(self, db: Session | None, text: str, *, task="RETRIEVAL_QUERY", stage="embed_query",
                    conversation_id=None, message_id=None) -> list[float]:
        key = (task, text.strip().lower())
        if key in self._embed_cache:  # repeated questions cost nothing
            return self._embed_cache[key]
        t0 = time.perf_counter()
        vec = await self._with_retries(lambda: self.provider.embed(model=config.EMBED_MODEL, text=text, task=task),
                                       patient=(stage == "embed_chunk"))
        vec = normalise(vec)
        self._log(db, conversation_id=conversation_id, message_id=message_id, stage=stage, model=config.EMBED_MODEL,
                  i=max(1, len(text) // 4), o=0, c=0, t0=t0)
        if len(self._embed_cache) > 2000:
            self._embed_cache.clear()
        self._embed_cache[key] = vec
        return vec
