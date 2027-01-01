"use strict";
const $ = id => document.getElementById(id);
import { readConfig, makeAuth, authErrorMessage, readAuthLink, emailVerification } from "./auth.js";
import { resolveTheme, themeChoice, defaultTheme, readThemePreference, saveThemePreference } from "./theme.js";
import { profileIdentity, preferredChat, sidebarWidth, profileDetails, profileUpdate, cleanAnswer, studyActions, studyPrompt } from "./workspace.js";
import { createAnswerPdf, pdfFilename, savePdf, canExportAnswer } from "./pdf-export.js";
import { isVideoFile, uploadProblem } from "./upload.js";
const config = readConfig(import.meta.env);
let incomingLink = readAuthLink(location.href);
if (incomingLink) {
  // Keep the credential in memory only, not in history, logs or storage.
  const cleaned = new URL(location.href);
  cleaned.hash = "";
  for (const key of ["error", "error_code", "error_description"]) cleaned.searchParams.delete(key);
  history.replaceState(null, "", cleaned.pathname + cleaned.search);
}
let auth = null;
const state = { base: config.apiURL, session: null, epoch: 0, online: false, ready: false, documents: [], attached: [], stats: null, view: "chat", selected: new Set(), chats: [], active: null, busy: false };
let authMode = "login", authWorking = false, emailCooldownUntil = 0, videoMode = "visual", uploadPickerEpoch = null, videoPickerEpoch = null;
const el = (tag, className, text) => {
  const item = document.createElement(tag);
  if (className) item.className = className;
  if (text !== undefined) item.textContent = text;
  return item;
};
async function api(path, options = {}, base = state.base, timeout = 180000) {
  if (!base || base !== config.apiURL) throw new Error("The study service is not configured.");
  const epoch = state.epoch;
  const headers = new Headers(options.headers);
  if (path !== "/api/health") {
    if (!state.online || !state.session) throw new Error("Sign in to access your study workspace.");
    headers.set("Authorization", "Bearer " + state.session.access_token);
  }
  let response;
  try {
    response = await fetch(base + path, { ...options, headers, credentials: "omit", cache: "no-store", redirect: "error", signal: AbortSignal.timeout(timeout) });
  } catch (err) {
    if (err.name === "TimeoutError" || err.name === "AbortError") throw new Error("Teach Buddy did not respond in time. Please retry.");
    throw new Error("Cannot reach the study service right now. Please retry.");
  }
  let body;
  try { body = await response.json(); } catch (_) { throw new Error("The server did not return a valid Teach Buddy API response."); }
  if (epoch !== state.epoch) throw new Error("Your account session changed.");
  if (response.status === 401 && path !== "/api/health") {
    // Fail closed if the server rejects the access token. Old content and
    // dialogs disappear immediately, even if the auth provider is unavailable.
    applySession(null);
    authBusy(true);
    try { await auth?.auth.signOut({scope:"local"}); } catch (_) {}
    finally { authBusy(false); authNotice("Your session expired. Please sign in again."); }
    throw new Error("Your session expired. Please sign in again.");
  }
  if (!response.ok) throw new Error(typeof body.detail === "string" ? cleanMessage(body.detail) : "The request failed (" + response.status + ").");
  return body;
}
function cleanMessage(text) {
  return String(text || "").replace(/gemini quota is exhausted or the service is busy\. retry later\.?/gi, "The study service has reached its usage limit or is busy. Please try again later.").replace(/gemini|supabase/gi, "study service");
}
function error(message) {
  $("error").textContent = cleanMessage(message);
  $("error").hidden = !message;
}
function setBusy(value) {
  state.busy = value;
  const selectors = "#new-chat,#send,#drop-zone,#files,#attach,#attach-video,#video-files,#video-speech,#video-visual,#chat-list button,.stored-row button,#open-settings,#answer-mode,#sign-out,#settings-signout";
  for (const control of document.querySelectorAll(selectors)) control.disabled = value;
  $("send").querySelector("span").textContent = value ? "Working…" : "Send";
  for(const control of document.querySelectorAll(".chat-tool,.remove-attachment,[data-view],[data-study-action]"))control.disabled=value;
  if(!value){renderChats();renderDocuments();}
}
function closeDrawers() {
  $("sidebar").classList.remove("open");
  $("overlay").hidden = true;
  if(innerWidth<=670)$("menu").setAttribute("aria-expanded","false");
}
function showDrawer(id) {
  closeDrawers();
  $(id).classList.add("open");
  const drawer = getComputedStyle($(id)).position === "fixed";
  $("overlay").hidden = !drawer;
}
function openSettings() {
  if (state.busy || !state.session) return;
  closeDrawers(); 
  $("display-name").value = profileIdentity(state.session?.user).name;
  const details = profileDetails(state.session?.user);
  $("profile-age").value = details.age;
  $("profile-occupation").value = details.occupation;
  $("account-email").textContent = state.session?.user?.email || "";
  $("profile-status").textContent = ""; $("account-status").textContent = "";
  if (!$("settings-dialog").open) $("settings-dialog").showModal();
}
function rememberedChat() {
  try { return localStorage.getItem("teach-buddy-active-chat:"+state.session?.user?.id); }
  catch (_) { return null; }
}
function rememberChat() {
  if (!state.session?.user?.id) return;
  try {
    const key="teach-buddy-active-chat:"+state.session.user.id;
    if(state.active)localStorage.setItem(key,state.active);else localStorage.removeItem(key);
  } catch (_) {}
}
function updateProfile(user) {
  const {name,email,initials}=profileIdentity(user);
  $("profile-name").textContent=name; $("profile-name").title=name;
  $("profile-email").textContent=email; $("profile-email").title=email;
  $("profile-mark").textContent=initials; $("profile-mark").title=name;
  $("profile-mark").setAttribute("aria-label",name);
}
function updateSelection() {
  const size = state.selected.size;
  $("selected-label").textContent = size ? size + (size === 1 ? " material attached" : " materials attached") : "No materials attached";
}
const kindLabel = doc => doc.kind === "pdf" ? "PDF" : doc.kind === "video" ? "VIDEO" : "JSON";
const metadata = doc => (doc.kind === "pdf" ? (doc.pages || 0) + " pages" : doc.kind === "video" ? "Video transcript" : "Lecture transcript") + " · " + doc.chunk_count + " text vectors";
function renderDocuments() {
  $("side-count").textContent = state.documents.length;
  const container = $("chat-attachments"); container.replaceChildren();
  container.hidden = !state.attached.length;
  for (const doc of state.attached) {
    const chip = el("div","attachment-chip");
    const label = el("span","file-type",kindLabel(doc));
    const title = el("span","attachment-name",doc.name); title.title = doc.name;
    const remove = el("button","remove-attachment","×"); remove.type = "button"; remove.disabled = state.busy;
    remove.setAttribute("aria-label","Detach " + doc.name); remove.onclick = () => detach(doc);
    chip.append(label,title,remove); container.append(chip);
  }
  updateSelection();
  if (state.view === "documents") renderPage();
}
async function refreshDocuments() {
  const chatId=state.active, epoch=state.epoch;
  const [docs, attached] = await Promise.all([api("/api/documents"),chatId?api("/api/chats/"+encodeURIComponent(chatId)+"/documents"):Promise.resolve([])]);
  if (!Array.isArray(docs) || !Array.isArray(attached)) throw new Error("Could not load stored documents.");
  if(epoch!==state.epoch)return;
  state.documents=docs;
  if(state.active===chatId){state.attached=attached;state.selected=new Set(attached.map(d=>d.id));}
  renderDocuments();
}
function renderChats() {
  $("chat-list").replaceChildren();
  $("chat-count").textContent = state.chats.length;
  if (!state.chats.length) $("chat-list").append(el("p","sidebar-empty","Your conversations will appear here."));
  for (const chat of state.chats) {
    const row = el("div","chat-row" + (chat.id === state.active && state.view === "chat" ? " active" : ""));
    const button = el("button","chat-item",chat.title); button.type = "button"; button.disabled = state.busy; button.title = chat.title;
    button.onclick = () => switchChat(chat.id);
    const rename = el("button","chat-tool","✎"); rename.title = "Rename chat"; rename.setAttribute("aria-label","Rename " + chat.title); rename.onclick = () => renameChat(chat); rename.disabled = state.busy;
    const del = el("button","chat-tool","×"); del.title = "Delete chat"; del.setAttribute("aria-label","Delete " + chat.title); del.onclick = () => deleteChat(chat); del.disabled = state.busy;
    row.append(button,rename,del); $("chat-list").append(row);
  }
  if (state.view === "chat") $("chat-title").textContent = state.chats.find(c=>c.id===state.active)?.title || "New conversation";
}
async function renameChat(chat) {
  if (state.busy) return;
  const title = prompt("Rename chat",chat.title)?.trim(); if (!title || title === chat.title) return;
  if (title.length > 100) { alert("Use a name of 100 characters or fewer."); return; }
  setBusy(true); try { await api("/api/chats/"+chat.id,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify({title})}); await refreshChats(); }
  catch(e){alert(cleanMessage(e.message));} finally {setBusy(false);}
}
async function deleteChat(chat) {
  if (state.busy || !confirm("Delete “"+chat.title+"” and its messages? Stored files will remain.")) return;
  setBusy(true); try {
    await api("/api/chats/"+chat.id,{method:"DELETE"});
    if(state.active===chat.id){state.active=null;rememberChat();state.attached=[];state.selected.clear();clearChat();renderDocuments();}
    await refreshChats(); if(state.view!=="chat") await refreshPage();
  } catch(e){alert(cleanMessage(e.message));} finally{setBusy(false);}
}
async function detach(doc) {
  if(state.busy || !state.active)return;
  setBusy(true); try{await api("/api/chats/"+state.active+"/documents/"+doc.id,{method:"DELETE"});await refreshDocuments();}
  catch(e){error(e.message);}finally{setBusy(false);}
}
async function attachStored(doc) {
  if(state.busy)return;
  setBusy(true); try{if(!state.active)await createChat();await api("/api/chats/"+state.active+"/documents/"+doc.id,{method:"POST"});await refreshDocuments();showView("chat");}
  catch(e){alert(cleanMessage(e.message));}finally{setBusy(false);}
}
const pageInfo = {dashboard:["Dashboard","Your study workspace at a glance."],documents:["Stored documents","Your indexed materials. Attach a stored file to the current chat only when needed."],analytics:["Analytics","Track your learning and study material activity."],hours:["Hours spent","Estimated active study time, recorded while this tab is visible and in use."]};
function showView(view) {
  state.view=view; document.querySelector(".header-caption").textContent = view==="chat"?"Study chat":"Workspace"; $("workspace-page").hidden=view==="chat"; $("chat-scroll").hidden=view!=="chat"; $("composer-region").hidden=view!=="chat";
  for(const b of document.querySelectorAll("[data-view]")) b.classList.toggle("nav-active",b.dataset.view===view);
  renderChats();closeDrawers();
  if(view!=="chat"){const [title,desc]=pageInfo[view];$("chat-title").textContent=title;$("page-title").textContent=title;$("page-description").textContent=desc;renderPage();}
}
function metric(label,value,detail) {
  const card=el("article","metric");card.append(el("span","metric-label",label),el("strong","metric-value",String(value)),el("span","metric-detail",detail));return card;
}
function duration(seconds) { const mins=Math.floor((Number(seconds)||0)/60);return Math.floor(mins/60)+"h "+mins%60+"m"; }
function renderPage() {
  const root=$("page-content");root.replaceChildren();
  if(state.view==="documents") {
    if(!state.documents.length){root.append(el("div","page-empty","No stored materials. Attach a PDF or video in a chat to begin."));return;}
    const list=el("div","stored-list");
    for(const doc of state.documents){const row=el("article","stored-row");const icon=el("span","stored-icon",kindLabel(doc));const info=el("div","stored-info");info.append(el("strong","",doc.name),el("p","",metadata(doc)+(doc.skipped_pages?.length?" · "+doc.skipped_pages.length+" page(s) need OCR":"")));
      const attach=el("button","secondary",state.attached.some(d=>d.id===doc.id)?"In current chat":"Attach to chat");attach.disabled=state.busy||state.attached.some(d=>d.id===doc.id);attach.onclick=()=>attachStored(doc);
      const remove=el("button","secondary danger","Delete");remove.disabled=state.busy;remove.onclick=()=>removeDocument(doc);
      row.append(icon,info,attach,remove);list.append(row);
    } root.append(list);return;
  }
  if(!state.stats){root.append(el("div","page-empty","Loading study statistics…"));return;}
  const stats=state.stats, grid=el("div","metrics-grid");
  if(state.view!=="hours")grid.append(metric("Conversations",stats.chats,"Saved chats"),metric("Stored documents",stats.documents,"PDFs, transcripts and videos"),metric("Questions asked",stats.questions,"Saved study questions"),metric("Videos indexed",stats.videos,"Searchable lecture videos"));
  grid.append(metric("Active study time",duration(stats.seconds),"Since tracking was enabled"));root.append(grid);
  const chart=el("section","activity-card");chart.append(el("h3","","Last 7 days"),el("p","","Active study time · UTC"));
  const days=new Map((stats.days||[]).map(d=>[d.day,Number(d.seconds)]));const bars=el("div","activity-bars");
  for(let i=6;i>=0;i--){const dt=new Date(Date.now()-i*86400000),date=dt.toISOString().slice(0,10),seconds=days.get(date)||0;const b=el("div","activity-column"),track=el("div","activity-track"),fill=el("div","activity-fill");fill.style.height=Math.min(100,seconds/Math.max(3600,...days.values())*100)+"%";track.append(fill);b.append(el("span","bar-value",Math.floor(seconds/60)+"m"),track,el("span","bar-day",dt.toLocaleDateString("en",{weekday:"short",timeZone:"UTC"})));bars.append(b);}chart.append(bars);root.append(chart);
  if(state.view==="dashboard"){const recent=el("section","activity-card");recent.append(el("h3","","Recent conversations"));for(const chat of state.chats.slice(0,5)){const b=el("button","recent-row",chat.title);b.onclick=()=>switchChat(chat.id);recent.append(b);}if(!state.chats.length)recent.append(el("p","","Start a conversation to see it here."));root.append(recent);}
}
async function refreshPage(){if(state.view==="chat")return;try{if(state.view==="documents")await refreshDocuments();else {state.stats=await api("/api/analytics");renderPage();}}catch(e){$("page-content").replaceChildren(el("div","error",cleanMessage(e.message)));}}
async function openPage(view){if(state.busy)return;showView(view);await refreshPage();}
async function refreshChats() {
  const chats = await api("/api/chats");
  if (!Array.isArray(chats)) throw new Error("Could not load conversations.");
  state.chats = chats; renderChats();
}
function formatTime(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const s = Math.floor(value);
  const minutes = String(Math.floor(s/60)%60).padStart(2,"0");
  const sec = String(s%60).padStart(2,"0");
  return s >= 3600 ? Math.floor(s/3600) + ":" + minutes + ":" + sec : minutes + ":" + sec;
}
function inlineText(parent,text) {
  for(const part of String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/g)){
    if(part.startsWith("**")&&part.endsWith("**")&&part.length>4)parent.append(el("strong","",part.slice(2,-2)));
    else if(part.startsWith("`")&&part.endsWith("`")&&part.length>2)parent.append(el("code","",part.slice(1,-1)));
    else parent.append(document.createTextNode(part));
  }
}
function appendAnswer(body,text) {
  const answer=el("div","bubble formatted-answer");
  const lines=cleanAnswer(text).split(/\r?\n/);
  let code=null, list=null, ordered=false;
  for(const line of lines){
    if(/^\s*```/.test(line)){
      if(code){answer.append(code);code=null;}else{code=el("pre","answer-code");code.append(el("code"));}list=null;continue;
    }
    if(code){code.firstChild.textContent+=line+"\n";continue;}
    if(!line.trim()){list=null;continue;}
    if(/^\s*[-*_]{3,}\s*$/.test(line)){list=null;answer.append(el("hr"));continue;}
    const head=line.match(/^#{1,6}\s+(.+)$/), bullet=line.match(/^\s*([-*]|\d+[.)])\s+(.+)$/);
    if(head){list=null;const h=el("h3");inlineText(h,head[1]);answer.append(h);continue;}
    if(bullet){const numeric=/^\d/.test(bullet[1]);if(!list||ordered!==numeric){ordered=numeric;list=el(numeric?"ol":"ul");answer.append(list);}const li=el("li");inlineText(li,bullet[2]);list.append(li);continue;}
    list=null;const p=el("p");inlineText(p,line);answer.append(p);
  }
  if(code)answer.append(code);
  body.append(answer);
}
function appendPdfDownload(body, content, sources, question) {
  if (!canExportAnswer(content, sources)) return;
  const actions = el("div", "answer-actions");
  const button = el("button", "answer-pdf", "↓ Download PDF");
  button.type = "button";
  const status = el("span", "answer-pdf-status");
  status.setAttribute("role", "status");
  actions.append(button, status);
  body.append(actions);
  button.onclick = async () => {
    if (!state.session || button.disabled) return;
    const epoch = state.epoch;
    const data = {answer: content, sources, question};
    button.disabled = true;
    button.textContent = "Preparing PDF…";
    status.textContent = "";
    try {
      const blob = await createAnswerPdf(data);
      // A logout, account switch or chat switch must not download stale content.
      if (epoch !== state.epoch || !state.session || !button.isConnected) return;
      savePdf(blob, pdfFilename(question, sources));
    } catch (_) {
      if (epoch === state.epoch && button.isConnected) status.textContent = "Could not create your PDF. Please try again.";
    } finally {
      if (epoch === state.epoch && button.isConnected) {
        button.disabled = false;
        button.textContent = "↓ Download PDF";
      }
    }
  };
}
function message(role, content, sources = [], pending = false, question = "") {
  $("welcome").hidden = true;
  const row = el("article","message " + (role==="user"?"user":"assistant") + (pending?" pending":""));
  if (role === "user") row.append(el("div","bubble",content));
  else {
    const mark = el("div","assistant-mark","TB"); mark.setAttribute("aria-hidden","true");
    const body = el("div","answer-body");
    body.append(el("span","answer-author","Teach Buddy Chat"));
    if(pending)body.append(el("div","bubble",content));else appendAnswer(body,content);
    if (Array.isArray(sources) && sources.length) {
      const sourceList = el("div","source-list"); sourceList.append(el("h3","", "Referenced study materials"));
      for (const source of sources) {
        const detail = el("details","source-item");
        const location = source.kind === "pdf" ? "Page " + source.page : formatTime(source.start) + "–" + formatTime(source.end);
        detail.append(el("summary","", "[" + source.id + "] " + (source.title || source.name) + " · " + location));
        if (typeof source.translated_text === "string" && source.translated_text.trim()) {
          detail.append(el("p","translation-label","English translation (excerpt)"),el("p","",source.translated_text));
        } else detail.append(el("p","",source.text));
        sourceList.append(detail);
      }
      body.append(sourceList);
    }
    if (!pending) appendPdfDownload(body, content, sources, question);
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
  const path = "/api/chats/" + encodeURIComponent(id);
  const [messages, attachments] = await Promise.all([api(path + "/messages"), api(path + "/documents")]);
  if (!Array.isArray(messages) || !Array.isArray(attachments)) throw new Error("Could not load the conversation.");
  state.active = id; rememberChat(); state.attached=attachments; state.selected=new Set(attachments.map(d=>d.id));
  $("upload-status").hidden=true; showView("chat"); renderDocuments(); clearChat();
  let previousQuestion = "";
  for (const m of messages) {
    if (m.role === "user") previousQuestion = m.content;
    message(m.role, m.content, m.sources, false, previousQuestion);
  }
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
  state.active = chat.id; rememberChat(); state.attached=[]; state.selected.clear(); $("upload-status").hidden=true; clearChat(); renderDocuments(); showView("chat"); await refreshChats();
  return chat.id;
}
async function newChat() {
  if (state.busy) return;
  if (!state.online) { await connectToBackend(); if(!state.online)return; }
  const epoch = state.epoch;
  setBusy(true); error("");
  try { await createChat(); closeDrawers(); $("question").value = ""; $("question").focus(); }
  catch(e) { if (epoch === state.epoch) error(e.message); }
  finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); } }
}
function setWorkspaceAccess(allowed) {
  document.body.classList.toggle("auth-gated", !allowed);
  for (const id of ["sidebar","private-workspace"]) {
    $(id).hidden = !allowed;
    $(id).inert = !allowed;
  }
  $("auth-screen").hidden = allowed;
}
function resetWorkspace() {
  // Clear previously rendered private fields and any open modal as well.
  uploadPickerEpoch = videoPickerEpoch = null; videoMode = "visual";
  for (const id of ["settings-dialog","study-shortcut-dialog","video-dialog"]) if ($(id).open) $(id).close();
  for (const id of ["question","files","video-files","display-name","profile-age","profile-occupation","study-topic"]) $(id).value = "";
  for (const id of ["page-content","account-email","account-status","profile-status","upload-status"]) $(id).replaceChildren();
  $("answer-mode").value = "auto";
  $("auth-email").value = "";
  $("study-topic").setCustomValidity("");
  updateProfile({});
  closeDrawers();
  state.documents = []; state.attached=[]; state.stats=null; state.selected = new Set(); state.chats = []; state.active = null; showView("chat");
  renderDocuments(); renderChats(); clearChat(); $("upload-status").hidden = true;
}
async function connectToBackend() {
  if (state.busy || !state.session) return;
  const epoch = state.epoch;
  setBusy(true); error("");
  try {
    const health = await api("/api/health", {}, state.base, 90000);
    if (health.status !== "ok" || typeof (health.ai_ready ?? health.gemini_configured) !== "boolean" || health.auth_required !== true) {
      throw new Error("Could not connect to your study workspace.");
    }
    state.online = true; state.ready = (health.ai_ready ?? health.gemini_configured); 
    await Promise.all([refreshDocuments(), refreshChats()]);
    const target=preferredChat(state.chats,rememberedChat());
    if(target && !state.active)await loadChat(target);
    if ($("settings-dialog").open) $("settings-dialog").close();
    if (!state.ready) error("Teach Buddy answers are temporarily unavailable. Please retry.");
  } catch(e) {
    if (epoch !== state.epoch) return;
    state.online = false; state.ready = false;  error(e.message);
  } finally {
    if (epoch === state.epoch) { setBusy(false); updateSelection(); }
  }
}
const darkPreference = matchMedia("(prefers-color-scheme: dark)");
let chosenTheme = defaultTheme;
try { chosenTheme = readThemePreference(localStorage); } catch (_) {}
function applyTheme(value) {
  chosenTheme = themeChoice(value);
  const resolved = resolveTheme(chosenTheme, darkPreference.matches);
  document.documentElement.dataset.theme = resolved;
  document.querySelector('meta[name="theme-color"]').content =
    ({glass:"#080d1d",midnight:"#17262c",light:"#f9faf8",forest:"#163c35",ocean:"#163a59",lavender:"#453663"})[resolved];
  for (const id of ["theme-select", "auth-theme-select"]) $(id).value = chosenTheme;
  for (const button of document.querySelectorAll("[data-theme-choice]")) {
    const selected = button.dataset.themeChoice === chosenTheme;
    button.classList.toggle("selected", selected); button.setAttribute("aria-pressed", String(selected));
  }
  try { saveThemePreference(localStorage, chosenTheme); } catch (_) {}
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
  if (session?.user?.is_anonymous || (session && !session.user?.id)) session = null;
  if (recovery && session) {
    setWorkspaceAccess(false);
    if (authMode === "recovery" && state.session?.user?.id === session?.user?.id) { state.session = session; return; }
    state.session = session; state.epoch++; state.online = false; state.ready = false;
    resetWorkspace(); setBusy(false);  displayAuthMode("recovery");
    return;
  }
  const prior = state.session?.user?.id;
  state.session = session;
  if (session && prior === session.user.id && authMode !== "recovery" && !document.body.classList.contains("auth-gated")) { updateProfile(session.user); return; }
  setWorkspaceAccess(false);
  state.epoch++; state.online = false; state.ready = false;
  resetWorkspace(); $("question").value = ""; $("files").value = ""; error(""); setBusy(false);  closeDrawers();
  if ($("settings-dialog").open) $("settings-dialog").close();
  if (!session) { displayAuthMode("login"); return; }
  lastActivity=Date.now();activeSince=Date.now();
  authMode = "login"; $("auth-password").value = "";
  updateProfile(session.user);
  setWorkspaceAccess(true);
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
  } catch(e) { authNotice(authErrorMessage(e)); authBusy(false); }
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
async function initializeAuthentication() {
  setWorkspaceAccess(false);
  displayAuthMode(incomingLink && incomingLink.kind !== "error" ? incomingLink.kind : "login");
  authBusy(true);
  try { auth = await makeAuth(config); } catch (_) { authNotice("Could not initialize sign-in. Reload and try again."); return; }
  if (!auth) { authNotice(config.issue); authBusy(false); return; }
  auth.auth.onAuthStateChange((event, session)=>{
    // Defer UI transitions and network calls outside the auth client's lock.
    setTimeout(async ()=>{
      if (event === "INITIAL_SESSION") {
        const epoch = state.epoch;
        if (incomingLink && incomingLink.kind !== "error") {
          displayAuthMode(incomingLink.kind);
        } else {
          const issue = incomingLink?.message; incomingLink = null;
          // Do not trust a user record read from client-side storage alone.
          // Validate the tab's access token before showing the private UI.
          let verified = null;
          if (session?.access_token) {
            try {
              const {data, error:failure} = await auth.auth.getUser(session.access_token);
              if (!failure && data.user?.id === session.user?.id && !data.user.is_anonymous)
                verified = {...session,user:data.user};
            } catch (_) {}
          }
          if (epoch !== state.epoch) { authBusy(false); return; }
          applySession(verified);
          if (issue && !verified) authNotice(issue);
          else if (session && !verified) authNotice("Could not verify your session. Please sign in again.");
        }
        authBusy(false); return;
      }
      if (event === "SIGNED_OUT") { incomingLink = null; applySession(null); authBusy(false); return; }
      if (authWorking || incomingLink) return;
      // Background notifications cannot authenticate a signed-out workspace
      // or replace its account. Only explicit sign-in/verification or the
      // verified initial session can open it.
      if (!state.session || state.session.user.id !== session?.user?.id) return;
      if (event === "PASSWORD_RECOVERY") applySession(session, true);
      else if (authMode === "recovery") state.session = session;
      else if (event === "SIGNED_IN" || event === "TOKEN_REFRESHED") applySession(session);
    },0);
  });
}
function startUpload() {
  // Open the picker synchronously under the original click gesture, even
  // when the sleeping backend has not yet been reconnected.
  if (state.busy || !state.session || document.body.classList.contains("auth-gated")) return;
  $("files").value = "";
  uploadPickerEpoch = state.epoch;
  $("files").click();
}
function openVideoDialog() {
  if (state.busy || !state.session || document.body.classList.contains("auth-gated")) return;
  $("video-dialog").showModal();
}
function selectVideoMode(mode) {
  if (state.busy || !state.session || ! $("video-dialog").open) return;
  videoMode = mode;
  $("video-dialog").close();
  $("video-files").value = "";
  videoPickerEpoch = state.epoch;
  $("video-files").click();
}
async function uploadFiles(files, mode = "visual") {
  if (state.busy || !state.session || !files.length || document.body.classList.contains("auth-gated")) return;
  const status = $("upload-status"); status.hidden = false;
  const issue = uploadProblem(files, mode);
  if (issue) { status.textContent = issue; return; }
  const initialEpoch = state.epoch;
  if (!state.online) { await connectToBackend(); if(!state.online || initialEpoch !== state.epoch || !state.session)return; }
  if (!state.ready) { error("The AI service must be available before indexing."); return; }
  const epoch = state.epoch;
  setBusy(true); error("");
  const started=Date.now();
  const video=files.some(isVideoFile);
  const progress=()=>{if (epoch !== state.epoch || !state.session) return; status.hidden=false;status.textContent=(mode==="speech"?"Extracting audio, transcribing speech and creating vectors…":video?"Analyzing speech, visuals and creating vectors…":"Indexing study materials…")+" ("+Math.floor((Date.now()-started)/1000)+"s elapsed)";};
  progress(); const clock=setInterval(progress,1000);
  try {
    if (!state.active) await createChat();
    if (epoch !== state.epoch || !state.session) return;
    progress();
    const form = new FormData();
    for (const file of files) form.append("files",file);
    const result = await api("/api/documents?chat_id="+encodeURIComponent(state.active)+"&video_mode="+encodeURIComponent(mode),{method:"POST",body:form},state.base,600000);
    if (!Array.isArray(result.results)) throw new Error("Could not confirm the upload. Check Stored documents before retrying.");
    clearInterval(clock);
    status.textContent = result.results.map(r=>r.filename + ": " + (r.status==="error" ? cleanMessage(r.error) : r.status==="duplicate" ? "Already indexed" : "Indexed" + (r.document?.skipped_pages?.length ? " (some pages need OCR)" : ""))).join("\n");
    await refreshDocuments();
  } catch(e) { clearInterval(clock); if (epoch === state.epoch) { status.textContent = cleanMessage(e.message); try { await refreshDocuments(); } catch(_) {} } }
  finally { clearInterval(clock); if (epoch === state.epoch) { $("files").value = ""; setBusy(false); updateSelection(); } }
}
async function removeDocument(doc) {
  if (state.busy || !confirm("Remove " + doc.name + " from your searchable library? Previous chat citations will stay in chat history.")) return;
  const epoch = state.epoch;
  setBusy(true); error("");
  try { await api("/api/documents/" + encodeURIComponent(doc.id),{method:"DELETE"}); await refreshDocuments(); }
  catch(e) { if (epoch === state.epoch) alert(cleanMessage(e.message)); }
  finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); } }
}
async function ask(event) {
  event.preventDefault();
  if (state.busy || !state.session || document.body.classList.contains("auth-gated")) return;
  const question = $("question").value.trim();
  if (!question) return;
  if (!state.online) { await connectToBackend(); if(!state.online)return; }
  if (!state.ready) { error("The AI service must be available before asking questions."); return; }
  const epoch = state.epoch;
  setBusy(true); error("");
  const mode=$("answer-mode").value;
  let userRow, pending, saved = false;
  try {
    if (!state.active) await createChat();
    $("question").value = "";
    userRow = message("user", question);
    pending = message("assistant", mode==="general"||!state.attached.length?"Preparing your explanation…":"Searching and checking your study materials…",[],true);
    const result = await api("/api/chat",{method:"POST",headers:{"Content-Type":"application/json"},
      body:JSON.stringify({chat_id:state.active,question,mode})});
    if (typeof result.answer !== "string" || !Array.isArray(result.sources)) throw new Error("Teach Buddy returned an invalid answer. Please retry.");
    saved = true; pending.remove(); message("assistant",result.answer,result.sources,false,question); await refreshChats();
  } catch(e) {
    if (epoch !== state.epoch) return;
    if (!saved) { userRow?.remove(); pending?.remove(); $("question").value = question; restoreWelcome(); }
    error(e.message);
  } finally { if (epoch === state.epoch) { setBusy(false); updateSelection(); $("question").focus(); } }
}
$("new-chat").addEventListener("click",newChat);
$("open-settings").addEventListener("click",openSettings);
$("close-settings").addEventListener("click",()=>{if(!state.busy)$("settings-dialog").close()});
$("settings-dialog").addEventListener("cancel",e=>{if(state.busy)e.preventDefault()});
$("settings-done").onclick=()=>$("settings-dialog").close();

let railWidth=278, railCollapsed=false;
try {railWidth=Number(localStorage.getItem("teach-buddy-sidebar-width"))||278;railCollapsed=localStorage.getItem("teach-buddy-sidebar-collapsed")==="true";}catch(_){}
function updateSidebar(save=false){
  railWidth=sidebarWidth(railWidth,Math.max(innerWidth,700));
  document.documentElement.style.setProperty("--sidebar-width",railWidth+"px");
  document.body.classList.toggle("rail-collapsed",railCollapsed);
  $("menu").setAttribute("aria-expanded",String(innerWidth<=670?$("sidebar").classList.contains("open"):!railCollapsed));
  $("sidebar-resize").setAttribute("aria-valuenow",String(railWidth));
  if(save)try{localStorage.setItem("teach-buddy-sidebar-width",String(railWidth));localStorage.setItem("teach-buddy-sidebar-collapsed",String(railCollapsed));}catch(_){}
}
$("menu").onclick=()=>{if(innerWidth<=670){if($("sidebar").classList.contains("open"))closeDrawers();else showDrawer("sidebar");updateSidebar();return;}railCollapsed=!railCollapsed;updateSidebar(true);};
const resizer=$("sidebar-resize");
let drag=null;
resizer.addEventListener("pointerdown",e=>{if(innerWidth<=670||railCollapsed||e.button!==0)return;e.preventDefault();drag={x:e.clientX,width:railWidth};resizer.setPointerCapture(e.pointerId);document.body.classList.add("rail-resizing");});
resizer.addEventListener("pointermove",e=>{if(drag){railWidth=drag.width+e.clientX-drag.x;updateSidebar();}});
for(const ev of ["pointerup","pointercancel","lostpointercapture"])resizer.addEventListener(ev,()=>{if(drag){drag=null;document.body.classList.remove("rail-resizing");updateSidebar(true);}});
resizer.addEventListener("keydown",e=>{if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();railWidth+=e.key==="ArrowLeft"?-20:20;updateSidebar(true);}else if(e.key==="Home"||e.key==="End"){e.preventDefault();railWidth=e.key==="Home"?220:440;updateSidebar(true);}});
resizer.ondblclick=()=>{railWidth=278;updateSidebar(true);};
window.addEventListener("resize",()=>updateSidebar());
updateSidebar();
for(const b of document.querySelectorAll("[data-view]")) b.onclick=()=>openPage(b.dataset.view);
$("page-refresh").onclick=refreshPage;
$("overlay").addEventListener("click",closeDrawers);
window.addEventListener("resize",()=> { if(innerWidth>670)closeDrawers(); });
$("drop-zone").addEventListener("click",startUpload); $("attach").addEventListener("click",startUpload);
$("files").addEventListener("change",e=>{const files=Array.from(e.target.files);e.target.value="";const epoch=uploadPickerEpoch;uploadPickerEpoch=null;if(epoch===state.epoch)uploadFiles(files);});
$("attach-video").addEventListener("click",openVideoDialog);
$("close-video-dialog").addEventListener("click",()=>$("video-dialog").close());
$("video-speech").addEventListener("click",()=>selectVideoMode("speech"));
$("video-visual").addEventListener("click",()=>selectVideoMode("visual"));
$("video-files").addEventListener("change",e=>{const files=Array.from(e.target.files);e.target.value="";const epoch=videoPickerEpoch;videoPickerEpoch=null;if(epoch===state.epoch)uploadFiles(files,videoMode);});
for (const e of ["dragenter","dragover"]) $("drop-zone").addEventListener(e,event=>{event.preventDefault();if(!state.busy)$("drop-zone").classList.add("dragging")});
for (const e of ["dragleave","drop"]) $("drop-zone").addEventListener(e,event=>{event.preventDefault();$("drop-zone").classList.remove("dragging")});
$("drop-zone").addEventListener("drop",e=>uploadFiles(Array.from(e.dataTransfer.files)));
$("profile-form").onsubmit=async e=>{
  e.preventDefault();if(!auth||!state.session)return;
  const epoch=state.epoch, save=$("save-profile");
  let fields;
  try { fields=profileUpdate($("display-name").value,$("profile-age").value,$("profile-occupation").value); }
  catch(e){$("profile-status").textContent=e.message;return;}
  save.disabled=true;
  $("profile-status").textContent="Saving profile…";
  try {
    const {data,error:failure}=await auth.auth.updateUser({data:fields});
    if(failure)throw failure;
    if(epoch!==state.epoch||!state.session)return;
    state.session.user=data.user;updateProfile(data.user);
    $("profile-status").textContent="Profile saved.";
  } catch(e){if(epoch===state.epoch)$("profile-status").textContent=authErrorMessage(e);}
  finally{save.disabled=false;}

};
$("account-reset").onclick=async()=>{
  if(!auth||!state.session?.user?.email)return;
  const button=$("account-reset");button.disabled=true;$("account-status").textContent="";
  try{const {error:failure}=await auth.auth.resetPasswordForEmail(state.session.user.email,{redirectTo:location.origin});if(failure)throw failure;$("account-status").textContent="Check your email for a reset link and code.";}catch(e){$("account-status").textContent=authErrorMessage(e);}finally{setTimeout(()=>button.disabled=false,60000);}
};
var lastActivity=Date.now(), activeSince=Date.now();
for(const event of ["pointerdown","keydown","scroll","touchstart"])window.addEventListener(event,()=>lastActivity=Date.now(),{passive:true,capture:true});
document.addEventListener("visibilitychange",()=>{activeSince=Date.now();});
setInterval(async()=>{
  if(!state.session||!state.online||document.hidden||Date.now()-activeSince<25000||Date.now()-lastActivity>120000)return;
  try{await api("/api/activity",{method:"POST"},state.base,15000);}catch(_){}
},30000);
$("question-form").addEventListener("submit",ask);
$("question").addEventListener("keydown",e=>{if(e.key==="Enter"&&!e.shiftKey&&!e.isComposing){e.preventDefault();$("question-form").requestSubmit()}});
let selectedStudyAction = null;
const shortcutDialog = $("study-shortcut-dialog");
for (const button of document.querySelectorAll("[data-study-action]")) button.addEventListener("click",()=>{
  if (state.busy || !state.session || document.body.classList.contains("auth-gated")) return;
  const key = button.dataset.studyAction, action = studyActions[key];
  if (!action) return;
  selectedStudyAction = {key,epoch:state.epoch,chat:state.active};
  $("study-shortcut-title").textContent = action.title;
  $("study-topic-label").textContent = action.label;
  $("study-topic").placeholder = action.example;
  $("study-topic").value = "";
  $("study-shortcut-hint").textContent = state.attached.length
    ? "Choose a topic. Your current answer mode controls whether attached study materials are used."
    : "Choose a topic first so Teach Buddy knows exactly what to answer.";
  shortcutDialog.showModal();
  $("study-topic").focus();
});
for (const id of ["close-study-shortcut","cancel-study-shortcut"]) $(id).onclick=()=>shortcutDialog.close();
shortcutDialog.addEventListener("close",()=>{selectedStudyAction=null;$("study-topic").value=""});
$("study-shortcut-form").addEventListener("submit",event=>{
  event.preventDefault();
  if (!selectedStudyAction || !state.session || state.busy || selectedStudyAction.epoch!==state.epoch || selectedStudyAction.chat!==state.active) return;
  const input = $("study-topic");
  const prompt = studyPrompt(selectedStudyAction.key,input.value);
  if (!prompt) {input.setCustomValidity("Enter a topic to continue.");input.reportValidity();return;}
  shortcutDialog.close();
  $("question").value=prompt;
  $("question-form").requestSubmit();
});
$("study-topic").addEventListener("input",event=>event.target.setCustomValidity(""));
renderDocuments();renderChats();
initializeAuthentication();
