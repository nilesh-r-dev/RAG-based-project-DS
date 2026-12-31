import heapq
import json
import re
import sqlite3
import uuid
from contextlib import contextmanager

import numpy as np

from .ingest import InputError

SCHEMA = """
CREATE TABLE IF NOT EXISTS metadata (
    key TEXT PRIMARY KEY, value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('pdf','transcript','video')),
    sha256 TEXT NOT NULL UNIQUE,
    bytes INTEGER NOT NULL,
    pages INTEGER,
    skipped_pages TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    text TEXT NOT NULL,
    page INTEGER,
    video_number TEXT,
    title TEXT,
    start REAL,
    end REAL,
    embedding BLOB NOT NULL,
    UNIQUE(document_id, position)
);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='unicode61'
);
CREATE TRIGGER IF NOT EXISTS chunks_insert AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts(rowid,text) VALUES(new.id,new.text);
END;
CREATE TRIGGER IF NOT EXISTS chunks_delete AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts(chunks_fts,rowid,text) VALUES('delete',old.id,old.text);
END;
CREATE TABLE IF NOT EXISTS chats (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT 'New chat',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK(role IN ('user','assistant')),
    content TEXT NOT NULL,
    sources TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS messages_chat_id ON messages(chat_id,id);
CREATE TABLE IF NOT EXISTS chat_documents (
    chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    PRIMARY KEY(chat_id,document_id)
);
CREATE TABLE IF NOT EXISTS study_activity (
    day TEXT PRIMARY KEY, seconds INTEGER NOT NULL, last_seen INTEGER NOT NULL
);
"""

STOPWORDS = set("a an the this that these those is are was were be been being to for of and or in on with it can could what which when where who why how do does did tell me about explain please give define describe".split())
ROW_SELECT = """SELECT c.id,c.document_id,c.position,c.text,c.page,c.video_number,c.title,
    c.start,c.end,d.name,d.kind FROM chunks c JOIN documents d ON d.id=c.document_id"""


class Database:
    def __init__(self, settings):
        self.settings = settings
        self.path = settings.database

    @contextmanager
    def connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=15000")
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.executescript(SCHEMA)
            old_schema = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='documents'").fetchone()[0]
            if "'video'" not in old_schema:
                # Rebuild the legacy CHECK constraint without deleting documents or chunks.
                con.commit()
                con.execute("PRAGMA foreign_keys=OFF")
                try:
                    con.execute("BEGIN IMMEDIATE")
                    con.execute(old_schema.replace("CREATE TABLE documents", "CREATE TABLE documents_v4", 1)
                                .replace("'pdf','transcript'", "'pdf','transcript','video'"))
                    con.execute("INSERT INTO documents_v4 SELECT * FROM documents")
                    con.execute("DROP TABLE documents")
                    con.execute("ALTER TABLE documents_v4 RENAME TO documents")
                    if con.execute("PRAGMA foreign_key_check").fetchone():
                        raise RuntimeError("Local document migration failed foreign key validation.")
                    con.commit()
                except Exception:
                    con.rollback()
                    raise
                finally:
                    con.execute("PRAGMA foreign_keys=ON")
            signature = f"{self.settings.embedding_model}:{self.settings.dimensions}"
            old = con.execute("SELECT value FROM metadata WHERE key='embedding_signature'").fetchone()
            if old and old[0] != signature and con.execute("SELECT 1 FROM documents LIMIT 1").fetchone():
                raise RuntimeError("Embedding configuration changed. Use a new TEACH_BUDDY_DB and re-index your sources.")
            con.execute("INSERT OR REPLACE INTO metadata VALUES('embedding_signature',?)", (signature,))

    def document_by_hash(self, digest):
        with self.connect() as con:
            row = con.execute("SELECT * FROM documents WHERE sha256=?", (digest,)).fetchone()
            return self._document(con, row) if row else None

    @staticmethod
    def _document(con, row):
        doc = dict(row)
        doc["skipped_pages"] = json.loads(doc["skipped_pages"])
        doc["chunk_count"] = con.execute("SELECT COUNT(*) FROM chunks WHERE document_id=?", (doc["id"],)).fetchone()[0]
        return doc

    def documents(self):
        with self.connect() as con:
            return [self._document(con, row) for row in con.execute("SELECT * FROM documents ORDER BY created_at DESC,id")]

    def add_document(self, name, kind, digest, file_size, pages, skipped, chunks, vectors, chat_id=None):
        if len(chunks) != len(vectors) or not chunks:
            raise InputError("The document has no valid embeddings.")
        document_id = str(uuid.uuid4())
        with self.connect() as con:
            # Serialise writers and make deduplication safe for concurrent uploads.
            con.execute("BEGIN IMMEDIATE")
            old = con.execute("SELECT * FROM documents WHERE sha256=?", (digest,)).fetchone()
            if old:
                if chat_id:
                    con.execute("INSERT OR IGNORE INTO chat_documents(chat_id,document_id) VALUES (?,?)", (chat_id, old["id"]))
                return self._document(con, old), True
            con.execute("""INSERT INTO documents(id,name,kind,sha256,bytes,pages,skipped_pages)
                VALUES (?,?,?,?,?,?,?)""", (document_id, name, kind, digest, file_size, pages, json.dumps(skipped)))
            for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
                vector = np.asarray(vector, dtype="<f4")
                if vector.shape != (self.settings.dimensions,) or not np.isfinite(vector).all():
                    raise InputError("Unexpected embedding dimensions or values.")
                norm = np.linalg.norm(vector)
                if not np.isfinite(norm) or norm == 0:
                    raise InputError("Invalid embedding vector.")
                con.execute("""INSERT INTO chunks(document_id,position,text,page,video_number,title,start,end,embedding)
                    VALUES (?,?,?,?,?,?,?,?,?)""", (document_id, i, chunk.text, chunk.page, chunk.video_number,
                        chunk.title, chunk.start, chunk.end, (vector/norm).astype("<f4").tobytes()))
            if chat_id:
                con.execute("INSERT OR IGNORE INTO chat_documents(chat_id,document_id) VALUES (?,?)", (chat_id, document_id))
            row = con.execute("SELECT * FROM documents WHERE id=?", (document_id,)).fetchone()
            return self._document(con, row), False

    def delete_document(self, document_id):
        with self.connect() as con:
            return con.execute("DELETE FROM documents WHERE id=?", (document_id,)).rowcount > 0

    @staticmethod
    def _scope(document_ids):
        if document_ids is None:
            return "", []
        if not document_ids:
            return " WHERE 0", []
        return " WHERE c.document_id IN (" + ",".join("?" for _ in document_ids) + ")", document_ids

    def retrieve(self, question, query_vector, document_ids=None, *, deadline=None):
        """Exact cosine retrieval + BM25 keyword matches + reciprocal rank fusion."""
        query = np.asarray(query_vector, dtype=np.float32)
        if query.shape != (self.settings.dimensions,) or not np.isfinite(query).all():
            raise InputError("Invalid query embedding.")
        norm = np.linalg.norm(query)
        if not np.isfinite(norm) or not norm:
            raise InputError("Invalid query embedding.")
        query = query / norm
        scope, params = self._scope(document_ids)
        limit = max(24, self.settings.top_k * 4)
        with self.connect() as con:
            con.execute("BEGIN")  # Consistent snapshot across semantic and keyword retrieval.
            # Stream vectors from SQLite; do not load every chunk's text into RAM.
            semantic = heapq.nlargest(limit, (
                (float(np.dot(np.frombuffer(r["embedding"], dtype="<f4"), query)), r["id"])
                for r in con.execute("SELECT c.id,c.embedding FROM chunks c" + scope, params)
            ))
            semantic = [(score, cid) for score, cid in semantic if score >= self.settings.min_similarity]
            terms = list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", question.lower()) if w not in STOPWORDS and len(w) > 1))[:20]
            lexical = []
            if terms:
                expression = " OR ".join('"' + word + '"' for word in terms)
                filter_clause = (" AND " + scope.removeprefix(" WHERE ")) if scope else ""
                lexical = [r[0] for r in con.execute(
                    """SELECT c.id FROM chunks_fts JOIN chunks c ON c.id=chunks_fts.rowid
                    WHERE chunks_fts MATCH ?""" + filter_clause + " ORDER BY bm25(chunks_fts) LIMIT ?",
                    [expression, *params, limit],
                )]
            scores = {}
            for ranks in ([cid for _, cid in semantic], lexical):
                for rank, cid in enumerate(ranks, 1):
                    scores[cid] = scores.get(cid, 0) + 1 / (60 + rank)
            ranked = sorted(scores, key=lambda cid: (-scores[cid], cid))[:self.settings.top_k]
            if not ranked:
                return []
            rows = con.execute(ROW_SELECT + " WHERE c.id IN (" + ",".join("?" for _ in ranked) + ")", ranked)
            by_id = {r["id"]: dict(r) for r in rows}
            return [by_id[cid] for cid in ranked]

    def ordered_chunks(self, document_ids, limit=121, pages=None):
        """Read exact indexed pages or chronological material without loading vectors."""
        scope, params = self._scope(document_ids)
        if pages is not None:
            if not pages:
                return []
            clause = "c.page IN (" + ",".join("?" for _ in pages) + ")"
            scope += (" AND " if scope else " WHERE ") + clause
            params = [*params, *pages]
        with self.connect() as con:
            return [dict(r) for r in con.execute(
                ROW_SELECT + scope + " ORDER BY c.document_id,c.position LIMIT ?", [*params, limit]
            )]

    def new_chat(self):
        chat_id = str(uuid.uuid4())
        with self.connect() as con:
            con.execute("INSERT INTO chats(id) VALUES(?)", (chat_id,))
            return dict(con.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone())

    def chats(self):
        with self.connect() as con:
            return [dict(r) for r in con.execute("SELECT * FROM chats ORDER BY updated_at DESC,id DESC")]

    def chat_exists(self, chat_id):
        with self.connect() as con:
            return con.execute("SELECT 1 FROM chats WHERE id=?", (chat_id,)).fetchone() is not None

    def messages(self, chat_id):
        with self.connect() as con:
            rows = [dict(r) for r in con.execute("SELECT * FROM messages WHERE chat_id=? ORDER BY id", (chat_id,))]
            for row in rows:
                row["sources"] = json.loads(row["sources"])
            return rows

    def save_turn(self, chat_id, question, answer, sources):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            chat = con.execute("SELECT title FROM chats WHERE id=?", (chat_id,)).fetchone()
            if not chat:
                raise InputError("Chat no longer exists.")
            con.execute("INSERT INTO messages(chat_id,role,content) VALUES(?,'user',?)", (chat_id, question))
            con.execute("INSERT INTO messages(chat_id,role,content,sources) VALUES(?,'assistant',?,?)",
                        (chat_id, answer, json.dumps(sources, ensure_ascii=False)))
            title = question[:60] if chat["title"] == "New chat" else chat["title"]
            con.execute("UPDATE chats SET title=?,updated_at=CURRENT_TIMESTAMP WHERE id=?", (title, chat_id))


    def chat_documents(self, chat_id):
        with self.connect() as con:
            return [self._document(con, row) for row in con.execute(
                "SELECT d.* FROM documents d JOIN chat_documents cd ON d.id=cd.document_id WHERE cd.chat_id=? ORDER BY created_at DESC", (chat_id,))]

    def attach_document(self, chat_id, document_id):
        with self.connect() as con:
            con.execute("INSERT OR IGNORE INTO chat_documents(chat_id,document_id) VALUES (?,?)", (chat_id, document_id))

    def detach_document(self, chat_id, document_id):
        with self.connect() as con:
            con.execute("DELETE FROM chat_documents WHERE chat_id=? AND document_id=?", (chat_id, document_id))

    def rename_chat(self, chat_id, title):
        with self.connect() as con:
            return con.execute("UPDATE chats SET title=? WHERE id=?", (title, chat_id)).rowcount > 0

    def delete_chat(self, chat_id):
        with self.connect() as con:
            return con.execute("DELETE FROM chats WHERE id=?", (chat_id,)).rowcount > 0

    def record_activity(self):
        import time
        from datetime import datetime, timezone
        now = int(time.time())
        day = datetime.now(timezone.utc).date().isoformat()
        with self.connect() as con:
            con.execute("""INSERT INTO study_activity(day,seconds,last_seen) VALUES(?,30,?)
                ON CONFLICT(day) DO UPDATE SET seconds=min(86400,study_activity.seconds+30),last_seen=excluded.last_seen
                WHERE excluded.last_seen-study_activity.last_seen>=25""", (day, now))

    def analytics(self):
        with self.connect() as con:
            return {"chats": con.execute("SELECT count(*) FROM chats").fetchone()[0],
                    "documents": con.execute("SELECT count(*) FROM documents").fetchone()[0],
                    "questions": con.execute("SELECT count(*) FROM messages WHERE role='user'").fetchone()[0],
                    "videos": con.execute("SELECT count(*) FROM documents WHERE kind='video'").fetchone()[0],
                    "seconds": con.execute("SELECT coalesce(sum(seconds),0) FROM study_activity").fetchone()[0],
                    "days": [dict(r) for r in con.execute("SELECT day,seconds FROM study_activity WHERE day>=date('now','-6 days') ORDER BY day")]}
