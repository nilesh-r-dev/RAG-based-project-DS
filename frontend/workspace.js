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

// Quick actions need a real topic or an intentionally selected material scope.
export const studyActions = {
  explain: {title:"Explain a concept", label:"Which concept?", example:"e.g. Python recursion", task:"Explain {topic} in clear, simple English. Include a practical example, key steps, and a short recap."},
  notes: {title:"Make revision notes", label:"Which topic or subject?", example:"e.g. Operating system scheduling", task:"Create exam revision notes on {topic} in English. Include definitions, key points, examples, and a quick revision checklist."},
  compare: {title:"Compare concepts", label:"Which concepts?", example:"e.g. for loops vs while loops", task:"Compare {topic} in English. Explain the differences in a table, give practical examples, and explain when to use each concept. If only one concept is given, ask which other concept to compare."},
  quiz: {title:"Test my knowledge", label:"Which topic?", example:"e.g. Database normalization", task:"Create a practice quiz about {topic} in English. Include five questions of mixed difficulty, followed by a separate answer key with brief explanations."}
};
export function studyPrompt(action, topic) {
  const item = Object.hasOwn(studyActions, action) ? studyActions[action] : null;
  const clean = String(topic || "").trim();
  if (!item || !clean || clean.length > 300) return null;
  return item.task.replace("{topic}", () => clean);
}
