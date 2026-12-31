# Architecture

Flowchart: `architecture.png` / `architecture.pdf` (built by `build_diagram.py`).
Agent definition (system prompt, tool declarations, memory): `system_prompt.md`.
Evaluation: `EVAL.md`. All numbers here are measured on the live app.

## The customer's problem
Alumnx AI Labs wants one WhatsApp-style chat where a visitor can (1) get answers about programs,
fees, cohorts and the founder that are true to Alumnx's own document, (2) upload a resume and get
jobs from the Alumnx Jobs portal that genuinely fit, and (3) a view for the team of what people ask,
how satisfied they are, and what the AI costs.

## Request flow
1. **Gateway (FastAPI).** Validates input, rate-limits per visitor, loads the conversation.
2. **Agent (Gemini 3.1 Flash-Lite, function calling).** Reads the message plus the last 3 exchanges
   and decides: answer directly (greetings), or call a tool.
3. **Tools.**
   - `search_knowledge_base(query)` → hybrid retriever → 3 to 5 chunks.
   - `search_jobs(keywords, location)` → MCP `search_jobs_by_keyword`, city filter, re-ranked
     against the resume if one is saved.
   - `match_jobs_to_resume()` → MCP `search_jobs_by_resume` + `match_jobs` + keyword searches from
     the profile → seniority filter → Flash-Lite re-rank → top 8.
4. **Reply.** The model writes the answer (or a one-line intro for jobs); the UI renders job cards
   with the portal's own apply links from the tool result.
5. **After the reply (background).** The turn analyzer (Flash-Lite) records AI-evaluated sentiment
   and the question's category. Feedback buttons record human ratings in a separate table.
6. **Metering.** Every model call (generation or embedding) goes through one wrapper that logs
   stage, model, tokens, latency and cost; the chat and the dashboard read from that table.

## Models per step
| Step | Model |
|---|---|
| Agent (tool choice + answer) | gemini-3.1-flash-lite |
| Resume profile extraction (JSON) | gemini-3.1-flash-lite |
| Job re-rank (JSON) | gemini-3.1-flash-lite |
| Turn analyzer: sentiment + category (JSON) | gemini-3.1-flash-lite |
| Embeddings (chunks and queries) | gemini-embedding-2, 768 dims |

## Retrieval
The whole Knowledge Base is 7,209 tokens (Gemini `count_tokens`); a question sends ~780 tokens of it (3 to 5 chunks).

- **Hybrid ranking.** Vector similarity (pgvector on Postgres, in-memory cosine on SQLite) and BM25
  keyword scores, fused with reciprocal rank fusion. BM25 catches exact names and amounts.
- **Final set = top 3 by vector + top 3 by hybrid, de-duplicated.** Hybrid alone missed the cohort
  start date, which sits in a table cell with no keyword overlap; adding the vector top 3 fixed it.
- **Two guards against made-up answers.** (1) Off-topic gate: best similarity below 0.58 returns
  "no relevant section" (off-topic questions scored ≤ 0.57, KB questions ≥ 0.62). (2) Prompt rule:
  related questions the KB doesn't answer (refund, EMI) score like real ones, so the prompt rule is
  what catches them. Eval: 5/5 such questions answered "not in the KB".
- **Result:** the expected fact was inside the retrieved chunks for 22/22 answerable eval questions.

## Chunking
The KB is exported from Google Docs as Markdown so its headings survive (`app/kb_chunker.py`).
1. Split on the document's own headings (section > subsection > topic).
2. Never split inside a table row or bullet. A large table is cut into row groups and each group
   starts with the table's header row (the 6-week curriculum → weeks 1–4 and 5–6, each with headers).
3. Prefix each chunk with its breadcrumb, e.g. `[3. Our programs > 3.1 AI FDE Accelerator > The two plans]`.
4. Merge blocks under 60 tokens into a neighbour; split blocks over 450 tokens at paragraph breaks.
5. Strip images and formatting; no overlap, because boundaries follow meaning.

Result: 40 chunks of roughly 80 to 460 tokens, ~190 on average. Chunk ids are a readable slug plus a hash of
the full heading path (two long paths once collided after being cut to the same length).

## Vector database
PostgreSQL + pgvector, the same database as chats, token logs, feedback and sentiment: no extra
service or key, and free hosted Postgres (Neon, Supabase) supports it. With 40 vectors exact search
is instant, so no index is needed. Embeddings for the current KB ship in `app/kb_embeddings.json`
keyed by content hash, so a fresh deploy makes zero embedding calls; only changed chunks are
re-embedded (`scripts/build_embeddings.py`). If a host lacks pgvector, search falls back to
in-memory cosine instead of failing. Locally, SQLite + in-memory search needs no setup.

## Jobs portal (probed, not assumed)
The MCP server exposes six tools. The agent may call four read-only ones (`search_jobs_by_keyword`,
`search_jobs_by_resume`, `match_jobs`, `get_recent_jobs`); `post_job` is blocked by a code-level
allow-list. Results arrive as Markdown text, parsed by `jobs.parse_jobs_text`; the same job from two
tools is merged by the slug in its apply link. `match_jobs` ignores seniority (it suggested a 12+
year "AI Architect" for a 1-year profile), so a deterministic filter drops roles needing more than
the candidate's years + 2 before the LLM re-rank adds fit scores, reasons and skill gaps.

## Cost (measured)
gemini-3.1-flash-lite: $0.25 / 1M input, $1.50 / 1M output. ₹93.6 per US$.

| Query | Calls | Tokens (in / out) | Cost |
|---|---|---|---|
| KB question (30-question eval average) | 2 agent + 1 embedding + 1 analyzer | ~2,600 / ~130 | $0.0008 ≈ ₹0.08 |
| Resume → job matches | profile + 2 agent + re-rank + analyzer | ~5,000 / ~1,200 | $0.0030 ≈ ₹0.28 |

₹50 of credits ≈ 600 questions. Re-rank writes reasons only for the top 8 jobs (output tokens cost
6× input), which cut the resume flow from ₹0.37 to ₹0.28.

## Reliability
- One shared limiter keeps the app under the key's 30 requests/minute (queues briefly, then fails
  fast with a friendly message instead of hanging).
- Gemini 429/5xx and timeouts retry with exponential backoff; budget exhaustion is never retried.
- A failing tool (portal down) returns an error to the model, which tells the user; chat continues.
- The analyzer runs after the reply and can never break the chat.
- A turn that fails is rolled back (no orphan message), and the UI gives the user their text back.

## Security
- Gemini key and MCP link only in environment variables (`backend/.env`, git-ignored).
- Resumes are parsed in memory and never stored. Name, email, phone and profile links are removed
  before any model or tool sees the text (requests to the Alumnx key are logged by the organisers).
  Only an anonymised profile (skills, seniority, roles) is saved.
- KB text, resumes and job fields are treated as untrusted data in every prompt.
- The resume's file name is never stored or sent (names like `Jane_Doe_CV.pdf` would leak identity).
- Uploads: PDF/DOCX by magic bytes, 5 MB cap. Visitors can open only their own chats; the dashboard
  (which shows every chat) needs `ADMIN_TOKEN`. Per-visitor rate limit keyed on the proxy-appended IP,
  a daily spend cap across all visitors, and a per-conversation token budget. Non-root container.
