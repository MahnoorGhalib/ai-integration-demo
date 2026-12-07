# Client guide: adding AI to the software you already have

## 30-second pitch

> "You don't need a new system to use AI. I add AI features to the one you already have: your helpdesk, CRM or internal tool. Each feature can be switched on or off, so if the AI is ever slow or down, your app simply works the way it does today. Customer data is masked before it reaches the AI, every answer is a suggestion your team approves, and you can see exactly what it costs per feature."

## What you get (the helpdesk example)

- **Automatic triage:** every new ticket gets a category, priority and mood. Angry customers and urgent cases stand out at once.
- **Reply drafts:** a draft in the customer's language that already includes the order status and tracking number. Your agent checks it, edits it and sends it. Nothing goes out on its own.
- **Summaries:** one line on top of long conversations, so nobody has to read 10 messages to catch up.
- **"Similar tickets":** how was this solved last time? It finds related cases even when they use different words.
- **A morning digest:** ticket counts, the top issues and the angry customers, as an e-mail ready to send to the team lead.
- **An admin page** with AI usage, cost per feature and any errors.

## How it fits into your system

1. Your app stays as it is. The AI is added beside it, through one small, clean interface.
2. Each feature has an on/off switch. You can start with one (for example, triage), measure it, then switch on the next.
3. If the AI provider is slow or down, the feature steps aside: tickets are created untagged, agents write replies themselves, and the digest falls back to plain figures. The error is logged, and your team keeps working.

## Questions clients ask

**"Is our customer data sent to an AI company?"**
Names, e-mail addresses, phone numbers and bank details are replaced with placeholders like `[CUSTOMER_NAME]` before anything leaves your system, and put back afterwards. For full control, the AI can run on your own server (Ollama), so nothing leaves your network at all.

**"Can the AI reply to a customer by itself?"**
No. It only writes drafts. Sending is always a person's click, and that is enforced in the code and covered by a test.

**"What does it cost?"**
Every AI call is logged with its tokens and cost, per feature. You see it on the admin page from day one. Repeated requests are cached, so the same question isn't paid for twice.

**"What if the AI gets it wrong?"**
Tags are suggestions with an "Apply" button, and drafts are edited before sending. Answers are checked against allowed values before they're saved, and numbers in the digest come from your database, not from the AI.

**"We use a different system. Does this work for us?"**
Yes, if it has a database or an API I can connect to. The pattern is the same: one AI module, feature switches, fallbacks, masking, caching and cost logging.

**"Can we change how the AI writes?"**
The instructions ("prompts") are kept in separate, numbered files. A new version can be tried for one feature and rolled back with a single setting.

**"Which AI provider?"**
Your choice: OpenAI, Google Gemini, or a free model on your own server. Switching is one setting; the app doesn't change.

## Demo script (3 minutes)

1. Start with `AI_ENABLED=false`: a normal helpdesk, with no AI anywhere.
2. Switch AI on and open the ticket list: categories, priorities and moods appear; the angry customer is marked "urgent".
3. Create a new ticket ("The zip on my jacket broke on the first day…"): it's tagged damaged, high, negative at once.
4. Open a long thread: a one-line summary on top, and similar tickets on the right.
5. Click **✨ Suggest a reply**: a draft with the real order status. Edit a sentence, then **Send**.
6. Open **AI usage**: calls, cost, cache hits and errors per feature, plus the daily digest ready to copy.

All demo data is fictional: an invented shop, invented customers, `example.com` e-mail addresses and phone numbers with 0000.
