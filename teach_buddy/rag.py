import hashlib
import re
from pathlib import PurePosixPath

from .gemini import clean_answer
from .ingest import InputError, pdf_chunks, transcript_chunks, VIDEO_MIMES, video_chunks

SUMMARY_PATTERN = re.compile(r"\b(?:summari[sz]e|summery|summary|summeri[sz]e|overview|recap)\b|सारांश", re.I)
MATERIAL_PATTERN = re.compile(r"\b(?:pdfs?|files?|documents?|materials?|videos?|notes?|textbooks?|lectures?|transcripts?)\b|वीडियो", re.I)
VIDEO_PATTERN = re.compile(r"\b(?:videos?|lectures?|transcripts?)\b|वीडियो", re.I)
SUMMARY_MAX_CHUNKS, SUMMARY_MAX_CHARS = 120, 100_000

NO_EVIDENCE = "I couldn't find enough information in the selected study materials to answer that. Try a more specific question or upload another relevant document."


class RAG:
    def __init__(self, settings, database, provider):
        self.settings = settings
        self.db = database
        self.provider = provider

    def ingest(self, filename, data, chat_id=None):
        name = PurePosixPath(filename.replace("\\", "/")).name[:250]
        if not name or not data:
            raise InputError("The file is empty.")
        if len(data) > self.settings.max_file_bytes:
            raise InputError("File exceeds the upload size limit.")
        suffix = PurePosixPath(name).suffix.lower()
        if suffix not in (".pdf", ".json", *VIDEO_MIMES):
            raise InputError("Upload a PDF, lecture JSON, or supported video (MP4, MOV, WebM, MPEG, AVI).")
        digest = hashlib.sha256(data).hexdigest()
        existing = self.db.document_by_hash(digest)
        if existing:
            if chat_id:
                self.db.attach_document(chat_id, existing["id"])
            return {"document": existing, "duplicate": True}
        if suffix == ".pdf":
            chunks, pages, skipped = pdf_chunks(data, self.settings.max_pages, self.settings.max_chunks)
            kind = "pdf"
        elif suffix == ".json":
            chunks, pages, skipped = transcript_chunks(data, self.settings.max_chunks)
            kind = "transcript"
        else:
            records = self.provider.transcribe_video(data, VIDEO_MIMES[suffix], name)
            chunks, pages, skipped = video_chunks(records, name, self.settings.max_chunks)
            kind = "video"
        vectors = self.provider.embed([chunk.text for chunk in chunks])
        doc, duplicate = self.db.add_document(name, kind, digest, len(data), pages, skipped, chunks, vectors, chat_id=chat_id)
        return {"document": doc, "duplicate": duplicate}

    def ask(self, chat_id, question, document_ids=None, mode="auto"):
        question = question.strip()
        if not question:
            raise InputError("Enter a question.")
        if not self.db.chat_exists(chat_id):
            raise InputError("Chat not found.")
        if mode not in ("auto", "materials", "general"):
            raise InputError("Choose a valid answer mode.")

        messages = self.db.recent_messages(chat_id) if hasattr(self.db, "recent_messages") else self.db.messages(chat_id)[-6:]
        history = [{"role": row["role"], "text": clean_answer(row["content"])[:2200] if row["role"] == "assistant" else row["content"][:2200]} for row in messages]
        # Fetch the authoritative associations from the database on every turn.
        attached = {doc["id"]: doc for doc in self.db.chat_documents(chat_id)}
        all_ids = set(attached)
        if document_ids is not None and not set(document_ids).issubset(all_ids):
            raise InputError("A selected document is not attached to this chat.")
        selected_ids = list(all_ids) if document_ids is None else document_ids
        # Explicit references must never be answered as though we had read a missing file.
        source_request = bool(re.search(
            r"\b(?:my|this|these|the|uploaded|attached|selected|provided|above)\s+(?:study\s+)?(?:pdfs?|files?|documents?|materials?|videos?|notes?|textbooks?|lecture(?:s|\s+transcripts?)?)\b|\b(?:from|according to|based on)\s+(?:the\s+)?(?:pdf|document|video|lecture|notes|materials)\b",
            question, re.I))
        summary = bool(SUMMARY_PATTERN.search(question) and MATERIAL_PATTERN.search(question))
        source_request = source_request or summary
        answer, sources = NO_EVIDENCE, []
        if mode == "general":
            answer = self.provider.general_answer(question, history)
        elif not selected_ids:
            if mode == "materials" or source_request:
                answer = "No study materials are attached to this conversation. You can attach an existing file from Stored documents without uploading it again."
            else:
                answer = self.provider.general_answer(question, history)
        else:
            partial_summary = False
            if summary:
                # Full-material summaries need sequential coverage rather than top-k similarity.
                summary_ids = [doc_id for doc_id in selected_ids if not VIDEO_PATTERN.search(question)
                               or attached[doc_id]["kind"] in ("video", "transcript")]
                rows = self.db.ordered_chunks(summary_ids, SUMMARY_MAX_CHUNKS + 1)
                results, chars = [], 0
                for row in rows:
                    if len(results) >= SUMMARY_MAX_CHUNKS or chars + len(row["text"]) > SUMMARY_MAX_CHARS:
                        partial_summary = True
                        break
                    doc = attached[row["document_id"]]
                    results.append({**row, "name": doc["name"], "kind": doc["kind"]})
                    chars += len(row["text"])
            else:
                query = question
                previous = [row["text"] for row in history if row["role"] == "user"][-2:]
                followup = bool(re.search(r"\b(it|that|this|they|those|them|its|above|more|continue)\b|^(?:explain in detail|give examples?|why|how so)\s*[?.!]?$", question, re.I))
                if previous and followup:
                    query = question + "\nRecent questions: " + " | ".join(q[:400] for q in previous)
                vector = self.provider.embed([query], query=True)[0]
                results = self.db.retrieve(query, vector, selected_ids)
            evidence = [
                {"id": i, "document_id": r["document_id"], "name": r["name"], "kind": r["kind"],
                 "page": r["page"], "video_number": r["video_number"], "title": r["title"],
                 "start": r["start"], "end": r["end"], "text": r["text"]}
                for i, r in enumerate(results, 1)
            ]
            if evidence:
                summary_question = question
                if summary:
                    summary_question += "\nSummarize the supplied indexed segments in chronological order, including the final topics."
                    if partial_summary:
                        summary_question += " Only a bounded subset could be supplied; summarize only that subset and do not claim coverage of the whole file."
                response = self.provider.answer(summary_question, evidence, history)
                ids = response.get("citations", [])
                if response.get("supported") is True and all(type(i) is int and 1 <= i <= len(evidence) for i in ids) and ids:
                    proposed = clean_answer(response.get("answer", ""))
                    inline = {int(x) for x in re.findall(r"\[(\d+)\]", proposed)}
                    if proposed and inline and inline == set(ids):
                        answer = proposed
                        if partial_summary:
                            answer += "\n\nThis summary covers only the indexed segments that fit in the request. Ask about a specific section for more detail."
                        translations = {}
                        for item in (response.get("translations", []) if isinstance(response.get("translations"), list) else []):
                            if (isinstance(item, dict) and type(item.get("id")) is int
                                    and item["id"] in ids and isinstance(item.get("text"), str)
                                    and item["text"].strip()):
                                translations[item["id"]] = item["text"].strip()[:3000]
                        sources = [{**evidence[i-1], **({"translated_text": translations[i]}
                                    if i in translations else {})} for i in dict.fromkeys(ids)]
            if not sources and mode == "auto" and not source_request:
                answer = self.provider.general_answer(question, history)
        answer = clean_answer(answer) or NO_EVIDENCE
        self.db.save_turn(chat_id, question, answer, sources)
        return {"answer": answer, "sources": sources}
