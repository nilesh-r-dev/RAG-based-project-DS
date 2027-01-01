import unittest
from uuid import uuid4
import httpx
import numpy as np
from fastapi.testclient import TestClient
from teach_buddy.config import Settings
from teach_buddy.main import create_app
from teach_buddy.supabase_store import SupabaseStore

class CloudApiTests(unittest.TestCase):
    def setUp(self):
        self.uid = str(uuid4())
        self.settings = Settings(mode="supabase", supabase_url="https://test.supabase.co",
            supabase_key="sb_publishable_mock", frontend_origins=("https://teach-buddy.example",))
        self.requests = []
        def handle(request):
            self.requests.append(request)
            assert request.headers["apikey"]=="sb_publishable_mock"
            if request.url.path=="/auth/v1/user":
                if request.headers["Authorization"]!="Bearer user-token":
                    return httpx.Response(401)
                return httpx.Response(200,json={"id":self.uid})
            assert request.headers["Authorization"]=="Bearer user-token"
            if request.url.path=="/rest/v1/rpc/tb_retrieve":
                import json
                data=json.loads(request.content)
                assert len(data["p_query_embedding"])==768
                return httpx.Response(200,json=[])
            assert request.url.params["user_id"]=="eq."+self.uid
            return httpx.Response(200,json=[])
        self.transport=httpx.MockTransport(handle)
    def test_api_authentication_and_owner_filter(self):
        with TestClient(create_app(self.settings,cloud_transport=self.transport)) as client:
            self.assertTrue(client.get("/api/health").json()["auth_required"])
            self.assertEqual(client.get("/api/documents").status_code,401)
            self.assertEqual(client.get("/api/documents",headers={"Authorization":"Bearer invalid"}).status_code,401)
            self.assertEqual(client.get("/api/documents",headers={"Authorization":"Bearer user-token"}).json(),[])
            self.assertEqual(client.get("/api/chats",headers={"Authorization":"Bearer user-token"}).json(),[])
    def test_retrieve_and_cors(self):
        with httpx.Client(transport=self.transport) as client:
            store=SupabaseStore(self.settings,client,"user-token",self.uid)
            self.assertEqual(store.retrieve("explain neural networks",np.ones(768)),[])
        with TestClient(create_app(self.settings,cloud_transport=self.transport)) as client:
            headers={"Origin":"https://teach-buddy.example","Access-Control-Request-Method":"GET","Access-Control-Request-Headers":"authorization"}
            self.assertEqual(client.options("/api/documents",headers=headers).headers["access-control-allow-origin"], headers["Origin"])
            headers["Origin"]="https://untrusted.example"
            self.assertNotIn("access-control-allow-origin",client.options("/api/documents",headers=headers).headers)


    def test_private_api_is_not_cacheable_and_rejects_anonymous_requests(self):
        with TestClient(create_app(self.settings,cloud_transport=self.transport)) as client:
            for path in ("/api/chats", "/api/documents", "/api/analytics", "/api/chats/" + str(uuid4()) + "/messages"):
                result = client.get(path)
                self.assertEqual(result.status_code, 401)
                self.assertIn("no-store", result.headers["Cache-Control"])
                self.assertIn("Authorization", result.headers["Vary"])
            self.assertEqual(len(self.requests), 0)
            result = client.get("/api/chats", headers={"Authorization":"Bearer user-token"})
            self.assertEqual(result.status_code, 200)
            self.assertIn("private", result.headers["Cache-Control"])
            self.assertIn("no-store", result.headers["Cache-Control"])

    def test_owner_scoped_attachment_reload_and_atomic_ingestion(self):
        from teach_buddy.ingest import Chunk
        import json
        doc,chat=str(uuid4()),str(uuid4())
        def handler(request):
            assert request.headers["Authorization"]=="Bearer user-token"
            if request.url.path.endswith("/tb_chat_documents"):
                self.assertEqual(request.url.params["chat_id"],"eq."+chat)
                self.assertEqual(request.url.params["user_id"],"eq."+self.uid)
                return httpx.Response(200,json=[{"document_id":doc}])
            if request.url.path.endswith("/tb_documents"):
                self.assertEqual(request.url.params["id"],"in.("+doc+")")
                self.assertEqual(request.url.params["user_id"],"eq."+self.uid)
                return httpx.Response(200,json=[{"id":doc,"name":"notes.pdf"}])
            self.assertTrue(request.url.path.endswith("/rpc/tb_ingest_chat_document"))
            data=json.loads(request.content)
            self.assertEqual(data["p_chat_id"],chat)
            self.assertEqual(len(data["p_chunks"][0]["embedding"]),768)
            return httpx.Response(200,json={"document":{"id":doc},"duplicate":False})
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            store=SupabaseStore(self.settings,client,"user-token",self.uid)
            self.assertEqual(store.chat_documents(chat)[0]["id"],doc)
            saved,duplicate=store.add_document("notes.pdf","pdf","0"*64,100,1,[],[Chunk("test",page=1)],[np.ones(768)],chat_id=chat)
            self.assertEqual(saved["id"],doc)
            self.assertFalse(duplicate)

    def test_ordered_summary_chunks_use_owner_and_document_filters(self):
        doc=str(uuid4())
        def handler(request):
            self.assertEqual(request.url.path,"/rest/v1/tb_chunks")
            self.assertEqual(request.url.params["user_id"],"eq."+self.uid)
            self.assertEqual(request.url.params["document_id"],"in.("+doc+")")
            self.assertEqual(request.url.params["order"],"document_id,position")
            self.assertNotIn("embedding",request.url.params["select"])
            return httpx.Response(200,json=[{"document_id":doc,"position":0,"text":"First"}])
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            self.assertEqual(SupabaseStore(self.settings,client,"user-token",self.uid).ordered_chunks([doc])[0]["text"],"First")

    def test_exact_pdf_page_filter_is_owner_scoped(self):
        doc=str(uuid4())
        def handler(request):
            self.assertEqual(request.url.path,"/rest/v1/tb_chunks")
            self.assertEqual(request.url.params["user_id"],"eq."+self.uid)
            self.assertEqual(request.url.params["document_id"],"in.("+doc+")")
            self.assertEqual(request.url.params["page"],"in.(1,3)")
            self.assertEqual(request.url.params["order"],"document_id,position")
            self.assertNotIn("embedding",request.url.params["select"])
            return httpx.Response(200,json=[{"document_id":doc,"position":0,"page":1,"text":"Introduction"}])
        with httpx.Client(transport=httpx.MockTransport(handler)) as client:
            store=SupabaseStore(self.settings,client,"user-token",self.uid)
            self.assertEqual(store.ordered_chunks([doc],pages=[1,3])[0]["page"],1)
