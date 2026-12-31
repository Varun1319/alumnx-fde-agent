"""End-to-end API tests on the offline mock model and mock jobs (no keys, no network).

Run: cd backend && python -m pytest -q
"""
import io
import os
import tempfile

os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/t.db"
os.environ["LLM_PROVIDER"] = "mock"
os.environ["JOBS_PROVIDER"] = "mock"
os.environ["RATE_LIMIT_PER_MIN"] = "1000"  # the per-visitor limit has its own test below
for k in ("ALUMNX_MCP_URL", "GEMINI_FDE_TALENT_HUNT_KEY", "GEMINI_API_KEY"):
    os.environ.pop(k, None)

import pytest
from fastapi.testclient import TestClient

from app import config
from app.main import app

H = {"X-User-Id": "user_test_0001"}
OTHER = {"X-User-Id": "user_test_0002"}

RESUME_TEXT = ("Jane Doe\njane@example.com | +91 98765 43210 | linkedin.com/in/janedoe\n"
               "Backend engineer with 1 years experience in Python, FastAPI, Docker, AWS, PostgreSQL and "
               "LLM / RAG projects using LangGraph and MCP. Built agents and deployed them on AWS with Terraform.")


def make_pdf(text: str) -> bytes:
    lines = text.replace("(", "").replace(")", "").split("\n")
    body = " ".join(f"({l}) Tj 0 -14 Td" for l in lines)
    stream = f"BT /F1 10 Tf 40 750 Td {body} ET".encode()
    objs = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
            b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offs = b"%PDF-1.4\n", []
    for i, o in enumerate(objs, 1):
        offs.append(len(out))
        out += b"%d 0 obj\n" % i + o + b"\nendobj\n"
    x = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for o in offs:
        out += b"%010d 00000 n \n" % o
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % (len(objs) + 1, x)
    return out


def make_docx(text: str) -> bytes:
    import docx
    d = docx.Document()
    for line in text.split("\n"):
        d.add_paragraph(line)
    b = io.BytesIO()
    d.save(b)
    return b.getvalue()


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def conv(client):
    return client.post("/api/conversations", headers=H).json()["id"]


def send(client, conv, text, headers=H):
    return client.post(f"/api/conversations/{conv}/messages", json={"text": text}, headers=headers)


def upload(client, conv, name="cv.pdf", data=None, mime="application/pdf"):
    return client.post(f"/api/conversations/{conv}/resume", headers=H,
                       files={"file": (name, data if data is not None else make_pdf(RESUME_TEXT), mime)})


# ----------------------------------------------------------------------------- basics
def test_health_runs_offline(client):
    h = client.get("/api/health").json()
    assert h["llm"] == "mock" and h["jobs"] == "mock" and h["kb_chunks"] == 40


def test_kb_question_uses_the_search_tool_and_is_metered(client, conv):
    body = send(client, conv, "How much does the AI FDE Accelerator with Placement Support cost?").json()
    trace = body["assistant"]["payload"]["trace"]
    assert trace[0]["tool"] == "search_knowledge_base" and trace[0]["sections"]
    assert "Accelerator" in body["assistant"]["content"] or "₹" in body["assistant"]["content"]
    stages = {s["stage"] for s in body["usage"]["by_stage"]}
    assert {"agent", "embed_query"} <= stages
    assert body["usage"]["total"]["cost_usd"] > 0 and body["usage"]["total"]["cost_inr"] > 0
    assert str(body["user"]["id"]) in body["usage"]["by_message"]  # per-query breakdown


def test_greeting_needs_no_tool(client, conv):
    body = send(client, conv, "hi").json()
    assert body["assistant"]["payload"]["trace"] == []


def test_unknown_question_gets_the_not_in_kb_reply(client, conv):
    body = send(client, conv, "zzqx blorf wibble?").json()
    assert "don't have that information" in body["assistant"]["content"]


def test_history_persists_and_conversations_are_listed(client, conv):
    send(client, conv, "Hello")
    fresh = client.get(f"/api/conversations/{conv}", headers=H).json()
    assert [m["role"] for m in fresh["messages"]][:2] == ["user", "assistant"]
    assert any(c["id"] == conv for c in client.get("/api/conversations", headers=H).json())


def test_conversations_are_private(client, conv):
    assert client.get(f"/api/conversations/{conv}", headers=OTHER).status_code == 404
    assert send(client, conv, "hi", headers=OTHER).status_code == 404


def test_missing_or_bad_user_header_rejected(client):
    assert client.get("/api/conversations").status_code == 400
    assert client.get("/api/conversations", headers={"X-User-Id": "x"}).status_code == 400


# ----------------------------------------------------------------------------- jobs
def test_keyword_job_search_returns_portal_links(client, conv):
    body = send(client, conv, "find python jobs").json()
    a = body["assistant"]
    assert a["kind"] == "jobs" and a["payload"]["trace"][0]["tool"] == "search_jobs"
    assert a["payload"]["jobs"] and all(j["url"].startswith("https://alumnx.com/jobs/") for j in a["payload"]["jobs"])


def test_resume_pdf_flow_scrubs_pii_filters_seniority_and_ranks(client, conv):
    r = upload(client, conv)
    assert r.status_code == 200, r.text
    p = r.json()["assistant"]["payload"]
    assert p["trace"][0]["tool"] == "match_jobs_to_resume"
    jobs = p["jobs"]
    assert jobs and jobs == sorted(jobs, key=lambda j: -j["score"])
    assert all(j["score"] >= config.MIN_FIT_SCORE for j in jobs)
    assert all("7+" not in j["experience"] for j in jobs)  # 1-year candidate: Senior AI Engineer (7+ yrs) dropped
    assert p["filtered_for_seniority"] >= 1
    assert {"resume_profile", "rerank"} <= {s["stage"] for s in r.json()["usage"]["by_stage"]}
    dump = client.get(f"/api/conversations/{conv}", headers=H).text
    for pii in ("Jane Doe", "jane@example.com", "98765", "janedoe"):
        assert pii not in dump


def test_resume_docx_then_follow_up_search_is_personalised(client, conv):
    assert upload(client, conv, "cv.docx", make_docx(RESUME_TEXT),
                  "application/vnd.openxmlformats-officedocument.wordprocessingml.document").status_code == 200
    a = send(client, conv, "find me python jobs").json()["assistant"]
    assert a["kind"] == "jobs" and all(j["score"] is not None for j in a["payload"]["jobs"])  # re-ranked with profile


def test_upload_rejects_bad_files(client, conv):
    assert upload(client, conv, "x.pdf", b"not a pdf at all").status_code == 400
    assert upload(client, conv, "x.exe", b"MZ\x90\x00" * 50, "application/octet-stream").status_code == 400
    assert upload(client, conv, "big.pdf", b"%PDF-" + b"0" * (config.MAX_UPLOAD_BYTES + 10)).status_code == 400


# ----------------------------------------------------------------------------- feedback & analytics
def test_human_feedback_and_ai_sentiment_are_stored_separately(client, conv):
    send(client, conv, "Thanks, that was great and helpful")
    c = client.get(f"/api/conversations/{conv}", headers=H).json()
    assistant_id = [m for m in c["messages"] if m["role"] == "assistant"][0]["id"]
    assert client.post(f"/api/conversations/{conv}/feedback", headers=H,
                       json={"message_id": assistant_id, "rating": "not_happy"}).status_code == 200
    assert client.post(f"/api/conversations/{conv}/feedback", headers=H,
                       json={"message_id": assistant_id, "rating": "bogus"}).status_code == 400
    d = client.get("/api/analytics").json()
    row = next(x for x in d["conversations"] if x["id"] == conv)
    assert row["human_feedback"] == "not_happy"  # what the person clicked
    assert row["ai_sentiment"] == "happy"        # what the analyzer inferred; the two can disagree
    assert d["sentiment"]["human_provided"]["not_happy"] >= 1 and d["sentiment"]["ai_evaluated"]["happy"] >= 1
    assert d["question_categories"] and d["cost_by_stage"] and d["totals"]["cost_inr"] > 0


def test_analyzer_sets_question_category(client, conv):
    send(client, conv, "What is the fee for the accelerator program?")
    msgs = client.get(f"/api/conversations/{conv}", headers=H).json()["messages"]
    assert [m for m in msgs if m["role"] == "user"][-1]["category"] == "programs_and_fees"


def test_per_visitor_rate_limit(client, conv, monkeypatch):
    from app import main
    monkeypatch.setattr(config, "RATE_LIMIT_PER_MIN", 2)
    main._hits.clear()
    codes = [send(client, conv, "hi").status_code for _ in range(3)]
    assert codes == [200, 200, 429]
    main._hits.clear()


# ----------------------------------------------------------------------------- review fixes
def test_dashboard_needs_the_admin_key_when_configured(client, conv, monkeypatch):
    monkeypatch.setattr(config, "ADMIN_TOKEN", "s3cret-key")
    assert client.get("/api/analytics").status_code == 401
    assert client.get(f"/api/analytics/conversations/{conv}").status_code == 401
    assert client.get("/api/analytics", headers={"X-Admin-Token": "wrong"}).status_code == 401
    assert client.get("/api/analytics", headers={"X-Admin-Token": "s3cret-key"}).status_code == 200


def test_resume_file_name_is_never_stored_or_sent(client, conv):
    r = upload(client, conv, "Jane_Doe_Resume.pdf")
    assert r.status_code == 200
    dump = client.get(f"/api/conversations/{conv}", headers=H).text + client.get("/api/analytics").text
    assert "Jane" not in dump and "Doe" not in dump
    assert r.json()["user"]["content"] == "📎 resume.pdf"


def test_failed_turn_leaves_no_orphan_message(client, conv, monkeypatch):
    from app import main
    from app.llm import LLMUnavailable

    async def boom(*a, **k):
        raise LLMUnavailable("The AI service is busy right now. Please try again in a moment.")
    monkeypatch.setattr(main.state["agent"], "run_turn", boom)
    r = send(client, conv, "this will fail")
    assert r.status_code == 503 and "busy" in r.json()["detail"]
    assert client.get(f"/api/conversations/{conv}", headers=H).json()["messages"] == []


def test_daily_spend_cap_blocks_model_calls(client, conv, monkeypatch):
    monkeypatch.setattr(config, "DAILY_COST_CAP_USD", 0.0)
    r = send(client, conv, "hi")
    assert r.status_code == 503 and "today" in r.json()["detail"]


def test_rate_limit_uses_the_proxy_appended_ip(client, conv, monkeypatch):
    from app import main
    monkeypatch.setattr(config, "RATE_LIMIT_PER_MIN", 2)
    main._hits.clear()
    # a client rotating a fake left-most X-Forwarded-For value is still one visitor
    codes = [client.post(f"/api/conversations/{conv}/messages", json={"text": "hi"},
                         headers={**H, "X-Forwarded-For": f"10.0.0.{i}, 203.0.113.7"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]
    main._hits.clear()
