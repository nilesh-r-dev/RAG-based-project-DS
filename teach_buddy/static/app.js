"use strict";
const $ = id => document.getElementById(id);
let documents = [], chats = [], activeChat = null, selected = new Set(), busy = false;
const el = (tag, className, text) => {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
};
async function api(path, options = {}) {
  const response = await fetch(path, options);
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Request failed. Check the input and try again.");
  return body;
}
function error(message) {
  $("api-error").hidden = !message;
  $("api-error").textContent = message || "";
}
function lock(value) {
  busy = value;
  for (const button of document.querySelectorAll("button:not(#toggle-sidebar), input[type=file], input[type=checkbox]")) button.disabled = value;
  $("send").textContent = value ? "Working…" : "Send ↑";
}
function renderChats() {
  $("chat-list").replaceChildren();
  for (const chat of chats) {
    const button = el("button", chat.id === activeChat ? "active" : "", chat.title);
    button.type = "button";
    button.disabled = busy;
    button.title = chat.title;
    button.addEventListener("click", () => switchChat(chat.id));
    $("chat-list").append(button);
  }
  const chat = chats.find(c => c.id === activeChat);
  $("chat-title").textContent = chat?.title || "New chat";
}
function renderDocuments() {
  $("document-list").replaceChildren();
  $("doc-count").textContent = documents.length;
  if (!documents.length) $("document-list").append(el("p", "empty", "Your library is empty."));
  for (const doc of documents) {
    const row = el("div", "doc"), info = el("div", "doc-info");
    const checkbox = el("input");
    checkbox.type = "checkbox";
    checkbox.checked = selected.has(doc.id);
    checkbox.disabled = busy;
    checkbox.setAttribute("aria-label", "Search in " + doc.name);
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) selected.add(doc.id); else selected.delete(doc.id);
      updateCount();
    });
    info.append(el("div", "doc-name", doc.name),
      el("div", "doc-meta", (doc.kind === "pdf" ? doc.pages + " pages" : "Lecture transcript") + " · " + doc.chunk_count + " chunks"));
    if (doc.skipped_pages.length) info.append(el("div", "doc-meta", "Text missing on " + doc.skipped_pages.length + " page(s)"));
    const remove = el("button", "remove", "×");
    remove.type = "button";
    remove.disabled = busy;
    remove.setAttribute("aria-label", "Remove " + doc.name);
    remove.addEventListener("click", () => removeDocument(doc));
    row.append(checkbox, info, remove); $("document-list").append(row);
  }
  updateCount();
}
function updateCount() {
  $("source-count").textContent = selected.size ? selected.size + " source" + (selected.size === 1 ? "" : "s") + " selected" : "No sources selected";
}
async function refreshDocuments() {
  const old = new Set(documents.map(d => d.id));
  documents = activeChat ? await api("/api/chats/"+encodeURIComponent(activeChat)+"/documents") : [];
  selected = new Set(documents.filter(d => selected.has(d.id) || !old.has(d.id)).map(d => d.id));
  renderDocuments();
}
async function refreshChats() { chats = await api("/api/chats"); renderChats(); }
function time(seconds) {
  if (seconds == null) return "—";
  const s = Math.floor(seconds);
  return Math.floor(s / 3600) ? [Math.floor(s / 3600), Math.floor(s / 60) % 60, s % 60].map(v => String(v).padStart(2, "0")).join(":") : Math.floor(s / 60) + ":" + String(s % 60).padStart(2, "0");
}
function message(role, content, sources = []) {
  $("welcome").hidden = true;
  const row = el("div", "message " + role);
  if (role === "assistant") {
    row.append(el("div", "avatar", "TB"));
    const body = el("div", "answer-body");
    body.append(el("span", "answer-label", "Teach Buddy Chat"), el("div", "bubble", String(content).replace(/^\s*(?:\*\*|#{1,6}\s*)?General explanation\s*[—–-]\s*not verified against attached materials(?:\*\*)?\s*$/gim, "").trim()));
    if (sources.length) {
      const container = el("div", "sources");
      container.append(el("h3", "", "Referenced study materials"));
      for (const source of sources) {
        const details = el("details", "source");
        const location = source.kind === "pdf" ? "Page " + source.page :
          "Video " + source.video_number + " · " + time(source.start) + "–" + time(source.end);
        details.append(el("summary", "", "[" + source.id + "] " + (source.title || source.name) + " · " + location),
          el("p", "", source.translated_text || source.text));
        container.append(details);
      }
      body.append(container);
    }
    row.append(body);
  } else row.append(el("div", "bubble", content));
  $("messages").append(row);
  $("chat-scroll").scrollTop = $("chat-scroll").scrollHeight;
  return row;
}
async function switchChat(id) {
  if (busy) return;
  lock(true); error("");
  try {
    const messages = await api("/api/chats/" + encodeURIComponent(id) + "/messages");
    activeChat = id; selected.clear(); await refreshDocuments(); renderChats();
    $("messages").replaceChildren(); $("welcome").hidden = messages.length > 0;
    for (const m of messages) message(m.role, m.content, m.sources);
    if (!messages.length) $("chat-scroll").scrollTop = 0;
    $("sidebar").classList.remove("open");
    $("toggle-sidebar").setAttribute("aria-expanded", "false");
  } catch (e) { error(e.message); } finally { lock(false); }
}
async function newChat() {
  if (busy) return;
  lock(true); error("");
  try {
    const chat = await api("/api/chats", {method:"POST"});
    activeChat = chat.id; $("messages").replaceChildren(); $("welcome").hidden = false;
    selected.clear(); await refreshDocuments(); await refreshChats();
    $("sidebar").classList.remove("open");
    $("toggle-sidebar").setAttribute("aria-expanded", "false");
  } catch(e) { error(e.message); } finally { lock(false); }
}
async function uploadFiles(files) {
  if (busy || !files.length) return;
  if (files.length > 10) { $("upload-status").textContent = "Choose at most 10 files per upload."; return; }
  lock(true); error("");
  $("upload-status").textContent = "Reading and indexing " + files.length + " file(s) with Teach Buddy. This may take a moment…";
  try {
    const form = new FormData();
    for (const file of files) form.append("files", file);
    if (!activeChat) { activeChat = (await api("/api/chats",{method:"POST"})).id; await refreshChats(); }
    const data = await api("/api/documents?chat_id="+encodeURIComponent(activeChat), {method:"POST",body:form});
    $("upload-status").textContent = data.results.map(r => r.filename + ": " +
      (r.status === "error" ? r.error : r.status === "duplicate" ? "Already indexed" : "Indexed" + (r.document.skipped_pages.length ? " (some pages require OCR)" : ""))).join("\n");
    await refreshDocuments();
  } catch(e) { $("upload-status").textContent = e.message; }
  finally { $("files").value = ""; lock(false); }
}
async function removeDocument(doc) {
  if (busy || !window.confirm("Remove " + doc.name + " and its searchable chunks from the library? Previous chat answers will remain.")) return;
  lock(true); error("");
  try { await api("/api/documents/" + encodeURIComponent(doc.id), {method:"DELETE"}); await refreshDocuments(); }
  catch(e) { error(e.message); } finally { lock(false); }
}
async function sendQuestion(event) {
  event.preventDefault();
  if (busy) return;
  const question = $("question").value.trim();
  if (!question) return;
  if (!activeChat) { await newChat(); if (!activeChat) return; }
  lock(true); error(""); $("question").value = "";
  const userMessage = message("user", question);
  const pending = message("assistant", "Searching your materials and preparing an answer…");
  let saved = false;
  try {
    const result = await api("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({chat_id:activeChat,question,document_ids:[...selected],mode:"auto"})});
    saved = true; pending.remove(); message("assistant",result.answer,result.sources); await refreshChats();
  } catch(e) {
    if (!saved) { pending.remove(); userMessage.remove(); $("question").value = question; $("welcome").hidden = $("messages").children.length > 0; }
    error(e.message);
  } finally { lock(false); $("question").focus(); }
}
$("new-chat").addEventListener("click", newChat);
$("question-form").addEventListener("submit", sendQuestion);
$("question").addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("question-form").requestSubmit(); } });
$("files").addEventListener("change", e => uploadFiles(Array.from(e.target.files)));
$("select-all").addEventListener("click", () => { selected = new Set(documents.map(d => d.id)); renderDocuments(); });
$("toggle-sidebar").addEventListener("click", () => {
  const open = $("sidebar").classList.toggle("open"); $("toggle-sidebar").setAttribute("aria-expanded", String(open));
});
for (const button of document.querySelectorAll("[data-prompt]")) button.addEventListener("click", () => { $("question").value = button.dataset.prompt; $("question").focus(); });
const drop = $("drop-zone");
for (const event of ["dragenter","dragover"]) drop.addEventListener(event, e => { e.preventDefault(); if (!busy) drop.classList.add("dragging"); });
for (const event of ["dragleave","drop"]) drop.addEventListener(event, e => { e.preventDefault(); drop.classList.remove("dragging"); });
drop.addEventListener("drop", e => uploadFiles(Array.from(e.dataTransfer.files)));
(async function init() {
  lock(true);
  try {
    const health = await api("/api/health");
    $("health-label").textContent = health.gemini_configured ? "Study service ready" : "Study service unavailable";
    $("health-dot").classList.toggle("ready", health.gemini_configured);
    await refreshDocuments(); await refreshChats();
    lock(false);
    if (chats.length) await switchChat(chats[0].id); else await newChat();
    if (!health.gemini_configured) error("The study service is not configured. Contact the administrator.");
  } catch(e) { error(e.message); } finally { lock(false); }
})();
