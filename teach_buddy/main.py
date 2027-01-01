from collections import defaultdict, deque
from contextlib import asynccontextmanager
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .config import Settings
from .database import Database
from .gemini import Gemini, ProviderError
from .ingest import InputError
from .rag import RAG
from .whisper_video import capabilities as speech_capabilities
from .agentic import supports_agent, MAX_ROUNDS, MAX_QUERIES
from .supabase_store import CloudError, SupabaseStore, verify_user

STATIC = Path(__file__).resolve().parent / "static"


class AskRequest(BaseModel):
    chat_id: str
    question: str = Field(min_length=1, max_length=4000)
    document_ids: list[str] | None = Field(default=None, max_length=500)
    mode: Literal["auto", "materials", "general"] = "auto"


class RenameRequest(BaseModel):
    title: str = Field(min_length=1, max_length=100)


class LocalRateLimiter:
    """Per-user, per-process provider abuse guard. Use a shared limiter when scaling replicas."""
    def __init__(self):
        self.lock = Lock()
        self.entries = defaultdict(deque)

    def check(self, user_id, action, max_calls, window):
        now = monotonic()
        with self.lock:
            # Bound stale memory even for many distinct users.
            for key, history in list(self.entries.items()):
                while history and now - history[0] > 900:
                    history.popleft()
                if not history:
                    del self.entries[key]
            items = self.entries[(user_id, action)]
            while items and now - items[0] > window:
                items.popleft()
            if len(items) >= max_calls:
                raise HTTPException(429, "Too many requests. Please wait before trying again.")
            items.append(now)


def create_app(settings=None, provider=None, *, cloud_transport=None):
    settings = settings or Settings.from_env()
    cloud = settings.mode == "supabase"
    database = None if cloud else Database(settings)
    provider = provider or Gemini(settings)
    client = httpx.Client(timeout=httpx.Timeout(65, connect=10), transport=cloud_transport) if cloud else None
    bearer = HTTPBearer(auto_error=False)
    limiter = LocalRateLimiter()

    @asynccontextmanager
    async def lifespan(app):
        if database:
            database.initialize()
        try:
            yield
        finally:
            if client:
                client.close()

    app = FastAPI(title="Teach Buddy Chat", version="6.1.1", lifespan=lifespan)
    if settings.frontend_origins:
        app.add_middleware(CORSMiddleware, allow_origins=list(settings.frontend_origins),
                           allow_credentials=False, allow_methods=["GET","POST","PATCH","DELETE","OPTIONS"],
                           allow_headers=["Authorization","Content-Type"])

    @app.middleware("http")
    async def bound_request(request: Request, call_next):
        length = request.headers.get("content-length")
        if request.url.path == "/api/documents" and request.method == "POST" and length:
            try:
                if int(length) > settings.max_request_bytes:
                    return JSONResponse(status_code=413, content={"detail":"Total request exceeds 40 MB of study files."})
            except ValueError:
                return JSONResponse(status_code=400,content={"detail":"Invalid Content-Length."})
        response = await call_next(request)
        if request.url.path.startswith("/api/") and request.url.path != "/api/health":
            # Private responses must not be reused from browser/CDN caches,
            # including when the same browser later signs in as another user.
            response.headers["Cache-Control"] = "private, no-store, max-age=0"
            response.headers["Pragma"] = "no-cache"
            response.headers.add_vary_header("Authorization")
        return response

    def get_database(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if not cloud:
            return database
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(401, "Sign in to access Teach Buddy.", headers={"WWW-Authenticate": "Bearer"})
        token = credentials.credentials
        user_id = verify_user(settings, client, token)
        return SupabaseStore(settings, client, token, user_id)

    def bound_rate(db, action, calls, seconds):
        if cloud:
            limiter.check(db.user_id, action, calls, seconds)

    @app.exception_handler(InputError)
    async def invalid_input(request, exc):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    @app.exception_handler(ProviderError)
    async def provider_failure(request, exc):
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(CloudError)
    async def cloud_failure(request, exc):
        return JSONResponse(status_code=exc.status, content={"detail": str(exc)})

    @app.get("/api/health")
    def health():
        return {"status": "ok", "version": app.version, "ai_ready": bool(settings.api_key), "gemini_configured": bool(settings.api_key), "model": settings.model,
                "embedding_model": settings.embedding_model, "database": "Supabase PostgreSQL" if cloud else "SQLite",
                "auth_required": cloud,
                "rag_strategy": "agentic-hybrid" if settings.agentic_enabled and supports_agent(provider) else "hybrid",
                "agentic_max_search_rounds": MAX_ROUNDS, "agentic_max_queries": MAX_QUERIES,
                "video_transcription": {"visual": True, **speech_capabilities()}}

    @app.get("/api/documents")
    def get_documents(db=Depends(get_database)):
        return db.documents()

    @app.post("/api/documents")
    async def upload(files: list[UploadFile] = File(...), chat_id: str | None = None,
                     video_mode: Literal["visual", "speech"] = "visual", db=Depends(get_database)):
        try:
            if cloud and not chat_id:
                raise HTTPException(400, "Choose a chat before uploading.")
            if chat_id and not db.chat_exists(chat_id):
                raise HTTPException(404, "Chat not found.")
            bound_rate(db, "upload", 5, 900)
            if not 1 <= len(files) <= settings.max_files:
                raise HTTPException(400, f"Select 1–{settings.max_files} files at a time.")
            if video_mode == "speech" and len(files) != 1:
                raise HTTPException(400, "Choose one video at a time for speech transcription.")
            # Starlette spools large multipart files to temporary storage.
            sizes = [file.size for file in files]
            if any(size is None for size in sizes) or sum(size or 0 for size in sizes) > 40*1024*1024:
                raise HTTPException(413, "Total upload must not exceed 40 MB.")
            rag = RAG(settings, db, provider)
            results = []
            for file in files:
                try:
                    data = await file.read(settings.max_file_bytes + 1)
                    result = await run_in_threadpool(rag.ingest, file.filename or "", data, chat_id, video_mode)
                    results.append({"filename": file.filename, "status": "duplicate" if result["duplicate"] else "indexed", **result})
                except (InputError, ProviderError) as exc:
                    results.append({"filename": file.filename, "status": "error", "error": str(exc)})
            return {"results": results}
        finally:
            for file in files:
                await file.close()

    @app.delete("/api/documents/{document_id}")
    def delete_document(document_id: str, db=Depends(get_database)):
        if not db.delete_document(document_id):
            raise HTTPException(404, "Document not found.")
        return {"deleted": True}

    @app.get("/api/chats")
    def chats(db=Depends(get_database)):
        return db.chats()

    @app.post("/api/chats", status_code=201)
    def new_chat(db=Depends(get_database)):
        return db.new_chat()

    @app.get("/api/chats/{chat_id}/documents")
    def chat_documents(chat_id: str, db=Depends(get_database)):
        if not db.chat_exists(chat_id):
            raise HTTPException(404, "Chat not found.")
        return db.chat_documents(chat_id)

    @app.post("/api/chats/{chat_id}/documents/{document_id}")
    def attach_document(chat_id: str, document_id: str, db=Depends(get_database)):
        if not db.chat_exists(chat_id) or not any(d["id"] == document_id for d in db.documents()):
            raise HTTPException(404, "Chat or document not found.")
        db.attach_document(chat_id, document_id)
        return {"attached": True}

    @app.delete("/api/chats/{chat_id}/documents/{document_id}")
    def detach_document(chat_id: str, document_id: str, db=Depends(get_database)):
        if not db.chat_exists(chat_id):
            raise HTTPException(404, "Chat not found.")
        db.detach_document(chat_id, document_id)
        return {"detached": True}

    @app.patch("/api/chats/{chat_id}")
    def rename_chat(chat_id: str, request: RenameRequest, db=Depends(get_database)):
        title = request.title.strip()
        if not title:
            raise HTTPException(400, "Enter a chat name.")
        if not db.rename_chat(chat_id, title):
            raise HTTPException(404, "Chat not found.")
        return {"renamed": True}

    @app.delete("/api/chats/{chat_id}")
    def delete_chat(chat_id: str, db=Depends(get_database)):
        if not db.delete_chat(chat_id):
            raise HTTPException(404, "Chat not found.")
        return {"deleted": True}

    @app.get("/api/analytics")
    def analytics(db=Depends(get_database)):
        return db.analytics()

    @app.post("/api/activity")
    def activity(db=Depends(get_database)):
        db.record_activity()
        return {"recorded": True}

    @app.get("/api/chats/{chat_id}/messages")
    def messages(chat_id: str, db=Depends(get_database)):
        if not db.chat_exists(chat_id):
            raise HTTPException(404, "Chat not found.")
        return db.messages(chat_id)

    @app.post("/api/chat")
    def ask(request: AskRequest, db=Depends(get_database)):
        bound_rate(db, "ask", 30, 600)
        return RAG(settings, db, provider).ask(request.chat_id, request.question, request.document_ids, request.mode)

    @app.get("/", include_in_schema=False)
    def home():
        if cloud:
            return {"service":"Teach Buddy Chat API","health":"/api/health","docs":"/docs"}
        return FileResponse(STATIC / "index.html")

    if not cloud:
        app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


app = create_app()
