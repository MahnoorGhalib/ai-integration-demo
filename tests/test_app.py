"""The web app and its API, with AI on and off; replies are never sent automatically; the CLI."""

from __future__ import annotations

from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from helpdesk.ai import AIService
from helpdesk.ai.demo import DemoLLM
from helpdesk.cli import main
from helpdesk.seed import seed
from helpdesk.web import create_app
from tests.conftest import BrokenLLM, SlowLLM

AI_MARKERS = ["AI tags", "Suggest a reply", "AI summary", "Similar tickets", "AI usage", "similar meaning (AI)"]


def client_for(settings, db, llm=None, **overrides) -> TestClient:
    s = replace(settings, **overrides)
    return TestClient(create_app(s, AIService(s, db, llm or DemoLLM(), sleep=lambda x: None)))


@pytest.fixture
def client(settings, db):
    return client_for(settings, db)


@pytest.fixture
def plain(settings, db):
    """The helpdesk with every AI feature switched off: the app as it was before."""
    return client_for(settings, db, ai_enabled=False)


def counts(db):
    return (db.one("SELECT COUNT(*) AS n FROM outbox")["n"], db.one("SELECT COUNT(*) AS n FROM messages")["n"])


# ---------- the helpdesk works the same with AI off ----------
@pytest.mark.parametrize("url", ["/", "/tickets/7", "/tickets/46", "/new", "/?q=refund", "/?status=open"])
def test_pages_without_ai_show_no_ai(plain, url):
    response = plain.get(url)
    assert response.status_code == 200
    for marker in AI_MARKERS:
        assert marker not in response.text
    assert "AI off" in response.text


def test_pages_with_ai(client):
    ticket = client.get("/tickets/7").text
    assert all(m in ticket for m in ["AI tags", "Suggest a reply", "AI summary", "Similar tickets"])
    assert "AI on" in client.get("/").text and "Sentiment" in client.get("/").text
    assert "AI usage" in client.get("/admin/ai").text


@pytest.mark.parametrize("url, method, body", [
    ("/api/tickets/46/ai/tags", "post", None),
    ("/api/tickets/46/ai/reply-suggestion", "post", {}),
    ("/api/tickets/7/ai/summary", "get", None),
    ("/api/tickets/46/ai/similar", "get", None),
    ("/api/ai/search?q=broken", "get", None),
    ("/api/ai/digest", "get", None),
])
def test_ai_endpoints_off_and_on(client, plain, url, method, body):
    off = getattr(plain, method)(url, **({"json": body} if body is not None else {}))
    assert off.status_code == 404 and "switched off" in off.json()["detail"]
    on = getattr(client, method)(url, **({"json": body} if body is not None else {}))
    assert on.status_code == 200


@pytest.mark.parametrize("feature, flag", [("autotag", "ai_autotag"), ("reply", "ai_reply"),
                                           ("summary", "ai_summary"), ("search", "ai_search"),
                                           ("digest", "ai_digest")])
def test_one_feature_off_hides_only_that_feature(settings, db, feature, flag):
    c = client_for(settings, db, **{flag: False})
    assert c.get("/api/health").json()["ai_features"] == {f: f != feature for f in
                                                          ("autotag", "reply", "summary", "search", "digest")}
    page = c.get("/tickets/7").text
    expected = {"autotag": "AI tags", "reply": "Suggest a reply", "summary": "AI summary", "search": "Similar tickets"}
    for name, marker in expected.items():
        assert (marker in page) == (name != feature)


# ---------- API endpoints ----------
def test_ticket_api(client, db):
    tickets = client.get("/api/tickets?status=open").json()
    assert tickets and all(t["status"] == "open" for t in tickets)
    assert client.get("/api/tickets?q=NW-10411").json()[0]["id"] == 60
    ticket = client.get("/api/tickets/7").json()
    assert len(ticket["messages"]) == 5 and ticket["customer"]["email"].endswith("@example.com")
    assert client.get("/api/tickets/999").status_code == 404


def test_create_ticket_is_tagged(client, db):
    email = db.one("SELECT email FROM customers WHERE id = 3")["email"]
    response = client.post("/api/tickets", json={"customer_email": email, "subject": "Zip broken",
                                                 "body": "The zip on my jacket is broken after one day. Unacceptable!"})
    assert response.status_code == 201
    tags = response.json()["ai_tags"]
    assert tags["category"] == "damaged" and tags["sentiment"] == "angry" and tags["priority"] == "high"
    page = client.get(f"/tickets/{response.json()['id']}").text
    assert "AI tags" in page and "Apply to ticket" in page


def test_create_ticket_validation(client, db):
    assert client.post("/api/tickets", json={"customer_email": "nobody@example.com", "subject": "x",
                                             "body": "y"}).status_code == 404
    assert client.post("/api/tickets", json={"customer_email": "a@example.com", "subject": "",
                                             "body": "y"}).status_code == 422
    email = db.one("SELECT email FROM customers WHERE id = 1")["email"]
    assert client.post("/api/tickets", json={"customer_email": email, "subject": "x", "body": "y",
                                             "order_number": "NW-99999"}).status_code == 404


def test_update_ticket(client):
    response = client.patch("/api/tickets/46", json={"category": "shipping", "priority": "high"})
    assert response.status_code == 200 and response.json()["priority"] == "high"
    assert client.patch("/api/tickets/46", json={"priority": "whenever"}).status_code == 422
    assert client.patch("/api/tickets/999", json={"status": "open"}).status_code == 404


def test_reply_needs_an_agent_and_text(client):
    assert client.post("/api/tickets/46/replies", json={"agent": "", "body": "Hi"}).status_code == 422
    assert client.post("/api/tickets/46/replies", json={"agent": "Sam", "body": "   "}).status_code == 422


def test_usage_and_health_endpoints(client):
    client.post("/api/tickets/46/ai/reply-suggestion", json={"agent": "Sam"})
    usage = client.get("/api/admin/ai-usage").json()
    assert usage["totals"]["calls"] >= 1 and usage["provider"] == "demo"
    assert client.get("/api/health").json()["ok"] is True
    assert client.get("/static/style.css").status_code == 200 and client.get("/static/secret.py").status_code == 404
    digest_page = client.get("/admin/ai?digest=1").text
    assert "Daily digest" in digest_page and "Subject: Support digest" in digest_page


# ---------- no reply is ever sent automatically ----------
def test_ai_never_sends_anything(client, db):
    before = counts(db)
    client.post("/api/tickets/46/ai/reply-suggestion", json={"agent": "Sam"})
    client.post("/api/tickets/46/ai/tags")
    client.get("/api/tickets/7/ai/summary")
    client.get("/api/tickets/46/ai/similar")
    client.get("/api/ai/digest")
    for url in ["/tickets/46", "/tickets/7", "/admin/ai?digest=1", "/"]:
        client.get(url)
    email = db.one("SELECT email FROM customers WHERE id = 5")["email"]
    created = client.post("/api/tickets", json={"customer_email": email, "subject": "Help", "body": "Where is it?"})
    assert counts(db) == (before[0], before[1] + 1)   # only the customer's own new message was added
    assert db.query("SELECT * FROM outbox") == []
    assert created.status_code == 201


def test_suggestion_is_a_draft_until_an_agent_sends_it(client, db):
    suggestion = client.post("/api/tickets/46/ai/reply-suggestion", json={"agent": "Sam"}).json()
    assert suggestion["available"] and suggestion["sent"] is False and db.query("SELECT * FROM outbox") == []
    edited = suggestion["draft"].replace("Viele Grüße", "Beste Grüße")
    response = client.post("/api/tickets/46/replies", json={"agent": "Sam", "body": edited, "ai_assisted": True})
    assert response.status_code == 201
    outbox = db.query("SELECT * FROM outbox")
    assert len(outbox) == 1 and outbox[0]["body"] == edited and outbox[0]["sent_by"] == "Sam"
    message = db.one("SELECT * FROM messages WHERE id = ?", (response.json()["message_id"],))
    assert message["ai_assisted"] == 1 and message["author_type"] == "agent"
    assert "edited AI draft" in client.get("/tickets/46").text


# ---------- the app still works when the AI times out or errors ----------
@pytest.mark.parametrize("llm", [SlowLLM(1.0), BrokenLLM()], ids=["timeout", "error"])
def test_app_keeps_working_when_ai_fails(settings, db, llm):
    c = client_for(settings, db, llm, timeout_seconds=0.05, retries=0)
    email = db.one("SELECT email FROM customers WHERE id = 2")["email"]
    created = c.post("/api/tickets", json={"customer_email": email, "subject": "Late", "body": "Where is my order?"})
    assert created.status_code == 201 and created.json()["ai_tags"] is None
    assert c.get(f"/tickets/{created.json()['id']}").status_code == 200
    assert c.get("/tickets/7").status_code == 200
    suggestion = c.post("/api/tickets/46/ai/reply-suggestion", json={}).json()
    assert suggestion["available"] is False and "write the reply yourself" in suggestion["message"]
    assert c.get("/api/ai/digest").json()["source"] == "fallback"
    assert c.post("/api/tickets/46/replies", json={"agent": "Sam", "body": "Hello"}).status_code == 201
    admin = c.get("/admin/ai").text
    assert "Recent errors" in admin and ("timeout" in admin or "ConnectionError" in admin)


# ---------- CLI exit codes ----------
def test_cli(settings, tmp_path, capsys, monkeypatch):
    db_path = str(tmp_path / "cli.db")
    assert main(["--db", db_path, "seed"]) == 0
    assert main(["--db", db_path, "features"]) == 0
    assert main(["--db", db_path, "tag", "--all"]) == 0
    assert "Tagged 60 tickets" in capsys.readouterr().out
    assert main(["--db", db_path, "tag", "46"]) == 0
    assert main(["--db", db_path, "digest", "--day", "2026-11-30"]) == 0
    assert "Subject: Support digest for 2026-11-30" in capsys.readouterr().out
    assert main(["--db", db_path, "usage"]) == 0
    assert main(["--db", db_path, "tag"]) == 2
    assert main(["--db", db_path, "tag", "999"]) == 2
    monkeypatch.setenv("AI_ENABLED", "false")
    assert main(["--db", db_path, "digest"]) == 1
    assert main(["--db", db_path, "tag", "--all"]) == 1
    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "nope")
    assert main(["--db", db_path, "tag", "46"]) == 2
    with pytest.raises(SystemExit) as stop:
        main([])
    assert stop.value.code == 2


def test_demo_data_is_reproducible(tmp_path):
    a, b = seed(tmp_path / "a.db"), seed(tmp_path / "b.db")
    for table in ("customers", "orders", "tickets", "messages"):
        assert a.query(f"SELECT * FROM {table}") == b.query(f"SELECT * FROM {table}")
    assert [a.one(f"SELECT COUNT(*) AS n FROM {t}")["n"] for t in ("customers", "orders", "tickets")] == [30, 80, 60]
    languages = {r["language"] for r in a.query("SELECT DISTINCT c.language FROM tickets t JOIN customers c "
                                                "ON c.id = t.customer_id")}
    assert languages == {"en", "de"}
