let sessionId = null;

const messagesEl = document.getElementById("messages");
const formEl = document.getElementById("chat-form");
const inputEl = document.getElementById("message-input");
const docxInputEl = document.getElementById("docx-input");
const badgeEl = document.getElementById("session-badge");
const modeBadgeEl = document.getElementById("mode-badge");
const newChatBtn = document.getElementById("new-chat-btn");

function appendMessage(role, text, linkUrl = null) {
  const div = document.createElement("div");
  div.className = `msg ${role}`;
  div.textContent = text;
  if (linkUrl) {
    const p = document.createElement("p");
    p.style.margin = "10px 0 0";
    const a = document.createElement("a");
    a.href = linkUrl;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
    a.textContent = "Open Google Slides Presentation →";
    a.style.fontWeight = "600";
    p.appendChild(a);
    div.appendChild(p);
  }
  messagesEl.appendChild(div);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function updateChecklist(c) {
  if (!c) return;
  const setItem = (id, done, label) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.classList.toggle("done", Boolean(done));
    el.innerHTML = `<span class="dot"></span>${label}`;
  };
  setItem(
    "chk-oos",
    c.order_of_service_uploaded,
    c.order_of_service_uploaded ? `Order of Service (${c.order_of_service_filename})` : "Order of Service (.docx)"
  );
  setItem("chk-date", Boolean(c.service_date), c.service_date ? `Service Date: ${c.service_date}` : "Service Date");
  setItem("chk-birthdays", c.birthdays_answered, `Birthdays (${c.birthdays_count})`);
  setItem("chk-reader", c.bible_reader && c.bible_reader !== "[READER TBD]", `Bible Reader: ${c.bible_reader}`);
  setItem("chk-notices", c.notices_count > 0, `Weekly Notices (${c.notices_count})`);
}

function renderConfirmationCard(conf) {
  const card = document.createElement("div");
  card.className = "hitl-card";
  card.innerHTML = `
    <h3>Human-in-the-Loop Confirmation Required</h3>
    <div style="white-space: pre-wrap; font-size: 0.9rem;"></div>
    <div class="hitl-actions">
      <button type="button" class="btn-primary approve-btn">Approve &amp; Create Google Slides</button>
      <button type="button" class="btn-secondary cancel-btn">Request Changes</button>
    </div>
  `;
  card.querySelector("div").textContent = conf.confirmation_prompt;

  card.querySelector(".approve-btn").addEventListener("click", async () => {
    card.querySelectorAll("button").forEach((b) => (b.disabled = true));
    const res = await fetch(`/api/sessions/${sessionId}/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approved: true }),
    });
    const data = await res.json();
    const liveUrl = data.result && !data.result.dry_run ? data.result.presentation_url : null;
    appendMessage("assistant", data.reply || "Slides created.", liveUrl);
    updateChecklist(data.checklist);
  });

  card.querySelector(".cancel-btn").addEventListener("click", async () => {
    card.querySelectorAll("button").forEach((b) => (b.disabled = true));
    const res = await fetch(`/api/sessions/${sessionId}/confirm`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ approved: false }),
    });
    const data = await res.json();
    appendMessage("assistant", data.reply || "Cancelled.");
    updateChecklist(data.checklist);
  });

  messagesEl.appendChild(card);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

async function initSession() {
  messagesEl.innerHTML = "";
  const [healthRes, res] = await Promise.all([
    fetch("/health"),
    fetch("/api/sessions", { method: "POST" }),
  ]);
  const health = await healthRes.json();
  if (modeBadgeEl) {
    modeBadgeEl.textContent = health.dry_run ? "Dry-Run Preview Mode" : "Live Google Slides";
    modeBadgeEl.style.background = health.dry_run ? "#fff8e1" : "#e6f4ea";
    modeBadgeEl.style.color = health.dry_run ? "#8a5a00" : "#137333";
  }
  const data = await res.json();
  sessionId = data.session_id;
  badgeEl.textContent = `Session ${sessionId}`;
  appendMessage("assistant", data.greeting);
  updateChecklist(data.checklist);
}

formEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = inputEl.value.trim();
  if (!text || !sessionId) return;
  inputEl.value = "";
  appendMessage("user", text);

  const res = await fetch(`/api/sessions/${sessionId}/message`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message: text }),
  });
  const data = await res.json();
  updateChecklist(data.checklist);
  if (data.status === "pending_confirmation" && data.confirmation) {
    renderConfirmationCard(data.confirmation);
  } else {
    appendMessage("assistant", data.reply || JSON.stringify(data));
  }
});

docxInputEl.addEventListener("change", async () => {
  const file = docxInputEl.files[0];
  if (!file || !sessionId) return;
  appendMessage("user", `Uploaded Order of Service: ${file.name}`);
  const form = new FormData();
  form.append("file", file);
  const res = await fetch(`/api/sessions/${sessionId}/upload`, {
    method: "POST",
    body: form,
  });
  const data = await res.json();
  appendMessage("assistant", data.reply || data.message || "File processed.");
  updateChecklist(data.checklist);
  docxInputEl.value = "";
});

document.querySelectorAll("[data-sample]").forEach((btn) => {
  btn.addEventListener("click", async () => {
    if (!sessionId) return;
    const sampleName = btn.getAttribute("data-sample");
    appendMessage("user", `Loaded synthetic sample: ${sampleName}`);
    const res = await fetch(`/api/sessions/${sessionId}/use-sample/${sampleName}`, {
      method: "POST",
    });
    const data = await res.json();
    appendMessage("assistant", data.reply || data.message);
    updateChecklist(data.checklist);
  });
});

newChatBtn.addEventListener("click", initSession);
initSession();
