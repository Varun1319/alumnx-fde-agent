# Explanation video script (target 2:45, hard limit 3:00)

Record your screen with voice (QuickTime → New Screen Recording, or Loom). Have open: the live app,
the dashboard, and `docs/architecture.png`. Before recording: start a fresh chat, close other tabs,
and make sure no `.env` file, key or MCP link is ever on screen. Upload as "anyone with the link".

| Time | Show | Say (roughly; your own words are better) |
|---|---|---|
| 0:00–0:20 | Live app, welcome screen | "Hi, I'm Varun. I treated Alumnx AI Labs as my customer. They need one chat that answers questions about their programs truthfully, matches a resume to real jobs on their portal, and shows the team what people ask and what it costs." |
| 0:20–0:50 | Architecture diagram | "It's one agent on Gemini 3.1 Flash-Lite with three tools: knowledge base search, job search, and resume matching. The knowledge base is split into 40 chunks along its own headings, so tables like the fee table never break mid-row. Search combines vector similarity in pgvector with keyword matching. Jobs come from the Alumnx MCP server, and `post_job` is blocked in code." |
| 0:50–1:20 | Chat: ask the fee, then "and the placement one?", open the cost chip | "It answers with exact fees. The follow-up works because the agent rewrites it into a full search query. Every reply shows its tokens and cost, stage by stage. A question costs about 8 paise." |
| 1:20–1:35 | Ask "What is your refund policy?" | "When something isn't in the knowledge base, it says so instead of guessing. On my 30-question eval it passed 30 out of 30, including five questions like this." |
| 1:35–2:15 | Attach the made-up resume; scroll the job cards | "Now a resume. It's read in memory and never stored, and the name, email and phone are removed before any model sees it. The portal's own matcher ignores seniority: it suggested a 12-plus-year architect role to a one-year profile. So I filter by experience first, then re-rank, and each job shows a fit score, the reason, matched skills and gaps, with the portal's apply link." |
| 2:15–2:40 | Rate an answer, open /dashboard | "Users can rate answers. When they don't, an AI analyzer infers sentiment, and the dashboard keeps human and AI sentiment separate. It also shows question categories and cost by stage." |
| 2:40–2:55 | README / GitHub | "The code, the eval, and the reasoning behind each decision are in the README. Thank you." |

Tips: rehearse once with a timer; if you run long, cut the dashboard to 15 seconds rather than
rushing the resume part, which shows the most engineering judgement.
