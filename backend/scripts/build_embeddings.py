"""Refresh app/kb_embeddings.json after the Knowledge Base or the chunker changes.

Reuses vectors for unchanged chunks (matched by content hash) and embeds only new ones, so a fresh
deploy needs zero embedding calls. Usage: cd backend && python scripts/build_embeddings.py
"""
import asyncio
import hashlib
import json
import sys

sys.path.insert(0, ".")
from app import config  # noqa: E402
from app.kb_chunker import chunk_markdown  # noqa: E402
from app.llm import LLMClient  # noqa: E402


async def main():
    path = config.BASE_DIR / "kb_embeddings.json"
    old = json.loads(path.read_text())["vectors"] if path.exists() else {}
    llm = LLMClient()
    assert not llm.is_mock, "set GEMINI_FDE_TALENT_HUNT_KEY (or GEMINI_API_KEY) first"
    chunks = chunk_markdown((config.BASE_DIR / "kb_source.md").read_text(encoding="utf-8"))
    vectors, new = {}, 0
    for c in chunks:
        h = hashlib.sha256(c.text.encode()).hexdigest()[:16]
        if h in old:
            vectors[h] = old[h]
        else:
            vectors[h] = [round(x, 6) for x in await llm.embed(None, c.text, task="RETRIEVAL_DOCUMENT", stage="embed_chunk")]
            new += 1
    path.write_text(json.dumps({"model": config.EMBED_MODEL, "dims": config.EMBED_DIMS, "vectors": vectors}))
    print(f"{len(chunks)} chunks, {new} newly embedded, {len(chunks) - new} reused -> {path.name}")

asyncio.run(main())
