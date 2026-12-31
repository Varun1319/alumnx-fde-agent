"""Structure-aware chunking of the Alumnx Knowledge Base (Markdown export of the Google Doc).

Strategy
1. Split on the document's own headings (H1 section > H2 subsection > H3 topic). Each heading
   block is one unit of meaning ("3.1 AI FDE Accelerator > The two plans"), which is also how
   users ask questions.
2. Never split inside a table row or a bullet. A table that is too big is split by row groups and
   every piece repeats the header row, so "Week 4 | RAG | ..." never loses its column names.
3. Prefix every chunk with its breadcrumb path. The embedding then knows that "₹25,000" belongs
   to "Programs > Fees", and the model can cite the section.
4. Merge blocks under MIN_TOKENS into the previous block of the same H1 section (a 2-line
   "Connect" block is useless alone). Split blocks over MAX_TOKENS at paragraph boundaries.
5. No overlap: boundaries are semantic, so overlap would only duplicate tokens in the prompt.
"""
import hashlib
import re
from dataclasses import dataclass, field

MIN_TOKENS = 60
MAX_TOKENS = 450

HEADING = re.compile(r"^(#{1,3})\s+(.*)$")


def est_tokens(text: str) -> int:
    """~4 characters per token for English; calibrated against Gemini count_tokens in scripts."""
    return max(1, round(len(text) / 4))


def clean_heading(h: str) -> str:
    h = re.sub(r"[*_]", "", h).replace("\\", "")
    return re.sub(r"\s+", " ", h).strip()


def clean_body(t: str) -> str:
    t = t.replace("\\", "")
    t = re.sub(r"\*\*(.+?)\*\*", r"\1", t)          # bold
    t = re.sub(r"(?<!\*)\*(?!\s)(.+?)(?<!\s)\*", r"\1", t)  # italics
    t = re.sub(r"!\[.*?\]\(.*?\)|!\[.*?\]\[.*?\]", "", t)  # inline / reference images
    t = re.sub(r"^\[image\d+\]:.*$", "", t, flags=re.M)  # base64 image definitions
    # table separator rows ("| :---- | :---- |"), removed with their newline so the header stays
    # attached to its rows
    t = re.sub(r"\n[ \t]*\|[\s:|-]*-{3,}[\s:|-]*\|[ \t]*(?=\n|$)", "", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


@dataclass
class Chunk:
    id: str
    path: list[str]
    body: str
    meta: dict = field(default_factory=dict)

    @property
    def section(self) -> str:
        return " > ".join(self.path)

    @property
    def text(self) -> str:
        """What gets embedded and what the model sees."""
        return f"[{self.section}]\n{self.body}"

    @property
    def tokens(self) -> int:
        return est_tokens(self.text)


def _blocks(md: str):
    """Yield (path, body) for every heading block, in document order."""
    path, buf = ["Overview"], []
    for line in md.splitlines():
        m = HEADING.match(line)
        if m:
            if "".join(buf).strip():
                yield list(path), "\n".join(buf)
            level, title = len(m.group(1)), clean_heading(m.group(2))
            path = path[: level - 1] + [title] if level > 1 else [title]
            buf = []
        else:
            buf.append(line)
    if "".join(buf).strip():
        yield list(path), "\n".join(buf)


def _split_large(body: str) -> list[str]:
    """Split an oversized block at paragraph / table-row boundaries. A table that is too big is cut
    into row groups and every group starts with the table's header row."""
    units: list[str] = []
    for para in re.split(r"\n\s*\n", body):
        lines = [l for l in para.splitlines() if l.strip()]
        if lines and lines[0].lstrip().startswith("|") and est_tokens(para) > MAX_TOKENS // 2:
            header, group = lines[0], []
            for row in lines[1:]:
                if group and est_tokens("\n".join([header] + group + [row])) > MAX_TOKENS:
                    units.append("\n".join([header] + group))
                    group = []
                group.append(row)
            if group:
                units.append("\n".join([header] + group))
        else:
            units.append(para)
    parts, cur = [], []
    for u in units:
        is_table_group = u.lstrip().startswith("|")
        if cur and (est_tokens("\n\n".join(cur + [u])) > MAX_TOKENS or is_table_group and cur[-1].lstrip().startswith("|")):
            parts.append("\n\n".join(cur))
            cur = []
        cur.append(u)
    if cur:
        parts.append("\n\n".join(cur))
    return parts


def chunk_markdown(md: str) -> list[Chunk]:
    raw = [(p, clean_body(b)) for p, b in _blocks(md)]
    raw = [(p, b) for p, b in raw if b]

    # merge tiny blocks into the previous block of the same top-level section
    merged: list[tuple[list[str], str]] = []
    for p, b in raw:
        if merged and est_tokens(b) < MIN_TOKENS and merged[-1][0][0] == p[0]:
            prev_p, prev_b = merged[-1]
            label = p[-1] if p != prev_p else ""
            merged[-1] = (prev_p, prev_b + (f"\n\n{label}:\n" if label else "\n\n") + b)
        else:
            merged.append((p, b))

    # a tiny block that opens a section (e.g. a one-line intro) is merged into the next block
    out: list[tuple[list[str], str]] = []
    carry = None
    for p, b in merged:
        if carry and carry[0][0] == p[0]:
            b = carry[1] + "\n\n" + b
        elif carry:
            out.append(carry)
        carry = None
        if est_tokens(b) < MIN_TOKENS:
            carry = (p, b)
        else:
            out.append((p, b))
    if carry:
        out.append(carry)
    merged = out

    chunks: list[Chunk] = []
    for p, b in merged:
        pieces = _split_large(b) if est_tokens(b) > MAX_TOKENS else [b]
        for i, piece in enumerate(pieces):
            full = re.sub(r"[^a-z0-9]+", "-", " ".join(p).lower()).strip("-")
            # readable prefix + hash of the full path: long paths can share their first 40 characters
            slug = f"{full[:40].rstrip('-')}-{hashlib.sha1(full.encode()).hexdigest()[:6]}"
            chunks.append(Chunk(id=f"{slug}-{i}" if len(pieces) > 1 else slug, path=p, body=piece,
                                meta={"part": i + 1, "parts": len(pieces)}))
    return chunks


if __name__ == "__main__":  # python -m app.kb_chunker
    from pathlib import Path

    md = (Path(__file__).parent / "kb_source.md").read_text(encoding="utf-8")
    cs = chunk_markdown(md)
    for c in cs:
        print(f"{c.tokens:4d}  {c.section}" + (f"  (part {c.meta['part']}/{c.meta['parts']})" if c.meta["parts"] > 1 else ""))
    print(f"\n{len(cs)} chunks, {sum(c.tokens for c in cs)} tokens total, "
          f"avg {sum(c.tokens for c in cs) // len(cs)}, max {max(c.tokens for c in cs)}")
