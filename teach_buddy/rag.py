import hashlib
import re
from pathlib import PurePosixPath

from .ingest import InputError, pdf_chunks, transcript_chunks, VIDEO_MIMES, video_chunks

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
        history = [{"role": row["role"], "text": row["content"][:2200]} for row in messages]
        # Fetch the authoritative associations from the database on every turn.
        all_ids = {doc["id"] for doc in self.db.chat_documents(chat_id)}
        if document_ids is not None and not set(document_ids).issubset(all_ids):
            raise InputError("A selected document is not attached to this chat.")
        selected_ids = list(all_ids) if document_ids is None else document_ids
        # Explicit references must never be answered as though we had read a missing file.
        source_request = bool(re.search(
            r"\b(?:my|this|these|the|uploaded|attached|selected|provided|above)\s+(?:study\s+)?(?:pdfs?|files?|documents?|materials?|videos?|notes?|textbooks?|lecture(?:s|\s+transcripts?)?)\b|\b(?:from|according to|based on)\s+(?:the\s+)?(?:pdf|document|video|lecture|notes|materials)\b",
            question, re.I))
        answer, sources = NO_EVIDENCE, []
        if mode == "general":
            answer = self.provider.general_answer(question, history)
        elif not selected_ids:
            if mode == "materials" or source_request:
                answer = "No study materials are attached to this conversation. You can attach an existing file from Stored documents without uploading it again."
            else:
                answer = self.provider.general_answer(question, history)
        else:
            query = question
            previous = [row["text"] for row in history if row["role"] == "user"][-2:]
            followup = bool(len(question.split()) <= 5 or re.search(r"\b(it|that|this|they|those|them|its|above|more|detail|example|continue)\b", question, re.I))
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
                response = self.provider.answer(question, evidence, history)
                ids = response.get("citations", [])
                if response.get("supported") is True and all(type(i) is int and 1 <= i <= len(evidence) for i in ids) and ids:
                    proposed = response.get("answer", "").strip()
                    inline = {int(x) for x in re.findall(r"\[(\d+)\]", proposed)}
                    if proposed and inline and inline == set(ids):
                        answer = proposed
                        sources = [{**evidence[i-1]} for i in dict.fromkeys(ids)]
            if not sources and mode == "auto" and not source_request:
                general = self.provider.general_answer(question, history)
                answer = "**General explanation — not verified against attached materials**\n\n" + general
        self.db.save_turn(chat_id, question, answer, sources)
        return {"answer": answer, "sources": sources}
