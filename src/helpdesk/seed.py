"""Demo data for the FICTIONAL online shop "Nordwind Outdoor": 30 customers, 80 orders, 60 support tickets in
English and German. A fixed random seed makes it the same on every machine.

All names are invented, e-mail addresses use example.com, and phone numbers are fake (0000).

    helpdesk seed
"""

from __future__ import annotations

import random
from datetime import datetime, timedelta
from pathlib import Path

from .db import Database

SEED = 21
FIRST = ["Anna", "Lukas", "Mia", "Jonas", "Emma", "Felix", "Lena", "Paul", "Clara", "Noah", "Ida", "Elias", "Sofia",
         "Ben", "Marie", "Tom", "Leonie", "Finn", "Hannah", "Oskar", "Nora", "Theo", "Greta", "Moritz", "Ella", "Jan",
         "Lea", "Max", "Zoe", "Erik"]
LAST = ["Birkholz", "Eschbach", "Falkenrath", "Grauwald", "Hagedorn", "Isenburg", "Kranich", "Lindqvist", "Moosbach",
        "Nebelung", "Ottersberg", "Quellmann", "Rabenau", "Sommerfeld", "Tannhauser", "Wiesental", "Ashcombe",
        "Brightmoor", "Coldridge", "Dunholm", "Fernwood", "Glenmere", "Hollowell", "Kestridge"]
CITIES = [("Hamburg", "DE", "de"), ("Munich", "DE", "de"), ("Leipzig", "DE", "de"), ("Vienna", "AT", "de"),
          ("Zurich", "CH", "de"), ("Bristol", "UK", "en"), ("Leeds", "UK", "en"), ("Copenhagen", "DK", "en"),
          ("Amsterdam", "NL", "en"), ("Dublin", "IE", "en")]
PRODUCTS = [("Trail Runner 30L Backpack", 89.0), ("Fjell Hiking Boots", 149.0), ("Polar Down Jacket", 219.0),
            ("Merino Base Layer", 59.0), ("Ultralight 2P Tent", 299.0), ("Trekking Poles (pair)", 49.0),
            ("Rain Shell Jacket", 129.0), ("Camping Stove", 64.0), ("Sleeping Bag -5°C", 139.0),
            ("Headlamp 400lm", 34.0), ("Wool Hiking Socks (3)", 24.0), ("Insulated Bottle 1L", 29.0)]
CARRIERS = ["DHL", "DPD", "UPS"]

# (category, priority, sentiment, english, german). {item}, {order}, {first}, {email}, {phone} are filled in.
TEMPLATES = [
    ("shipping", "normal", "neutral",
     "Where is my order {order}? I ordered the {item} over a week ago and the tracking hasn't changed for days.",
     "Wo bleibt meine Bestellung {order}? Ich habe den Artikel {item} vor über einer Woche bestellt und die "
     "Sendungsverfolgung zeigt seit Tagen nichts Neues."),
    ("shipping", "high", "angry",
     "This is the THIRD time I'm asking! Order {order} still hasn't arrived and I need the {item} for a trip on "
     "Saturday. Completely unacceptable!",
     "Das ist jetzt das DRITTE Mal, dass ich nachfrage! Bestellung {order} ist immer noch nicht da und ich brauche "
     "den Artikel {item} am Samstag für eine Tour. Absolut inakzeptabel!"),
    ("returns", "normal", "neutral",
     "I'd like to return the {item} from order {order}. It doesn't fit. How do I get a return label?",
     "Ich möchte den Artikel {item} aus Bestellung {order} zurückschicken, er passt nicht. Wie bekomme ich ein "
     "Rücksendeetikett?"),
    ("returns", "normal", "negative",
     "I sent back the {item} (order {order}) two weeks ago and still haven't received my refund. Please check.",
     "Ich habe den Artikel {item} (Bestellung {order}) vor zwei Wochen zurückgeschickt und noch keine Erstattung "
     "erhalten. Bitte prüfen Sie das."),
    ("damaged", "high", "negative",
     "The {item} from order {order} arrived damaged: the zip is broken and there's a tear in the fabric. "
     "You can reach me at {phone}.",
     "Der Artikel {item} aus Bestellung {order} ist beschädigt angekommen: Der Reißverschluss ist kaputt und der "
     "Stoff gerissen. Sie erreichen mich unter {phone}."),
    ("wrong_item", "high", "negative",
     "I ordered the {item} (order {order}) but received something completely different. Please send the right one.",
     "Ich habe den Artikel {item} bestellt (Bestellung {order}), aber etwas ganz anderes bekommen. Bitte schicken "
     "Sie mir den richtigen Artikel."),
    ("payment", "normal", "neutral",
     "I was charged twice for order {order}. Can you refund the duplicate payment? My account email is {email}.",
     "Mir wurde Bestellung {order} doppelt abgebucht. Können Sie die doppelte Zahlung erstatten? Meine "
     "E-Mail-Adresse ist {email}."),
    ("account", "low", "neutral",
     "I can't log in to my account. The password reset email never arrives at {email}.",
     "Ich kann mich nicht in mein Kundenkonto einloggen. Die E-Mail zum Zurücksetzen des Passworts kommt bei "
     "{email} nie an."),
    ("product_question", "low", "positive",
     "Love the gear so far! Quick question: is the {item} waterproof enough for multi-day hikes in Scotland?",
     "Bin bisher sehr zufrieden! Kurze Frage: Ist der Artikel {item} wasserdicht genug für mehrtägige Touren in "
     "den Alpen?"),
    ("order_change", "normal", "neutral",
     "Can I still change the delivery address for order {order}? I'll be at my parents' place next week.",
     "Kann ich die Lieferadresse für Bestellung {order} noch ändern? Ich bin nächste Woche bei meinen Eltern."),
]
FOLLOW_UPS = {
    "en": [("agent", "Thanks for getting in touch. I've asked our warehouse to check this and will update you "
                     "as soon as I hear back."),
           ("customer", "Any news? It's been three days and I still haven't heard anything."),
           ("agent", "Sorry for the wait. The warehouse confirmed the issue and we're preparing a solution."),
           ("customer", "OK, but I need this sorted by Friday. Please call me if needed: {phone}.")],
    "de": [("agent", "Danke für Ihre Nachricht. Ich habe unser Lager gebeten, das zu prüfen, und melde mich, "
                     "sobald ich eine Antwort habe."),
           ("customer", "Gibt es schon Neuigkeiten? Es sind jetzt drei Tage vergangen."),
           ("agent", "Entschuldigen Sie die Wartezeit. Das Lager hat das Problem bestätigt, wir kümmern uns darum."),
           ("customer", "Gut, aber ich brauche bis Freitag eine Lösung. Rufen Sie mich gern an: {phone}.")],
}
SUBJECTS = {
    "shipping": ("Where is my order?", "Wo ist meine Bestellung?"),
    "returns": ("Return / refund", "Rücksendung / Erstattung"),
    "damaged": ("Item arrived damaged", "Artikel beschädigt angekommen"),
    "wrong_item": ("Wrong item received", "Falschen Artikel erhalten"),
    "payment": ("Charged twice", "Doppelt abgebucht"),
    "account": ("Can't log in", "Login funktioniert nicht"),
    "product_question": ("Product question", "Frage zum Produkt"),
    "order_change": ("Change delivery address", "Lieferadresse ändern"),
}
AGENTS = ["Sam (Support)", "Kim (Support)", "Alex (Support)"]
LAST_DAY = datetime(2026, 11, 30, 17, 0)


def _ts(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M")


def seed(db_path: str | Path, seed_value: int = SEED) -> Database:
    path = Path(db_path)
    if path.exists():
        path.unlink()
    db = Database(path)
    rng = random.Random(seed_value)

    customers = []
    for cid in range(1, 31):
        first, last = FIRST[cid - 1], rng.choice(LAST)
        city, country, language = rng.choice(CITIES)
        email = f"{first}.{last}{cid}@example.com".lower()
        phone = f"+{rng.choice(['49', '43', '44', '45'])} 0000 {rng.randint(100000, 999999)}"
        customers.append((cid, f"{first} {last}", email, phone, city, country, language))
    with db.connect() as con:
        con.executemany("INSERT INTO customers VALUES (?, ?, ?, ?, ?, ?, ?)", customers)

    orders = []
    for oid in range(1, 81):
        customer = customers[(oid - 1) % 30] if oid <= 30 else rng.choice(customers)
        picks = rng.sample(PRODUCTS, k=rng.randint(1, 3))
        ordered = LAST_DAY - timedelta(days=rng.randint(3, 60), hours=rng.randint(0, 12))
        status = rng.choices(["delivered", "shipped", "processing", "returned"], weights=[55, 25, 12, 8])[0]
        carrier = rng.choice(CARRIERS) if status != "processing" else None
        tracking = f"{carrier[:2].upper()}{rng.randint(10**9, 10**10 - 1)}" if carrier else None
        orders.append((oid, f"NW-{10400 + oid}", customer[0], _ts(ordered), status,
                       "; ".join(name for name, _ in picks), round(sum(p for _, p in picks), 2), carrier, tracking))
    with db.connect() as con:
        con.executemany("INSERT INTO orders VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", orders)
    by_customer = {}
    for order in orders:
        by_customer.setdefault(order[2], []).append(order)

    tickets, messages = [], []
    for tid in range(1, 61):
        customer = customers[rng.randrange(30)]
        language = customer[6]
        order = rng.choice(by_customer[customer[0]])
        category, priority, sentiment, en, de = TEMPLATES[rng.randrange(len(TEMPLATES))]
        item = order[5].split("; ")[0]
        body = (de if language == "de" else en).format(item=item, order=order[1], first=customer[1].split()[0],
                                                      email=customer[2], phone=customer[3])
        created = LAST_DAY - timedelta(days=(60 - tid) // 9, hours=rng.randint(0, 9), minutes=rng.randint(0, 59))
        is_new = tid > 45                                      # the 15 newest haven't been triaged by an agent yet
        status = "open" if is_new else rng.choices(["open", "pending", "closed"], weights=[3, 3, 4])[0]
        subject = SUBJECTS[category][1 if language == "de" else 0]
        tickets.append((tid, customer[0], order[0], subject, status, None if is_new else category,
                        None if is_new else priority, _ts(created), _ts(created)))
        messages.append((tid, "customer", customer[1], body, _ts(created)))
        if not is_new and rng.random() < 0.3:                   # a longer thread
            moment = created
            for author_type, text in FOLLOW_UPS[language][: rng.randint(2, 4)]:
                moment += timedelta(hours=rng.randint(5, 30))
                author = rng.choice(AGENTS) if author_type == "agent" else customer[1]
                messages.append((tid, author_type, author, text.format(phone=customer[3]), _ts(moment)))
    with db.connect() as con:
        con.executemany("INSERT INTO tickets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", tickets)
        con.executemany("INSERT INTO messages (ticket_id, author_type, author, body, created_at) "
                        "VALUES (?, ?, ?, ?, ?)", messages)
        con.execute("UPDATE tickets SET updated_at = (SELECT MAX(created_at) FROM messages "
                    "WHERE messages.ticket_id = tickets.id)")
    return db
