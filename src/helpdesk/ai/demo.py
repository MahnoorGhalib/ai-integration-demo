"""Offline demo LLM: rules and templates, so every AI feature works with NO API key (tests, CI, the demo).

It reads the same prompts a real model gets (they start with "TASK: ...") and answers in the same format.
It only ever sees masked text, exactly like a real provider would.
"""

from __future__ import annotations

import json
import re

CATEGORY_RULES = [
    ("damaged", r"damaged|broken|broke\b|snapped|ripped|defect|tear\b|torn|beschädigt|kaputt|gerissen|defekt"),
    ("wrong_item", r"wrong item|something completely different|falschen artikel|ganz anderes"),
    ("payment", r"charged twice|double charge|duplicate payment|invoice|doppelt abgebucht|zahlung|rechnung"),
    ("account", r"log ?in|password|account|einloggen|passwort|kundenkonto"),
    ("order_change", r"change the delivery address|change my order|delivery address|lieferadresse|adresse ändern"),
    ("returns", r"\breturn|refund|send back|sent back|rücksend|zurückschick|erstattung"),
    ("shipping", r"where is my order|tracking|hasn't arrived|not arrived|still hasn't|wo bleibt|nicht da|"
                 r"sendungsverfolgung|lieferung"),
    ("product_question", r"question|waterproof|which size|frage|wasserdicht|größe"),
]
ANGRY = r"unacceptable|ridiculous|third time|inakzeptabel|dritte mal|frechheit|furious|worst"
NEGATIVE = (r"damaged|broken|still haven't|haven't received|never arrives|wrong|disappoint|noch keine|kommt nie|"
            r"beschädigt|kaputt|falsch|gerissen|any news|neuigkeiten")
POSITIVE = r"love|great|thanks a lot|happy|zufrieden|super|toll"

REPLIES = {
    "en": {
        "shipping": "I've checked order {order}: it is {status_en}{carrier_en}. {next_en}",
        "returns": "For order {order}, you can start the return in your account under \"Orders\"; the return label "
                   "is free. Once the parcel is back in our warehouse, the refund usually takes 3-5 working days.",
        "damaged": "I'm sorry the {item} from order {order} arrived damaged. Could you send us a photo of the damage? "
                   "We'll then send a replacement or refund you, whichever you prefer.",
        "wrong_item": "I'm sorry you received the wrong item for order {order}. I've asked our warehouse to send the "
                      "{item} and will e-mail you a free return label for the item you received.",
        "payment": "Thanks for letting us know about the double charge on order {order}. I've passed it to our "
                   "payments team; they'll check it and refund any duplicate payment.",
        "account": "I'm sorry you can't log in. Please check your spam folder for the reset e-mail; if it isn't "
                   "there, reply to this message and we'll reset your access for you.",
        "product_question": "Thanks for your question about the {item}. I'll check the details with our product "
                            "team and get back to you shortly.",
        "order_change": "I've checked order {order}: it is {status_en}. {change_en}",
        "other": "Thanks for your message. I'm looking into it and will get back to you shortly.",
    },
    "de": {
        "shipping": "ich habe Bestellung {order} geprüft: Sie ist {status_de}{carrier_de}. {next_de}",
        "returns": "für Bestellung {order} können Sie die Rücksendung in Ihrem Kundenkonto unter \"Bestellungen\" "
                   "starten; das Rücksendeetikett ist kostenlos. Sobald das Paket bei uns ist, dauert die "
                   "Erstattung meist 3-5 Werktage.",
        "damaged": "es tut mir leid, dass der Artikel {item} aus Bestellung {order} beschädigt angekommen ist. "
                   "Könnten Sie uns ein Foto des Schadens schicken? Dann senden wir Ihnen Ersatz oder erstatten den "
                   "Betrag, ganz wie Sie möchten.",
        "wrong_item": "es tut mir leid, dass Sie für Bestellung {order} den falschen Artikel erhalten haben. Ich habe "
                      "unser Lager gebeten, den Artikel {item} zu verschicken, und sende Ihnen ein kostenloses "
                      "Rücksendeetikett.",
        "payment": "danke für den Hinweis auf die doppelte Abbuchung bei Bestellung {order}. Ich habe das an unser "
                   "Zahlungsteam weitergegeben; es prüft das und erstattet eine doppelte Zahlung.",
        "account": "es tut mir leid, dass der Login nicht funktioniert. Bitte prüfen Sie Ihren Spam-Ordner; falls "
                   "die E-Mail nicht dort ist, antworten Sie einfach hierauf und wir setzen Ihren Zugang zurück.",
        "product_question": "danke für Ihre Frage zum Artikel {item}. Ich kläre die Details mit unserem Produktteam "
                            "und melde mich kurzfristig.",
        "order_change": "ich habe Bestellung {order} geprüft: Sie ist {status_de}. {change_de}",
        "other": "danke für Ihre Nachricht. Ich kümmere mich darum und melde mich in Kürze.",
    },
}
STATUS = {"en": {"processing": "still being packed", "shipped": "on its way", "delivered": "marked as delivered",
                 "returned": "marked as returned", "cancelled": "cancelled"},
          "de": {"processing": "noch in Bearbeitung", "shipped": "unterwegs", "delivered": "als zugestellt markiert",
                 "returned": "als zurückgeschickt markiert", "cancelled": "storniert"}}
NEXT = {
    "en": {"shipped": "Deliveries usually take 2-4 working days after shipping; if it hasn't arrived in 2 days, we'll "
                      "open an investigation with the carrier.",
           "processing": "As soon as it ships, you'll get an e-mail with the tracking link.",
           "delivered": "Could you check with your neighbours and your parcel box? If you can't find it, reply to this "
                        "e-mail and we'll open an investigation with the carrier right away.",
           "returned": "Our records show it came back to us; reply to this e-mail and we'll sort out a new delivery "
                       "or a refund."},
    "de": {"shipped": "Die Zustellung dauert nach dem Versand meist 2-4 Werktage; ist das Paket in 2 Tagen nicht da, "
                      "starten wir einen Nachforschungsauftrag beim Versanddienst.",
           "processing": "Sobald sie versendet wird, erhalten Sie eine E-Mail mit dem Sendungslink.",
           "delivered": "Könnten Sie bitte bei Ihren Nachbarn und in Ihrer Paketbox nachsehen? Falls Sie das Paket "
                        "nicht finden, antworten Sie einfach auf diese E-Mail, dann starten wir sofort eine "
                        "Nachforschung beim Versanddienst.",
           "returned": "Laut unseren Daten ist das Paket an uns zurückgegangen; antworten Sie einfach, dann klären wir "
                       "eine neue Zustellung oder eine Erstattung."},
}
CHANGE = {
    "en": {"processing": "Because it hasn't shipped yet, I can still change the delivery address: just reply with the "
                         "new address.",
           "shipped": "Because it has already shipped, the address can only be changed with the carrier; I'll send "
                      "you the link to do that.",
           "delivered": "Because it has already been delivered, the address can't be changed any more. If you need "
                        "anything else for this order, just reply to this e-mail.",
           "returned": "Because it has already come back to us as a return, there's no delivery left to redirect. If "
                       "you'd like to order it again, just reply and I'll help."},
    "de": {"processing": "Da sie noch nicht versendet ist, kann ich die Lieferadresse noch ändern: Antworten Sie "
                         "einfach mit der neuen Adresse.",
           "shipped": "Da sie bereits versendet ist, kann die Adresse nur noch beim Versanddienst geändert werden; "
                      "ich schicke Ihnen den Link dafür.",
           "delivered": "Da sie bereits zugestellt wurde, kann die Adresse nicht mehr geändert werden. Wenn Sie noch "
                        "etwas zu dieser Bestellung brauchen, antworten Sie einfach auf diese E-Mail.",
           "returned": "Da sie bereits als Rücksendung bei uns angekommen ist, gibt es keine Zustellung mehr zum "
                       "Umleiten. Wenn Sie sie neu bestellen möchten, antworten Sie einfach, ich helfe gern."},
}
SUMMARY_TOPIC = {"shipping": "a late delivery", "returns": "a return and refund", "damaged": "a damaged item",
                 "wrong_item": "a wrong item", "payment": "a double charge", "account": "a login problem",
                 "product_question": "a product question", "order_change": "changing the delivery address",
                 "other": "an issue"}


def classify(text: str) -> dict:
    text = re.sub(r"\[[A-Z_0-9]+\]", "", text)  # placeholders like [CUSTOMER_NAME] aren't shouting
    lower = text.lower()
    category = next((name for name, pattern in CATEGORY_RULES if re.search(pattern, lower)), "other")
    caps_words = len(re.findall(r"\b[A-ZÄÖÜ]{4,}\b", text))
    if re.search(ANGRY, lower) or (caps_words and "!" in text):
        sentiment = "angry"
    elif re.search(NEGATIVE, lower):
        sentiment = "negative"
    elif re.search(POSITIVE, lower):
        sentiment = "positive"
    else:
        sentiment = "neutral"
    deadline = re.search(r"saturday|samstag|tomorrow|morgen|by friday|bis freitag", lower)
    if sentiment == "angry" and deadline:
        priority = "urgent"
    elif sentiment == "angry" or category in ("damaged", "wrong_item"):
        priority = "high"
    elif category in ("account", "product_question"):
        priority = "low"
    else:
        priority = "normal"
    return {"category": category, "priority": priority, "sentiment": sentiment}


def _section(text: str, name: str) -> str:
    m = re.search(rf"^{name}[^\n]*:\s*\n?(.*?)(?=^[A-Z][A-Z ()0-9]*:|\Z)", text, re.DOTALL | re.MULTILINE)
    return m.group(1).strip() if m else ""


def _field(text: str, name: str) -> str:
    m = re.search(rf"^{name}: (.*)$", text, re.MULTILINE)
    return m.group(1).strip() if m else ""


def draft_reply(user: str) -> str:
    language = "de" if _field(user, "LANGUAGE") == "de" else "en"
    category = _field(user, "CATEGORY")
    thread = _section(user, "THREAD")
    if category not in REPLIES[language]:
        category = classify(thread)["category"]
    order_line = next((line for line in _section(user, "ORDERS").splitlines() if line.startswith("- ")), "")
    fields = dict(re.findall(r"(\w+)=([^|]+?)(?=\s*\||$)", order_line))
    order = fields.get("number", "")
    referenced = re.findall(r"NW-\d+", thread)
    if referenced:
        order = referenced[-1]
        for line in _section(user, "ORDERS").splitlines():
            if order in line:
                fields = dict(re.findall(r"(\w+)=([^|]+?)(?=\s*\||$)", line))
    status = fields.get("status", "processing")
    carrier, tracking = fields.get("carrier"), fields.get("tracking")
    values = {
        "order": order or ("your order" if language == "en" else "Ihre Bestellung"),
        "item": fields.get("items", "").split(";")[0].strip() or ("item" if language == "en" else "Artikel"),
        "status_en": STATUS["en"].get(status, status), "status_de": STATUS["de"].get(status, status),
        "carrier_en": f" with {carrier} (tracking number {tracking})" if carrier and tracking else "",
        "carrier_de": f" mit {carrier} (Sendungsnummer {tracking})" if carrier and tracking else "",
        "next_en": NEXT["en"].get(status, NEXT["en"]["processing"]),
        "next_de": NEXT["de"].get(status, NEXT["de"]["processing"]),
        "change_en": CHANGE["en"].get(status, CHANGE["en"]["delivered"]),
        "change_de": CHANGE["de"].get(status, CHANGE["de"]["delivered"]),
    }
    upset = classify(thread)["sentiment"] in ("angry", "negative")
    body = REPLIES[language][category].format(**values)
    if language == "de":
        # after "Hallo Name," German continues in lower case; a sentence after the apology starts upper case
        sorry = "es tut mir leid, dass Sie warten mussten. " if upset and category == "shipping" else ""
        text = sorry + (body[0].upper() + body[1:] if sorry else body)
        return f"Hallo [CUSTOMER_FIRST_NAME],\n\n{text}\n\nViele Grüße\n[AGENT_NAME]"
    sorry = "I'm sorry for the wait. " if upset and category == "shipping" else ""
    return f"Hi [CUSTOMER_FIRST_NAME],\n\n{sorry}{body}\n\nBest regards\n[AGENT_NAME]"


def summarise(user: str) -> str:
    thread = _section(user, "THREAD")
    lines = [line for line in thread.splitlines() if re.match(r"^(customer|agent): ", line)]
    first = lines[0].split(": ", 1)[1] if lines else thread
    topic = SUMMARY_TOPIC[classify(first)["category"]]
    order = re.search(r"NW-\d+", thread)
    last_author = lines[-1].split(":", 1)[0] if lines else "customer"
    waiting = "the customer is waiting for an update" if last_author == "customer" else \
        "the team has replied and is waiting for the customer"
    deadline = " and wants it solved by Friday" if re.search(r"friday|freitag", thread.lower()) else ""
    return (f"[CUSTOMER_NAME] contacted us about {topic}{f' on order {order.group(0)}' if order else ''}{deadline}; "
            f"after {len(lines)} messages, {waiting}.")


def digest(user: str) -> str:
    data = json.loads(_section(user, "DATA"))
    day = _field(user, "DATE")
    counts = data["counts"]
    top = data["top_issues"]
    angry = data["angry_customers"]
    new = f"{counts['new']} new ticket{'s' if counts['new'] != 1 else ''}"
    lines = [f"Subject: Support digest for {day}: {new}, {counts['open']} open", "",
             f"On {day}, {new} came in, and {counts['open']} tickets are open in total. "
             f"The biggest topic was {top[0]['category'].replace('_', ' ') if top else 'none'}.", "",
             "Ticket counts",
             f"- New: {counts['new']}  Open: {counts['open']}  Pending: {counts['pending']}  "
             f"Closed: {counts['closed']}", "", "Top issues"]
    lines += [f"- {t['category'].replace('_', ' ')}: {t['count']}" for t in top[:3]] or ["- none"]
    lines += ["", "Angry customers"]
    lines += [f"- #{a['ticket']} {a['customer']}: {a['subject']}" for a in angry] or ["- none today"]
    focus = (f"Answer the {len(angry)} angry customer(s) first, then the "
             f"{top[0]['category'].replace('_', ' ') if top else 'open'} tickets.") if angry else \
        f"Work through the {top[0]['category'].replace('_', ' ') if top else 'open'} tickets first."
    lines += ["", "Suggested focus", f"- {focus}"]
    return "\n".join(lines)


class DemoLLM:
    def complete(self, system: str, user: str) -> str:
        task = re.match(r"TASK: (\w+)", system)
        task = task.group(1) if task else ""
        if task == "ticket_tagging":
            return json.dumps(classify(_field(user, "SUBJECT") + "\n" + _section(user, "MESSAGE")))
        if task == "reply_draft":
            return draft_reply(user)
        if task == "thread_summary":
            return summarise(user)
        if task == "daily_digest":
            return digest(user)
        return ""
