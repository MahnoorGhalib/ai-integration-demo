"""The helpdesk web app (FastAPI): HTML pages for the support team and a JSON API.

The AI features are added through `helpdesk.ai.AIService` only. Every AI call site checks the switch, and every AI
result may be None (switched off, timed out, failed): the page then looks exactly like the helpdesk before AI.

    helpdesk serve            (or: uvicorn helpdesk.web:create_app --factory --reload)
    open http://localhost:8000
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, Response
from jinja2 import Environment, FileSystemLoader, select_autoescape
from pydantic import BaseModel, Field

from .ai import AIService
from .config import Settings
from .db import Database
from .seed import seed
from .service import CATEGORIES, PRIORITIES, STATUSES, Helpdesk, NotFound

HERE = Path(__file__).parent
TEMPLATES = Environment(loader=FileSystemLoader(HERE / "templates"), autoescape=select_autoescape(["html"]))


class NewTicket(BaseModel):
    customer_email: str = Field(max_length=200)
    subject: str = Field(min_length=1, max_length=200)
    body: str = Field(min_length=1, max_length=5000)
    order_number: str | None = None


class TicketUpdate(BaseModel):
    status: str | None = None
    category: str | None = None
    priority: str | None = None


class Reply(BaseModel):
    agent: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=5000)
    ai_assisted: bool = False


class DraftRequest(BaseModel):
    agent: str = ""


def create_app(settings: Settings | None = None, ai: AIService | None = None) -> FastAPI:
    settings = settings or Settings()
    if not Path(settings.db_path).exists():
        seed(settings.db_path)  # first start: the demo data, built from its fixed seed
    db = Database(settings.db_path)
    desk = Helpdesk(db)
    ai = ai or AIService(settings, db)
    app = FastAPI(title=f"{settings.company} Helpdesk", version="1.0.0")
    app.state.desk, app.state.ai = desk, ai  # handy in tests and scripts

    def page(name: str, **values) -> HTMLResponse:
        html = TEMPLATES.get_template(name).render(company=settings.company, ai_on=ai.features(),
                                                   ai_any=any(ai.features().values()), **values)
        return HTMLResponse(html)

    def ticket_or_404(ticket_id: int) -> dict:
        try:
            return desk.get_ticket(ticket_id)
        except NotFound as err:
            raise HTTPException(status_code=404, detail=str(err)) from err

    # ---------------- HTML pages ----------------
    @app.get("/")
    def ticket_list(status: str | None = None, category: str | None = None, q: str | None = None,
                    semantic: bool = False):
        search = None
        if q and semantic:
            search = ai.search(q)  # None when semantic search is switched off
        if search is not None:
            tickets = [desk.get_ticket(r["id"]) | {"customer": r["customer"], "score": r["score"]}
                       for r in search["results"]]
        else:
            tickets = desk.list_tickets(status or None, category or None, q or None)
        for t in [t for t in tickets if not t.get("category")][:20]:
            ai.tag_ticket(t["id"])  # new, untriaged tickets get their AI tags (cached after the first time)
        tags = ai.tags_for([t["id"] for t in tickets])
        return page("list.html", tickets=tickets, tags=tags, status=status or "", category=category or "",
                    q=q or "", semantic=semantic, search=search, statuses=STATUSES, categories=CATEGORIES,
                    counts=desk.counts())

    @app.get("/tickets/{ticket_id}")
    def ticket_page(ticket_id: int):
        ticket = ticket_or_404(ticket_id)
        tags = ai.tag_ticket(ticket_id)          # new / not yet tagged tickets get their AI tags now
        summary = ai.summarize(ticket_id)        # only for long threads
        return page("ticket.html", ticket=ticket, tags=tags, summary=summary, statuses=STATUSES,
                    categories=CATEGORIES, priorities=PRIORITIES)

    @app.get("/new")
    def new_ticket_page():
        return page("new.html", customers=desk.customers())

    @app.get("/admin/ai")
    def admin_page(digest: bool = False, day: str | None = None):
        written = ai.digest(day) if digest else None  # first, so its own call shows up in the usage figures
        return page("admin.html", report=ai.usage_report(), digest=written,
                    outbox=len(desk.outbox()))

    @app.get("/static/{name}")
    def static(name: str):
        path = HERE / "static" / name
        if name not in ("style.css", "app.js") or not path.exists():
            raise HTTPException(status_code=404, detail="not found")
        media = "text/css" if name.endswith(".css") else "application/javascript"
        return Response(path.read_text(encoding="utf-8"), media_type=media)

    @app.get("/favicon.ico")
    def favicon():
        return Response(status_code=204)

    # ---------------- JSON API: the helpdesk ----------------
    @app.get("/api/health")
    def health():
        return {"ok": True, "ai_features": ai.features(), "provider": settings.provider}

    @app.get("/api/tickets")
    def api_tickets(status: str | None = None, category: str | None = None, q: str | None = None):
        tickets = desk.list_tickets(status, category, q)
        tags = ai.tags_for([t["id"] for t in tickets])
        return [t | {"ai_tags": tags.get(t["id"])} for t in tickets]

    @app.post("/api/tickets", status_code=201)
    def api_create(body: NewTicket):
        try:
            ticket_id = desk.create_ticket(body.customer_email, body.subject, body.body, body.order_number)
        except NotFound as err:
            raise HTTPException(status_code=404, detail=str(err)) from err
        tags = ai.tag_ticket(ticket_id)  # AI on: tagged right away; AI off or failing: created anyway, untagged
        return {"id": ticket_id, "ai_tags": tags}

    @app.get("/api/tickets/{ticket_id}")
    def api_ticket(ticket_id: int):
        ticket = ticket_or_404(ticket_id)
        return ticket | {"ai_tags": ai.tags_for([ticket_id]).get(ticket_id)}

    @app.patch("/api/tickets/{ticket_id}")
    def api_update(ticket_id: int, body: TicketUpdate):
        ticket_or_404(ticket_id)
        try:
            return desk.update_ticket(ticket_id, body.status, body.category, body.priority)
        except ValueError as err:
            raise HTTPException(status_code=422, detail=str(err)) from err

    @app.post("/api/tickets/{ticket_id}/replies", status_code=201)
    def api_reply(ticket_id: int, body: Reply):
        """An agent sends a reply. This is the only endpoint that puts anything into the outbox."""
        ticket_or_404(ticket_id)
        try:
            message_id = desk.send_reply(ticket_id, body.agent, body.body, body.ai_assisted)
        except ValueError as err:
            raise HTTPException(status_code=422, detail=str(err)) from err
        return {"message_id": message_id, "queued_for_sending": True}

    # ---------------- JSON API: AI features ----------------
    def feature_off(feature: str):
        raise HTTPException(status_code=404, detail=f"The AI feature '{feature}' is switched off.")

    @app.post("/api/tickets/{ticket_id}/ai/tags")
    def api_ai_tags(ticket_id: int, force: bool = False):
        ticket_or_404(ticket_id)
        if not ai.enabled("autotag"):
            feature_off("autotag")
        tags = ai.tag_ticket(ticket_id, force=force)
        return {"ticket_id": ticket_id, "tags": tags, "available": tags is not None}

    @app.post("/api/tickets/{ticket_id}/ai/reply-suggestion")
    def api_ai_reply(ticket_id: int, body: DraftRequest):
        ticket_or_404(ticket_id)
        if not ai.enabled("reply"):
            feature_off("reply")
        draft = ai.suggest_reply(ticket_id, body.agent)
        if draft is None:
            return {"ticket_id": ticket_id, "draft": None, "available": False, "sent": False,
                    "message": "The AI suggestion isn't available right now. Please write the reply yourself."}
        return draft | {"available": True}

    @app.get("/api/tickets/{ticket_id}/ai/summary")
    def api_ai_summary(ticket_id: int, force: bool = False):
        ticket_or_404(ticket_id)
        if not ai.enabled("summary"):
            feature_off("summary")
        result = ai.summarize(ticket_id, force=force)
        return result or {"ticket_id": ticket_id, "summary": None, "reason": "unavailable"}

    @app.get("/api/tickets/{ticket_id}/ai/similar")
    def api_ai_similar(ticket_id: int):
        ticket_or_404(ticket_id)
        if not ai.enabled("search"):
            feature_off("search")
        return ai.similar(ticket_id)

    @app.get("/api/ai/search")
    def api_ai_search(q: str):
        if not ai.enabled("search"):
            feature_off("search")
        return ai.search(q)

    @app.get("/api/ai/digest")
    def api_ai_digest(day: str | None = None):
        if not ai.enabled("digest"):
            feature_off("digest")
        return ai.digest(day)

    @app.get("/api/admin/ai-usage")
    def api_ai_usage():
        return ai.usage_report()

    return app

