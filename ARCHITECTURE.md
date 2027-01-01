# v6.0: bounded Agentic Hybrid RAG

The semantic question-answer path now runs a model-directed agent with read-only tools, rather than a fixed single retrieval pass. Gemini returns structured actions, not private reasoning. A Python orchestrator validates and executes them.

```mermaid
flowchart TD
    Q[Student question + chat context] --> G{Deterministic access and intent guards}
    G -->|General or no materials| T[General tutor]
    G -->|Exact page or full summary| X[Existing exact page / chronological route]
    G -->|Attached-material question| P[Model planner]
    P -->|Unrelated and permitted| T
    P -->|Original query + focused subqueries| H[Batch query embeddings]
    H --> R[Owner and chat scoped hybrid search]
    R --> F[Fuse, deduplicate and bound evidence]
    F --> A[Model evidence reviewer]
    A -->|Request new search| B{Search budget left?}
    B -->|Yes| H
    B -->|No| N[Explain source limitation]
    A -->|Draft with citations| C[Backend citation and completeness checks]
    C -->|Valid draft| V[Independent model grounding check]
    V -->|Accept| S[Save final answer and sources]
    V -->|Revise or search| B
    C -->|Invalid draft| A
    A -->|Insufficient| N
    A -->|Unrelated and permitted| T
    X --> S
    T --> S
    N --> S
```

- **Planner:** chooses direct general tutoring only when Auto permits it and the request is not source-dependent, or plans one/two focused search queries for a single or multi-part question. The original query is retained.
- **Tools:** authenticated hybrid retrieval only, using the already verified user's JWT and immutable selected chat-document IDs. The agent cannot select arbitrary document IDs, access external sites, issue SQL, execute code, or mutate data. Search results are filtered again by the orchestrator.
- **Evidence reviewer:** receives actual retrieval observations, chooses to answer, request a new search, abstain, or use general tutoring if permitted. Across separate queries, evidence is deduplicated and fused by reciprocal ranks.
- **Verification:** citation IDs and Markdown completeness are checked in Python, then a separate Gemini call checks the cited claims and translations against the underlying passages. Rejected drafts may be repaired or trigger a second search. No rejected draft is stored as a grounded answer. This is probabilistic model verification, not a proof of correctness.
- **Budgets:** maximum two retrieval rounds, five distinct search queries, two evidence-review passes, two grounding-check calls; a 120-second cooperative agent deadline, individual HTTP timeouts, no automatic network retries within agent tool calls, 16 evidence chunks and 40,000 evidence characters. Query embeddings within a round share one batch request. General chats and protected page/summary paths do not pay the agent's extra planning cost.
- **Observability:** semantic agent responses expose a non-sensitive `processing` object with actual search/query/review counts, verification state and outcome. `/api/health` reports the configured strategy. No prompts, search strings, intermediate drafts or private reasoning are exposed in the client response, or logged. Final messages and cited passages use the existing persistence mechanism.
- **Rollback:** set `TEACH_BUDDY_AGENTIC=false` on the backend to use the previous hybrid retrieval route. No database migration, re-embedding, auth changes or extra provider keys are required.

The tests exercise model-directed second searches, verifier-triggered repair, invalid citations, bounded loops, source-only and general mode, scope isolation, quota propagation, preserved exact-page/full-summary paths, and a simulated Gemini REST + FastAPI end-to-end run. Live model correctness varies; free-tier quotas and network latency can limit responses.

---

# v5: durable conversation and answer routing

```mermaid
flowchart LR
    Upload[Upload PDF or video] --> D[Hash dedup]
    D --> Extract[PDF text or video transcription]
    Extract --> V[Deduplicated text vector batches]
    V --> TX[Atomic document + chunk + chat-link transaction]
    D -->|Already indexed| Link[Attach existing vectors to current chat]
    Q[Question] --> Mode{Answer mode}
    Mode -->|General| G[General AI tutor]
    Mode -->|Auto or Materials only| R[Owner and chat scoped retrieval]
    TX --> R
    Link --> R
    R -->|Verified evidence| C[Grounded response and citations]
    R -->|Auto + unrelated question| G
    R -->|Materials only, insufficient evidence| N[Explain source limitation]
    G --> S[Saved chat turn]
    C --> S
    N --> S
```

New `tb_ingest_chat_document` uses the existing document ingest function and inserts a chat association in the same transaction. RLS remains enabled and the function runs as the caller. The frontend restores the last valid chat by user ID and fetches its authoritative attachments. No account-wide fallback retrieval is permitted.

---

# v4 workspace data flow

```mermaid
flowchart LR
  U[User in chat] --> F[Upload PDF or video]
  F --> D{File hash already indexed?}
  D -- Yes --> L[Attach existing document to chat]
  D -- No --> E[PDF text / timestamped video transcript]
  E --> V[Chunk text and batch embeddings]
  V --> DB[(Owner-scoped documents + vectors)]
  DB --> L
  L --> R[Chat-scoped hybrid retrieval]
  Q[Question] --> R
  R --> A[Grounded answer + page/time citations]
  A --> H[Chat history]
  U --> T[Visible active-time heartbeat]
  T --> S[(Daily activity)]
```

Database additions: `tb_chat_documents` (composite owner foreign keys, cascade links) and `tb_study_activity` (per-user daily counters with owner RLS). `tb_workspace_stats` and `tb_record_activity` are invoker functions restricted to authenticated users. Existing materials are retained; they are not implicitly attached to a new chat. Video binary is only temporarily processed, not retained in the database.

---

# Teach Buddy Chat v3 architecture

Original flow: video → FFmpeg → Whisper → JSON → Ollama → Joblib → local cosine search. The upgraded app supports multiple PDFs, retains the lecture transcript workflow, uses Gemini embeddings and answers, and adds a shared cloud database with per-account isolation.

```mermaid
flowchart TB
    U[Student] --> F[Vercel Vite frontend]
    F --> A[Supabase Auth: email/password or Google]
    A --> F
    F -->|HTTPS bearer JWT| B[Render FastAPI]
    B -->|Validate JWT| A
    B --> I[Page-aware PDF or timestamped transcript extraction]
    I --> C[Overlapping chunks and duplicate check]
    C --> E[Gemini document embeddings]
    E --> P[(Supabase Postgres + pgvector)]
    B --> Q[Gemini query embedding]
    Q --> R[Hybrid cosine + full-text search]
    P --> R
    R --> G[Grounded Gemini generation + citation validation]
    G --> P
    G --> F
```

## Data and ownership

```mermaid
erDiagram
    AUTH_USERS ||--o{ TB_DOCUMENTS : owns
    AUTH_USERS ||--o{ TB_CHATS : owns
    TB_DOCUMENTS ||--|{ TB_CHUNKS : contains
    TB_CHATS ||--o{ TB_MESSAGES : contains
    TB_DOCUMENTS {
        uuid id PK
        uuid user_id FK
        text name
        text sha256
        int pages
        jsonb skipped_pages
    }
    TB_CHUNKS {
        bigint id PK
        uuid document_id FK
        uuid user_id FK
        text text
        int page
        vector embedding
        tsvector search_vector
    }
    TB_CHATS {
        uuid id PK
        uuid user_id FK
        text title
    }
    TB_MESSAGES {
        bigint id PK
        uuid chat_id FK
        uuid user_id FK
        text role
        text content
        jsonb sources
    }
```

RLS is enabled on all four tables; authenticated requests use the verified user's own JWT. Composite foreign keys prevent cross-account child records. RPCs use SECURITY INVOKER, ownership filters, and transactional document ingestion and chat-turn saves. The frontend never receives a Gemini key or privileged Supabase key.

## Retrieval and ingestion

1. Validate upload size/type and detect duplicate bytes by user-scoped SHA-256.
2. Extract pypdf page text or timestamped Whisper JSON; segment overlapping chunks.
3. Embed using Gemini document retrieval task type; normalize 768 dimensions.
4. Save all chunks atomically in PostgreSQL only after embeddings succeed.
5. Embed questions with query retrieval task type; short follow-ups may include a bounded previous question.
6. Retrieve only selected source documents using exact pgvector cosine similarity plus indexed PostgreSQL text retrieval. Fuse rankings using reciprocal rank fusion.
7. Give Gemini bounded evidence and recent chat context; request grounded structured output.
8. Validate numeric citation IDs and inline references; abstain when insufficient. Persist question/answer/sources as a turn and display page/timestamp source excerpts.

Local development preserves SQLite, FTS5 BM25 and local web UI. Cloud mode uses PostgreSQL full-text ranks, not BM25. Only extracted content and metadata are stored, not PDF binaries. No OCR of scanned images is included.

## Runtime layout

- frontend/: Vite UI, Supabase Auth, Google opt-in, six themes, upload/chat/history and settings.
- teach_buddy/main.py: FastAPI with exact CORS allowlist, per-user authentication, routes and rate limiter.
- teach_buddy/ingest.py: extraction, chunking and limits.
- teach_buddy/gemini.py: Gemini REST client.
- teach_buddy/rag.py: orchestration and citation validation.
- teach_buddy/supabase_store.py: JWT-scoped Data API requests.
- teach_buddy/database.py: local SQLite implementation.
- database/: live cloud schema and indexes.
- render.yaml and frontend/vercel.json: deployment configuration.
- tests/: mocked backend and frontend checks.

Current scope: small study libraries, synchronous batch ingestion, single API instance, exact-vector queries and free-tier resource constraints. Consider shared quotas/rate limiting, stricter upload proxy limits, background workers, retained document storage with access controls, monitoring and larger-scale indexed vector search before broad public release.


## v5.1 English and full-material summary path

The generation instructions require English explanations for multilingual questions and source material. New media is translated during timestamped transcription, before embedding; old vectors and source text remain intact. Grounded generation may return ID-keyed translated source excerpts, validated against the actually cited IDs and displayed as English translations. Raw video is not persisted. Full-material summary requests use owner-filtered, chronological chunk reads (120 chunks / 100,000 text characters), with a clear partial-coverage statement if bounded. New output and prior chat context are cleaned of the obsolete general-answer banner. The existing per-chat attachment isolation is unchanged. Optional profile age and occupation use existing Supabase account metadata, avoiding a schema migration or disclosure to the model.

## v5.2 Location-aware retrieval

A deterministic intent parser identifies numbered, ordinal, relative and range-based PDF page questions before semantic retrieval. For explicit page requests, RAG verifies attachment ownership, resolves physical page numbers from document metadata and reads only matching page chunks using the existing user JWT and owner/document/page filters. No embedding call is needed. Exact-page generation receives only those chunks without previous assistant answers, and cannot fall back to unsupported general knowledge. Missing pages are reported with actual page counts or OCR guidance. No database schema or embedding migration is needed.

## v5.3 Summary-specific generation

The full-material branch reads the same chronological, chat-scoped evidence without embedding the summary query. A dedicated structured generation schema produces sections with headings, English explanations and source IDs. The server validates each ID against the evidence set and appends the actual references to the rendered section, using those same IDs to populate the source list. Invalid structured output gets one bounded retry; persistent format or citation failures produce a clearly labeled extractive overview of the available indexed evidence, not an unrelated general answer or a false missing-material message. Transport, quota and safety failures remain explicit provider errors. No database changes are required.
