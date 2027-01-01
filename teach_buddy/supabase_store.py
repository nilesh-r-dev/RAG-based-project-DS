"""User-scoped Supabase Data API storage. No secret/service-role key is required."""
import re
from time import monotonic
from dataclasses import asdict
from uuid import UUID

import httpx
import numpy as np

from .database import STOPWORDS
from .ingest import InputError


class CloudError(RuntimeError):
    def __init__(self, message, status=503):
        super().__init__(message)
        self.status = status


def uuid_string(value):
    try:
        return str(UUID(str(value)))
    except (TypeError, ValueError, AttributeError):
        raise InputError("Invalid document or conversation identifier.") from None


def headers(settings, token):
    return {"apikey": settings.supabase_key, "Authorization": f"Bearer {token}",
            "Accept": "application/json"}


def verify_user(settings, client: httpx.Client, token):
    if not token or len(token) > 16000:
        raise CloudError("Sign in to access Teach Buddy.", 401)
    try:
        response = client.get(settings.supabase_url + "/auth/v1/user", headers=headers(settings, token))
    except httpx.HTTPError:
        raise CloudError("Authentication service temporarily unavailable. Please retry.") from None
    if response.status_code in (401, 403):
        raise CloudError("Your session expired or is invalid. Sign in again.", 401)
    if not response.is_success:
        raise CloudError("Authentication service temporarily unavailable. Please retry.")
    try:
        user = response.json()
        if user.get("is_anonymous"):
            raise CloudError("An authenticated email or Google account is required.", 401)
        return str(UUID(user["id"]))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise CloudError("Invalid authentication response.", 401) from None


class SupabaseStore:
    """Implements the Database interface, with every request scoped by the verified user's JWT."""
    DOC_FIELDS = "id,name,kind,sha256,bytes,pages,skipped_pages,chunk_count,created_at"
    CHAT_FIELDS = "id,title,created_at,updated_at"
    MESSAGE_FIELDS = "id,chat_id,role,content,sources,created_at"

    def __init__(self, settings, client, token, user_id):
        self.settings = settings
        self.client = client
        self._headers = headers(settings, token)
        self.user_id = uuid_string(user_id)
        self.base = settings.supabase_url + "/rest/v1/"

    def _request(self, method, path, *, params=None, data=None, prefer=None, deadline=None):
        request_headers = {**self._headers}
        if prefer:
            request_headers["Prefer"] = prefer
        kwargs = {"headers": request_headers, "params": params}
        if data is not None:
            kwargs["json"] = data
        if deadline is not None:
            remaining = min(15, deadline - monotonic())
            if remaining < 1:
                raise CloudError("Study search timed out. Try a narrower question.")
            kwargs["timeout"] = httpx.Timeout(remaining, connect=min(5, remaining))
        try:
            response = self.client.request(method, self.base + path, **kwargs)
        except httpx.HTTPError:
            raise CloudError("Database temporarily unavailable. Please retry.") from None
        if response.status_code == 401:
            raise CloudError("Your session expired. Sign in again.", 401)
        if response.status_code == 403:
            raise CloudError("You cannot access this resource.", 403)
        if not response.is_success:
            message = ""
            try:
                message = response.json().get("message", "")
            except (ValueError, AttributeError):
                pass
            if any(s in message for s in ("Document library limit", "Study library chunk limit", "Document chunk limit")):
                raise InputError("Your study library has reached its limit. Remove unused materials before uploading.")
            if response.status_code == 409:
                raise InputError("A conflicting database record exists. Refresh and try again.")
            raise CloudError("The database request failed. Check the Teach Buddy schema and retry.")
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError:
            raise CloudError("The database returned an invalid response.") from None

    def _rows(self, path, params):
        result = self._request("GET", path, params=params)
        if not isinstance(result, list):
            raise CloudError("The database returned an invalid record list.")
        return result

    def _owner(self, **params):
        return {"user_id": f"eq.{self.user_id}", **params}

    def document_by_hash(self, digest):
        rows = self._rows("tb_documents", self._owner(select=self.DOC_FIELDS, sha256=f"eq.{digest}", limit=1))
        return rows[0] if rows else None

    def documents(self):
        return self._rows("tb_documents", self._owner(select=self.DOC_FIELDS, order="created_at.desc,id", limit=100))

    def add_document(self, name, kind, digest, file_size, pages, skipped, chunks, vectors, chat_id=None):
        if not chunks or len(chunks) != len(vectors):
            raise InputError("The document has no valid embeddings.")
        payload = []
        for chunk, vector in zip(chunks, vectors):
            normalized = self._vector(vector)
            payload.append({**asdict(chunk), "embedding": normalized})
        data = {
            "p_name": name, "p_kind": kind, "p_sha256": digest, "p_bytes": file_size,
            "p_pages": pages, "p_skipped_pages": skipped, "p_chunks": payload,
        }
        path = "rpc/tb_ingest_document"
        if chat_id:
            path = "rpc/tb_ingest_chat_document"
            data["p_chat_id"] = uuid_string(chat_id)
        result = self._request("POST", path, data=data)
        if not isinstance(result, dict) or not isinstance(result.get("document"), dict):
            raise CloudError("Invalid document-ingestion result.")
        return result["document"], bool(result["duplicate"])

    def _vector(self, vector):
        x = np.asarray(vector, dtype=np.float32)
        if x.shape != (768,) or not np.isfinite(x).all():
            raise InputError("Invalid embedding dimensions or values.")
        norm = np.linalg.norm(x)
        if not np.isfinite(norm) or norm == 0:
            raise InputError("Invalid embedding vector.")
        return (x / norm).tolist()

    def delete_document(self, document_id):
        result = self._request("DELETE", "tb_documents",
            params=self._owner(id=f"eq.{uuid_string(document_id)}", select="id"), prefer="return=representation")
        return bool(result)

    def retrieve(self, question, query_vector, document_ids=None, *, deadline=None):
        terms = list(dict.fromkeys(w for w in re.findall(r"[^\W_]+", question.lower())
                                   if w not in STOPWORDS and len(w)>1))[:20]
        result = self._request("POST", "rpc/tb_retrieve", data={
            "p_query_embedding": self._vector(query_vector),
            "p_keyword_query": " OR ".join(terms),
            "p_document_ids": None if document_ids is None else [uuid_string(d) for d in document_ids],
            "p_top_k": self.settings.top_k, "p_min_similarity": self.settings.min_similarity,
        }, deadline=deadline)
        if not isinstance(result, list):
            raise CloudError("Invalid retrieval result.")
        return result

    def ordered_chunks(self, document_ids, limit=121, pages=None):
        """Read exact indexed pages or chronological text with the user JWT and owner filter."""
        if not document_ids or pages == []:
            return []
        ids = [uuid_string(d) for d in document_ids]
        filters = {}
        if pages is not None:
            if any(type(page) is not int or page < 1 for page in pages):
                raise InputError("Choose a valid PDF page number.")
            filters["page"] = "in.(" + ",".join(str(p) for p in pages) + ")"
        return self._rows("tb_chunks", self._owner(
            select="document_id,position,text,page,video_number,title,start,end",
            document_id="in.(" + ",".join(ids) + ")", order="document_id,position", limit=limit, **filters))

    def new_chat(self):
        result = self._request("POST", "tb_chats", params={"select": self.CHAT_FIELDS},
                               data={"user_id": self.user_id}, prefer="return=representation")
        if not isinstance(result, list) or len(result) != 1:
            raise CloudError("Could not create a conversation.")
        return result[0]

    def chats(self):
        return self._rows("tb_chats", self._owner(select=self.CHAT_FIELDS, order="updated_at.desc,id", limit=100))

    def chat_exists(self, chat_id):
        return bool(self._rows("tb_chats", self._owner(id=f"eq.{uuid_string(chat_id)}",select="id",limit=1)))

    def messages(self, chat_id):
        # Return newest 1000 messages in chronological order (API response size is bounded).
        rows = self._rows("tb_messages", self._owner(chat_id=f"eq.{uuid_string(chat_id)}",
                                                    select=self.MESSAGE_FIELDS, order="id.desc",limit=1000))
        return list(reversed(rows))

    def recent_messages(self, chat_id):
        rows = self._rows("tb_messages", self._owner(chat_id=f"eq.{uuid_string(chat_id)}",
                                                    select="role,content,sources",order="id.desc",limit=6))
        return list(reversed(rows))

    def save_turn(self, chat_id, question, answer, sources):
        self._request("POST","rpc/tb_save_turn", data={
            "p_chat_id": uuid_string(chat_id), "p_question": question,
            "p_answer": answer, "p_sources": sources,
        })


    def chat_documents(self, chat_id):
        rows = self._rows("tb_chat_documents", self._owner(chat_id=f"eq.{uuid_string(chat_id)}",
                         select="document_id", limit=100))
        ids = [uuid_string(r["document_id"]) for r in rows]
        if not ids:
            return []
        return self._rows("tb_documents", self._owner(select=self.DOC_FIELDS,
            id="in.(" + ",".join(ids) + ")", order="created_at.desc,id", limit=100))

    def attach_document(self, chat_id, document_id):
        self._request("POST", "tb_chat_documents", data={"user_id": self.user_id,
                      "chat_id": uuid_string(chat_id), "document_id": uuid_string(document_id)},
                      params={"on_conflict": "chat_id,document_id"}, prefer="resolution=ignore-duplicates,return=minimal")

    def detach_document(self, chat_id, document_id):
        self._request("DELETE", "tb_chat_documents", params=self._owner(
            chat_id=f"eq.{uuid_string(chat_id)}", document_id=f"eq.{uuid_string(document_id)}"))

    def rename_chat(self, chat_id, title):
        return bool(self._request("PATCH", "tb_chats", params=self._owner(id=f"eq.{uuid_string(chat_id)}"),
                                  data={"title": title}, prefer="return=representation"))

    def delete_chat(self, chat_id):
        return bool(self._request("DELETE", "tb_chats", params=self._owner(id=f"eq.{uuid_string(chat_id)}"),
                                  prefer="return=representation"))

    def analytics(self):
        return self._request("POST", "rpc/tb_workspace_stats", data={})

    def record_activity(self):
        self._request("POST", "rpc/tb_record_activity", data={})
