from collections import defaultdict

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import config
from .db import Conversation, Feedback, LLMCall, Message, SentimentEval


def usage_for_conversation(db: Session, conv_id: str):
    """Token and cost breakdown for one conversation: total, per stage, and per user query (with stages)."""
    rows = db.query(LLMCall).filter(LLMCall.conversation_id == conv_id).all()
    by_stage = defaultdict(lambda: {"input_tokens": 0, "output_tokens": 0, "cached_tokens": 0, "cost_usd": 0.0, "calls": 0})
    by_msg = defaultdict(lambda: {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "stages": {}})
    tot = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}
    for r in rows:
        s = by_stage[r.stage]
        s["input_tokens"] += r.input_tokens; s["output_tokens"] += r.output_tokens
        s["cached_tokens"] += r.cached_tokens; s["cost_usd"] += r.cost_usd; s["calls"] += 1
        tot["input_tokens"] += r.input_tokens; tot["output_tokens"] += r.output_tokens; tot["cost_usd"] += r.cost_usd
        if r.message_id:
            m = by_msg[r.message_id]
            m["input_tokens"] += r.input_tokens; m["output_tokens"] += r.output_tokens; m["cost_usd"] += r.cost_usd
            st = m["stages"].setdefault(r.stage, {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0})
            st["calls"] += 1; st["input_tokens"] += r.input_tokens; st["output_tokens"] += r.output_tokens; st["cost_usd"] += r.cost_usd
    inr = config.USD_TO_INR
    for m in by_msg.values():
        m["cost_inr"] = round(m["cost_usd"] * inr, 4)
        m["cost_usd"] = round(m["cost_usd"], 6)
        for st in m["stages"].values():
            st["cost_usd"] = round(st["cost_usd"], 6)
    return {
        "total": {**tot, "cost_usd": round(tot["cost_usd"], 6), "cost_inr": round(tot["cost_usd"] * inr, 4)},
        "by_stage": [{"stage": k, **v, "cost_usd": round(v["cost_usd"], 6)} for k, v in by_stage.items()],
        "by_message": {str(k): v for k, v in by_msg.items()},
        "usd_to_inr": inr,
    }


def _latest_ai_sentiment(db: Session) -> dict:
    sub = db.query(SentimentEval.conversation_id, func.max(SentimentEval.id).label("mid")) \
            .group_by(SentimentEval.conversation_id).subquery()
    rows = db.query(SentimentEval).join(sub, SentimentEval.id == sub.c.mid).all()
    return {r.conversation_id: r for r in rows}


def dashboard(db: Session):
    convs = db.query(Conversation).all()
    n_msgs = db.query(func.count(Message.id)).filter(Message.role == "user").scalar() or 0

    cats = defaultdict(int)
    for cat, n in db.query(Message.category, func.count(Message.id)) \
                    .filter(Message.role == "user", Message.category != "").group_by(Message.category):
        cats[cat] = n

    ai = _latest_ai_sentiment(db)
    ai_dist = defaultdict(int)
    for r in ai.values():
        ai_dist[r.sentiment] += 1
    human_dist = defaultdict(int)
    for rating, n in db.query(Feedback.rating, func.count(Feedback.id)).group_by(Feedback.rating):
        human_dist[rating] = n

    tok = db.query(func.coalesce(func.sum(LLMCall.input_tokens), 0), func.coalesce(func.sum(LLMCall.output_tokens), 0),
                   func.coalesce(func.sum(LLMCall.cost_usd), 0.0), func.count(LLMCall.id)).one()
    stage_rows = db.query(LLMCall.stage, func.sum(LLMCall.input_tokens), func.sum(LLMCall.output_tokens),
                          func.sum(LLMCall.cost_usd), func.count(LLMCall.id)).group_by(LLMCall.stage).all()
    by_day = defaultdict(lambda: [0, 0.0])
    for r in db.query(LLMCall.created_at, LLMCall.input_tokens, LLMCall.output_tokens, LLMCall.cost_usd).all():
        d = r.created_at.strftime("%Y-%m-%d")
        by_day[d][0] += r.input_tokens + r.output_tokens
        by_day[d][1] += r.cost_usd

    per_conv_cost = dict(db.query(LLMCall.conversation_id, func.sum(LLMCall.cost_usd)).group_by(LLMCall.conversation_id).all())
    per_conv_tok = {c: (i or 0) + (o or 0) for c, i, o in
                    db.query(LLMCall.conversation_id, func.sum(LLMCall.input_tokens), func.sum(LLMCall.output_tokens))
                      .group_by(LLMCall.conversation_id)}
    human_by_conv = defaultdict(list)
    for f in db.query(Feedback).order_by(Feedback.id).all():
        human_by_conv[f.conversation_id].append(f.rating)
    counts = dict(db.query(Message.conversation_id, func.count(Message.id)).group_by(Message.conversation_id).all())
    convs = [c for c in convs if counts.get(c.id, 0) > 0]  # a "+ New chat" click nobody typed in is not a conversation

    table = []
    for c in sorted(convs, key=lambda c: c.updated_at, reverse=True):
        a = ai.get(c.id)
        h = human_by_conv.get(c.id, [])
        table.append({
            "id": c.id, "title": c.title, "updated_at": c.updated_at.isoformat(), "messages": counts.get(c.id, 0),
            "tokens": int(per_conv_tok.get(c.id, 0)), "cost_usd": round(per_conv_cost.get(c.id) or 0, 6),
            "ai_sentiment": a.sentiment if a else None, "ai_reason": a.reason if a else None,
            "human_feedback": h[-1] if h else None, "human_feedback_count": len(h),
            "has_resume": bool(c.profile_json),
        })

    return {
        "totals": {"conversations": len(convs), "user_messages": n_msgs, "input_tokens": int(tok[0]),
                   "output_tokens": int(tok[1]), "cost_usd": round(float(tok[2]), 6), "llm_calls": int(tok[3]),
                   "avg_cost_per_conversation_usd": round(float(tok[2]) / len(convs), 6) if convs else 0,
                   "cost_inr": round(float(tok[2]) * config.USD_TO_INR, 3), "usd_to_inr": config.USD_TO_INR,
                   "model": config.MODEL},
        "question_categories": [{"category": k, "count": v} for k, v in sorted(cats.items(), key=lambda x: -x[1])],
        "sentiment": {"ai_evaluated": dict(ai_dist), "human_provided": dict(human_dist)},
        "cost_by_stage": [{"stage": s, "input_tokens": int(i or 0), "output_tokens": int(o or 0),
                           "cost_usd": round(float(c or 0), 6), "calls": int(n)} for s, i, o, c, n in stage_rows],
        "usage_by_day": [{"day": d, "tokens": v[0], "cost_usd": round(v[1], 6)} for d, v in sorted(by_day.items())],
        "conversations": table,
    }
