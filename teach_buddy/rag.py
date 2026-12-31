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
        doc, duplicate = self.db.add_document(name, kind, digest, len(data), pages, skipped, chunks, vectors)
        if chat_id:
            self.db.attach_document(chat_id, doc["id"])
        return {"document": doc, "duplicate": duplicate}

    def ask(self, chat_id, question, document_ids):
        question = question.strip()
        if not question:
            raise InputError("Enter a question.")
        if not self.db.chat_exists(chat_id):
            raise InputError("Chat not found.")
        all_ids = {doc["id"] for doc in self.db.chat_documents(chat_id)}
        if document_ids is not None and not set(document_ids).issubset(all_ids):
            raise InputError("A selected document is not attached to this chat.")
        if not all_ids or document_ids == []:
            answer, sources = "Attach a PDF, lecture transcript, or video to this chat to start asking questions.", []
        else:
            messages = self.db.recent_messages(chat_id) if hasattr(self.db, "recent_messages") else self.db.messages(chat_id)[-6:]
            history = [{"role": row["role"], "text": row["content"][:1600]} for row in messages]
            # Current question dominates. Include previous user question only for short/anaphoric follow-ups.
            query = question
            previous_question = next((row["text"] for row in reversed(history) if row["role"] == "user"), "")
            if previous_question and (len(question.split()) <= 5 or re.search(r"\b(it|that|this|they|those|them|its|above|more)\b", question, re.I)):
                query = f"{question}\nPrevious question: {previous_question[:500]}"
            vector = self.provider.embed([query], query=True)[0]
            results = self.db.retrieve(query, vector, list(all_ids) if document_ids is None else document_ids)
            evidence = [
                {"id": i, "document_id": r["document_id"], "name": r["name"], "kind": r["kind"],
                 "page": r["page"], "video_number": r["video_number"], "title": r["title"],
                 "start": r["start"], "end": r["end"], "text": r["text"]}
                for i, r in enumerate(results, 1)
            ]
            answer, sources = NO_EVIDENCE, []
            if evidence:
                response = self.provider.answer(question, evidence, history)
                ids = response.get("citations", [])
                if response.get("supported") is True and all(type(i) is int and 1 <= i <= len(evidence) for i in ids) and ids:
                    proposed = response.get("answer", "").strip()
                    inline = {int(x) for x in re.findall(r"\[(\d+)\]", proposed)}
                    if proposed and inline and inline == set(ids):
                        answer = proposed
                        sources = [{**evidence[i-1]} for i in dict.fromkeys(ids)]
        self.db.save_turn(chat_id, question, answer, sources)
        return {"answer": answer, "sources": sources}
