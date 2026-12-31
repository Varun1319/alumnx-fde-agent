"""Central configuration. Every secret comes from environment variables (backend/.env locally)."""
import json
import os
from pathlib import Path

try:  # optional: load backend/.env for local development
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
except ImportError:  # pragma: no cover
    pass

BASE_DIR = Path(__file__).resolve().parent

# --- Gemini (Alumnx FDE Talent Hunt key goes through Alumnx's proxy; a plain AI Studio key works too)
GEMINI_API_KEY = os.getenv("GEMINI_FDE_TALENT_HUNT_KEY") or os.getenv("GEMINI_API_KEY", "")
GEMINI_BASE_URL = os.getenv("GEMINI_BASE_URL", "")  # https://fde-talent-hunt-geminikeys.onrender.com
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "gemini" if GEMINI_API_KEY else "mock").lower()

MODEL = os.getenv("MODEL", "gemini-3.1-flash-lite")          # every generation step
EMBED_MODEL = os.getenv("EMBED_MODEL", "gemini-embedding-2")  # KB chunks and queries
EMBED_DIMS = 768

# --- Alumnx Jobs MCP (personal link from alumnx.com/jobs -> "Connect through MCP"; never log it)
ALUMNX_MCP_URL = os.getenv("ALUMNX_MCP_URL", "")
JOBS_PROVIDER = os.getenv("JOBS_PROVIDER", "mcp" if ALUMNX_MCP_URL else "mock").lower()
# Read-only tools the agent may call (probed 2026-12-31). post_job creates a real submission on the
# portal, so it is deliberately absent.
ALLOWED_MCP_TOOLS = {"search_jobs_by_keyword", "search_jobs_by_resume", "match_jobs", "get_recent_jobs"}

# --- Pricing: USD per 1M tokens (input, output), standard tier, Google's published rates.
PRICING = {
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-embedding-2": (0.20, 0.0),
    "gemini-embedding-001": (0.15, 0.0),
}
if os.getenv("PRICING_JSON"):
    PRICING.update({k: tuple(v) for k, v in json.loads(os.environ["PRICING_JSON"]).items()})
CACHED_INPUT_FRACTION = 0.10  # cached input billed at 10% of the input price on these models
USD_TO_INR = float(os.getenv("USD_TO_INR", "93.6"))

# --- Admin dashboard: if set, /api/analytics needs this key (give it to judges as the "test login")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")

# --- Limits
GEMINI_RPM = int(os.getenv("GEMINI_RPM", "28"))  # the Alumnx key allows 30 requests/minute
LLM_TIMEOUT_S = float(os.getenv("LLM_TIMEOUT_S", "30"))
LLM_MAX_RETRIES = int(os.getenv("LLM_MAX_RETRIES", "3"))
MAX_TOOL_STEPS = 3            # tool calls per user message
HISTORY_EXCHANGES = 3         # user/assistant pairs sent to the agent
MAX_CONVERSATION_TOKENS = int(os.getenv("MAX_CONVERSATION_TOKENS", "120000"))
MAX_UPLOAD_BYTES = int(os.getenv("MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
RATE_LIMIT_PER_MIN = int(os.getenv("RATE_LIMIT_PER_MIN", "12"))  # per visitor IP
MAX_MESSAGE_CHARS = 2000
# Hard daily spend cap across all visitors, so nobody can drain the shared ₹50/month credit.
DAILY_COST_CAP_USD = float(os.getenv("DAILY_COST_CAP_USD", "0.12"))  # ≈ ₹11/day ≈ 140 questions

# --- Retrieval
RETRIEVE_VECTOR_K = 3
RETRIEVE_HYBRID_K = 3
RETRIEVE_MAX = 5
OFF_TOPIC_MIN_SIM = float(os.getenv("OFF_TOPIC_MIN_SIM", "0.58"))  # measured: off-topic <= 0.57, KB >= 0.62

# --- Jobs
RERANK_REASONS_FOR = 8        # reasons only for the top 8 (output tokens dominate cost)
MIN_FIT_SCORE = 50
SENIORITY_SLACK_YEARS = 2     # drop jobs asking for more than candidate years + 2

# --- Database: SQLite locally, Postgres (+ pgvector) when DATABASE_URL is set
DATABASE_URL = os.getenv("DATABASE_URL", f"sqlite:///{BASE_DIR.parent / 'data' / 'app.db'}")
for old, new in (("postgres://", "postgresql+psycopg2://"), ("postgresql://", "postgresql+psycopg2://")):
    if DATABASE_URL.startswith(old):
        DATABASE_URL = DATABASE_URL.replace(old, new, 1)
IS_POSTGRES = DATABASE_URL.startswith("postgresql")

CATEGORIES = [
    "programs_and_fees", "cohorts_and_schedule", "founder_and_company", "success_stories",
    "career_advice", "talent_hunt", "jobs_and_resume", "smalltalk", "out_of_scope",
]
