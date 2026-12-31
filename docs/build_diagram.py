"""Builds the architecture flowchart (architecture.svg / .pdf / .png). v2: tool-calling agent + RAG.

Hand-placed layout so every connector is orthogonal and nothing crosses.
Run: python docs/build_diagram.py   (needs: pip install cairosvg)
"""
from pathlib import Path

import cairosvg

OUT = Path(__file__).resolve().parent
W, H = 1440, 1090
FONT = "Lato, Helvetica, Arial, sans-serif"
INK, SUB, LINE, PURPLE = "#0F172A", "#64748B", "#94A3B8", "#8B5CF6"
C = {  # fill, stroke
    "user": ("#ECFDF5", "#10B981"),
    "step": ("#FFFFFF", "#CBD5E1"),
    "agent": ("#FFFBEB", "#F59E0B"),
    "tool": ("#F0FDFA", "#14B8A6"),
    "ext": ("#F5F3FF", "#8B5CF6"),
    "obs": ("#FFF7ED", "#FB923C"),
    "data": ("#F8FAFC", "#94A3B8"),
}
el = []


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def text(x, y, s, size=13, weight=400, color=INK, anchor="middle", extra="", font=FONT):
    el.append(f'<text x="{x}" y="{y}" font-family="{font}" font-size="{size}" font-weight="{weight}" '
              f'fill="{color}" text-anchor="{anchor}" {extra}>{esc(s)}</text>')


def pill(cx, y, label):
    pw = 6.6 * len(label) + 18
    el.append(f'<rect x="{cx - pw / 2}" y="{y}" width="{pw}" height="17" rx="8.5" fill="#EFF6FF" stroke="#BFDBFE"/>')
    text(cx, y + 12.5, label, 10.5, 700, "#1D4ED8")


def box(x, y, w, h, title, sub=(), kind="step", model=None, badge=None, dashed=False, mono=False):
    fill, stroke = C[kind]
    dash = ' stroke-dasharray="5 4"' if dashed else ""
    el.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="12" fill="{fill}" stroke="{stroke}" stroke-width="1.6"{dash}/>')
    cx = x + w / 2
    sub = [sub] if isinstance(sub, str) else list(sub)
    n = 1 + len(sub) + (1 if model else 0)
    top = y + h / 2 - (n - 1) * 8.5 + 5
    if mono:
        text(cx, top, title, 13, 700, "#0F766E", font="DejaVu Sans Mono, monospace")
    else:
        text(cx, top, title, 14.5, 700)
    for i, s in enumerate(sub):
        text(cx, top + 17 * (i + 1), s, 11.5, 400, SUB)
    if model:
        pill(cx, top + 17 * (len(sub) + 1) - 11, model)
    if badge:
        el.append(f'<circle cx="{x + 2}" cy="{y + 2}" r="12" fill="{INK}"/>')
        text(x + 2, y + 6.5, badge, 11 if len(badge) == 1 else 10, 700, "#FFFFFF")


def cyl(x, y, w, h, title, sub):
    f, s = C["data"]
    el.append(f'<path d="M {x} {y + 10} A {w / 2} 10 0 0 1 {x + w} {y + 10} L {x + w} {y + h - 10} '
              f'A {w / 2} 10 0 0 1 {x} {y + h - 10} Z" fill="{f}" stroke="{s}" stroke-width="1.6"/>')
    el.append(f'<path d="M {x} {y + 10} A {w / 2} 10 0 0 0 {x + w} {y + 10}" fill="none" stroke="{s}" stroke-width="1.6"/>')
    text(x + w / 2, y + h / 2 + 4, title, 14.5, 700)
    text(x + w / 2, y + h / 2 + 21, sub, 11, 400, SUB)


def path(pts, label=None, lpos=None, color=LINE, dashed=False, both=False, anchor="middle", head=True):
    d = "M " + " L ".join(f"{x} {y}" for x, y in pts)
    dash = ' stroke-dasharray="6 5"' if dashed else ""
    m = "url(#a)" if color == LINE else "url(#ap)"
    end = f' marker-end="{m}"' if head else ""
    start = f' marker-start="{m}"' if both else ""
    el.append(f'<path d="{d}" fill="none" stroke="{color}" stroke-width="1.8"{dash}{end}{start} stroke-linejoin="round"/>')
    if label:
        text(lpos[0], lpos[1], label, 11.5, 700, SUB if color == LINE else color, anchor)


def panel(x, y, w, h, title):
    el.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="#F8FAFC" stroke="#E2E8F0" stroke-width="1.4"/>')
    text(x + 20, y + 27, title, 12.5, 700, SUB, "start", 'letter-spacing="1.2"')


def card(x, y, w, h, title):
    el.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="18" fill="#FFFFFF" stroke="#E2E8F0" stroke-width="1.4"/>')
    text(x + 20, y + 30, title, 12.5, 700, SUB, "start", 'letter-spacing="1.2"')


# ---------------- header ----------------
text(40, 54, "Alumnx AI Labs Assistant: Agent Architecture", 28, 800, INK, "start")
text(40, 83, "FDE Talent Hunt  ·  Varun Kudli  ·  one tool-calling agent on Gemini 3.1 Flash-Lite, RAG over the Alumnx Knowledge Base, "
             "Alumnx Jobs via MCP", 14, 400, SUB, "start")

# ---------------- offline ingestion ----------------
panel(440, 112, 960, 140, "OFFLINE  ·  KB INGESTION  (re-runs only when the Knowledge Base changes)")
iy, ih = 152, 82
box(460, iy, 200, ih, "Alumnx Knowledge Base", ["Google Doc, exported", "as Markdown (keeps headings)"], "ext", dashed=True)
box(700, iy, 210, ih, "Heading-aware chunker", ["H1 > H2 > H3 blocks, tables kept", "whole · 40 chunks · ~190 tok avg"])
box(950, iy, 170, ih, "Embed chunks", ["768-dim, once per change"], model="gemini-embedding-2")
cyl(1160, iy - 4, 220, ih + 8, "PostgreSQL + pgvector", "chunk · section path · vector")
path([(660, iy + ih / 2), (700, iy + ih / 2)])
path([(910, iy + ih / 2), (950, iy + ih / 2)])
path([(1120, iy + ih / 2), (1160, iy + ih / 2)])

# ---------------- agent runtime ----------------
panel(225, 272, 1175, 470, "AGENT RUNTIME  ·  FASTAPI")
R1, R2, R3 = 345, 470, 595        # tool rows
box(40, R2 - 40, 170, 80, "User", ["WhatsApp-style chat", "message or resume"], "user")
box(250, R2 - 40, 170, 80, "Gateway", ["validate · rate limit", "load chat history"], badge="1")
box(250, 568, 170, 86, "Resume upload", ["PDF/DOCX parsed in memory,", "name, email, phone removed,", "profile extracted"],
    badge="R")
pill(335, 657, "3.1 Flash-Lite")

# agent
ax, ay, aw, ah = 470, 380, 270, 180
el.append(f'<rect x="{ax}" y="{ay}" width="{aw}" height="{ah}" rx="14" fill="{C["agent"][0]}" stroke="{C["agent"][1]}" stroke-width="2"/>')
el.append(f'<circle cx="{ax + 2}" cy="{ay + 2}" r="12" fill="{INK}"/>')
text(ax + 2, ay + 6.5, "2", 11, 700, "#FFFFFF")
text(ax + aw / 2, ay + 34, "Agent", 17, 800)
pill(ax + aw / 2, ay + 46, "Gemini 3.1 Flash-Lite · function calling")
for i, s in enumerate(["System prompt: role · answer only from KB", "'not in KB' reply · when to use each tool",
                       "Picks a tool, reads the result, answers", "Memory: last 3 exchanges, no old tool output"]):
    text(ax + aw / 2, ay + 92 + i * 19, s, 11.8, 400, "#475569")

path([(210, R2), (250, R2)])
path([(420, R2), (ax, R2)])
path([(335, R2 + 40), (335, 568)], "file", (343, 540), anchor="start")
path([(420, 600), (520, 600), (520, ay + ah)], "profile saved", (470, 592))

# reply
rx, ry, rw, rh = 470, 640, 270, 74
box(rx, ry, rw, rh, "Reply in chat", ["answer, or job cards with portal links", "cost per message + per conversation"], "user",
    badge="4")
path([(640, ay + ah), (640, ry)])
path([(rx, 690), (125, 690), (125, R2 + 40)], "reply", (300, 706))

# tools
tx, tw, th = 815, 255, 78
box(tx, R1 - th / 2, tw, th, "search_knowledge_base", ["standalone query → 3-5 KB chunks"], "tool", badge="3a", mono=True)
box(tx, R2 - th / 2, tw, th, "search_jobs", ["keywords (+ city) → portal jobs"], "tool", badge="3b", mono=True)
box(tx, R3 - th / 2, tw, th, "match_jobs_to_resume", ["MCP → seniority filter → re-rank", "top 8: fit score · reason · gaps"],
    "tool", badge="3c", mono=True)
pill(tx + tw / 2, R3 + th / 2 - 4, "re-rank: 3.1 Flash-Lite")
bus = 778
path([(ax + aw, R2), (bus, R2)], head=False)
path([(bus, R1), (bus, R3)], head=False)
for r in (R1, R2, R3):
    path([(bus, r), (tx, r)], both=False)
text(bus - 6, R1 - 12, "tool call / result", 11.5, 700, SUB, "end")

# retriever + MCP
gx, gw = 1110, 270
box(gx, R1 - 46, gw, 92, "Hybrid retriever", ["vector (pgvector) + keyword (BM25), RRF", "top-3 vector + top-3 hybrid · ~780 tok"],
    model="query → gemini-embedding-2")
path([(tx + tw, R1), (gx, R1)])
path([(1270, iy + ih + 4), (1270, R1 - 46)], "chunks", (1278, 282), anchor="start")
box(gx, 452, gw, 160, "Alumnx Jobs MCP", ["search_jobs_by_keyword · search_jobs_by_resume", "match_jobs (no seniority filter:", "we add one) · get_recent_jobs", "post_job blocked by allow-list"],
    "ext", dashed=True)
path([(tx + tw, R2), (gx, R2)], "MCP", (1090, R2 - 9), PURPLE, dashed=True, both=True)
path([(tx + tw, R3), (gx, R3)], "MCP", (1090, R3 - 9), PURPLE, dashed=True, both=True)

# ---------------- analytics ----------------
panel(440, 762, 720, 312, "FEEDBACK, COST & ANALYTICS")
oy = 822
cols = [(460, "Token & cost meter", ["every Gemini call:", "stage · tokens · USD"], None),
        (690, "Human feedback", ["Happy · Neutral · Not happy"], None),
        (920, "Turn analyzer", ["AI sentiment + question", "category, after each turn"], "3.1 Flash-Lite")]
for x, t, s, m in cols:
    box(x, oy, 210, 84 if m else 70, t, s, "obs", model=m)
mids = [x + 105 for x, *_ in cols]
path([(705, ry + rh), (705, 802), (mids[0], 802), (mids[0], oy)])
path([(mids[1], 802), (mids[1], oy)])
path([(mids[0], 802), (mids[2], 802), (mids[2], oy)])
for i, m in enumerate(mids):
    path([(m, oy + (84 if i == 2 else 70)), (m, 935)], head=False)
path([(mids[0], 935), (mids[2], 935)], head=False)
path([(mids[1], 935), (mids[1], 960)])
cyl(690, 960, 210, 84, "PostgreSQL", "human & AI sentiment kept separate")
path([(690, 1002), (670, 1002)])
box(460, 965, 210, 74, "Analytics dashboard", ["question types · sentiment", "feedback · tokens & cost"], "user")

# ---------------- cost card ----------------
card(1180, 762, 220, 312, "COST / QUERY (MEASURED)")
text(1200, 824, "KB question", 14, 700, INK, "start")
text(1200, 844, "2 agent calls + 1 analyzer call", 11.5, 400, SUB, "start")
text(1200, 862, "~2,600 input · ~130 output tok", 11.5, 400, SUB, "start")
text(1200, 890, "≈ $0.0008  ·  ≈ ₹0.08", 16, 800, "#047857", "start")
text(1200, 928, "Resume → job matches", 14, 700, INK, "start")
text(1200, 948, "profile + 2 agent + re-rank + analyzer", 11.5, 400, SUB, "start")
text(1200, 966, "~5,000 input · ~1,200 output tok", 11.5, 400, SUB, "start")
text(1200, 994, "≈ $0.0030  ·  ≈ ₹0.28", 16, 800, "#047857", "start")
text(1200, 1028, "30-question eval: 30/30 passed.", 10.5, 400, SUB, "start")
text(1200, 1044, "Flash-Lite $0.25 in / $1.50 out per 1M", 10.5, 400, SUB, "start")
text(1200, 1059, "tok · ₹93.6 per $ · ₹50 ≈ 600 questions", 10.5, 400, SUB, "start")

# ---------------- security card ----------------
card(40, 762, 380, 312, "SECURITY & RELIABILITY")
items = ["API key + MCP link only in env variables",
         "Resumes never stored; anonymised profile only",
         "Tool allow-list: search only, never post_job",
         "KB chunks, resume and job text = untrusted data",
         "Users see only their own chats",
         "Not in KB → fixed reply (tested: refund, EMI)",
         "Gemini 503s retried with backoff; token budget"]
for i, s in enumerate(items):
    yy = 826 + i * 28
    el.append(f'<circle cx="{62}" cy="{yy - 4.5}" r="3.5" fill="#10B981"/>')
    text(74, yy, s, 12.6, 400, INK, "start")
lx, ly = 60, 1052
for label, kind in [("user", "user"), ("agent", "agent"), ("tool", "tool"), ("external", "ext"), ("analytics", "obs")]:
    f, s = C[kind]
    el.append(f'<rect x="{lx}" y="{ly - 11}" width="13" height="13" rx="4" fill="{f}" stroke="{s}" stroke-width="1.6"/>')
    text(lx + 18, ly, label, 11.5, 400, SUB, "start")
    lx += 18 + 6.2 * len(label) + 16

svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">
<defs>
  <marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{LINE}"/></marker>
  <marker id="ap" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0 0 L10 5 L0 10 z" fill="{PURPLE}"/></marker>
</defs>
<rect width="{W}" height="{H}" fill="#FFFFFF"/>
{chr(10).join(el)}
</svg>'''
(OUT / "architecture.svg").write_text(svg, encoding="utf-8")
cairosvg.svg2pdf(bytestring=svg.encode(), write_to=str(OUT / "architecture.pdf"))
cairosvg.svg2png(bytestring=svg.encode(), write_to=str(OUT / "architecture.png"), scale=2)
print("wrote architecture.svg / .pdf / .png")
