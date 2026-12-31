# Deploy: GitHub → Render (app) + Neon (Postgres with pgvector)

Total time about 20 minutes. Everything here is free tier.

## 1. Push to GitHub (keys must not go with it)
```bash
cd ~/Desktop/fde-talent-hunt
git init
git add .
git status                  # backend/.env must NOT appear in the list
git check-ignore -v backend/.env   # should print the .gitignore rule that hides it
git commit -m "Alumnx AI Labs assistant: tool-calling agent, hybrid RAG, MCP jobs, analytics"
```
Create an empty **public** repo on github.com (no README), then:
```bash
git branch -M main
git remote add origin https://github.com/<your-username>/alumnx-fde-agent.git
git push -u origin main
```
Before sharing, search the repo on GitHub for `sk-` and `alx-` to confirm no key or MCP link was pushed.

## 2. Database: Neon
1. Sign up at neon.tech → **New project** (region: AWS ap-southeast-1 Singapore, closest to India).
2. Copy the connection string (Dashboard → Connect). It looks like
   `postgresql://user:password@ep-xxx.ap-southeast-1.aws.neon.tech/neondb?sslmode=require`.
3. Nothing else: the app runs `CREATE EXTENSION IF NOT EXISTS vector` and creates its tables on startup.

## 3. App: Render
1. Sign up at render.com with GitHub → **New → Web Service** → pick the repo.
2. Runtime: **Docker** (Render finds the `Dockerfile`). Instance type: **Free**.
3. Environment variables:

| Key | Value |
|---|---|
| `GEMINI_FDE_TALENT_HUNT_KEY` | your Alumnx key (from Vijender's email) |
| `GEMINI_BASE_URL` | `https://fde-talent-hunt-geminikeys.onrender.com` |
| `ALUMNX_MCP_URL` | your personal MCP link |
| `DATABASE_URL` | the Neon connection string (required: without it the app uses SQLite, which Render wipes on every restart) |
| `ADMIN_TOKEN` | a long random string; it unlocks `/dashboard`. Put it in the submission form as the test login |

4. Health check path: `/api/health`. Create the service; the first build takes ~5 minutes.

(Alternative: **New → Blueprint** uses `render.yaml` and asks for the same secrets.)

Generate a token with `python3 -c "import secrets; print(secrets.token_urlsafe(16))"`.
Optional: `DAILY_COST_CAP_USD` (default `0.12`, ≈ ₹11/day ≈ 140 questions).

## 4. Check it
Open `https://<your-app>.onrender.com/api/health`. You should see:
```json
{"ok": true, "llm": "gemini", "model": "gemini-3.1-flash-lite", "jobs": "mcp", "kb_chunks": 40, "dashboard_locked": true, "vector_store": "pgvector"}
```
- `"vector_store": "pgvector"` confirms Postgres vector search is live. If it says `"in-memory"`,
  the app still works (it falls back), but check the Render logs for the pgvector warning.
- Then open the app: ask "How much is the AI FDE Accelerator?", attach
  `docs/sample_resume_made_up.docx`, rate an answer, and open `/dashboard` (enter your `ADMIN_TOKEN`).

## 5. Keep it awake during evaluation
Render's free tier sleeps after 15 minutes idle; the first request then takes ~50 seconds. Until
results are announced (7 Jan), add a free monitor at uptimerobot.com that requests
`https://<your-app>.onrender.com/api/health` every 5 minutes.

## Budget
Each question costs ≈ ₹0.08 of your ₹50 monthly Alumnx credit (resets on the 1st), so evaluators can
ask ~600 questions. Check what's left any time:
```bash
curl https://fde-talent-hunt-geminikeys.onrender.com/v1/usage -H "Authorization: Bearer $GEMINI_FDE_TALENT_HUNT_KEY"
```
