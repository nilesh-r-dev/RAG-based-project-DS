// Pure workspace helpers, covered by tests.
export function profileIdentity(user = {}) {
  const email = String(user.email || "");
  const meta = user.user_metadata || {};
  const full = [meta.full_name,meta.name,meta.display_name].find(v => typeof v === "string" && v.trim());
  const local = email.split("@")[0].replace(/[._-]+/g," ").replace(/\d+$/,"").trim();
  const name = (full || local || "My workspace").trim();
  const pieces = name.split(/\s+/).filter(Boolean);
  const first = v => Array.from(v)[0] || "";
  const initials = (first(pieces[0] || "T") + (pieces.length > 1 ? first(pieces.at(-1)) : "")).toLocaleUpperCase();
  return {name,email,initials};
}
export function preferredChat(chats, savedId) {
  return chats.find(chat=>chat.id===savedId)?.id || chats[0]?.id || null;
}
export function sidebarWidth(value, viewport) {
  const max = Math.max(220,Math.min(440,viewport-440));
  const number=Number(value);
  return Math.min(max,Math.max(220,Number.isFinite(number)&&number>0?number:278));
}
