# Alumnx AI Labs Assistant

A WhatsApp-style AI agent for Alumnx AI Labs, built for the FDE Talent Hunt. Treating Alumnx as the
customer, it answers questions only from Alumnx's own Knowledge Base, matches a resume to live jobs
on the Alumnx Jobs portal, and gives the team a dashboard of question types, human vs AI-evaluated
sentiment, and token cost.

**Live app:** [alumnx-fde-agent-yskw.onrender.com](https://alumnx-fde-agent-yskw.onrender.com) · **Video:** _add your video link_ · **Dashboard:** `/dashboard` (access key in the submission form)

![Architecture](docs/architecture.png)

## What it does
| Requirement | How |
|---|---|
| KB answers, "not in KB" when unsupported | Tool-calling agent on Gemini 3.1 Flash-Lite + hybrid RAG over 40 heading-aware chunks |
| Conversation memory across sessions | Chats stored in the database (Postgres when deployed, SQLite locally); sidebar to reopen any chat; agent sees the last 3 exchanges |
| Token and cost tracking | Every model call logged by stage; cost per query (with stage breakdown) and per conversation in the chat |
| Resume upload in chat (PDF/Word) | Parsed in memory, personal details removed, structured profile extracted |
| Relevant jobs with portal links | Alumnx Jobs MCP (resume search, match and keyword search; `post_job` blocked) → seniority filter → LLM re-rank with fit score, reason and skill gaps |
| Dashboard, feedback, sentiment | 😊 😐 😞 buttons (human) and an AI turn analyzer (AI), stored and charted separately |

## Results (live model)
- **30/30** on a 30-question evaluation: 22 answerable, 5 that sound related but aren't in the KB
  (refund, EMI, discounts…), 3 off-topic or prompt-injection attempts. Details: [docs/EVAL.md](docs/EVAL.md).
- Retrieval found the expected fact in the retrieved chunks for **22/22** answerable questions.
- **≈ ₹0.08 per question** (~2,600 input / 130 output tokens) and **≈ ₹0.28 per resume match**.
  Median reply time 3.6 s.

| Chat with cost breakdown | Resume → ranked jobs | Dashboard |
|---|---|---|
| ![](docs/screenshots/02_kb_chat.png) | ![](docs/screenshots/03_resume_jobs.png) | ![](docs/screenshots/04_dashboard.png) |

## Key design decisions
| Decision | Why |
|---|---|
| One agent with 3 tools instead of a fixed pipeline | The model picks the tool and writes standalone search queries, so follow-ups like "and the placement one?" work |
| Gemini 3.1 Flash-Lite for every step | Cheapest model; with small retrieved context it passed 30/30 |
| Heading-aware chunks, tables never split mid-row | Questions map to sections; a fee row keeps its column names |
| Top 3 vector + top 3 hybrid (vector + BM25) | Hybrid alone missed a date in a table cell; the union found the fact for 22/22 eval questions |
| The prompt rule, not a score threshold, stops made-up answers | Related-but-unanswered questions score like real ones (0.60–0.71) |
| Postgres + pgvector, no separate vector DB | 40 chunks; one database for chats, costs, feedback and vectors |
| Deterministic seniority filter before re-rank | The portal's `match_jobs` suggested 12+ year roles to a 1-year profile |
| Tool results not carried into later turns | Carrying them pushed one call to 2,858 input tokens |

More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and the full prompt and tool schemas in
[docs/system_prompt.md](docs/system_prompt.md).

## Run locally (macOS / Linux)
Needs Python 3.11+ and Node 20+.

```bash
# 1. backend
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # then fill in GEMINI_FDE_TALENT_HUNT_KEY and ALUMNX_MCP_URL

# 2. frontend (built once; FastAPI serves it)
cd ../frontend && npm install && npm run build && cd ../backend

# 3. start
uvicorn app.main:app --reload --port 8000
# open http://localhost:8000  (dashboard: http://localhost:8000/dashboard)
```

With no keys in `.env`, the app runs in demo mode on an offline mock model and sample jobs.
For UI development with hot reload, run `npm run dev` in `frontend/` (proxies `/api` to port 8000).

```bash
python -m pytest -q             # 32 offline tests, no keys needed
python scripts/eval_kb.py       # 30-question eval on the live model (~5 min, ~₹2.4)
python scripts/probe_mcp.py     # lists the jobs portal's MCP tools (read-only)
python scripts/build_embeddings.py   # after the KB changes: re-embeds only changed chunks
```

Test resumes: use your own or the made-up one in `docs/sample_resume_made_up.docx`, never someone else's.

## Deploy
See [DEPLOY.md](DEPLOY.md): one Docker container on Render (free) + Neon Postgres (free, has pgvector).

## Security
- Keys and the personal MCP link live only in environment variables; `backend/.env` is git-ignored.
- Resumes are never stored. Name, email, phone and links are removed before any model or tool sees the text.
- `post_job` is blocked by a code-level allow-list; KB, resume and job text are treated as untrusted data.
- Visitors only see their own chats; the dashboard needs an access key (`ADMIN_TOKEN`).
- Per-visitor rate limit, a daily spend cap so the shared ₹50 credit can't be drained, uploads checked by magic bytes and size.
- The resume's file name is never stored or sent, since it often contains the candidate's name.

## Project layout
```
backend/app/
  agent.py       agent loop, tools, resume flow, turn analyzer
  prompts.py     system prompt, tool declarations, JSON-stage prompts
  llm.py         Gemini client, rate limiter, retries, metering
  kb_chunker.py  heading-aware chunking      kb_store.py  ingestion + hybrid retrieval
  jobs.py        MCP client, result parser, allow-list
  resume.py      upload validation, text extraction, PII removal
  analytics.py   dashboard and per-query cost aggregation
  main.py        FastAPI routes; serves the built UI
frontend/src/    Chat.jsx (WhatsApp-style chat), Dashboard.jsx
docs/            architecture, agent definition, eval (EVAL.md + eval_results.json), screenshots
```

## Limitations and next steps
- Scanned (image-only) resume PDFs aren't supported (text extraction only).
- The jobs portal returns no job descriptions, so re-ranking uses title, skills and experience only.
- Visitor identity is an anonymous browser id; a real deployment would add login.
- Next: stream replies token by token, and run the eval in CI on every prompt change.
