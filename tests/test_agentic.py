import json
import tempfile
import unittest
from pathlib import Path

import httpx
import numpy as np
from fastapi.testclient import TestClient
from teach_buddy.agentic import MAX_QUERIES, MAX_ROUNDS, UNVERIFIED, queries_from
from teach_buddy.config import Settings
from teach_buddy.gemini import AgentFormatError, Gemini, ProviderError
from teach_buddy.main import create_app
from teach_buddy.rag import RAG


def row(identifier, document_id, text, page=1):
    return {"id": identifier, "document_id": document_id, "name": "untrusted database label",
            "kind": "pdf", "page": page, "text": text, "video_number": None, "title": None,
            "start": None, "end": None}


def answer(ids=(1,), text="A supported explanation [1]"):
    return {"action": "answer", "queries": [], "answer": text, "citations": list(ids), "translations": []}


def search(*queries):
    return {"action": "search", "queries": list(queries), "answer": "", "citations": [], "translations": []}


class ScriptedDB:
    def __init__(self):
        self.docs = [{"id": "source-a", "name": "Systems.pdf", "kind": "pdf", "pages": 10},
                     {"id": "source-b", "name": "Networks.pdf", "kind": "pdf", "pages": 10}]
        self.search_calls, self.saved = [], []
        self.history = []

    def chat_exists(self, chat_id):
        return chat_id == "chat"

    def recent_messages(self, chat_id):
        return self.history

    def chat_documents(self, chat_id):
        return self.docs

    def retrieve(self, question, vector, document_ids, *, deadline=None):
        self.search_calls.append((question, tuple(document_ids), deadline))
        results = [row(1, "source-a", "A queue is a FIFO structure."), row(99, "other-user", "PRIVATE_OTHER_ACCOUNT")]
        if "reliability" in question.lower():
            results.append(row(2, "source-b", "Acknowledgments improve reliable delivery.", 3))
        return results

    def save_turn(self, chat_id, question, text, sources):
        self.saved.append((chat_id, question, text, sources))

    def ordered_chunks(self, document_ids, limit, pages=None):
        return [row(3, document_ids[0], "Physical page contains a queue.", pages[0] if pages else 1)]


class ScriptedAgent:
    def __init__(self, plan=None, decisions=(), checks=()):
        self.plan = plan if plan is not None else {"action": "search", "source_required": True, "queries": ["queues"]}
        self.decisions, self.checks = iter(decisions), iter(checks)
        self.events = []
        self.batches = []
        self.general_calls = 0

    def agent_plan(self, question, history, materials, allow_general, *, deadline):
        self.events.append(("plan", allow_general))
        if isinstance(self.plan, Exception):
            raise self.plan
        return self.plan

    def embed(self, texts, *, query=False, deadline=None):
        self.batches.append(texts)
        assert query and deadline
        return [np.ones(4) for _ in texts]

    def agent_review(self, question, history, evidence, searched, allow_search, allow_general, feedback, *, deadline):
        self.events.append(("review", evidence, searched, allow_search, allow_general, feedback))
        decision = next(self.decisions)
        if callable(decision):
            return decision(evidence)
        if isinstance(decision, Exception):
            raise decision
        return decision

    def agent_verify(self, question, draft, evidence, searched, allow_search, *, deadline):
        self.events.append(("verify", draft, evidence, allow_search))
        return next(self.checks)

    def general_answer(self, question, history, *, deadline=None):
        self.general_calls += 1
        return "A general explanation."

    def answer(self, question, evidence, history):
        self.events.append(("exact", evidence))
        return {"supported": True, "answer": "Physical page contains a queue. [1]", "citations": [1]}

    def summarize(self, question, evidence):
        self.events.append(("summary", evidence))
        return {"supported": True, "answer": "Summary from the material [1]", "citations": [1]}


ACCEPT = {"action": "accept", "queries": [], "feedback": ""}


class AgenticTests(unittest.TestCase):
    def run_agent(self, provider, question="Explain queues and reliable transmission from my notes", mode="auto", ids=None):
        db = ScriptedDB()
        result = RAG(Settings(dimensions=4), db, provider).ask("chat", question, ids, mode)
        self.assertEqual(len(db.saved), 1)
        self.assertEqual(db.saved[0][2], result["answer"])
        return result, db

    def test_model_decomposes_and_requests_a_second_search_then_verifies(self):
        provider = ScriptedAgent(plan={"action": "search", "source_required": True,
            "queries": ["queues", "network transport"]},
            decisions=[search("delivery reliability"), lambda e: answer((1, 2), "Queue FIFO [1]; reliable delivery uses acknowledgments [2].")],
            checks=[ACCEPT])
        result, db = self.run_agent(provider)
        self.assertEqual(result["processing"]["search_rounds"], 2)
        self.assertEqual(result["processing"]["search_queries"], 4)
        self.assertEqual(result["processing"]["verification"], "model_checked")
        self.assertEqual(len(provider.batches), 2)
        self.assertIn("delivery reliability", provider.batches[1])
        self.assertEqual({x["document_id"] for x in result["sources"]}, {"source-a", "source-b"})
        self.assertNotIn("PRIVATE_OTHER_ACCOUNT", str(provider.events))
        self.assertTrue(all(scopes == ("source-a", "source-b") for _, scopes, _ in db.search_calls))

    def test_verifier_can_request_new_evidence(self):
        provider = ScriptedAgent(decisions=[answer(), answer((1, 2), "FIFO [1]. Acknowledgments [2].")],
            checks=[{"action": "search", "queries": ["reliability"], "feedback": "Cover reliable transmission."}, ACCEPT])
        result, _ = self.run_agent(provider)
        self.assertEqual(result["processing"]["search_rounds"], 2)
        self.assertEqual(result["processing"]["verification"], "model_checked")
        self.assertIn("reliability", provider.batches[-1])
        self.assertIn("Cover reliable", provider.events[-2][-1])

    def test_invalid_source_ids_force_revision_without_saving_draft(self):
        provider = ScriptedAgent(decisions=[answer((999,), "Fabrication [999]"), answer()], checks=[ACCEPT])
        result, db = self.run_agent(provider)
        self.assertEqual(result["processing"]["review_passes"], 2)
        self.assertEqual(result["processing"]["search_rounds"], 1)
        self.assertNotIn("999", str(db.saved))
        self.assertEqual(len([e for e in provider.events if e[0] == "verify"]), 1)

    def test_rejected_claims_are_not_returned_for_strict_source_requests(self):
        provider = ScriptedAgent(decisions=[answer(), {"action": "general"}],
            checks=[{"action": "revise", "queries": [], "feedback": "Unsupported claim."}])
        result, _ = self.run_agent(provider, "Explain queues from my notes", mode="materials")
        self.assertNotIn("A supported explanation", result["answer"])
        self.assertEqual(result["processing"]["outcome"], "source_excerpts")
        self.assertEqual(result["sources"][0]["document_id"], "source-a")
        self.assertEqual(provider.general_calls, 0)

    def test_strict_mode_ignores_planner_attempt_to_choose_general_or_other_tools(self):
        provider = ScriptedAgent(plan={"action": "general", "source_required": False, "queries": ["queue"], "document_ids": ["other-user"]},
                                 decisions=[answer()], checks=[ACCEPT])
        result, db = self.run_agent(provider, "Explain queues", "materials", ["source-a"])
        self.assertEqual(provider.general_calls, 0)
        self.assertEqual(result["sources"][0]["name"], "Systems.pdf")
        self.assertTrue(all(scope == ("source-a",) for _, scope, _ in db.search_calls))

    def test_implicit_source_intent_tightens_auto_mode_and_does_not_guess(self):
        provider = ScriptedAgent(plan={"action": "general", "source_required": True, "queries": ["lecture chapter"]},
            decisions=[{"action": "general"}, {"action": "insufficient"}])
        result, _ = self.run_agent(provider, "What did chapter three cover?")
        self.assertEqual(provider.general_calls, 0)
        self.assertEqual(result["sources"], [])

    def test_clear_general_intent_needs_no_embeddings(self):
        provider = ScriptedAgent(plan={"action": "general", "source_required": False, "queries": []})
        result, db = self.run_agent(provider, "What is the weather concept?")
        self.assertEqual(result["processing"]["outcome"], "general")
        self.assertEqual(provider.general_calls, 1)
        self.assertFalse(provider.batches)
        self.assertFalse(db.search_calls)

    def test_duplicate_and_malicious_unbounded_search_requests_are_bounded(self):
        provider = ScriptedAgent(plan={"action": "search", "source_required": True,
            "queries": ["one", "two", "three", "four", "five"]},
            decisions=[search("ONE", "two", "new search", "other search", "another"), search("unbounded search")])
        result, _ = self.run_agent(provider)
        self.assertEqual(result["processing"]["search_rounds"], MAX_ROUNDS)
        self.assertLessEqual(result["processing"]["search_queries"], MAX_QUERIES)
        self.assertTrue(all(source["document_id"] in ("source-a", "source-b") for source in result["sources"]))
        self.assertNotIn("PRIVATE_OTHER_ACCOUNT", str(result))
        self.assertEqual(queries_from([" a " * 999, 1, {}, "ok"], limit=2)[1], "ok")
        self.assertLessEqual(len(queries_from(["a"*999])[0]), 600)

    def test_malformed_planner_recovers_with_original_query_without_general_fallback(self):
        provider = ScriptedAgent(plan=AgentFormatError("invalid"), decisions=[answer()], checks=[ACCEPT])
        result, _ = self.run_agent(provider, "Explain queues")
        self.assertEqual(provider.batches[0], ["Explain queues"])
        self.assertEqual(result["processing"]["verification"], "model_checked")

    def test_quota_error_is_not_disguised_as_missing_material_and_turn_not_saved(self):
        provider = ScriptedAgent(plan=ProviderError("Quota", 429))
        db = ScriptedDB()
        with self.assertRaises(ProviderError) as caught:
            RAG(Settings(dimensions=4), db, provider).ask("chat", "Explain queues")
        self.assertEqual(caught.exception.status, 429)
        self.assertFalse(db.saved)

    def test_exact_page_and_whole_summary_keep_their_safe_fast_paths(self):
        provider = ScriptedAgent()
        db = ScriptedDB()
        rag = RAG(Settings(dimensions=4), db, provider)
        p = rag.ask("chat", "What is on the first page of Systems.pdf?")
        self.assertEqual(p["sources"][0]["page"], 1)
        self.assertEqual(provider.events[0][0], "exact")
        q = rag.ask("chat", "Summarize the provided PDF", ["source-a"])
        self.assertTrue(q["sources"])
        self.assertEqual(provider.events[-1][0], "summary")
        self.assertFalse(provider.batches)

    def test_misspelled_video_topic_overview_uses_ordered_chunks(self):
        db = ScriptedDB()
        db.docs = [{"id": "source-a", "name": "Operations on Tuples in Python.mp4", "kind": "video"}]
        db.ordered_chunks = lambda ids, limit, pages=None: [
            {**row(1, ids[0], "Tuples are immutable.", None), "start": 0, "end": 15},
            {**row(2, ids[0], "Tuples support count and index.", None), "start": 15, "end": 30},
        ]
        provider = ScriptedAgent()
        result = RAG(Settings(dimensions=4), db, provider).ask("chat", "what topic coverd here'")
        self.assertEqual(provider.events[0][0], "summary")
        self.assertEqual([x["start"] for x in provider.events[0][1]], [0, 15])
        self.assertEqual(result["sources"][0]["kind"], "video")
        self.assertFalse(provider.batches)

    def test_misspelled_concept_retrieves_corrected_query_and_recovers(self):
        db = ScriptedDB()
        db.docs = [{"id": "source-a", "name": "Operations on Tuples in Python.mp4", "kind": "video"}]
        db.retrieve = lambda *args, **kwargs: [
            {**row(1, "source-a", "Tuples are immutable sequences.", None), "start": 2, "end": 12}]
        provider = ScriptedAgent(decisions=[answer((999,), "Invalid draft [999]"), {"action": "insufficient"}])
        provider.general_answer = lambda question, history, **kwargs: (
            "A tuple is an immutable sequence." if "tuples" in question else "Spelling was not repaired.")
        result = RAG(Settings(dimensions=4), db, provider).ask("chat", "what is tupples")
        self.assertIn("what is tuples", provider.batches[0])
        self.assertIn("A tuple is an immutable sequence.", result["answer"])
        self.assertNotIn("Invalid draft", result["answer"])
        self.assertEqual(result["sources"], [])
        self.assertEqual(result["processing"]["outcome"], "general_fallback")

    def test_tuple_code_indexes_are_not_citations(self):
        provider = ScriptedAgent(decisions=[answer((1,), "Use `items[0]` to access the first element [1].\n\n```python\nprint(items[0])\n```")],
                                 checks=[ACCEPT])
        result, _ = self.run_agent(provider, "Explain indexing from my notes")
        self.assertEqual(result["processing"]["verification"], "model_checked")
        self.assertEqual(len(result["sources"]), 1)
        self.assertIn("items[0]", result["answer"])

    def test_materials_only_does_not_fall_back_to_general_for_misspelling(self):
        provider = ScriptedAgent(decisions=[{"action": "insufficient"}, {"action": "insufficient"}])
        db = ScriptedDB()
        db.docs = [{"id": "source-a", "name": "Operations on Tuples in Python.mp4", "kind": "video"}]
        db.retrieve = lambda *args, **kwargs: [
            {**row(1, "source-a", "A tuple is immutable.", None), "start": 2, "end": 12}]
        result = RAG(Settings(dimensions=4), db, provider).ask("chat", "what is tupples", mode="materials")
        self.assertEqual(provider.general_calls, 0)
        self.assertEqual(result["processing"]["outcome"], "source_excerpts")
        self.assertEqual(result["sources"][0]["start"], 2)

    def test_general_fallback_does_not_override_implicit_source_question(self):
        provider = ScriptedAgent(decisions=[{"action": "insufficient"}, {"action": "insufficient"}])
        result, _ = self.run_agent(provider, "What is the topic in chapter three?")
        self.assertEqual(provider.general_calls, 0)
        self.assertNotEqual(result["processing"]["outcome"], "general_fallback")

    def test_real_gemini_rest_protocol_through_fastapi_with_synthetic_material(self):
        calls = []
        def handler(request):
            body = json.loads(request.content)
            self.assertEqual(request.headers["x-goog-api-key"], "synthetic-test-key")
            if request.url.path.endswith(":batchEmbedContents"):
                calls.append(("embed", len(body["requests"])))
                return httpx.Response(200, json={"embeddings": [{"values":[1,2,3,4]} for _ in body["requests"]]})
            fields = body["generationConfig"]["responseSchema"]["properties"]
            payload = json.loads(body["contents"][0]["parts"][0]["text"])
            if "source_required" in fields:
                calls.append(("plan", payload))
                output = {"action":"search","source_required":True,"queries":["FIFO queue"]}
            elif "answer" in fields:
                calls.append(("review", payload))
                self.assertTrue(payload["evidence"])
                if payload["allow_search"]:
                    output = search("queue order")
                else:
                    output = answer((1,), "A queue follows FIFO order [1].")
            else:
                calls.append(("verify", payload))
                self.assertIn("FIFO", payload["evidence"][0]["text"])
                output = ACCEPT
            return httpx.Response(200, json={"candidates":[{"finishReason":"STOP","content":{"parts":[{"text":json.dumps(output)}]}}]})
        with tempfile.TemporaryDirectory() as folder:
            settings = Settings(api_key="synthetic-test-key", dimensions=4, database=Path(folder)/"test.sqlite3")
            provider = Gemini(settings, transport=httpx.MockTransport(handler))
            with TestClient(create_app(settings, provider=provider)) as client:
                health = client.get("/api/health").json()
                self.assertEqual(health["rag_strategy"], "agentic-hybrid")
                chat = client.post("/api/chats").json()["id"]
                data = json.dumps({"chunks":[{"number":"1","title":"Data Structures","start":0,"end":10,
                                             "text":"A queue follows FIFO order."}]}).encode()
                r = client.post("/api/documents", params={"chat_id":chat}, files={"files":("synthetic.json",data,"application/json")})
                self.assertEqual(r.status_code, 200, r.text)
                result = client.post("/api/chat", json={"chat_id":chat,"question":"Explain queues from the attached study materials"}).json()
                self.assertEqual(result["processing"]["verification"],"model_checked",result)
                self.assertEqual(result["processing"]["search_rounds"],2)
                self.assertIn("FIFO", result["answer"])
                self.assertEqual(len(client.get(f"/api/chats/{chat}/messages").json()),2)
                self.assertEqual([c[0] for c in calls],["embed","plan","embed","review","embed","review","verify"])


if __name__ == "__main__":
    unittest.main()
