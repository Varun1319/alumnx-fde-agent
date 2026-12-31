import hmac
import logging
import re
import time
from datetime import datetime, timezone
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import BackgroundTasks, Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from sqlalchemy import func
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlalchemy.orm import Session

from . import agent as agent_mod
from . import analytics, config
from .db import PGVECTOR, Conversation, Feedback, LLMCall, Message, SentimentEval, SessionLocal, get_db, init_db
from .jobs import get_jobs_client
from .kb_store import KnowledgeBase
from .llm import LLMClient, LLMUnavailable
from .resume import BadUpload

log = logging.getLogger("alumnx")
state: dict = {}


@asynccontextmanager
async def lifespan(app):
    init_db()
    llm = LLMClient()
    kb = KnowledgeBase()
    db = SessionLocal()
    try:
        info = await kb.load(db, llm)
        log.info("knowledge base ready: %s", info)
    finally:
        db.close()
    state.update(llm=llm, kb=kb, agent=agent_mod.Agent(llm, kb, get_jobs_client()))
    yield


app = FastAPI(title="Alumnx AI Labs Agent", lifespan=lifespan)
_hits: dict = defaultdict(deque)


def client_ip(request: Request) -> str:
    """Right-most X-Forwarded-For entry: the one the hosting proxy appended, which clients can't forge."""
    xff = request.headers.get("x-forwarded-for", "")
    return xff.split(",")[-1].strip() if xff else (request.client.host if request.client else "?")


def rate_limit(request: Request):
    ip = client_ip(request)
    q, t = _hits[ip], time.time()
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= config.RATE_LIMIT_PER_MIN:
        raise HTTPException(429, "You're sending messages quickly. Please wait a few seconds.")
    q.append(t)


def spend_cap(db: Session = Depends(get_db)):
    """Stops all model calls for the day once the daily cap is reached (protects the shared credit)."""
    start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    spent = db.query(func.coalesce(func.sum(LLMCall.cost_usd), 0.0)).filter(LLMCall.created_at >= start).scalar() or 0.0
    if spent >= config.DAILY_COST_CAP_USD:
        raise HTTPException(503, "This demo has reached today's AI usage limit. Please try again tomorrow.")


def require_admin(x_admin_token: str = Header(default=""), key: str = ""):
    """The dashboard shows every conversation, so it needs ADMIN_TOKEN when one is configured."""
    if config.ADMIN_TOKEN and not hmac.compare_digest((x_admin_token or key).encode(), config.ADMIN_TOKEN.encode()):
        raise HTTPException(401, "Dashboard access key required.")


def user_id(x_user_id: str = Header(default="")):
    if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", x_user_id or ""):
        raise HTTPException(400, "Missing or invalid X-User-Id header.")
    return x_user_id


def own_conversation(conv_id: str, uid: str, db: Session) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if not conv or conv.user_id != uid:  # users can only open their own chats
        raise HTTPException(404, "Conversation not found.")
    return conv


def msg_out(m: Message):
    return {"id": m.id, "role": m.role, "kind": m.kind, "content": m.content, "payload": m.payload,
            "category": m.category, "created_at": m.created_at.isoformat()}


async def _analyze(conv_id: str):
    db = SessionLocal()
    try:
        await agent_mod.analyze_turn(db, state["llm"], conv_id)
    finally:
        db.close()


def _drop_unanswered(db: Session, conv: Conversation, before: set):
    """A turn that failed leaves no half-saved user message behind (the UI restores the typed text)."""
    db.rollback()
    db.expire(conv)
    for m in list(conv.messages):
        if m.id not in before:
            db.delete(m)
    db.commit()


class ChatIn(BaseModel):
    text: str


class FeedbackIn(BaseModel):
    message_id: int
    rating: str


@app.get("/api/health")
def health():
    return {"ok": True, "llm": "mock" if state["llm"].is_mock else "gemini", "model": config.MODEL,
            "jobs": "mcp" if config.JOBS_PROVIDER == "mcp" and config.ALUMNX_MCP_URL else "mock",
            "kb_chunks": len(state["kb"].chunks), "dashboard_locked": bool(config.ADMIN_TOKEN), "vector_store": "pgvector" if PGVECTOR["enabled"] else "in-memory"}


@app.get("/api/conversations")
def list_conversations(uid: str = Depends(user_id), db: Session = Depends(get_db)):
    rows = db.query(Conversation).filter(Conversation.user_id == uid).order_by(Conversation.updated_at.desc()).limit(50).all()
    return [{"id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat(),
             "preview": c.messages[-1].content[:80] if c.messages else ""} for c in rows]


@app.post("/api/conversations", dependencies=[Depends(rate_limit)])
def create_conversation(uid: str = Depends(user_id), db: Session = Depends(get_db)):
    c = Conversation(user_id=uid)
    db.add(c)
    db.commit()
    return {"id": c.id, "title": c.title}


@app.get("/api/conversations/{conv_id}")
def get_conversation(conv_id: str, uid: str = Depends(user_id), db: Session = Depends(get_db)):
    c = own_conversation(conv_id, uid, db)
    fb = {f.message_id: f.rating for f in db.query(Feedback).filter(Feedback.conversation_id == c.id).order_by(Feedback.id)}
    return {"id": c.id, "title": c.title, "has_resume": bool(c.profile_json),
            "messages": [{**msg_out(m), "feedback": fb.get(m.id)} for m in c.messages],
            "usage": analytics.usage_for_conversation(db, c.id)}


@app.delete("/api/conversations/{conv_id}")
def delete_conversation(conv_id: str, uid: str = Depends(user_id), db: Session = Depends(get_db)):
    c = own_conversation(conv_id, uid, db)
    for model in (Feedback, LLMCall, SentimentEval):
        db.query(model).filter(model.conversation_id == c.id).delete()
    db.delete(c)
    db.commit()
    return {"ok": True}


@app.post("/api/conversations/{conv_id}/messages", dependencies=[Depends(rate_limit), Depends(spend_cap)])
async def send_message(conv_id: str, body: ChatIn, bg: BackgroundTasks, uid: str = Depends(user_id),
                       db: Session = Depends(get_db)):
    if not body.text.strip():
        raise HTTPException(400, "Message is empty.")
    c = own_conversation(conv_id, uid, db)
    before = {m.id for m in c.messages}
    try:
        u, a = await agent_mod.handle_text(db, state["agent"], c, body.text)
    except LLMUnavailable as e:
        _drop_unanswered(db, c, before)
        raise HTTPException(503, str(e))
    except Exception:
        log.exception("chat failed")
        _drop_unanswered(db, c, before)
        raise HTTPException(502, "Something went wrong on our side. Please try again.")
    bg.add_task(_analyze, c.id)
    return {"user": msg_out(u), "assistant": msg_out(a), "usage": analytics.usage_for_conversation(db, c.id)}


@app.post("/api/conversations/{conv_id}/resume", dependencies=[Depends(rate_limit), Depends(spend_cap)])
async def upload_resume(conv_id: str, bg: BackgroundTasks, file: UploadFile = File(...),
                        uid: str = Depends(user_id), db: Session = Depends(get_db)):
    c = own_conversation(conv_id, uid, db)
    data = await file.read(config.MAX_UPLOAD_BYTES + 1)  # bounded read, then reject if too big
    before = {m.id for m in c.messages}
    try:
        u, a = await agent_mod.handle_resume(db, state["agent"], c, file.filename or "resume", data)
    except BadUpload as e:
        raise HTTPException(400, str(e))
    except LLMUnavailable as e:
        _drop_unanswered(db, c, before)
        raise HTTPException(503, str(e))
    except Exception:
        log.exception("resume flow failed")
        _drop_unanswered(db, c, before)
        raise HTTPException(502, "Something went wrong reading that resume. Please try again.")
    bg.add_task(_analyze, c.id)
    return {"user": msg_out(u), "assistant": msg_out(a), "usage": analytics.usage_for_conversation(db, c.id)}


@app.post("/api/conversations/{conv_id}/feedback")
def feedback(conv_id: str, body: FeedbackIn, uid: str = Depends(user_id), db: Session = Depends(get_db)):
    c = own_conversation(conv_id, uid, db)
    if body.rating not in {"happy", "neutral", "not_happy"}:
        raise HTTPException(400, "rating must be happy, neutral or not_happy")
    m = db.get(Message, body.message_id)
    if not m or m.conversation_id != c.id or m.role != "assistant":
        raise HTTPException(404, "Message not found.")
    db.query(Feedback).filter(Feedback.message_id == m.id).delete()  # one rating per message, changeable
    db.add(Feedback(conversation_id=c.id, message_id=m.id, rating=body.rating))
    db.commit()
    return {"ok": True}


@app.get("/api/analytics", dependencies=[Depends(require_admin)])
def get_analytics(db: Session = Depends(get_db)):
    return analytics.dashboard(db)


@app.get("/api/analytics/conversations/{conv_id}", dependencies=[Depends(require_admin)])
def analytics_conversation(conv_id: str, db: Session = Depends(get_db)):
    c = db.get(Conversation, conv_id)
    if not c:
        raise HTTPException(404, "Conversation not found.")
    return {"id": c.id, "title": c.title, "usage": analytics.usage_for_conversation(db, c.id),
            "messages": [msg_out(m) for m in c.messages]}


# Serve the built React app (frontend/dist) from the same service: one URL, one container.
DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (DIST / path).resolve()
        if path and f.is_file() and DIST in f.parents:
            return FileResponse(f)
        return FileResponse(DIST / "index.html")
