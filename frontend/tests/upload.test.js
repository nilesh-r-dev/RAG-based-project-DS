import assert from "node:assert/strict";
import test from "node:test";
import { isVideoFile, uploadProblem, FILE_LIMIT } from "../upload.js";
const file = (name, size=1024, type="") => ({name, size, type});
test("video picker accepts common video formats and speech-only alternatives", () => {
  assert.equal(uploadProblem([file("lecture.MP4")]), "");
  assert.equal(uploadProblem([file("lecture.mkv")], "speech"), "");
  assert.match(uploadProblem([file("lecture.mkv")]), /Speech only/);
  assert.equal(isVideoFile(file("lecture", 1024, "video/mp4")), true);
});
test("upload errors explain file size and speech-only selection", () => {
  assert.match(uploadProblem([file("lecture.mp4", FILE_LIMIT+1)]), /20 MB/);
  assert.match(uploadProblem([file("a.mp4"), file("b.mp4")], "speech"), /one video/);
  assert.match(uploadProblem([file("lecture.pdf")], "speech"), /video/);
  assert.match(uploadProblem([file("lecture.mp4", 0)]), /empty/);
});
