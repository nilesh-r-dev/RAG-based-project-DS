export const FILE_LIMIT = 20 * 1024 * 1024;
export const TOTAL_LIMIT = 40 * 1024 * 1024;
const visualVideo = /\.(mp4|mov|webm|mpeg|mpg|avi)$/i;
const speechVideo = /\.(mp4|mov|webm|mpeg|mpg|avi|mkv|m4v|3gp|wmv|flv)$/i;
export function isVideoFile(file) {
  return speechVideo.test(String(file?.name || "")) || /^video\//i.test(String(file?.type || ""));
}
export function uploadProblem(files, mode = "visual") {
  if (mode === "speech" && files.length !== 1) return "Choose one video at a time for speech transcription.";
  if (files.length > 10) return "Choose up to 10 files at a time.";
  for (const f of files) {
    if (!f.size) return f.name + " is empty.";
    if (f.size > FILE_LIMIT) return f.name + " is " + (f.size / 1024 / 1024).toFixed(1) + " MB. The limit is 20 MB per file; compress or split it first.";
    if (mode === "speech" ? !speechVideo.test(f.name) : !(/\.(pdf|json)$/i.test(f.name) || visualVideo.test(f.name))) {
      if (mode !== "speech" && isVideoFile(f)) return f.name + " is not supported in speech + visuals mode. Choose Video → Speech only for additional video formats.";
      return f.name + " is not a supported " + (mode === "speech" ? "video" : "study material") + ". Choose a supported file.";
    }
  }
  if (files.reduce((sum, f) => sum + f.size, 0) > TOTAL_LIMIT) return "Total upload must not exceed 40 MB.";
  return "";
}
