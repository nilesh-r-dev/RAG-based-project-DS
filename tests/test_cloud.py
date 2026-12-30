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
