"use strict";
const $ = id => document.getElementById(id);
import { readConfig, makeAuth, authErrorMessage, readAuthLink, emailVerification } from "./auth.js";
import { resolveTheme, themeChoice } from "./theme.js";
const config = readConfig(import.meta.env);
let incomingLink = readAuthLink(location.href);
if (incomingLink) {
  // Keep the credential in memory only, not in history, logs or storage.
  const cleaned = new URL(location.href);
  cleaned.hash = "";
  for (const key of ["error", "error_code", "error_description"]) cleaned.searchParams.delete(key);
  history.replaceState(null, "", cleaned.pathname + cleaned.search);
}
const auth = makeAuth(config);
const state = { base: config.apiURL, session: null, epoch: 0, online: false, gemini: false, documents: [], selected: new Set(), chats: [], active: null, busy: false };
let authMode = "login", authWorking = false, emailCooldownUntil = 0;
const el = (tag, className, text) => {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
};
async function api(path, options = {}, base = state.base, timeout = 180000) {
  if (!base || base !== config.apiURL) throw new Error("The backend URL is not configured.");
  const epoch = state.epoch;
  const headers = new Headers(options.headers);
  if (path !== "/api/health") {
    if (!state.online || !state.session) throw new Error("Sign in and check the backend connection.");
    headers.set("Authorization", "Bearer " + state.session.access_token);
  }
  let response;
  try {
    response = await fetch(base + path, { ...options, headers, credentials: "omit", redirect: "error", signal: AbortSignal.timeout(timeout) });
  } catch (err) {
    if (err.name === "TimeoutError" || err.name === "AbortError") throw new Error("The backend did not respond in time. Check its status before retrying.");
    throw new Error("Cannot reach the study service. Retry after the backend starts.");
  }
  let body;
  try { body = await response.json(); } catch (_) { throw new Error("The server did not return a valid Teach Buddy API response."); }
  if (epoch !== state.epoch) throw new Error("Your account session changed.");
  if (!response.ok) throw new Error(typeof body.detail === "string" ? body.detail : "The request failed (" + response.status + ").");
  return body;
}
function error(message) {
  $("error").textContent = message || "";
  $("error").hidden = !message;
}
function setStatus() {
  const ready = state.online && state.gemini;
  $("connection-dot").classList.toggle("online", ready);
  $("connection-text").textContent = !state.base ? "Backend not set" : !state.online ? "Backend offline" : state.gemini ? "Backend online" : "AI service unavailable";
  $("setup-hint").hidden = ready;
  $("setup-hint").querySelector("strong").textContent = state.online ? "Study service unavailable." : "Study service unavailable.";
  $("setup-hint").querySelector("p").textContent = state.online
    ? "The AI service is not configured. Contact the administrator or retry later."
    : "The study service must be deployed and online before you can upload or ask questions.";
  $("settings-status").textContent = $("connection-text").textContent;
}
function setBusy(value) {
  state.busy = value;
  const selectors = "#new-chat,#send,#drop-zone,#files,#attach,#select-all,#chat-list button,#document-list button,#document-list input,#connection-button,#open-settings,#retry-backend,#welcome-connect,#sign-out,#settings-signout";
  for (const control of document.querySelectorAll(selectors)) control.disabled = value;
  $("send").querySelector("span").textContent = value ? "Working…" : "Send";
}
function closeDrawers() {
  $("sidebar").classList.remove("open");
  $("library-panel").classList.remove("open");
  $("overlay").hidden = true;
}
function showDrawer(id) {
  closeDrawers();
  $(id).classList.add("open");
  const drawer = getComputedStyle($(id)).position === "fixed";
  $("overlay").hidden = !drawer;
}
function openSettings() {
  if (state.busy) return;
  closeDrawers(); setStatus();
  if (!$("settings-dialog").open) $("settings-dialog").showModal();
}
function updateSelection() {
  const size = state.selected.size;
  $("selected-label").textContent = size ? size + (size === 1 ? " source selected" : " sources selected") : "No sources selected";
  $("select-all").textContent = size && size === state.documents.length ? "Clear selection" : "Select all";
  $("select-all").disabled = state.busy || !state.documents.length;
}
function renderDocuments() {
  const list = $("document-list"); list.replaceChildren();
  $("doc-count").textContent = state.documents.length;
  $("side-count").textContent = state.documents.length;
  if (!state.documents.length) {
    const empty = el("div", "library-empty"), file = el("div", "empty-file");
    file.setAttribute("aria-hidden", "true");
    for (let i=0;i<3;i++) file.append(el("span"));
    empty.append(file,el("strong","","No materials yet"),el("p","","Upload your first PDF or transcript to start learning."));
    list.append(empty);
  }
  for (const doc of state.documents) {
    const row = el("div", "document");
    const checkbox = el("input");
    checkbox.type = "checkbox"; checkbox.checked = state.selected.has(doc.id); checkbox.disabled = state.busy;
    checkbox.setAttribute("aria-label", "Search in " + doc.name);
    checkbox.addEventListener("change", () => {
      checkbox.checked ? state.selected.add(doc.id) : state.selected.delete(doc.id);
      updateSelection();
    });
    const icon = el("div", "doc-icon" + (doc.kind === "pdf" ? "" : " json"), doc.kind === "pdf" ? "PDF" : "JSON");
    const info = el("div", "doc-info");
    info.append(el("strong","",doc.name),el("div","doc-meta",(doc.kind === "pdf" ? doc.pages + " pages" : "Lecture transcript") + " · " + doc.chunk_count + " chunks"));
    if (doc.skipped_pages?.length) info.append(el("div","doc-meta",doc.skipped_pages.length + " page(s) require OCR"));
    const remove = el("button","remove-doc","×");
    remove.type = "button"; remove.disabled = state.busy;
    remove.setAttribute("aria-label","Delete " + doc.name);
    remove.addEventListener("click", () => removeDocument(doc));
    row.append(checkbox, icon, info, remove); list.append(row);
  }
  updateSelection();
}
async function refreshDocuments() {
  const old = new Set(state.documents.map(d=>d.id));
  const docs = await api("/api/documents");
  if (!Array.isArray(docs)) throw new Error("The backend document API returned an invalid result.");
  state.documents = docs;
  state.selected = new Set(docs.filter(d=>state.selected.has(d.id)||!old.has(d.id)).map(d=>d.id));
  renderDocuments();
}
function renderChats() {
  $("chat-list").replaceChildren();
  $("chat-count").textContent = state.chats.length;
  if (!state.chats.length) $("chat-list").append(el("p","sidebar-empty","Your conversations will appear here."));
  for (const chat of state.chats) {
    const button = el("button","chat-item" + (chat.id === state.active ? " active" : ""), chat.title);
    button.type = "button"; button.disabled = state.busy; button.title = chat.title;
    button.addEventListener("click", () => switchChat(chat.id));
    $("chat-list").append(button);
  }
  $("chat-title").textContent = state.chats.find(c=>c.id===state.active)?.title || "New conversation";
}
async function refreshChats() {
  const chats = await api("/api/chats");
  if (!Array.isArray(chats)) throw new Error("The backend chat API returned an invalid result.");
  state.chats = chats; renderChats();
}
function formatTime(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const s = Math.floor(value);
  const minutes = String(Math.floor(s/60)%60).padStart(2,"0");
  const sec = String(s%60).padStart(2,"0");
  return s >= 3600 ? Math.floor(s/3600) + ":" + minutes + ":" + sec : minutes + ":" + sec;
}
function message(role, content, sources = [], pending = false) {
  $("welcome").hidden = true;
  const row = el("article","message " + (role==="user"?"user":"assistant") + (pending?" pending":""));
  if (role === "user") row.append(el("div","bubble",content));
  else {
    const mark = el("div","assistant-mark","TB"); mark.setAttribute("aria-hidden","true");
    const body = el("div","answer-body");
    body.append(el("span","answer-author","Teach Buddy Chat"),el("div","bubble",content));
    if (Array.isArray(sources) && sources.length) {
      const sourceList = el("div","source-list"); sourceList.append(el("h3","", "Referenced study materials"));
      for (const source of sources) {
        const detail = el("details","source-item");
        const location = source.kind === "pdf" ? "Page " + source.page : "Video " + source.video_number + " · " + formatTime(source.start) + "–" + formatTime(source.end);
        detail.append(el("summary","", "[" + source.id + "] " + (source.title || source.name) + " · " + location),el("p","",source.text));
        sourceList.append(detail);
      }
      body.append(sourceList);
    }
    row.append(mark,body);
  }
  $("messages").append(row);
  $("chat-scroll").scrollTop = $("chat-scroll").scrollHeight;
  return row;
}
function clearChat() {
  $("messages").replaceChildren(); $("welcome").hidden = false; $("chat-scroll").scrollTop = 0;
}
function restoreWelcome() { $("welcome").hidden = $("messages").children.length > 0; }
async function loadChat(id) {
  const messages = await api("/api/chats/" + encodeURIComponent(id) + "/messages");
  if (!Array.isArray(messages)) throw new Error("The backend chat history is invalid.");
  state.active = id; renderChats(); clearChat();
  for (const m of messages) message(m.role, m.content, m.sources);
}
async function switchChat(id) {
  if (state.busy) return;
  const epoch = state.epoch;
  setBusy(true); error("");
  try { await loadChat(id); closeDrawers(); }
  catch (e) { if (epoch === state.epoch) error(e.message); }
  finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); } }
}
async function createChat() {
  const chat = await api("/api/chats",{method:"POST"});
  state.active = chat.id; clearChat(); await refreshChats();
  return chat.id;
}
async function newChat() {
  if (state.busy) return;
  if (!state.online) { openSettings(); return; }
  const epoch = state.epoch;
  setBusy(true); error("");
  try { await createChat(); closeDrawers(); $("question").value = ""; $("question").focus(); }
  catch(e) { if (epoch === state.epoch) error(e.message); }
  finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); } }
}
function resetWorkspace() {
  state.documents = []; state.selected = new Set(); state.chats = []; state.active = null;
  renderDocuments(); renderChats(); clearChat(); $("upload-status").hidden = true;
}
async function connectToBackend() {
  if (state.busy || !state.session) return;
  const epoch = state.epoch;
  setBusy(true); error("");
  try {
    const health = await api("/api/health", {}, state.base, 90000);
    if (health.status !== "ok" || typeof health.gemini_configured !== "boolean" || health.auth_required !== true) {
      throw new Error("The configured backend is not an authenticated Teach Buddy v3 API.");
    }
    state.online = true; state.gemini = health.gemini_configured; setStatus();
    await refreshDocuments(); await refreshChats();
    if (state.chats.length && !state.active) await loadChat(state.chats[0].id);
    if ($("settings-dialog").open) $("settings-dialog").close();
    if (!state.gemini) error("The backend is online, but the AI service is not configured.");
  } catch(e) {
    if (epoch !== state.epoch) return;
    state.online = false; state.gemini = false; setStatus(); error(e.message);
  } finally {
    if (epoch === state.epoch) { setBusy(false); updateSelection(); }
  }
}
const darkPreference = matchMedia("(prefers-color-scheme: dark)");
let chosenTheme = "forest";
try { chosenTheme = themeChoice(localStorage.getItem("teach-buddy-theme-v3")); } catch (_) {}
function applyTheme(value) {
  chosenTheme = themeChoice(value);
  document.documentElement.dataset.theme = resolveTheme(chosenTheme, darkPreference.matches);
  for (const id of ["theme-select", "auth-theme-select"]) $(id).value = chosenTheme;
  for (const button of document.querySelectorAll("[data-theme-choice]")) {
    const selected = button.dataset.themeChoice === chosenTheme;
    button.classList.toggle("selected", selected); button.setAttribute("aria-pressed", String(selected));
  }
  try { localStorage.setItem("teach-buddy-theme-v3", chosenTheme); } catch (_) {}
}
for (const id of ["theme-select", "auth-theme-select"]) $(id).addEventListener("change", e=>applyTheme(e.target.value));
for (const button of document.querySelectorAll("[data-theme-choice]")) button.addEventListener("click", ()=>applyTheme(button.dataset.themeChoice));
darkPreference.addEventListener("change", ()=>applyTheme(chosenTheme));
applyTheme(chosenTheme);

function authNotice(problem = "", notice = "") {
  $("auth-error").textContent = problem; $("auth-error").hidden = !problem;
  $("auth-message").textContent = notice; $("auth-message").hidden = !notice;
}
function authBusy(value) {
  authWorking = value;
  for (const id of ["auth-submit","auth-toggle","google-login","forgot-password","resend-confirmation","enter-code","auth-email","auth-password","auth-code"]) $(id).disabled = value || !auth;
}
function displayAuthMode(mode) {
  authMode = mode;
  const signup = mode === "signup", reset = mode === "reset", recovery = mode === "recovery";
  const link = ["confirm-link","recovery-link"].includes(mode);
  const code = ["confirm-code","recovery-code"].includes(mode);
  const recovering = ["recovery-link","recovery-code"].includes(mode);
  const verification = link || code;
  const login = mode === "login";
  $("auth-title").textContent = recovery ? "Choose a new password" : reset ? "Reset password" : signup ? "Create your account" : verification ? (recovering ? "Verify password reset" : "Confirm your email") : "Welcome back";
  $("auth-subtitle").textContent = recovery ? "Enter your new password." : reset ? "We will email you a secure reset link and code." : signup ? "Start your private study workspace." : link ? "Continue to securely verify your email." : code ? "Enter the code from your newest Teach Buddy Chat email." : "Sign in to your Teach Buddy workspace.";
  $("auth-submit").textContent = recovery ? "Update password" : reset ? "Send reset email" : signup ? "Create account" : verification ? (recovering ? "Continue to reset password" : "Verify email") : "Sign in";
  $("auth-switch-text").textContent = login ? "Don't have an account?" : "Return to your account?";
  $("auth-toggle").textContent = login ? "Create an account" : "Sign in";
  $("auth-toggle").hidden = recovery;
  const showEmail = !recovery && !link, showPassword = login || signup || recovery;
  $("email-label").hidden = !showEmail; $("auth-email").hidden = !showEmail; $("auth-email").required = showEmail;
  $("password-label").hidden = !showPassword; $("auth-password").hidden = !showPassword; $("auth-password").required = showPassword;
  $("code-label").hidden = !code; $("auth-code").hidden = !code; $("auth-code").required = code;
  $("auth-password").minLength = signup || recovery ? 8 : 1;
  $("auth-password").autocomplete = signup || recovery ? "new-password" : "current-password";
  $("forgot-password").hidden = !login;
  $("resend-confirmation").hidden = !(login || signup || mode === "confirm-code");
  $("enter-code").hidden = !(login || signup || reset || link || mode === "recovery-code");
  $("enter-code").textContent = mode === "recovery-code" ? "Request a new reset email" : (reset || mode === "recovery-link") ? "Enter password reset code" : "Enter email confirmation code";
  $("google-login").hidden = !config.google || !(login || signup); $("google-divider").hidden = $("google-login").hidden;
  $("auth-password").value = ""; $("auth-code").value = ""; authNotice();
}
function maySendEmail() {
  const seconds = Math.ceil((emailCooldownUntil - Date.now()) / 1000);
  if (seconds <= 0) return true;
  authNotice("Wait " + seconds + " seconds before requesting another email. You can use the email already sent.");
  return false;
}
function markEmailSent() { emailCooldownUntil = Date.now() + 60000; }
function applySession(session, recovery = false) {
  if (recovery) {
    if (authMode === "recovery" && state.session?.user?.id === session?.user?.id) { state.session = session; return; }
    state.session = session; state.epoch++; state.online = false; state.gemini = false;
    resetWorkspace(); setBusy(false); setStatus(); displayAuthMode("recovery");
    document.body.classList.add("auth-gated"); $("auth-screen").hidden = false; return;
  }
  const prior = state.session?.user?.id;
  state.session = session;
  if (session && prior === session.user.id && authMode !== "recovery" && !document.body.classList.contains("auth-gated")) return;
  state.epoch++; state.online = false; state.gemini = false;
  resetWorkspace(); $("question").value = ""; $("files").value = ""; error(""); setBusy(false); setStatus(); closeDrawers();
  if ($("settings-dialog").open) $("settings-dialog").close();
  document.body.classList.toggle("auth-gated", !session);
  $("auth-screen").hidden = Boolean(session);
  if (!session) { displayAuthMode("login"); return; }
  authMode = "login"; $("auth-password").value = "";
  const name = session.user.user_metadata?.full_name || session.user.email?.split("@")[0] || "My workspace";
  $("profile-name").textContent = name; $("profile-email").textContent = session.user.email || "";
  $("profile-mark").textContent = name.slice(0,2).toUpperCase();
  connectToBackend();
}
$("auth-form").addEventListener("submit", async e=>{
  e.preventDefault(); if (!auth || authWorking) return;
  const mode = authMode;
  if ((mode === "reset" || mode === "signup") && !maySendEmail()) return;
  authBusy(true); authNotice();
  const email = $("auth-email").value.trim(), password = $("auth-password").value;
  try {
    if (mode === "reset") {
      const {error: failure} = await auth.auth.resetPasswordForEmail(email, {redirectTo: location.origin});
      if (failure) throw failure;
      markEmailSent(); displayAuthMode("recovery-code");
      authNotice("", "If the account exists, a reset email has been sent. Open the link or enter its code.");
    } else if (mode === "recovery") {
      const {error: failure} = await auth.auth.updateUser({password});
      if (failure) throw failure;
      const {data} = await auth.auth.getSession();
      applySession(data.session);
    } else if (mode === "signup") {
      const {data, error: failure} = await auth.auth.signUp({email,password,options:{emailRedirectTo:location.origin}});
      if (failure) throw failure;
      if (data.session) applySession(data.session);
      else {
        markEmailSent(); displayAuthMode("confirm-code");
        authNotice("", "Check your inbox and spam. Open the confirmation link or enter the code.");
      }
    } else if (["confirm-link","recovery-link","confirm-code","recovery-code"].includes(mode)) {
      const payload = emailVerification(mode, email, $("auth-code").value.trim(), incomingLink);
      const {data, error: failure} = await auth.auth.verifyOtp(payload);
      if (failure) throw failure;
      if (!data.session) throw new Error("No verified session was returned. Please try again.");
      incomingLink = null;
      applySession(data.session, payload.type === "recovery");
      if (payload.type === "recovery") authNotice("", "Email verified. Choose your new password.");
    } else {
      const {data, error: failure} = await auth.auth.signInWithPassword({email,password});
      if (failure) throw failure;
      if (data.session) applySession(data.session);
    }
  } catch(e) {
    if (mode === "confirm-link" || mode === "recovery-link") {
      incomingLink = null;
      displayAuthMode(mode === "recovery-link" ? "recovery-code" : "confirm-code");
    }
    authNotice(authErrorMessage(e));
  } finally { authBusy(false); }
});
$("resend-confirmation").addEventListener("click", async ()=>{
  if (!auth || authWorking || !["login","signup","confirm-code"].includes(authMode)) return;
  const emailInput = $("auth-email");
  if (!emailInput.reportValidity() || !maySendEmail()) return;
  authBusy(true); authNotice();
  try {
    const {error: failure} = await auth.auth.resend({
      type: "signup", email: emailInput.value.trim(),
      options: { emailRedirectTo: location.origin }
    });
    if (failure) throw failure;
    markEmailSent(); displayAuthMode("confirm-code");
    authNotice("", "If confirmation is still needed, check your inbox and spam for a new email. Open the link or enter its code.");
  } catch(e) { authNotice(authErrorMessage(e)); }
  finally { authBusy(false); }
});
$("enter-code").addEventListener("click", ()=>{
  const mode = authMode; incomingLink = null;
  displayAuthMode(mode === "recovery-code" ? "reset" : (mode === "reset" || mode === "recovery-link") ? "recovery-code" : "confirm-code");
});
$("google-login").addEventListener("click", async ()=>{
  if (!auth || !config.google || authWorking) return;
  authBusy(true); authNotice();
  try {
    const {error: failure} = await auth.auth.signInWithOAuth({provider:"google",options:{redirectTo:location.origin}});
    if (failure) throw failure;
  } catch(e) { authNotice(e.message); authBusy(false); }
});
$("auth-toggle").addEventListener("click", ()=>{ incomingLink = null; displayAuthMode(authMode === "login" ? "signup" : "login"); });
$("forgot-password").addEventListener("click", ()=>displayAuthMode("reset"));
async function signOut() {
  if (!auth || state.busy) return;
  setBusy(true);
  try {
    const {error: failure} = await auth.auth.signOut({scope:"local"});
    if (failure) throw failure;
    applySession(null);
  } catch (e) { error(e.message); setBusy(false); updateSelection(); }
}
$("sign-out").addEventListener("click", signOut);
$("settings-signout").addEventListener("click", signOut);
displayAuthMode(incomingLink && incomingLink.kind !== "error" ? incomingLink.kind : "login");
if (!auth) { authNotice(config.issue); authBusy(false); }
else {
  authBusy(true);
  auth.auth.onAuthStateChange((event, session)=>{
    // Defer UI/session transitions outside the Supabase auth lock.
    setTimeout(()=>{
      if (event === "INITIAL_SESSION") {
        if (incomingLink && incomingLink.kind !== "error") {
          displayAuthMode(incomingLink.kind);
        } else {
          const issue = incomingLink?.message; incomingLink = null;
          applySession(session);
          if (issue && !session) authNotice(issue);
        }
        authBusy(false); return;
      }
      // Explicit link/code verification and sign-in handlers apply their own
      // sessions. An initial background refresh must not replace those screens.
      if (event === "SIGNED_OUT") { incomingLink = null; applySession(null); authBusy(false); return; }
      if (authWorking || incomingLink) return;
      if (event === "PASSWORD_RECOVERY") applySession(session, true);
      else if (authMode === "recovery" && session) state.session = session;
      else if (event === "SIGNED_IN" || event === "TOKEN_REFRESHED") {
        if (session) applySession(session);
      }
    },0);
  });
}
function startUpload() {
  if (state.busy) return;
  if (!state.online) { openSettings(); return; }
  if (!state.gemini) { error("The AI service is not configured."); return; }
  $("files").click();
}
async function uploadFiles(files) {
  if (state.busy || !files.length) return;
  if (!state.online) { openSettings(); return; }
  if (!state.gemini) { error("The AI service must be available before uploading."); return; }
  const status = $("upload-status"); status.hidden = false;
  if (files.length > 10) { status.textContent = "Choose up to 10 files at a time."; return; }
  if (files.reduce((sum, f)=>sum+f.size,0)>40*1024*1024) { status.textContent = "Total upload must not exceed 40 MB."; return; }
  if (files.some(f=>f.size > 20*1024*1024 || !/\.(pdf|json)$/i.test(f.name))) {
    status.textContent = "Upload PDF or JSON files no larger than 20 MB each."; return;
  }
  const epoch = state.epoch;
  setBusy(true); error("");
  status.textContent = "Indexing " + files.length + " file(s). This may take a few minutes.";
  try {
    const form = new FormData();
    for (const file of files) form.append("files",file);
    const result = await api("/api/documents",{method:"POST",body:form},state.base,300000);
    if (!Array.isArray(result.results)) throw new Error("The backend returned an invalid upload result.");
    status.textContent = result.results.map(r=>r.filename + ": " + (r.status==="error" ? r.error : r.status==="duplicate" ? "Already indexed" : "Indexed" + (r.document?.skipped_pages?.length ? " (some pages need OCR)" : ""))).join("\n");
    await refreshDocuments();
  } catch(e) { if (epoch === state.epoch) { status.textContent = e.message; try { await refreshDocuments(); } catch(_) {} } }
  finally { if (epoch === state.epoch) { $("files").value = ""; setBusy(false); updateSelection(); } }
}
async function removeDocument(doc) {
  if (state.busy || !confirm("Remove " + doc.name + " from your searchable library? Previous chat citations will stay in chat history.")) return;
  const epoch = state.epoch;
  setBusy(true); error("");
  try { await api("/api/documents/" + encodeURIComponent(doc.id),{method:"DELETE"}); await refreshDocuments(); }
  catch(e) { if (epoch === state.epoch) error(e.message); }
  finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); } }
}
async function ask(event) {
  event.preventDefault();
  if (state.busy) return;
  const question = $("question").value.trim();
  if (!question) return;
  if (!state.online) { openSettings(); return; }
  if (!state.gemini) { error("The AI service must be available before asking questions."); return; }
  if (!state.selected.size) { error("Upload and select at least one study material to ask a grounded question."); showDrawer("library-panel"); return; }
  const epoch = state.epoch;
  setBusy(true); error("");
  let userRow, pending, saved = false;
  try {
    if (!state.active) await createChat();
    $("question").value = "";
    userRow = message("user", question);
    pending = message("assistant","Searching the selected materials and preparing a grounded answer…",[],true);
    const result = await api("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({chat_id:state.active,question,document_ids:[...state.selected]})});
    if (typeof result.answer !== "string" || !Array.isArray(result.sources)) throw new Error("The backend returned an invalid answer.");
    saved = true; pending.remove(); message("assistant",result.answer,result.sources); await refreshChats();
  } catch(e) {
    if (epoch !== state.epoch) return;
    if (!saved) { userRow?.remove(); pending?.remove(); $("question").value = question; restoreWelcome(); }
    error(e.message);
  } finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); $("question").focus(); } }
}
$("new-chat").addEventListener("click",newChat);
$("connection-button").addEventListener("click",openSettings);
$("open-settings").addEventListener("click",openSettings);
$("welcome-connect").addEventListener("click",connectToBackend);
$("close-settings").addEventListener("click",()=>{if(!state.busy)$("settings-dialog").close()});
$("settings-dialog").addEventListener("cancel",e=>{if(state.busy)e.preventDefault()});
$("retry-backend").addEventListener("click",connectToBackend);
$("menu").addEventListener("click",()=>showDrawer("sidebar"));
$("open-library").addEventListener("click",()=>{showDrawer("library-panel");$("drop-zone").focus()});
$("library-toggle").addEventListener("click",()=>showDrawer("library-panel"));
$("close-library").addEventListener("click",closeDrawers);
$("overlay").addEventListener("click",closeDrawers);
window.addEventListener("resize",()=> { if(innerWidth>980)closeDrawers(); });
$("drop-zone").addEventListener("click",startUpload); $("attach").addEventListener("click",startUpload);
$("files").addEventListener("change",e=>uploadFiles(Array.from(e.target.files)));
for (const e of ["dragenter","dragover"]) $("drop-zone").addEventListener(e,event=>{event.preventDefault();if(!state.busy)$("drop-zone").classList.add("dragging")});
for (const e of ["dragleave","drop"]) $("drop-zone").addEventListener(e,event=>{event.preventDefault();$("drop-zone").classList.remove("dragging")});
$("drop-zone").addEventListener("drop",e=>uploadFiles(Array.from(e.dataTransfer.files)));
$("select-all").addEventListener("click",()=>{
  if(state.busy)return; state.selected=state.selected.size===state.documents.length?new Set():new Set(state.documents.map(d=>d.id));renderDocuments();
});
$("question-form").addEventListener("submit",ask);
$("question").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();$("question-form").requestSubmit()}});
for (const button of document.querySelectorAll("[data-prompt]")) button.addEventListener("click",()=>{$("question").value=button.dataset.prompt;$("question").focus()});
renderDocuments();renderChats();setStatus();
