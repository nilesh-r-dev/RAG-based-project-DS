import test from "node:test";
import assert from "node:assert/strict";
import {isSummaryRequest, pdfFilename, pdfDefinition, createAnswerPdf, canExportAnswer} from "../pdf-export.js";

test("summary and revision note requests receive a meaningful PDF title and filename", () => {
  for (const question of ["Summarise all notes", "summerize the PDF", "make sumari pdf", "Make revision notes", "Give me a summary"]) {
    assert.equal(isSummaryRequest(question), true, question);
    assert.equal(pdfDefinition({question, answer: "Study content"}).content[0].text, "Study summary");
  }
  assert.equal(isSummaryRequest("What is recursion?"), false);
  assert.equal(pdfFilename("Summarize this PDF", [{name:"Python Book.pdf"},{name:"Python Book.pdf"}]), "Teach-Buddy-summary-Python-Book.pdf");
  assert.equal(pdfFilename("Summarize all notes", [{name:"One.pdf"},{name:"Two.pdf"}]), "Teach-Buddy-summary.pdf");
  assert.equal(pdfFilename("Explain recursion", [{name:"../../<bad>.pdf"}]), "Teach-Buddy-study-answer-bad.pdf");
});

test("PDF reproduces the saved answer and references without HTML, source excerpts, or redundant banners", () => {
  const definition = pdfDefinition({
    question: "Summarize attached documents",
    answer: "**General explanation — not verified against attached materials**\n# Overview\n- **Variables** [1]\n```py\n    print(1)\n```\nThis summary covers only indexed segments.",
    sources: [
      {id:1,kind:"pdf",name:"notes.pdf",page:12,text:"Private excerpt not exported"},
      {id:2,kind:"video",title:"Lecture",start:65,end:93},
    ],
  });
  const payload = JSON.stringify(definition.content);
  assert.match(payload, /Overview/);
  assert.match(payload, /Variables/);
  assert.match(payload, /    print\(1\)/);
  assert.match(payload, /only indexed segments/);
  assert.match(payload, /notes\.pdf · Page 12/);
  assert.match(payload, /Lecture · 01:05–01:33/);
  assert.doesNotMatch(payload, /Private excerpt not exported|General explanation/);
  assert.throws(() => pdfDefinition({answer:""}));
});

test("the PDF renderer produces an actual downloadable PDF blob for a multi-page answer", async () => {
  const blob = await createAnswerPdf({
    question: "Summarize all notes",
    answer: "# Main concepts\n" + Array.from({length:100}, (_, i) => "Section " + (i+1) + ": Detailed explanation and example.").join("\n"),
    sources: [{id:1,kind:"pdf",name:"notes.pdf",page:4}],
  });
  assert.equal(blob.type, "application/pdf");
  assert.ok(blob.size > 1000);
  assert.match(await blob.slice(0,8).text(), /^%PDF-/);
});


test("content overview requests export as summaries, not error notices", () => {
  assert.equal(isSummaryRequest("what topic coverd here'"), true);
  assert.equal(canExportAnswer("I found indexed study material, but couldn't verify a complete answer from it. Try a more specific topic or attach the relevant source."), false);
  assert.equal(canExportAnswer("A tuple is an immutable sequence."), true);
  assert.equal(canExportAnswer("Indexed passages [1]", [{id: 1}]), true);
});
