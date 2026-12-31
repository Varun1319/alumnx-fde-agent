"""Knowledge Base store: ingestion (chunk -> embed -> store) and hybrid retrieval.

Ingestion runs at startup and is idempotent: each chunk has a content hash, and only new or changed
chunks are embedded. Embeddings for the current KB ship in app/kb_embeddings.json (same model,
gemini-embedding-2), so a fresh deploy needs zero embedding calls and no rate-limit budget.

Retrieval (answer inside the retrieved chunks for 22/22 answerable questions in docs/EVAL.md, ~780 tokens):
  1. vector ranking  - pgvector cosine distance on Postgres, in-memory cosine on SQLite
  2. keyword ranking - BM25 over the 40 chunks, in memory (exact names, amounts, "GST")
  3. hybrid ranking  - reciprocal rank fusion of 1 and 2
  4. final set       - top 3 by vector + top 3 by hybrid, de-duplicated, max 5 chunks
  5. off-topic gate  - best cosine below 0.58 -> "no relevant section" (off-topic scored <= 0.57,
                       KB questions >= 0.62). Related-but-unanswered questions (refund, EMI) score
                       like real ones, so the prompt rule handles those, not this gate.
"""
import hashlib
import json
import math
import re

from sqlalchemy import text as sql
from sqlalchemy.orm import Session

from . import config
from .db import PGVECTOR, KBChunk
from .kb_chunker import chunk_markdown

TOKEN_RE = re.compile(r"[a-z0-9₹,]+")


def _tok(s: str):
    return TOKEN_RE.findall(s.lower())


def _hash(s: str) -> str:
    return hashlib.sha256(s.encode()).hexdigest()[:16]


class KnowledgeBase:
    def __init__(self):
        self.chunks: list[dict] = []   # {id, section, body, text, tokens, vec}
        self._docs, self._df, self._avg = [], {}, 1.0

    # ------------------------------------------------------------------ ingestion
    async def load(self, db: Session, llm) -> dict:
        md = (config.BASE_DIR / "kb_source.md").read_text(encoding="utf-8")
        cached = {}
        cache_file = config.BASE_DIR / "kb_embeddings.json"
        if cache_file.exists() and not llm.is_mock:
            data = json.loads(cache_file.read_text())
            if data.get("model") == config.EMBED_MODEL and data.get("dims") == config.EMBED_DIMS:
                cached = data["vectors"]

        existing = {c.id: c for c in db.query(KBChunk).all()}
        seen, embedded = set(), 0
        self.chunks = []
        for ch in chunk_markdown(md):
            h = _hash(ch.text)
            row = existing.get(ch.id)
            if row and row.content_hash == h and row.embedding_json:
                vec = json.loads(row.embedding_json)
            elif h in cached:
                vec = cached[h]
            else:
                vec = await llm.embed(db, ch.text, task="RETRIEVAL_DOCUMENT", stage="embed_chunk")
                embedded += 1
            if not row or row.content_hash != h or not row.embedding_json:
                row = row or KBChunk(id=ch.id)
                row.content_hash, row.section, row.body, row.tokens = h, ch.section, ch.body, ch.tokens
                row.embedding_json = json.dumps(vec)
                db.merge(row)
            seen.add(ch.id)
            self.chunks.append({"id": ch.id, "section": ch.section, "body": ch.body, "text": ch.text,
                                "tokens": ch.tokens, "vec": vec})
        for stale in set(existing) - seen:
            db.query(KBChunk).filter(KBChunk.id == stale).delete()
        db.commit()

        if PGVECTOR["enabled"]:  # keep the pgvector column in sync
            for c in self.chunks:
                db.execute(sql("UPDATE kb_chunks SET embedding = CAST(:v AS vector) WHERE id = :id"),
                           {"v": "[" + ",".join(f"{x:.6f}" for x in c["vec"]) + "]", "id": c["id"]})
            db.commit()

        self._docs = [_tok(c["text"]) for c in self.chunks]
        self._avg = sum(map(len, self._docs)) / max(len(self._docs), 1)
        self._df = {}
        for d in self._docs:
            for w in set(d):
                self._df[w] = self._df.get(w, 0) + 1
        return {"chunks": len(self.chunks), "embedded_now": embedded}

    # ------------------------------------------------------------------ retrieval
    def _bm25(self, query: str) -> list[float]:
        n, qs, out = len(self._docs), _tok(query), []
        for d in self._docs:
            s = 0.0
            for w in qs:
                f = d.count(w)
                if f:
                    idf = math.log(1 + (n - self._df[w] + 0.5) / (self._df[w] + 0.5))
                    s += idf * f * 2.2 / (f + 1.2 * (1 - 0.75 + 0.75 * len(d) / self._avg))
            out.append(s)
        return out

    def _vector_rank(self, db: Session, qv: list[float]) -> list[tuple[int, float]]:
        """[(chunk_index, cosine)] best first."""
        if PGVECTOR["enabled"]:
            idx = {c["id"]: i for i, c in enumerate(self.chunks)}
            rows = db.execute(sql(
                "SELECT id, 1 - (embedding <=> CAST(:q AS vector)) AS sim FROM kb_chunks "
                "WHERE embedding IS NOT NULL ORDER BY embedding <=> CAST(:q AS vector) LIMIT 10"),
                {"q": "[" + ",".join(f"{x:.6f}" for x in qv) + "]"}).fetchall()
            return [(idx[r[0]], float(r[1])) for r in rows if r[0] in idx]
        sims = [(i, sum(a * b for a, b in zip(qv, c["vec"]))) for i, c in enumerate(self.chunks)]
        return sorted(sims, key=lambda x: -x[1])

    async def search(self, db: Session, llm, query: str, *, conversation_id=None, message_id=None) -> dict:
        query = (query or "").strip()[:500]
        if not query or not self.chunks:
            return {"results": [], "note": "no relevant section in the knowledge base"}
        qv = await llm.embed(db, query, conversation_id=conversation_id, message_id=message_id)
        vr = self._vector_rank(db, qv)
        best_sim = vr[0][1] if vr else 0.0
        gate = 0.15 if llm.is_mock else config.OFF_TOPIC_MIN_SIM  # calibrated for gemini-embedding-2
        if best_sim < gate:
            return {"results": [], "note": "no relevant section in the knowledge base", "best_similarity": round(best_sim, 3)}

        bm = self._bm25(query)
        br = sorted(range(len(self.chunks)), key=lambda i: -bm[i])
        rrf = {}
        for rank, (i, _) in enumerate(vr):
            rrf[i] = rrf.get(i, 0) + 1 / (60 + rank)
        for rank, i in enumerate(br):
            rrf[i] = rrf.get(i, 0) + 1 / (60 + rank)
        hybrid = sorted(rrf, key=lambda i: -rrf[i])

        picked = list(dict.fromkeys([i for i, _ in vr[:config.RETRIEVE_VECTOR_K]] + hybrid[:config.RETRIEVE_HYBRID_K]))
        picked = picked[:config.RETRIEVE_MAX]
        return {"results": [{"section": self.chunks[i]["section"], "text": self.chunks[i]["body"]} for i in picked],
                "best_similarity": round(best_sim, 3)}
