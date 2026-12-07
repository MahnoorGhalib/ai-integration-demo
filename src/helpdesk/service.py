"""The helpdesk as it was before AI: tickets, customers, orders, replies, keyword search. No AI in this file.

The AI features hook in from the outside (web.py calls helpdesk.ai), so this code didn't change to add them.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from .db import Database

CATEGORIES = ["shipping", "returns", "damaged", "wrong_item", "payment", "account", "product_question",
              "order_change", "other"]
PRIORITIES = ["low", "normal", "high", "urgent"]
STATUSES = ["open", "pending", "closed"]


class NotFound(LookupError):
    pass


@dataclass
class Helpdesk:
    db: Database

    @staticmethod
    def now() -> str:
        return datetime.now().strftime("%Y-%m-%d %H:%M")

    # ---------- read ----------
    def list_tickets(self, status: str | None = None, category: str | None = None, q: str | None = None,
                     limit: int = 100) -> list[dict]:
        sql = ("SELECT t.*, c.name AS customer, c.language FROM tickets t JOIN customers c ON c.id = t.customer_id "
               "WHERE 1 = 1")
        params: list = []
        if status:
            sql += " AND t.status = ?"
            params.append(status)
        if category:
            sql += " AND t.category = ?"
            params.append(category)
        if q:  # plain keyword search, as before AI
            sql += (" AND (t.subject LIKE ? OR EXISTS (SELECT 1 FROM messages m "
                    "WHERE m.ticket_id = t.id AND m.body LIKE ?))")
            params += [f"%{q}%", f"%{q}%"]
        sql += " ORDER BY t.created_at DESC, t.id DESC LIMIT ?"
        return self.db.query(sql, (*params, limit))

    def get_ticket(self, ticket_id: int) -> dict:
        ticket = self.db.one("SELECT * FROM tickets WHERE id = ?", (ticket_id,))
        if not ticket:
            raise NotFound(f"ticket {ticket_id} not found")
        ticket["customer"] = self.db.one("SELECT * FROM customers WHERE id = ?", (ticket["customer_id"],))
        ticket["orders"] = self.db.query("SELECT * FROM orders WHERE customer_id = ? ORDER BY ordered_at DESC",
                                         (ticket["customer_id"],))
        ticket["order"] = next((o for o in ticket["orders"] if o["id"] == ticket["order_id"]), None)
        ticket["messages"] = self.db.query("SELECT * FROM messages WHERE ticket_id = ? ORDER BY created_at, id",
                                           (ticket_id,))
        return ticket

    def thread_text(self, ticket: dict) -> str:
        return "\n".join(f"{m['author_type']}: {m['body']}" for m in ticket["messages"])

    def customers(self) -> list[dict]:
        return self.db.query("SELECT id, name, email, language FROM customers ORDER BY name")

    def counts(self) -> dict:
        rows = self.db.query("SELECT status, COUNT(*) AS n FROM tickets GROUP BY status")
        return {r["status"]: r["n"] for r in rows}

    # ---------- write ----------
    def create_ticket(self, customer_email: str, subject: str, body: str, order_number: str | None = None,
                      created_at: str | None = None) -> int:
        customer = self.db.one("SELECT * FROM customers WHERE lower(email) = lower(?)", (customer_email.strip(),))
        if not customer:
            raise NotFound(f"no customer with e-mail {customer_email}")
        order = None
        if order_number:
            order = self.db.one("SELECT * FROM orders WHERE number = ? AND customer_id = ?",
                                (order_number.strip(), customer["id"]))
            if not order:
                raise NotFound(f"order {order_number} not found for this customer")
        moment = created_at or self.now()
        with self.db.connect() as con:
            ticket_id = con.execute(
                "INSERT INTO tickets (customer_id, order_id, subject, status, created_at, updated_at) "
                "VALUES (?, ?, ?, 'open', ?, ?)", (customer["id"], order["id"] if order else None, subject.strip(),
                                                    moment, moment)).lastrowid
            con.execute("INSERT INTO messages (ticket_id, author_type, author, body, created_at) "
                        "VALUES (?, 'customer', ?, ?, ?)", (ticket_id, customer["name"], body.strip(), moment))
        return ticket_id

    def update_ticket(self, ticket_id: int, status: str | None = None, category: str | None = None,
                      priority: str | None = None) -> dict:
        self.get_ticket(ticket_id)
        for value, allowed, column in ((status, STATUSES, "status"), (category, CATEGORIES, "category"),
                                       (priority, PRIORITIES, "priority")):
            if value is not None:
                if value not in allowed:
                    raise ValueError(f"{column} must be one of {', '.join(allowed)}")
                self.db.execute(f"UPDATE tickets SET {column} = ?, updated_at = ? WHERE id = ?",
                                (value, self.now(), ticket_id))
        return self.get_ticket(ticket_id)

    def send_reply(self, ticket_id: int, agent: str, body: str, ai_assisted: bool = False) -> int:
        """The ONLY way a reply leaves the helpdesk: an agent presses Send. It goes to the outbox for the mailer."""
        if not agent.strip():
            raise ValueError("an agent name is required to send a reply")
        if not body.strip():
            raise ValueError("the reply is empty")
        ticket = self.get_ticket(ticket_id)
        moment = self.now()
        with self.db.connect() as con:
            message_id = con.execute(
                "INSERT INTO messages (ticket_id, author_type, author, body, created_at, ai_assisted) "
                "VALUES (?, 'agent', ?, ?, ?, ?)", (ticket_id, agent.strip(), body.strip(), moment,
                                                    int(ai_assisted))).lastrowid
            con.execute("INSERT INTO outbox (ticket_id, message_id, to_email, subject, body, created_at, sent_by) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?)", (ticket_id, message_id, ticket["customer"]["email"],
                                                        f"Re: {ticket['subject']}", body.strip(), moment,
                                                        agent.strip()))
            con.execute("UPDATE tickets SET status = 'pending', updated_at = ? WHERE id = ?", (moment, ticket_id))
        return message_id

    def outbox(self) -> list[dict]:
        return self.db.query("SELECT * FROM outbox ORDER BY id")
