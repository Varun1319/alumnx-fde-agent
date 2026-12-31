"""Fill the deployed dashboard with real conversations (real Gemini calls, real retrieval, real jobs search).

Usage (from backend/, with the venv active):
    python scripts/seed_demo.py https://alumnx-fde-agent-yskw.onrender.com
    python scripts/seed_demo.py https://alumnx-fde-agent-yskw.onrender.com --no-resume

Each conversation uses its own made-up visitor id, like separate people opening the app. Nothing is
faked: topics, token counts, costs and AI sentiment all come from the live app. Human ratings
(the 😊 😐 😞 buttons) are deliberately NOT sent: click those yourself in the UI.
Cost: about 20 model calls per conversation set, roughly Rs 2 of the shared credit.
"""
import argparse
import sys
import time
import uuid
from pathlib import Path

import httpx

RESUME = Path(__file__).resolve().parents[2] / "docs" / "sample_resume_made_up.docx"

CONVERSATIONS = [
    # (visitor label, [turns]); a turn is a question, or "RESUME" to upload the made-up sample resume
    ("fees", ["How much does the AI FDE Accelerator Standard plan cost?", "and the placement one?",
              "Do you offer EMI instalments?"]),
    ("schedule", ["When does the next Accelerator cohort start?", "What time are the live sessions?",
                  "When is demo day for the Accelerator?"]),
    ("about", ["Who founded Alumnx and where did he study?", "Where is the Alumnx office?"]),
    ("talent-hunt", ["What do winners of the FDE Talent Hunt get?", "What do I need to submit?"]),
    ("curriculum", ["What is covered in week 4 of the curriculum?", "What do learners build on Saturdays?"]),
    ("jobs", ["RESUME", "Which of these jobs fits a fresher best?"]),
    ("out-of-scope", ["What is your refund policy?", "Write me a poem about the sea."]),
]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("base_url")
    ap.add_argument("--no-resume", action="store_true", help="skip the resume upload conversation")
    args = ap.parse_args()
    base = args.base_url.rstrip("/")
    ok = fail = 0
    with httpx.Client(base_url=base, timeout=90) as c:
        health = c.get("/api/health").json()
        if health.get("llm") != "gemini":
            sys.exit(f"Deployed app is not using Gemini: {health}")
        for label, turns in CONVERSATIONS:
            if args.no_resume and "RESUME" in turns:
                continue
            h = {"X-User-Id": f"demo_{label}_{uuid.uuid4().hex[:8]}"}
            cid = c.post("/api/conversations", headers=h).json()["id"]
            print(f"\n== {label}")
            for t in turns:
                t0 = time.time()
                if t == "RESUME":
                    if not RESUME.exists():
                        print("   (sample resume missing, skipped)")
                        continue
                    files = {"file": (RESUME.name, RESUME.read_bytes(),
                                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document")}
                    r = c.post(f"/api/conversations/{cid}/resume", files=files, headers=h)
                    shown = "[resume upload]"
                else:
                    r = c.post(f"/api/conversations/{cid}/messages", json={"text": t}, headers=h)
                    shown = t
                good = r.status_code == 200
                ok += good
                fail += not good
                print(f"   {'ok ' if good else r.status_code} {time.time() - t0:4.1f}s  {shown[:70]}")
                if r.status_code == 503 and "limit" in r.text.lower():
                    sys.exit("Daily spend cap reached; try again tomorrow.")
                time.sleep(8)  # stay well under the 30 requests/minute limit and the app's own rate limit
    print(f"\nDone: {ok} ok, {fail} failed. Refresh the dashboard.")


if __name__ == "__main__":
    main()
