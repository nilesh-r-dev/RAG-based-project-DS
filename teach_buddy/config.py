import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    api_key: str = ""
    model: str = "gemini-3.5-flash-lite"
    embedding_model: str = "gemini-embedding-001"
    dimensions: int = 768
    database: Path = ROOT / "data" / "teach_buddy.sqlite3"
    top_k: int = 8
    min_similarity: float = 0.35
    max_file_bytes: int = 20 * 1024 * 1024
    max_files: int = 10
    max_pages: int = 400
    max_chunks: int = 1500
    mode: str = "local"
    supabase_url: str = ""
    supabase_key: str = ""
    frontend_origins: tuple[str, ...] = ()
    max_request_bytes: int = 42 * 1024 * 1024
    agentic_enabled: bool = True

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / ".env")
        path = Path(os.getenv("TEACH_BUDDY_DB", "data/teach_buddy.sqlite3"))
        settings = cls(
            api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            model=os.getenv("GEMINI_MODEL", cls.model).removeprefix("models/"),
            embedding_model=os.getenv("GEMINI_EMBEDDING_MODEL", cls.embedding_model).removeprefix("models/"),
            dimensions=int(os.getenv("EMBEDDING_DIMENSIONS", "768")),
            database=path if path.is_absolute() else ROOT / path,
            top_k=int(os.getenv("RAG_TOP_K", "8")),
            agentic_enabled=os.getenv("TEACH_BUDDY_AGENTIC", "true").strip().lower() not in ("0", "false", "no"),
            min_similarity=float(os.getenv("RAG_MIN_SIMILARITY", "0.35")),
            mode=os.getenv("TEACH_BUDDY_MODE", "local").strip().lower(),
            supabase_url=os.getenv("SUPABASE_URL", "").strip().rstrip("/"),
            supabase_key=os.getenv("SUPABASE_PUBLISHABLE_KEY", "").strip(),
            frontend_origins=tuple(v.strip().rstrip("/") for v in os.getenv("FRONTEND_ORIGINS", "").split(",") if v.strip()),
        )
        if settings.embedding_model != "gemini-embedding-001":
            raise ValueError("This version supports gemini-embedding-001 retrieval task types only.")
        if not 1 <= settings.dimensions <= 3072 or not 1 <= settings.top_k <= 20:
            raise ValueError("Invalid embedding dimensions or RAG_TOP_K.")
        if not -1 <= settings.min_similarity <= 1:
            raise ValueError("RAG_MIN_SIMILARITY must be between -1 and 1.")
        if settings.mode not in ("local", "supabase"):
            raise ValueError("TEACH_BUDDY_MODE must be local or supabase.")
        if settings.mode == "supabase":
            from urllib.parse import urlsplit
            url = urlsplit(settings.supabase_url)
            if url.scheme != "https" or not url.hostname or url.username or url.password or url.path or url.query or url.fragment:
                raise ValueError("SUPABASE_URL must be the HTTPS project origin.")
            if not settings.supabase_key.startswith("sb_publishable_"):
                raise ValueError("SUPABASE_PUBLISHABLE_KEY must be a publishable sb_publishable_ key, never a service-role key.")
            if settings.dimensions != 768:
                raise ValueError("The Supabase schema uses 768-dimensional Gemini embeddings.")
        for origin in settings.frontend_origins:
            from urllib.parse import urlsplit
            u = urlsplit(origin)
            if u.scheme not in ("http", "https") or not u.hostname or u.username or u.password or u.path or u.query or u.fragment:
                raise ValueError("FRONTEND_ORIGINS must contain exact origins, not wildcards or paths.")
        return settings
