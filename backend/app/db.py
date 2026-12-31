import json
import os
import uuid
from datetime import datetime, timezone

from sqlalchemy import (Column, DateTime, Float, ForeignKey, Integer, String, Text, create_engine,
                        text)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker

from . import config

Base = declarative_base()


def now():
    return datetime.now(timezone.utc)


def new_id():
    return uuid.uuid4().hex


class Conversation(Base):
    __tablename__ = "conversations"
    id = Column(String, primary_key=True, default=new_id)
    user_id = Column(String, index=True, nullable=False)
    title = Column(String, default="New chat")
    profile_json = Column(Text, default="")  # anonymised structured profile; the resume itself is never stored
    created_at = Column(DateTime(timezone=True), default=now)
    updated_at = Column(DateTime(timezone=True), default=now, onupdate=now)
    messages = relationship("Message", back_populates="conversation", order_by="Message.id",
                            cascade="all, delete-orphan")

    @property
    def profile(self):
        return json.loads(self.profile_json) if self.profile_json else None


class Message(Base):
    __tablename__ = "messages"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, ForeignKey("conversations.id"), index=True)
    role = Column(String)                 # user | assistant
    kind = Column(String, default="text")  # text | resume | jobs
    content = Column(Text)
    payload_json = Column(Text, default="")  # job cards, file name, tool trace
    category = Column(String, default="")    # set by the turn analyzer on user messages
    created_at = Column(DateTime(timezone=True), default=now)
    conversation = relationship("Conversation", back_populates="messages")

    @property
    def payload(self):
        return json.loads(self.payload_json) if self.payload_json else None


class LLMCall(Base):
    """One row per model call (generation or embedding). The single source for every cost figure."""
    __tablename__ = "llm_calls"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, index=True, nullable=True)
    message_id = Column(Integer, index=True, nullable=True)  # the user message that triggered it
    stage = Column(String, index=True)  # agent | rerank | resume_profile | analyzer | embed_query | embed_chunk
    model = Column(String)
    input_tokens = Column(Integer, default=0)
    output_tokens = Column(Integer, default=0)
    cached_tokens = Column(Integer, default=0)
    cost_usd = Column(Float, default=0.0)
    latency_ms = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=now, index=True)


class Feedback(Base):
    """Human-provided feedback (source = human)."""
    __tablename__ = "feedback"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, ForeignKey("conversations.id"), index=True)
    message_id = Column(Integer, index=True)
    rating = Column(String)  # happy | neutral | not_happy
    created_at = Column(DateTime(timezone=True), default=now)


class SentimentEval(Base):
    """AI-evaluated sentiment (source = ai). Latest row per conversation is the current value."""
    __tablename__ = "sentiment_evals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String, ForeignKey("conversations.id"), index=True)
    sentiment = Column(String)
    confidence = Column(Float, default=0.0)
    reason = Column(Text, default="")
    message_count = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=now)


class KBChunk(Base):
    """Knowledge Base chunks. On Postgres the vector also lives in a pgvector column (see kb_store)."""
    __tablename__ = "kb_chunks"
    id = Column(String, primary_key=True)     # stable slug from the heading path
    content_hash = Column(String, index=True)  # re-embed only when this changes
    section = Column(Text)
    body = Column(Text)
    tokens = Column(Integer, default=0)
    embedding_json = Column(Text)              # portable copy, used on SQLite and for warm start


def _make_engine():
    kwargs = {}
    if config.DATABASE_URL.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        path = config.DATABASE_URL.replace("sqlite:///", "")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    else:
        kwargs["pool_pre_ping"] = True
    return create_engine(config.DATABASE_URL, **kwargs)


engine = _make_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


PGVECTOR = {"enabled": False}


def init_db():
    Base.metadata.create_all(engine)
    if config.IS_POSTGRES:
        try:
            with engine.begin() as conn:
                conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
                conn.execute(text(f"ALTER TABLE kb_chunks ADD COLUMN IF NOT EXISTS embedding vector({config.EMBED_DIMS})"))
            PGVECTOR["enabled"] = True
        except Exception:  # a host without pgvector still works: search falls back to in-memory cosine
            import logging
            logging.getLogger("alumnx").warning("pgvector unavailable; using in-memory vector search")


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
