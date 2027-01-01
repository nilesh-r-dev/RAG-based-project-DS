import hashlib
import logging
import re
from pathlib import PurePosixPath

from .gemini import SummaryFormatError, clean_answer
from .agentic import StudyAgent, supports_agent
from .query_intent import page_reference, followup_question, identity_question, mentioned_documents, material_overview, standalone_concept, title_spelling_query
from .ingest import InputError, pdf_chunks, transcript_chunks, VIDEO_MIMES, video_chunks
from .whisper_video import SPEECH_SUFFIXES, transcribe_speech

SUMMARY_PATTERN = re.compile(r"\b(?:summari[sz]e|summery|summary|summeri[sz]e|sumari|summari|sumary|summarise|overview|recap)\b|सारांश", re.I)
MATERIAL_PATTERN = re.compile(r"\b(?:pdfs?|files?|docs?|documents?|materials?|videos?|notes?|books?|textbooks?|lectures?|transcripts?)\b|वीडियो", re.I)
VIDEO_PATTERN = re.compile(r"\b(?:videos?|lectures?|transcripts?)\b|वीडियो", re.I)
SUMMARY_MAX_CHUNKS, SUMMARY_MAX_CHARS = 120, 100_000
logger = logging.getLogger(__name__)

SOURCE_PATTERN = re.compile(
    r"\b(?:my|this|these|the|uploaded|attached|selected|provided|above)\s+(?:study\s+)?(?:pdfs?|files?|docs?|documents?|materials?|videos?|notes?|books?|textbooks?|lectures?|transcripts?)\b"
    r"|\b(?:from|according to|based on|in)\s+(?:the\s+)?(?:pdfs?|docs?|documents?|videos?|lectures?|notes|materials|books?)\b",
    re.I,
)
NO_EVIDENCE = "I couldn't find enough information in the selected study materials to answer that. Try a more specific question or upload another relevant document."


class RAG:
    def __init__(self, settings, database, provider):
        self.settings = settings
        self.db = database
        self.provider = provider

    def ingest(self, filename, data, chat_id=None, video_mode="visual"):
        name = PurePosixPath(filename.replace("\\", "/")).name[:250]
        if not name or not data:
            raise InputError("The file is empty.")
        if len(data) > self.settings.max_file_bytes:
            raise InputError("File exceeds the upload size limit.")
        suffix = PurePosixPath(name).suffix.lower()
        if video_mode == "speech":
            if suffix not in SPEECH_SUFFIXES:
                raise InputError("Choose a supported video for speech transcription.")
        elif suffix not in (".pdf", ".json", *VIDEO_MIMES):
            raise InputError("Upload a PDF, lecture JSON, or supported video (MP4, MOV, WebM, MPEG, AVI). For MKV and other formats, choose Video → Speech only.")
        # Keep old visual-mode hashes untouched; the speech-only index can coexist.
        digest = hashlib.sha256(b"teach-buddy-speech-v1\0" + data if video_mode == "speech" else data).hexdigest()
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
            if video_mode == "speech":
                records = transcribe_speech(data, suffix)
                name = name[:238] + " (speech)"
            else:
                records = self.provider.transcribe_video(data, VIDEO_MIMES[suffix], name)
            chunks, pages, skipped = video_chunks(records, name, self.settings.max_chunks)
            kind = "video"
        vectors = self.provider.embed([chunk.text for chunk in chunks])
        doc, duplicate = self.db.add_document(name, kind, digest, len(data), pages, skipped, chunks, vectors, chat_id=chat_id)
        return {"document": doc, "duplicate": duplicate}

    def _finish(self, chat_id, question, answer, sources=None, processing=None):
        answer = clean_answer(answer) or NO_EVIDENCE
        sources = sources or []
        self.db.save_turn(chat_id, question, answer, sources)
        result = {"answer": answer, "sources": sources}
        if processing is not None:
            result["processing"] = processing
        return result

    @staticmethod
    def _bounded_rows(rows, attached):
        results, chars, partial = [], 0, False
        for row in rows:
            if len(results) >= SUMMARY_MAX_CHUNKS or chars + len(row["text"]) > SUMMARY_MAX_CHARS:
                partial = True
                break
            doc = attached[row["document_id"]]
            results.append({**row, "name": doc["name"], "kind": doc["kind"]})
            chars += len(row["text"])
        return results, partial

    def _exact_page_rows(self, pages, selected, attached, question, prior_sources):
        """An exact page lookup must never search or substitute other pages."""
        pdf_ids = [doc_id for doc_id in selected if attached[doc_id]["kind"] == "pdf"]
        if not pdf_ids:
            return [], False, "Attach the PDF you want to read from Stored documents."
        if len(pdf_ids) > 1 and not re.search(r"\b(?:all|each|both|every)\b", question, re.I):
            names = ", ".join(attached[d]["name"] for d in pdf_ids[:10])
            return [], False, f"Which PDF should I use? Please specify the file name: {names}."
        if len(pdf_ids) > 10:
            return [], False, "Choose up to 10 attached PDFs for a page comparison."
        all_rows, unavailable = [], []
        for doc_id in pdf_ids:
            doc = attached[doc_id]
            total = doc.get("pages") or 0
            target = []
            for page in pages:
                if page == "last":
                    page = total
                elif page in ("next", "previous"):
                    previous = [source.get("page") for source in prior_sources
                                if source.get("document_id") == doc_id and type(source.get("page")) is int]
                    if not previous:
                        return [], False, "Which page number would you like to read? I don't have a previous cited page for this PDF."
                    page = max(previous)+1 if page == "next" else min(previous)-1
                if type(page) is not int or not 1 <= page <= total:
                    unavailable.append(f"{doc['name']} has {total} PDF pages. The requested page is outside that range.")
                else:
                    target.append(page)
            if target:
                rows = self.db.ordered_chunks([doc_id], SUMMARY_MAX_CHUNKS + 1, pages=sorted(set(target)))
                # Defense-in-depth: an unexpected database row is never used as page evidence.
                rows = [r for r in rows if r["document_id"] == doc_id and r["page"] in target]
                actual = {r["page"] for r in rows}
                missing = sorted(set(target) - actual)
                if missing:
                    unavailable.append(f"No readable indexed text for {doc['name']} page(s) {', '.join(map(str, missing))}. Scanned pages may need OCR.")
                all_rows.extend(rows[:SUMMARY_MAX_CHUNKS+1])
            if len(all_rows) > SUMMARY_MAX_CHUNKS:
                break
        if not all_rows:
            return [], False, " ".join(unavailable) or "No readable text was found on the requested PDF page."
        results, partial = self._bounded_rows(all_rows, attached)
        return results, partial, " ".join(unavailable)

    @staticmethod
    def _cited_sources(response, evidence, *, require_inline=True):
        ids = response.get("citations", [])
        if (response.get("supported") is not True or not isinstance(ids, list) or not ids
                or any(type(i) is not int or not 1 <= i <= len(evidence) for i in ids)):
            return "", []
        proposed = clean_answer(response.get("answer", ""))
        if not proposed:
            return "", []
        if require_inline:
            # Numeric tuple/list indexes inside Markdown code are not citations.
            prose = re.sub(r"(?ms)^[ \t]*```[^\n]*\n.*?^[ \t]*```[^\n]*$", "", proposed)
            prose = re.sub(r"`[^`\n]*`", "", prose)
            inline = {int(x) for x in re.findall(r"\[(\d+)\]", prose)}
            if not inline or inline != set(ids):
                return "", []
        translations = {}
        for item in (response.get("translations", []) if isinstance(response.get("translations"), list) else []):
            if (isinstance(item, dict) and type(item.get("id")) is int
                    and item["id"] in ids and isinstance(item.get("text"), str) and item["text"].strip()):
                translations[item["id"]] = item["text"].strip()[:3000]
        return proposed, [{**evidence[i-1], **({"translated_text": translations[i]}
                           if i in translations else {})} for i in dict.fromkeys(ids)]

    @staticmethod
    def _extractive_overview(evidence):
        """Last resort if the summary output is unusable: show actual source excerpts,
        not an invented synthesis or a misleading claim of missing material.
        """
        grouped = {}
        for row in evidence:
            grouped.setdefault(row["document_id"], []).append(row)
        # Sample across the available text, including the end and every included file.
        per_doc = max(1, 10 // len(grouped))
        sources, bullets = [], []
        for rows in grouped.values():
            count = min(per_doc, len(rows))
            indexes = [0] if count == 1 else [round(i * (len(rows)-1) / (count-1)) for i in range(count)]
            bullets.append("### " + rows[0]["name"])
            for j in indexes:
                row = rows[j]
                words = row["text"].split()
                excerpt = " ".join(words[:42]) + ("…" if len(words) > 42 else "")
                location = f"Page {row['page']}" if row["kind"] == "pdf" else "Transcript segment"
                bullets.append(f"- **{location}:** {excerpt} [{row['id']}]")
                sources.append(row)
        return ("I found your indexed material, but the AI could not complete a verified summary. "
                "Here is a source-based overview using representative excerpts in their original language. "
                "Ask about a specific section for an explanation in English.\n\n" + "\n".join(bullets), sources)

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
        attached = {doc["id"]: doc for doc in self.db.chat_documents(chat_id)}
        if document_ids is not None and not set(document_ids).issubset(attached):
            raise InputError("A selected document is not attached to this chat.")
        selected = list(attached) if document_ids is None else list(dict.fromkeys(document_ids))
        if identity_question(question):
            return self._finish(chat_id, question, "My name is **Teach Buddy Chat**.")

        previous = next((row["content"] for row in reversed(messages) if row["role"] == "user"), "")
        prior_turn = next((row for row in reversed(messages) if row["role"] == "assistant"), {})
        prior_sources = [r for r in (prior_turn.get("sources") or []) if isinstance(r, dict)]
        followup = bool(previous and followup_question(question))
        pages = page_reference(question)
        if followup and pages is None:
            # Retry the previous exact-page scope, not an unrelated similarity search.
            pages = page_reference(previous)
            # A relative location from an earlier turn should resolve to the page actually cited then.
            if pages and pages[0] in ("next", "previous"):
                cited_pages = sorted({r["page"] for r in prior_sources if type(r.get("page")) is int})
                pages = tuple(cited_pages) or None
        summary = bool(SUMMARY_PATTERN.search(question) and (
            MATERIAL_PATTERN.search(question)
            or (attached and re.fullmatch(r"\s*(?:please\s+)?(?:summari[sz]e|summarize|summary|recap)(?:\s+(?:it|this|that|everything))?\s*[?.!]*", question, re.I))
        ))
        if not pages and material_overview(question):
            summary = True
        if followup and not pages and ((SUMMARY_PATTERN.search(previous) and MATERIAL_PATTERN.search(previous))
                                      or material_overview(previous)):
            summary = True
        source_request = bool(pages or summary or SOURCE_PATTERN.search(question)
                              or (followup and (prior_sources or SOURCE_PATTERN.search(previous))))
        named = mentioned_documents(question, [attached[d] for d in selected])
        if named and (source_request or ".pdf" in question.lower()):
            selected = named
            source_request = True
        elif (pages or summary or SOURCE_PATTERN.search(question)) and ".pdf" in question.lower():
            return self._finish(chat_id, question, "That named PDF isn't attached to this chat. Attach it from Stored documents first.")
        if followup and not named and prior_sources:
            prior_ids = {r.get("document_id") for r in prior_sources}
            still_attached = [d for d in selected if d in prior_ids]
            if still_attached:
                selected = still_attached
            elif source_request:
                return self._finish(chat_id, question, "The previous source isn't attached to this chat now. Attach it again from Stored documents.")
        if pages and not named and (pages[0] in ("next", "previous")):
            prior_pdf_ids = {s.get("document_id") for s in prior_sources if type(s.get("page")) is int}
            candidate_ids = [d for d in selected if d in prior_pdf_ids]
            if len(candidate_ids) == 1:
                selected = candidate_ids

        if mode == "general":
            if source_request:
                return self._finish(chat_id, question, "Switch Answer mode to Auto or Materials only to read the attached document. I won't guess what a PDF page contains.")
            return self._finish(chat_id, question, self.provider.general_answer(question, history))
        if not selected:
            if mode == "materials" or source_request:
                return self._finish(chat_id, question, "No study materials are attached to this conversation. You can attach an existing file from Stored documents without uploading it again.")
            return self._finish(chat_id, question, self.provider.general_answer(question, history))

        # Exact locations and full-document summaries stay on their safe,
        # deterministic routes. Other attached-material questions now use the
        # model-directed planner/retriever/reviewer loop.
        if (self.settings.agentic_enabled and supports_agent(self.provider)
                and not pages and not summary):
            query = previous[:500] + "\nFollow-up: " + question if followup else question
            agent = StudyAgent(self.provider, self.db, selected, attached, self._cited_sources)
            concept = mode == "auto" and not source_request and not followup and standalone_concept(question)
            corrected = title_spelling_query(question, [attached[d] for d in selected])
            answer, sources, processing = agent.run(
                question, history, query, allow_general=(mode == "auto" and not source_request),
                concept_fallback=concept, corrected_query=corrected)
            return self._finish(chat_id, question, answer, sources, processing)

        partial, unavailable = False, ""
        model_question = question
        if pages:
            results, partial, unavailable = self._exact_page_rows(pages, selected, attached, question, prior_sources)
            if not results:
                return self._finish(chat_id, question, unavailable)
            model_question += ("\nAnswer from the exact physical PDF page(s) supplied as evidence. "
                               "For a topic/title question, state the actual heading or topic found there, then briefly explain it. "
                               "Do not infer from other pages or typical textbook contents.")
            if followup:
                model_question += "\nThe preceding question was: " + previous[:500] + ". Explain the same page in simpler terms."
        elif summary:
            scope_text = previous if followup else question
            summary_ids = [doc_id for doc_id in selected if not VIDEO_PATTERN.search(scope_text)
                           or attached[doc_id]["kind"] in ("video", "transcript")]
            if re.search(r"\bpdfs?\b", scope_text, re.I):
                summary_ids = [d for d in summary_ids if attached[d]["kind"] == "pdf"]
            if not summary_ids:
                return self._finish(chat_id, question, "No attached materials match the requested document type. Attach the relevant file from Stored documents.")
            rows = self.db.ordered_chunks(summary_ids, SUMMARY_MAX_CHUNKS + 1)
            rows = [r for r in rows if r.get("document_id") in summary_ids and r.get("text", "").strip()]
            results, partial = self._bounded_rows(rows, attached)
            if not results:
                return self._finish(chat_id, question, "The attached material has no readable indexed text. Check the document in Stored documents; scanned PDFs may need OCR.")

            model_question += "\nSummarize the supplied indexed segments in chronological order, including the final topics."
            if material_overview(scope_text):
                model_question += " List the actual topics covered, with a brief explanation of each. Do not guess based on the filename."
        else:
            query = previous[:500] + "\nFollow-up: " + question if followup else question
            vector = self.provider.embed([query], query=True)[0]
            results = self.db.retrieve(query, vector, selected)
            if followup:
                model_question += "\nThe preceding question was: " + previous[:500] + ". Explain it in clear, simple language."
        if partial:
            model_question += "\nOnly a bounded subset of indexed text fits this request. Do not claim full coverage."

        evidence = [
            {"id": i, "document_id": r["document_id"], "name": r["name"], "kind": r["kind"],
             "page": r["page"], "video_number": r["video_number"], "title": r["title"],
             "start": r["start"], "end": r["end"], "text": r["text"]}
            for i, r in enumerate(results, 1)
        ]
        answer, sources = NO_EVIDENCE, []
        if summary and not pages and evidence:
            try:
                response = self.provider.summarize(model_question, evidence)
                # The summary renderer already adds citations from the structured section source IDs.
                # Do not reject a valid summary because of a separate regex over prose/code.
                answer, sources = self._cited_sources(response, evidence, require_inline=False)
            except SummaryFormatError:
                logger.warning("Summary response format invalid after retry")
                answer, sources = "", []
            if not sources:
                logger.warning("Summary has no validated citations; using source excerpts")
                answer, sources = self._extractive_overview(evidence)
        elif evidence:
            # Exact page tasks are standalone evidence operations. Do not let earlier
            # inaccurate answers influence the source-specific explanation.
            response = self.provider.answer(model_question, evidence, [] if pages else history)
            proposed, sources = self._cited_sources(response, evidence)
            if sources:
                answer = proposed
        if not sources and pages and evidence:
            # The page exists; show the verified source rather than fabricate a topic.
            first = evidence[0]
            answer = (f"I found **{first['name']} — page {first['page']}** [1], but couldn't produce a verified explanation. "
                      "Expand the referenced study material to read the indexed text from that page.")
            sources = [first]
        elif not sources and mode == "auto" and not source_request:
            answer = self.provider.general_answer(question, history)
        if partial:
            answer += "\n\nThis summary or explanation covers only the indexed segments that fit in the request. Ask about a specific section for more detail."
        if unavailable:
            answer += "\n\n" + unavailable
        return self._finish(chat_id, question, answer, sources)
