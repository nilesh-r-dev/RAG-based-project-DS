import io
import json
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import replace
from pathlib import Path

import httpx
import numpy as np
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from teach_buddy.config import Settings
from teach_buddy.database import Database
from teach_buddy.gemini import Gemini, ProviderError, clean_answer, complete_answer
from teach_buddy.ingest import InputError, pdf_chunks, split_text, transcript_chunks
from teach_buddy.main import create_app
from teach_buddy.rag import NO_EVIDENCE, RAG
from teach_buddy.query_intent import page_reference


def pdf(texts):
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=612, height=792)
        font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                 NameObject("/BaseFont"): NameObject("/Helvetica")})
        page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})})
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 30 740 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


def transcript():
    return json.dumps({"chunks": [
        {"number": "4", "title": "Algorithms", "start": 5.0, "end": 10.0, "text": "Sorting orders items."},
        {"number": "4", "title": "Algorithms", "start": 10.0, "end": 14.0, "text": "Merge sort divides the list."},
    ]}).encode()


class FakeGemini:
    def __init__(self):
        self.calls = 0
        self.invalid = False
        self.last_evidence = []
        self.general_calls = 0

    def embed(self, texts, *, query=False):
        self.calls += 1
        if query:
            self.last_query = texts[0]
        return [np.array([int("photosynthesis" in t.lower()), int("sorting" in t.lower() or "merge sort" in t.lower()),
                          int("gravity" in t.lower()), 0.01], dtype=np.float32) for t in texts]

    def general_answer(self, question, history):
        self.general_calls += 1
        self.last_history = history
        return "Detailed general explanation of " + question

    def summarize(self, question, evidence):
        return self.answer(question, evidence, [])

    def answer(self, question, evidence, history):
        self.last_evidence = evidence
        if self.invalid:
            return {"supported": True, "answer": "Made up [999]", "citations": [999]}
        return {"supported": True, "answer": evidence[0]["text"] + " [1]", "citations": [1]}


class TeachBuddyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(database=Path(self.temp.name) / "test.sqlite3", dimensions=4, api_key="test")
        self.db = Database(self.settings)
        self.db.initialize()
        self.fake = FakeGemini()
        self.rag = RAG(self.settings, self.db, self.fake)

    def tearDown(self):
        self.temp.cleanup()

    def test_pdf_pages_and_scanned_detection(self):
        chunks, pages, skipped = pdf_chunks(pdf(["Photosynthesis uses sunlight.", "", "Gravity attracts matter."]), 10, 100)
        self.assertEqual([c.page for c in chunks], [1, 3])
        self.assertEqual(pages, 3)
        self.assertEqual(skipped, [2])
        with self.assertRaises(InputError):
            pdf_chunks(pdf([""]), 10, 100)
        with self.assertRaises(InputError):
            pdf_chunks(b"not a PDF", 10, 100)

    def test_chunk_overlap_and_lecture_metadata(self):
        chunks = list(split_text(" ".join(map(str, range(25))), size=10, overlap=2))
        self.assertEqual(chunks[0].split()[-2:], chunks[1].split()[:2])
        records, _, _ = transcript_chunks(transcript(), 100)
        self.assertEqual(len(records), 1)
        self.assertEqual((records[0].video_number, records[0].start, records[0].end), ("4", 5, 14))

    def test_multiple_pdf_retrieval_dedup_and_persistence(self):
        data1 = pdf(["Photosynthesis uses sunlight."])
        data2 = pdf(["Gravity attracts matter."])
        doc1 = self.rag.ingest("biology.pdf", data1)["document"]
        doc2 = self.rag.ingest("physics.pdf", data2)["document"]
        count = self.fake.calls
        self.assertTrue(self.rag.ingest("renamed.pdf", data1)["duplicate"])
        self.assertEqual(self.fake.calls, count)
        chat = self.db.new_chat()
        self.db.attach_document(chat["id"], doc1["id"])
        self.db.attach_document(chat["id"], doc2["id"])
        result = self.rag.ask(chat["id"], "What is photosynthesis?", [doc1["id"], doc2["id"]])
        self.assertEqual(result["sources"][0]["name"], "biology.pdf")
        self.assertEqual(result["sources"][0]["page"], 1)
        result = self.rag.ask(chat["id"], "Explain gravity.", [doc2["id"]])
        self.assertEqual(result["sources"][0]["name"], "physics.pdf")
        reopened = Database(self.settings)
        reopened.initialize()
        self.assertEqual(len(reopened.documents()), 2)
        self.assertEqual(len(reopened.messages(chat["id"])), 4)
        self.assertEqual(reopened.chats()[0]["title"], "What is photosynthesis?")
        self.assertTrue(reopened.delete_document(doc2["id"]))
        self.assertEqual(len(reopened.documents()), 1)
        self.assertEqual(reopened.retrieve("gravity", np.array([0, 0, 1, 0.01]), None), [])
        self.assertEqual(len(reopened.messages(chat["id"])), 4)

    def test_lexical_fallback_transcript_and_invalid_citations(self):
        doc = self.rag.ingest("lecture.json", transcript())["document"]
        results = self.db.retrieve("Merge", [0, 0, 1, 0], None)
        self.assertEqual(results[0]["video_number"], "4")
        chat = self.db.new_chat()
        self.db.attach_document(chat["id"], doc["id"])
        result = self.rag.ask(chat["id"], "How does merge sort work?", None)
        self.assertEqual(result["sources"][0]["start"], 5.0)
        self.fake.invalid = True
        result = self.rag.ask(chat["id"], "Explain sorting", None, "materials")
        self.assertEqual(result, {"answer": NO_EVIDENCE, "sources": []})
        result = self.rag.ask(chat["id"], "What is the capital of Peru?", None)
        self.assertEqual(result["sources"], [])

    def test_changed_embedding_settings_rejected(self):
        self.rag.ingest("notes.pdf", pdf(["Photosynthesis uses sunlight."]))
        with self.assertRaises(RuntimeError):
            Database(replace(self.settings, dimensions=3)).initialize()

    def test_failed_embedding_leaves_no_partial_document(self):
        original = self.fake.embed
        self.fake.embed = lambda texts, **kw: (_ for _ in ()).throw(ProviderError("quota"))
        with self.assertRaises(ProviderError):
            self.rag.ingest("notes.pdf", pdf(["Photosynthesis uses sunlight."]))
        self.assertEqual(self.db.documents(), [])
        self.fake.embed = original

    def test_api_end_to_end(self):
        app = create_app(self.settings, self.fake)
        with TestClient(app) as client:
            self.assertEqual(client.get("/").status_code, 200)
            self.assertIn("Teach Buddy Chat", client.get("/").text)
            self.assertEqual(client.get("/static/app.js").status_code, 200)
            self.assertTrue(client.get("/api/health").json()["gemini_configured"])
            files = [
                ("files", ("biology.pdf", pdf(["Photosynthesis uses sunlight."]), "application/pdf")),
                ("files", ("physics.pdf", pdf(["Gravity attracts matter."]), "application/pdf")),
                ("files", ("bad.pdf", b"bad", "application/pdf")),
            ]
            chat = client.post("/api/chats").json()
            results = client.post("/api/documents", params={"chat_id":chat["id"]}, files=files).json()["results"]
            self.assertEqual([r["status"] for r in results], ["indexed", "indexed", "error"])
            docs = client.get("/api/documents").json()
            self.assertEqual(len(docs), 2)
            response = client.post("/api/chat", json={"chat_id": chat["id"], "question": "What is gravity?",
                "document_ids": [results[1]["document"]["id"]]})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["sources"][0]["name"], "physics.pdf")
            self.assertEqual(len(client.get(f"/api/chats/{chat['id']}/messages").json()), 2)
            self.assertEqual(client.delete(f"/api/documents/{docs[0]['id']}").status_code, 200)
            self.assertEqual(client.post("/api/chat", json={"chat_id": chat["id"], "question": "x", "document_ids": ["deleted"]}).status_code, 400)

    def test_chat_scoping_and_video_dedup(self):
        self.fake.transcribe_video = lambda data,mime,name: [{"start": 5, "end": 20, "text": "Sorting orders items."}]
        a,b = self.db.new_chat(),self.db.new_chat()
        doc = self.rag.ingest("lecture.mp4",b"fake video",a["id"])["document"]
        self.assertEqual(doc["kind"],"video")
        self.assertEqual(self.db.chat_documents(b["id"]),[])
        self.assertEqual(self.rag.ask(b["id"],"sorting",None)["sources"],[])
        with self.assertRaises(InputError):
            self.rag.ask(b["id"],"sorting",[doc["id"]])
        answer = self.rag.ask(a["id"],"sorting",None)
        self.assertEqual(answer["sources"][0]["start"],5)
        calls = self.fake.calls
        self.assertTrue(self.rag.ingest("lecture.mp4",b"fake video",b["id"])["duplicate"])
        self.assertEqual(self.fake.calls,calls)
        self.assertEqual(self.db.chat_documents(b["id"])[0]["id"],doc["id"])
        self.assertTrue(self.db.rename_chat(a["id"],"Algorithms"))
        self.assertTrue(self.db.delete_chat(a["id"]))
        self.assertEqual(len(self.db.documents()),1)
        self.db.record_activity();self.db.record_activity()
        self.assertEqual(self.db.analytics()["seconds"],30)
        self.assertEqual(self.db.analytics()["videos"],1)

    def test_whisper_speech_index_separate_and_reused(self):
        self.fake.transcribe_video = lambda *args: [{"start": 2, "end": 5, "text": "Sorting orders items."}]
        chat = self.db.new_chat()
        data = b"same video"
        visual = self.rag.ingest("lecture.mp4", data, chat["id"])["document"]
        with patch("teach_buddy.rag.transcribe_speech", return_value=[
            {"start": 7, "end": 10, "text": "Sorting orders items."}
        ]) as transcribe:
            speech = self.rag.ingest("lecture.mp4", data, chat["id"], video_mode="speech")["document"]
            self.assertNotEqual(visual["id"], speech["id"])
            self.assertTrue(speech["name"].endswith("(speech)"))
            self.assertTrue(self.rag.ingest("lecture.mp4", data, chat["id"], video_mode="speech")["duplicate"])
            transcribe.assert_called_once_with(data, ".mp4")
            self.assertEqual(len(self.db.chat_documents(chat["id"])), 2)
            result = self.rag.ask(chat["id"], "sorting", [speech["id"]])
            self.assertEqual(result["sources"][0]["start"], 7)

    def test_video_provider_protocol(self):
        calls=[]
        def handler(request):
            calls.append(request.method)
            if request.url.path=="/upload/v1beta/files":
                return httpx.Response(200,headers={"x-goog-upload-url":"https://generativelanguage.googleapis.com/upload/session"})
            if request.url.path=="/upload/session":
                return httpx.Response(200,json={"file":{"name":"files/video1","uri":"https://generativelanguage.googleapis.com/v1beta/files/video1","state":"ACTIVE","mimeType":"video/mp4"}})
            if request.method=="DELETE":return httpx.Response(200)
            self.assertIn("fileData",json.loads(request.content)["contents"][0]["parts"][0])
            return httpx.Response(200,json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":json.dumps({"segments":[{"start":0,"end":12,"text":"Sorting."}]})}]}}]})
        provider=Gemini(self.settings,transport=httpx.MockTransport(handler))
        self.assertEqual(provider.transcribe_video(b"mock","video/mpeg","lecture.mpeg")[0]["end"],12)
        self.assertEqual(calls,["POST","POST","POST","DELETE"])

    def test_general_and_material_modes_with_persisted_chat(self):
        chat = self.db.new_chat()
        original_calls = self.fake.calls
        result = self.rag.ask(chat["id"], "What is Python?", mode="auto")
        self.assertIn("Detailed general explanation", result["answer"])
        self.assertEqual(result["sources"], [])
        self.assertEqual(self.fake.calls, original_calls)
        self.assertEqual(self.rag.ask(chat["id"],"Explain my PDF",mode="auto")["sources"],[])
        self.assertIn("No study materials",self.db.messages(chat["id"])[-1]["content"])
        doc = self.rag.ingest("biology.pdf",pdf(["Photosynthesis uses sunlight."]),chat["id"])["document"]
        reopened=Database(self.settings)
        reopened.initialize()
        self.assertEqual([d["id"] for d in reopened.chat_documents(chat["id"])],[doc["id"]])
        rag=RAG(self.settings,reopened,self.fake)
        sourced=rag.ask(chat["id"],"Explain photosynthesis in detail",mode="auto")
        self.assertEqual(sourced["sources"][0]["document_id"],doc["id"])
        fresh=reopened.new_chat()
        self.assertEqual(reopened.chat_documents(fresh["id"]),[])
        count=self.fake.calls
        result=rag.ask(chat["id"],"What is sorting?",mode="general")
        self.assertEqual(result["sources"],[])
        self.assertEqual(self.fake.calls,count)
        self.assertTrue(self.fake.last_history)
        self.fake.invalid=True
        result=rag.ask(chat["id"],"Explain photosynthesis",mode="auto")
        self.assertNotIn("not verified against attached materials",result["answer"])
        self.assertIn("Detailed general explanation",result["answer"])
        self.assertEqual(result["sources"],[])
        strict=rag.ask(chat["id"],"Explain photosynthesis",mode="materials")
        self.assertEqual(strict["answer"],NO_EVIDENCE)
        reopened.detach_document(chat["id"],doc["id"])
        self.assertEqual(reopened.chat_documents(chat["id"]),[])

    def test_upload_is_atomic_if_chat_missing(self):
        import sqlite3
        with self.assertRaises(sqlite3.IntegrityError):
            self.rag.ingest("biology.pdf",pdf(["Photosynthesis uses sunlight."]),"missing-chat")
        self.assertEqual(self.db.documents(),[])

    def test_inline_video_fast_path(self):
        calls=[]
        def handler(request):
            calls.append(request.url.path)
            body=json.loads(request.content)
            self.assertEqual(body["contents"][0]["parts"][0]["inlineData"]["mimeType"],"video/mp4")
            self.assertIn("translate",body["contents"][0]["parts"][1]["text"])
            self.assertIn("English",body["contents"][0]["parts"][1]["text"])
            return httpx.Response(200,json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":json.dumps({"segments":[{"start":1,"end":2,"text":"Sorting."}]})}]}}]})
        provider=Gemini(self.settings,transport=httpx.MockTransport(handler))
        self.assertEqual(provider.transcribe_video(b"mock","video/mp4","video.mp4")[0]["text"],"Sorting.")
        self.assertEqual(len(calls),1)

    def test_inline_video_quota_does_not_retry_upload(self):
        calls=[]
        def handler(request):
            calls.append(request.url.path)
            return httpx.Response(429,json={"error":{"message":"quota"}})
        provider=Gemini(self.settings,transport=httpx.MockTransport(handler))
        with self.assertRaises(ProviderError):
            provider.transcribe_video(b"mock","video/mp4","video.mp4")
        self.assertEqual(len(calls),1)

    def test_deduplicated_text_vectors_keep_order(self):
        calls=[]
        def handler(request):
            body=json.loads(request.content)
            calls.append(len(body["requests"]))
            return httpx.Response(200,json={"embeddings":[{"values":[1,2,3,4]} for r in body["requests"]]})
        provider=Gemini(self.settings,transport=httpx.MockTransport(handler))
        result=provider.embed(["one","two","one"])
        self.assertEqual(calls,[2])
        self.assertEqual(len(result),3)
        self.assertTrue(np.array_equal(result[0],result[2]))

    def test_general_provider_protocol(self):
        def handler(request):
            body=json.loads(request.content)
            self.assertIn("Teach Buddy Chat",body["systemInstruction"]["parts"][0]["text"])
            self.assertIn("Always answer in clear English",body["systemInstruction"]["parts"][0]["text"])
            self.assertNotIn("evidence",json.loads(body["contents"][0]["parts"][0]["text"]))
            return httpx.Response(200,json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":"## Explanation\nPython is a programming language."}]}}]})
        provider=Gemini(self.settings,transport=httpx.MockTransport(handler))
        self.assertIn("Python",provider.general_answer("What is Python?",[]))

    def test_legacy_banner_removed_from_response_and_history(self):
        banner = "**General explanation — not verified against attached materials**"
        chat = self.db.new_chat()
        self.db.save_turn(chat["id"], "Old question", banner + "\n\n" + banner + "\n\nOld answer", [])
        self.fake.general_answer = lambda q,h: (self.assertNotIn(banner, h[-1]["text"]) or banner + "\n\nNew answer")
        response = self.rag.ask(chat["id"], "What is a module?", mode="general")
        self.assertEqual(response["answer"], "New answer")
        self.assertEqual(clean_answer(banner+"\n"+banner+"\nReal answer"), "Real answer")

    def test_video_summary_covers_final_segments_and_translated_sources(self):
        chat = self.db.new_chat()
        other = self.db.new_chat()
        self.fake.transcribe_video = lambda *args: [{"start": i*100, "end": i*100+30,
            "text": f"Segment {i}: स्ट्रिंग"} for i in range(12)]
        video = self.rag.ingest("lesson.mp4", b"video-one", chat["id"])["document"]
        self.rag.ingest("unrelated.pdf", pdf(["Photosynthesis uses sunlight."]), chat["id"])
        self.rag.ingest("private.mp4", b"video-two", other["id"])
        def answer(q,evidence,history):
            self.assertEqual(len(evidence),12)
            self.assertTrue(all(row["document_id"] == video["id"] for row in evidence))
            self.assertEqual(evidence[-1]["start"],1100)
            self.assertIn("chronological order",q)
            return {"supported": True, "answer": "The first and final concepts [1] [12].",
                    "citations": [1,12], "translations": [{"id":12,"text":"Segment 11: string"}, {"id":999,"text":"Invalid"}]}
        self.fake.answer = answer
        calls = self.fake.calls
        result = self.rag.ask(chat["id"],"summerise all video")
        self.assertEqual(self.fake.calls,calls)
        self.assertEqual(result["sources"][-1]["translated_text"],"Segment 11: string")
        self.assertIn("स्ट्रिंग",result["sources"][-1]["text"])
        self.assertEqual(result["sources"][-1]["start"],1100)

    def test_summary_coverage_limit_is_disclosed(self):
        chat=self.db.new_chat()
        self.fake.transcribe_video=lambda *args:[{"start":i*100,"end":i*100+20,"text":f"Segment {i}"} for i in range(125)]
        self.rag.ingest("long.mp4",b"long",chat["id"])
        result=self.rag.ask(chat["id"],"summarize the entire video")
        self.assertEqual(len(self.fake.last_evidence),120)
        self.assertIn("only the indexed segments",result["answer"])

    def test_incomplete_output_retries_and_complete_markdown(self):
        calls=[]
        def handler(request):
            body=json.loads(request.content)
            calls.append(body)
            content="### Short explanation\n```python\nprint('hello')" if len(calls)==1 else "### Explanation\n```python\nprint('hello')\n```"
            return httpx.Response(200,json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":content}]}}]})
        provider=Gemini(self.settings,transport=httpx.MockTransport(handler))
        answer=provider.general_answer("Explain",[])
        self.assertTrue(complete_answer(answer))
        self.assertEqual(len(calls),2)
        self.assertFalse(complete_answer("Strings can be created using `"))
        self.assertTrue(complete_answer("Use `str()` to convert a number."))

    def test_exact_page_intent_variants(self):
        for phrase in ("what topic in first page", "page 1", "page no. 1", "1st page", "page one"):
            self.assertEqual(page_reference(phrase), (1,))
        self.assertEqual(page_reference("second page"), (2,))
        self.assertEqual(page_reference("last page"), ("last",))
        self.assertEqual(page_reference("next page"), ("next",))
        self.assertEqual(page_reference("pages 2 to 4"), (2,3,4))
        self.assertEqual(page_reference("pages 1, 2 and 3"), (1,2,3))
        self.assertIsNone(page_reference("write a web page 1"))
        self.assertIsNone(page_reference("what is recursion?"))
        with self.assertRaises(InputError): page_reference("pages 1-100")

    def test_exact_first_page_bypasses_vector_search_and_old_wrong_answer(self):
        chat = self.db.new_chat()
        doc = self.rag.ingest("python book.pdf", pdf([
            "Introduction to Python and Programming",
            "Variables and Operators",
            "Recursion examples",
        ]), chat["id"])["document"]
        self.db.save_turn(chat["id"], "What is in page 1?", "Variables and Operators (incorrect old response)", [])
        calls = self.fake.calls
        def answer(question, evidence, history):
            self.assertEqual(history, [])
            self.assertIn("exact physical PDF page", question)
            self.assertEqual([r["page"] for r in evidence], [1])
            self.assertEqual(evidence[0]["document_id"], doc["id"])
            return {"supported": True, "answer": evidence[0]["text"] + " [1]", "citations": [1]}
        self.fake.answer = answer
        result = self.rag.ask(chat["id"], "what topic in first page")
        self.assertIn("Introduction to Python and Programming", result["answer"])
        self.assertNotIn("Variables", result["answer"])
        self.assertEqual(result["sources"][0]["page"], 1)
        self.assertEqual(self.fake.calls, calls)
        self.assertEqual(self.fake.general_calls, 0)
        simpler = self.rag.ask(chat["id"], "i cant understand")
        self.assertEqual(simpler["sources"][0]["page"], 1)
        self.assertEqual(self.fake.calls, calls)

    def test_page_not_found_does_not_guess_or_search_other_pages(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Intro", "", "Loops"]), chat["id"])
        calls = self.fake.calls
        missing = self.rag.ask(chat["id"], "what topic on page 10")
        self.assertIn("has 3 PDF pages", missing["answer"])
        self.assertFalse(missing["sources"])
        blank = self.rag.ask(chat["id"], "explain page 2")
        self.assertIn("No readable indexed text", blank["answer"])
        self.assertFalse(blank["sources"])
        self.assertEqual(self.fake.calls, calls)
        self.assertEqual(self.fake.general_calls, 0)
        self.assertIn("Switch Answer mode", self.rag.ask(chat["id"], "what topic in first page", mode="general")["answer"])

    def test_exact_pages_multi_document_and_relative_navigation(self):
        a, b = self.db.new_chat(), self.db.new_chat()
        python = self.rag.ingest("python book.pdf", pdf(["Python introduction", "Variables", "Loops"]), a["id"])["document"]
        other = self.rag.ingest("other book.pdf", pdf(["Another topic"]), a["id"])["document"]
        self.rag.ingest("private.pdf", pdf(["Private material"]), b["id"])
        self.assertIn("Which PDF", self.rag.ask(a["id"], "first page")["answer"])
        result = self.rag.ask(a["id"], "What is in the first page of python book.pdf?")
        self.assertEqual(result["sources"][0]["document_id"], python["id"])
        result = self.rag.ask(a["id"], "next page")
        self.assertEqual(result["sources"][0]["page"], 2)
        result = self.rag.ask(a["id"], "last page of python book.pdf")
        self.assertEqual(result["sources"][0]["page"], 3)
        result = self.rag.ask(a["id"], "page 1 of private.pdf")
        self.assertIn("isn't attached", result["answer"])
        self.assertFalse(result["sources"])

    def test_doc_summary_typo_identity_and_followup(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction","Variables","Recursion"]), chat["id"])
        calls = self.fake.calls
        result = self.rag.ask(chat["id"], "what is your name")
        self.assertEqual(result["answer"], "My name is **Teach Buddy Chat**.")
        self.assertEqual(result["sources"], [])
        self.assertEqual(self.fake.calls, calls)
        self.rag.ask(chat["id"], "make sumari pdf")
        self.assertEqual([r["page"] for r in self.fake.last_evidence], [1,2,3])
        self.rag.ask(chat["id"], "give me summary of provided doc")
        self.assertEqual([r["page"] for r in self.fake.last_evidence], [1,2,3])
        self.assertEqual(self.fake.calls, calls)

    def test_summary_sections_are_rendered_with_citations_by_backend(self):
        chat = self.db.new_chat()
        pages = [f"Python lesson {n} with key study concepts." for n in range(1,82)]
        self.rag.ingest("python book.pdf", pdf(pages), chat["id"])
        requests = []
        def handler(request):
            body = json.loads(request.content)
            requests.append(body)
            payload = json.loads(body["contents"][0]["parts"][0]["text"])
            self.assertEqual(len(payload["evidence"]), 81)
            self.assertEqual(payload["evidence"][0]["page"], 1)
            self.assertEqual(payload["evidence"][-1]["page"], 81)
            self.assertNotIn("conversation", payload)
            self.assertIn("sections", body["generationConfig"]["responseSchema"]["properties"])
            data = {"sections": [
                {"heading": "Early lessons", "text": "Foundations and core study concepts.", "source_ids": [1]},
                {"heading": "Later lessons", "text": "Later Python concepts.", "source_ids": [40,81]},
            ], "translations": []}
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                "content": {"parts": [{"text": json.dumps(data)}]}}]})
        rag = RAG(self.settings, self.db, Gemini(self.settings, transport=httpx.MockTransport(handler)))
        result = rag.ask(chat["id"], "Summarize the provided document")
        self.assertEqual([row["page"] for row in result["sources"]], [1,40,81])
        self.assertIn("Later Python concepts", result["answer"])
        self.assertIn("[40] [81]", result["answer"])
        self.assertEqual(len(requests), 1)
        self.assertEqual(self.db.messages(chat["id"])[-1]["content"], result["answer"])

    def test_summary_retries_invalid_reference_then_succeeds(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction", "Variables", "Recursion"]), chat["id"])
        calls = []
        def handler(request):
            calls.append(json.loads(request.content))
            data = {"sections": [{"heading": "Summary", "text": "Introduction to Python",
                                   "source_ids": [999] if len(calls) == 1 else [1]}], "translations": []}
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                "content": {"parts": [{"text": json.dumps(data)}]}}]})
        result = RAG(self.settings, self.db, Gemini(self.settings, transport=httpx.MockTransport(handler))).ask(
            chat["id"], "Summarize the provided document")
        self.assertEqual(len(calls),2)
        self.assertEqual(result["sources"][0]["page"],1)
        self.assertIn("Introduction to Python",result["answer"])
        self.assertNotIn("[999]",result["answer"])

    def test_summary_invalid_output_has_grounded_extractive_overview(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction to Python", "Variables and operators", "Recursion"]), chat["id"])
        self.fake.invalid = True
        result = self.rag.ask(chat["id"], "Summarize the provided document")
        self.assertNotIn(NO_EVIDENCE, result["answer"])
        self.assertIn("AI could not complete a verified summary",result["answer"])
        self.assertIn("Introduction to Python",result["answer"])
        self.assertIn("Recursion",result["answer"])
        self.assertNotIn("[999]",result["answer"])
        self.assertEqual([r["page"] for r in result["sources"]], [1,2,3])
        self.assertEqual(self.fake.general_calls,0)

    def test_summary_empty_provider_sections_use_excerpts_after_retry(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction", "Variables", "Recursion"]), chat["id"])
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP",
                "content": {"parts": [{"text": json.dumps({"sections": [], "translations": []})}]}}]})
        result = RAG(self.settings, self.db, Gemini(self.settings, transport=httpx.MockTransport(handler))).ask(
            chat["id"], "Summarize the provided document")
        self.assertEqual(len(calls),2)
        self.assertIn("source-based overview",result["answer"])
        self.assertEqual([r["page"] for r in result["sources"]], [1,2,3])

    def test_summary_provider_quota_is_not_disguised_as_missing_document(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction"]), chat["id"])
        calls = []
        def handler(request):
            calls.append(request)
            return httpx.Response(429, json={"error": {"message": "quota"}})
        rag = RAG(self.settings, self.db, Gemini(self.settings, transport=httpx.MockTransport(handler)))
        with self.assertRaisesRegex(ProviderError, "usage limit"):
            rag.ask(chat["id"], "Summarize the provided document")
        self.assertEqual(len(calls), 1)
        self.assertEqual(self.db.messages(chat["id"]), [])

    def test_summary_only_requested_material_and_no_matching_type(self):
        chat, unrelated = self.db.new_chat(), self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction"]), chat["id"])
        self.rag.ingest("another.pdf", pdf(["Private content"]), unrelated["id"])
        result = self.rag.ask(chat["id"], "summarize the video")
        self.assertIn("No attached materials match", result["answer"])
        self.assertFalse(result["sources"])
        result = self.rag.ask(chat["id"], "summarize it")
        self.assertEqual([r["name"] for r in result["sources"]], ["python book.pdf"])

    def test_page_answer_invalid_citations_preserves_verified_page_reference(self):
        chat = self.db.new_chat()
        self.rag.ingest("python book.pdf", pdf(["Introduction", "Variables"]), chat["id"])
        self.fake.invalid=True
        res=self.rag.ask(chat["id"], "what topic in first page")
        self.assertIn("couldn't produce a verified explanation", res["answer"])
        self.assertIn("page 1", res["answer"])
        self.assertEqual(res["sources"][0]["page"],1)
        self.assertEqual(self.fake.general_calls,0)

    def test_gemini_http_protocol(self):
        calls = []
        def handler(request):
            calls.append(request)
            self.assertEqual(request.headers["x-goog-api-key"], "test")
            self.assertNotIn("test", str(request.url))
            body = json.loads(request.content)
            if request.url.path.endswith(":batchEmbedContents"):
                self.assertEqual(body["requests"][0]["taskType"], "RETRIEVAL_QUERY")
                self.assertEqual(body["requests"][0]["outputDimensionality"], 4)
                return httpx.Response(200, json={"embeddings": [{"values": [1, 2, 3, 4]}]})
            self.assertIn("systemInstruction", body)
            return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [
                {"text": json.dumps({"supported": True, "answer": "Grounded answer [1]", "citations": [1]})}
            ]}}]})
        provider = Gemini(self.settings, transport=httpx.MockTransport(handler))
        self.assertAlmostEqual(float(np.linalg.norm(provider.embed(["question"], query=True)[0])), 1.0, places=6)
        self.assertEqual(provider.answer("Q", [{"id": 1, "text": "A"}], [])["citations"], [1])
        self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
