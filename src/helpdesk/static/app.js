// Small helpers for the helpdesk pages. The AI parts only run when their elements exist on the page.
const ticketEl = document.querySelector("[data-ticket]");
const esc = text => String(text ?? "").replace(/[&<>"']/g,
  c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ticketId = ticketEl ? ticketEl.dataset.ticket : null;

async function api(method, url, body) {
  const res = await fetch(url, { method, headers: { "Content-Type": "application/json" },
                                 body: body ? JSON.stringify(body) : undefined });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail ? JSON.stringify(data.detail) : res.statusText);
  return data;
}

async function suggestReply() {
  const button = document.getElementById("suggest");
  button.disabled = true; button.textContent = "Writing a draft…";
  try {
    const data = await api("POST", `/api/tickets/${ticketId}/ai/reply-suggestion`,
                           { agent: document.getElementById("agent").value });
    if (data.available) {
      document.getElementById("reply-body").value = data.draft;
      document.getElementById("ai-assisted").value = "1";
      document.getElementById("draft-note").hidden = false;
    } else {
      document.getElementById("reply-status").textContent = data.message;
    }
  } catch (err) {
    document.getElementById("reply-status").textContent = "AI suggestion unavailable: " + err.message;
  }
  button.disabled = false; button.textContent = "✨ Suggest a reply";
}

async function sendReply(event) {
  event.preventDefault();
  const status = document.getElementById("reply-status");
  try {
    await api("POST", `/api/tickets/${ticketId}/replies`, {
      agent: document.getElementById("agent").value,
      body: document.getElementById("reply-body").value,
      ai_assisted: document.getElementById("ai-assisted").value === "1",
    });
    status.textContent = "Reply sent.";
    location.reload();
  } catch (err) { status.textContent = "Could not send: " + err.message; }
}

async function saveTicket() {
  const value = id => document.getElementById(id).value || null;
  await api("PATCH", `/api/tickets/${ticketId}`,
            { status: value("f-status"), category: value("f-category"), priority: value("f-priority") });
  location.reload();
}

async function applyTags(category, priority) {
  await api("PATCH", `/api/tickets/${ticketId}`, { category, priority });
  location.reload();
}

async function loadSimilar() {
  const box = document.getElementById("similar");
  if (!box) return;
  try {
    const data = await api("GET", `/api/tickets/${ticketId}/ai/similar`);
    box.innerHTML = data.results.length ? data.results.map(r =>
      `<div class="similar-item"><a href="/tickets/${Number(r.id)}">#${Number(r.id)} ${esc(r.subject)}</a>
       <span class="muted">· ${esc(r.status)}${r.category ? " · " + esc(r.category.replace("_", " ")) : ""}</span></div>`).join("")
      + `<div class="muted" style="font-size:12px">method: ${esc(data.method)}</div>` : "No similar tickets.";
  } catch (err) { box.textContent = "Not available right now."; }
}

async function createTicket(event) {
  event.preventDefault();
  const value = id => document.getElementById(id).value;
  try {
    const data = await api("POST", "/api/tickets", {
      customer_email: value("n-customer"), subject: value("n-subject"), body: value("n-body"),
      order_number: value("n-order") || null,
    });
    location.href = `/tickets/${data.id}`;
  } catch (err) { document.getElementById("new-status").textContent = "Could not create the ticket: " + err.message; }
}

loadSimilar();
