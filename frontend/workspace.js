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

// Optional profile details are stored with the signed-in account, not in browser-only storage.
export const occupations = ["Student", "Teacher", "Researcher", "Professional", "Other"];
export function profileDetails(user = {}) {
  const meta = user?.user_metadata || {};
  const age = (typeof meta.age === "number" || typeof meta.age === "string") && String(meta.age).trim() !== "" ? Number(meta.age) : NaN;
  return {age: Number.isInteger(age) && age >= 1 && age <= 120 ? String(age) : "",
    occupation: occupations.includes(meta.occupation) ? meta.occupation : ""};
}
export function profileUpdate(name, age, occupation) {
  name = String(name).trim();
  if (!name || name.length > 80) throw new Error("Enter a display name of up to 80 characters.");
  const number = age === "" ? null : Number(age);
  if (number !== null && (!Number.isInteger(number) || number < 1 || number > 120))
    throw new Error("Enter a valid age between 1 and 120, or leave it blank.");
  if (occupation !== "" && !occupations.includes(occupation)) throw new Error("Choose an occupation.");
  return {full_name: name, age: number, occupation: occupation || null};
}
export function cleanAnswer(text) {
  return String(text || "").replace(/^\s*(?:\*\*|#{1,6}\s*)?General explanation\s*[—–-]\s*not verified against attached materials(?:\*\*)?\s*$/gim, "").trim();
}
