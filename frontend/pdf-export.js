// Export the answer already saved in this chat, without invoking the AI again.
import { cleanAnswer } from "./workspace.js";

const summaryWords = /\b(?:summari[sz](?:e|ing|ation)|summary|summaries|summery|summeri[sz]e|sumari|summari|sumary|recap|overview|revision\s+notes|study\s+notes|(?:make|create|prepare)\s+(?:\w+\s+){0,3}notes)\b/i;

export function isSummaryRequest(question = "") {
  return summaryWords.test(String(question)) || /\b(?:what|which|list|tell me)\b.*\btopics?\b.*\b(?:covered|coverd|cover|explained|here)\b/i.test(String(question));
}

// A retry/error notice is not a study answer. Preserve export for real answers
// and source-based summaries, including messages from older saved chats.
export function canExportAnswer(answer, sources = []) {
  const content = cleanAnswer(answer);
  if (!content) return false;
  if (Array.isArray(sources) && sources.length) return true;
  return !/^(?:I found indexed study material, but couldn't verify a complete answer|I couldn't find enough information in the selected study materials|The available study material doesn't contain enough evidence|No study materials are attached to this conversation|No attached materials match the requested document type|The attached material has no readable indexed text|Switch Answer mode to Auto or Materials only)/i.test(content);
}

export function pdfFilename(question = "", sources = []) {
  const title = isSummaryRequest(question) ? "summary" : "study-answer";
  const unique = [...new Set((Array.isArray(sources) ? sources : [])
    .map(source => source?.name || source?.title).filter(value => typeof value === "string" && value.trim()))];
  const stem = (unique.length === 1 ? unique[0].replace(/\.[a-z0-9]{1,6}$/i, "") : "")
    .normalize("NFKD").replace(/[^a-z0-9]+/gi, "-").replace(/^-+|-+$/g, "").slice(0, 65);
  return ["Teach-Buddy", title, stem].filter(Boolean).join("-") + ".pdf";
}

// This is intentionally plain PDF text, not HTML. Model text, document names,
// and citations cannot create external links, embedded scripts, or fetches.
function inline(text) {
  return String(text).split(/(\*\*[^*]+\*\*|`[^`]+`)/g).filter(Boolean).map(part =>
    part.startsWith("**") && part.endsWith("**") && part.length > 4
      ? {text: part.slice(2, -2), bold: true}
      : part.startsWith("`") && part.endsWith("`") && part.length > 2
        ? {text: part.slice(1, -1), color: "#263e58"}
        : {text: part});
}

function answerBlocks(answer) {
  const blocks = [];
  let code = false;
  for (const line of cleanAnswer(answer).split(/\r?\n/)) {
    if (/^\s*```/.test(line)) { code = !code; continue; }
    if (code) {
      blocks.push({text: line || " ", style: "code", preserveLeadingSpaces: true});
      continue;
    }
    if (!line.trim() || /^\s*[-*_]{3,}\s*$/.test(line)) continue;
    const heading = line.match(/^\s*#{1,6}\s+(.+)$/);
    const bullet = line.match(/^\s*([-*]|\d+[.)])\s+(.+)$/);
    if (heading) blocks.push({text: inline(heading[1]), style: "heading"});
    else if (bullet) blocks.push({text: [{text: /^\d/.test(bullet[1]) ? bullet[1] + "  " : "•  "}, ...inline(bullet[2])], style: "bullet"});
    else blocks.push({text: inline(line), style: "paragraph"});
  }
  return blocks;
}

function timestamp(value) {
  if (value == null || !Number.isFinite(Number(value))) return "—";
  const seconds = Math.max(0, Math.floor(Number(value)));
  return [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60]
    .slice(seconds >= 3600 ? 0 : 1).map(n => String(n).padStart(2, "0")).join(":");
}

export function pdfDefinition({answer, question = "", sources = []}) {
  const cleaned = cleanAnswer(answer);
  if (!cleaned) throw new Error("This answer is empty.");
  const title = isSummaryRequest(question) ? "Study summary" : "Study answer";
  const content = [{text: title, style: "title"}];
  if (String(question).trim()) content.push({text: String(question).trim(), style: "question"});
  content.push(...answerBlocks(cleaned));
  const citations = (Array.isArray(sources) ? sources : []).filter(source => source && typeof source === "object");
  if (citations.length) {
    content.push({text: "Referenced study materials", style: "heading", margin: [0, 18, 0, 7]});
    for (const source of citations) {
      const location = source.kind === "pdf" ? "Page " + (source.page ?? "—")
        : timestamp(source.start) + "–" + timestamp(source.end);
      content.push({text: "[" + String(source.id ?? "?") + "] " + String(source.title || source.name || "Study material")
        + " · " + location, style: "citation"});
    }
  }
  return {
    info: {title: "Teach Buddy Chat — " + title, author: "Teach Buddy Chat"},
    pageSize: "A4", pageMargins: [46, 62, 46, 54],
    header: {text: "TEACH BUDDY CHAT", color: "#355d82", fontSize: 9, bold: true, margin: [46, 26, 46, 0]},
    footer: (page, count) => ({columns: [{text: "Teach Buddy Chat", color: "#607185", fontSize: 9},
      {text: page + " / " + count, alignment: "right", color: "#607185", fontSize: 9}], margin: [46, 12, 46, 0]}),
    defaultStyle: {font: "Roboto", fontSize: 11, lineHeight: 1.19, color: "#1c2737"},
    styles: {
      title: {fontSize: 23, bold: true, color: "#173d66", margin: [0, 0, 0, 12]},
      question: {fontSize: 10, italics: true, color: "#53657b", margin: [0, 0, 0, 15]},
      heading: {fontSize: 14, bold: true, color: "#173d66", margin: [0, 12, 0, 5]},
      paragraph: {margin: [0, 0, 0, 7]},
      bullet: {margin: [12, 0, 0, 5]},
      code: {fontSize: 9, color: "#263e58", margin: [10, 0, 0, 1]},
      citation: {fontSize: 10, color: "#47617b", margin: [0, 0, 0, 4]}
    },
    // Avoid an orphaned heading at the foot of a page.
    pageBreakBefore: (node, following) => node.style === "heading" && following.length === 0,
    content
  };
}

let pdfEngine;
async function engine() {
  if (!pdfEngine) {
    pdfEngine = Promise.all([import("pdfmake/build/pdfmake.js"), import("pdfmake/build/vfs_fonts.js")])
      .then(([library, fonts]) => {
        const pdf = library.default;
        pdf.addVirtualFileSystem(fonts.default);
        return pdf;
      }).catch(error => { pdfEngine = undefined; throw error; });
  }
  return pdfEngine;
}

export async function createAnswerPdf(data) {
  const definition = pdfDefinition(data);
  const pdf = await engine();
  return new Promise((resolve, reject) => {
    try { pdf.createPdf(definition).getBlob(resolve); }
    catch (error) { reject(error); }
  });
}

export function savePdf(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = filename;
  document.body.append(link);
  try { link.click(); }
  finally {
    link.remove();
    // Allow the browser to finish consuming the object URL.
    setTimeout(() => URL.revokeObjectURL(url), 30000);
  }
}
