# Teach Buddy Chat v5

- Conversations retain indexed material links across reloads; the last valid chat is remembered per account. New chats remain isolated. Legacy production citation links were repaired once without reprocessing documents.
- Apply `database/workspace_v5.sql` after the v4 schema. New document/chunk ingestion and the conversation attachment are now committed together using an owner-scoped invoker RPC. Identical-file reuploads attach existing vectors.
- **Auto** uses attached materials when relevant, otherwise returns general tutoring, clearly identified when not supported by attached sources. **Materials only** stays grounded and does not invent answers. **General** answers without embedding or searching documents. Follow-up questions use recent conversation context.
- Small MP4, WebM and MOV videos (up to 12 MiB raw bytes) use a single inline multimodal request, avoiding the remote-file upload handshake and polling. Larger or rejected inline inputs use the Files API; quota failures are not retried as file uploads. Text vector batching deduplicates identical chunks and reuses a connection. Existing 20 MB/file limits remain. Actual latency varies by file duration, service quota and network.
- Resize the left navigation rail by dragging its right edge, or collapse it with the header toggle. Sidebar width/collapse preference persists locally; profile initials derive from the current name. Routine backend status indicators are removed; actual errors still display when an action fails.
- Hosted frontend safely renders common markdown headings, lists, bold text, and code blocks without accepting generated HTML.

---

# Teach Buddy Chat v4 — workspace upgrade

- The deployed frontend uses a single navigation sidebar with Dashboard, Stored documents, Analytics, Hours spent, chat history, and Settings.
- Attach PDFs, lecture JSON, or short videos (MP4/MOV/WebM/MPEG/AVI; 20 MB each, 40 MB total, up to 10 per upload). Videos are sent to the configured multimodal AI service for timestamped transcription, then text is chunked and embedded; temporary remote media is deleted on completion when possible. The original binary is not stored. Use short clips for reliable transcription and review cited timestamps.
- Every chat has its own document associations. Old files remain in Stored documents and can be explicitly attached. Reuploading identical content reuses previously indexed vectors. Deleting a chat removes its turns and associations, not the stored documents.
- Active study time is an estimate: one 30-second heartbeat while the page is visible and recently active, counted at most once per 25 seconds per account; tracking starts with v4. Charts use UTC.
- For an existing cloud database, apply `database/workspace_v4.sql` after the v3 schema. For new deployments, apply both the original schema and v4 migration. Keep the existing 768-dimensional embedding model; changing models requires re-indexing.
- Video transcription and AI answers depend on provider availability and quota. Mock tests validate the upload protocol and timestamp-to-vector path; live accuracy and latency vary by video and service.
- Vercel and Render deploy the `teach-buddy-production` branch. The original main branch is intentionally unchanged.

---

# Teach Buddy Chat v3

Personal study workspace: upload multiple PDFs or timestamped lecture transcripts, ask Gemini-powered questions, and inspect the cited source passages. The original video-to-transcript workflow remains supported.

## Architecture

| Layer | Technology |
|---|---|
| Frontend | Vite + responsive JavaScript; seven themes; Supabase Auth |
| Public API | FastAPI on Render |
| Generation & embeddings | Google Gemini, 768-dimensional retrieval vectors |
| Cloud database | Supabase PostgreSQL + pgvector + full-text search |
| Local mode | SQLite + FTS5, with the existing local web interface |
| Security | Verified user JWT, Row Level Security, exact CORS origins, HTTPS |

See [ARCHITECTURE.md](ARCHITECTURE.md). The original architecture pictures and sample prompt/response files are historical references, not the current architecture.

## Cloud deployment (Vercel + Render + Supabase)

A dedicated free Supabase project named **Teach Buddy Chat** already exists:
[Supabase dashboard](https://supabase.com/dashboard/project/bbtolcninphpuxigimzq).
The tables, retrieval RPCs, RLS policies and indexes are already installed there. On a different empty project, execute database/teach_buddy_schema.sql and then database/teach_buddy_fk_indexes.sql using SQL Editor, once each.

### 1. Push the source to GitHub

The root folder contains `render.yaml`, `frontend/`, `teach_buddy/`, and the database migrations. Commit only source and example configuration; never commit real .env files or API secrets.

### 2. Render backend

Create a free Web Service from this GitHub repository (or use the provided Blueprint). Root directory: repository root. Runtime Python. Build command: `pip install -r requirements.txt`. Start command: `uvicorn teach_buddy.main:app --host 0.0.0.0 --port $PORT`. Health check: `/api/health`.

Set the following environment variables in Render:
- `TEACH_BUDDY_MODE=supabase`
- `SUPABASE_URL=https://bbtolcninphpuxigimzq.supabase.co`
- `SUPABASE_PUBLISHABLE_KEY`: the publishable key from Supabase Project Settings > API Keys.
- `GEMINI_API_KEY`: your real Gemini key from [Google AI Studio](https://aistudio.google.com/app/apikey). Do not commit it.
- `FRONTEND_ORIGINS`: the exact Vercel production origin after creating the frontend. Multiple origins may be comma separated; no wildcards or paths.

The public health response should indicate status ok, auth_required true and gemini_configured true. Document, chat, and message endpoints should return 401 without a valid bearer token.

### 3. Vercel frontend

Import the same GitHub repository and select `frontend` as Root Directory, Vite framework, Node 22.12+ or 24, install `npm ci`, build `npm run build`, and output `dist`.

Set these Vercel environment variables before building:
- `VITE_SUPABASE_URL=https://bbtolcninphpuxigimzq.supabase.co`
- `VITE_SUPABASE_PUBLISHABLE_KEY`: the same publishable key (public client configuration).
- `VITE_API_URL`: the deployed Render HTTPS origin, without a path.
- `VITE_ENABLE_GOOGLE_AUTH=false` initially.

No Gemini or Supabase secret/service-role key belongs in Vercel's public VITE_ variables. Redeploy the frontend after editing build-time variables. Put the Vercel production URL in Render FRONTEND_ORIGINS and redeploy Render if needed.

### 4. Authentication

In Supabase Authentication > URL Configuration, set Site URL to the Vercel production origin and add that exact URL to the allowed redirects. Add any explicitly used local or preview URLs separately. Enable the email provider with email confirmation. Configure a custom SMTP provider before inviting many real users; Supabase's default email limits and availability are restricted.

Email/password sign-in, registration, confirmation and password recovery are implemented. Optional Google OAuth is implemented but must be configured: create Google OAuth web credentials, use Supabase's supplied callback URL as the authorized redirect, enter the client ID and secret in Supabase Authentication > Providers > Google, then set VITE_ENABLE_GOOGLE_AUTH=true in Vercel and redeploy. Configure only approved domains and redirect URLs. Google credentials remain in Supabase.

### 5. Verify the deployed app

Sign up/sign in, upload two PDFs, ask about each, expand the cited pages and check against the PDFs. Reload and check history. Sign out and sign in with another account; verify the prior account's documents and conversations are not visible. Check theme selection after reload and a mobile viewport. Test an unrelated question and confirm abstention. Free hosting may have cold starts, storage limits, quotas and bandwidth restrictions.

## Local mode (Windows PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
.\.venv\Scripts\python.exe -m uvicorn teach_buddy.main:app --host 127.0.0.1 --port 8000
```

Fill the Gemini key in .env first. Open http://127.0.0.1:8000 (local single-user UI, no authentication). Do not expose local mode publicly. For the new authenticated frontend locally, copy frontend/.env.example to frontend/.env.local, set the publishable key and VITE_API_URL=http://127.0.0.1:8000; run the backend in Supabase mode with FRONTEND_ORIGINS=http://127.0.0.1:5173 and add the matching auth redirect URL. From frontend run npm ci and npm run dev.

## Optional original lecture workflow (local only)

Install FFmpeg, then pip install -r requirements-video.txt. Put videos in videos/. Run video_to_mp3.py, mp3_to_json.py, then preprocess_json.py. Upload timestamped JSONs directly into the cloud app if desired. CLI preprocess_json.py and process_incoming.py intentionally use local SQLite only. Previous Ollama embeddings must be re-indexed using Gemini.

## Tests and limits

```bash
python -m unittest discover -s tests -v
cd frontend
npm ci
npm test
npm run build
```

Tests use deterministic provider mocks; they do not consume Gemini quota. The cloud database's RLS and RPCs were checked using two synthetic users in a transaction that was rolled back. Live end-to-end Gemini and real authentication require deployed services and credentials.

Limits: 10 PDFs/JSON files per upload, 20 MiB each, 40 MiB total, 400 pages per PDF, 1,500 chunks per document, 100 displayed documents/chats per user. Cloud ingest RPC limits 25,000 chunks per library. Scanned pages without selectable text are flagged: OCR those before uploading. PDFs are not retained as raw files; extracted text, metadata, vector embeddings and chats persist. Removing a document does not remove earlier message citations.

The default generation model (`gemini-3.5-flash-lite`) is configurable with GEMINI_MODEL; change it if your Gemini account has a different supported text-generation model. Gemini model access, free quotas and cost depend on your account. Opening another chat does not reset quota. Embedding model/dimensions must match stored vectors.

This is a modest initial deployment, not an unlimited or fully stress-tested production service. It uses synchronous ingestion and exact-vector retrieval; large libraries can benefit from background jobs and approximate vector indexing. The API uses per-process provider request rate limits; stronger public deployments need shared abuse controls, storage quotas and monitoring. Public database access is scoped by RLS. Source prompts and validated citation IDs reduce but do not eliminate hallucinations. Check study answers against source materials and only upload data you are authorized to send to Gemini.


## v5.1 — English study answers and profile

- All new tutoring answers are requested in clear English, regardless of the question or source language. New video uploads are transcribed and translated into English in the same media-processing request, retaining timestamps, code and technical terms. Previously indexed foreign-language videos remain usable without re-uploading: new grounded responses may include a labeled English translation of a cited excerpt alongside the original stored text.
- Auto mode answers unrelated/general questions without inventing source citations; Materials only remains grounded, and General skips retrieval. The old repeated general-explanation heading is removed from new responses and hidden when rendering prior messages.
- Full-video/document summary requests read attached chunks in chronological order rather than top-k retrieval; the request covers up to 120 indexed chunks and 100,000 text characters and explicitly discloses partial coverage. This does not guarantee perfect transcription or retrieval. Incomplete model output is retried once with a compact-answer instruction.
- Settings > Edit profile supports optional age and occupation, stored with the authenticated account's user metadata. These fields are not sent to the AI provider and are not required for use.

## v5.2 — Exact PDF page questions

- Physical PDF page requests (for example "what topic in first page", "page 12", "page one", "last page", "pages 2–4") use exact page-number filtering in the user's attached PDF, not vector similarity. The original PDF page numbers and citation IDs stay intact. If several PDFs match, specify the filename; "next page" and "previous page" use the last cited page where possible. Ranges are bounded to 20 pages.
- Page-specific requests cannot fall back to general knowledge. Missing, out-of-range, or unreadable pages produce a useful message, and even if the model cannot produce a verified answer an actual retrieved page reference is retained. General mode explicitly asks the learner to switch to Auto or Materials only for document-specific requests.
- Common misspellings of summary and abbreviations such as "doc" route to chronological material summarization. Short contextual follow-ups such as "I can't understand" reuse their preceding page or topic; questions about Teach Buddy Chat's name are answered directly, without retrieval.

## v5.3 — Reliable document summaries

- Whole-material summaries use a dedicated structured summary response rather than the question-answer relevance gate. Each section carries its actual source IDs, and the backend renders the citations from those IDs. This prevents a mismatch between independently generated inline citations and a separate citation list from discarding a usable summary.
- Invalid summary output is retried once. If the service still cannot return a validated summary, Teach Buddy presents clearly labeled representative indexed excerpts instead of saying that a populated document contains no information. Provider quota and availability failures remain explicit errors. All attached material remains chat-scoped, and no re-upload or migration is required.
- The existing 120-chunk / 100,000-character input bound remains; coverage limits are disclosed.


## Glass appearance

Glass is the new default for both new browsers and existing browsers on the first load of the Glass rollout. The versioned preference key resets the prior appearance once; later explicit choices persist normally. Other saved preferences, documents, chats and account sessions are not reset. Glass is available from the login theme selector, the workspace header, and Settings → Themes. The original dark blue/violet appearance uses CSS gradients, translucent surfaces, soft cyan borders, and restrained glow; no external background assets or new runtime dependencies are needed. Login, verification, recovery, study chat, documents, analytics and account settings share the same palette. The layout preserves the resizable navigation rail, keyboard focus, mobile behavior, and reduced-motion settings. No backend or database change is required.

## Private tab sessions and study shortcuts

An independent tab or browser must sign in before loading any workspace content. Auth credentials belong to a tab-scoped sessionStorage area with a unique SDK key (including its cross-tab channel); the old project's browser-wide credentials are removed once encountered. Refreshing a signed-in tab keeps its session, which is validated with the auth service before opening the workspace. Supporting browsers also use a document-lifetime Web Lock to detect a copied live tab. Browsers that restore or clone sessionStorage without Web Locks may restore the same session. Account data stays on the server; the API uses verified bearer tokens, ownership filters and row-level security, and returns private, no-store responses. Signing out or receiving an unauthorized API response clears the workspace UI.

The four welcome cards now open a topic input. They create specific prompts for explanations, revision notes, comparisons or quizzes; ordinary typed questions remain supported, and the selected answer mode still determines use of attached materials.

## Agentic Hybrid RAG (v6.0)

Teach Buddy now plans attached-material searches using Gemini, uses the existing hybrid vector/keyword engine, assesses the retrieved evidence, and can autonomously perform a second targeted search or revise a rejected draft. A separate model verification call and deterministic source-ID validation gate grounded answers. The agent has no external tools beyond read-only retrieval, and its document scope is fixed by the user's authenticated chat.

General-only questions, exact PDF page requests, and whole-material summaries keep their optimized dedicated paths. The maximum search budget is two rounds/five queries, with at most two review/verification passes and a cooperative 120-second agent deadline. Existing chat attachments, vectors, users and saved answers remain unchanged; all new actions run within the current Gemini integration. The API returns actual processing metrics (not model reasoning); the health route reports `rag_strategy`. See [ARCHITECTURE.md](ARCHITECTURE.md) for the flow and constraints. Set `TEACH_BUDDY_AGENTIC=false` on Render if the additional free-tier API calls are unsuitable. Agent tests use synthetic data and mocked model requests.

## Download study summaries as PDF

Ask Teach Buddy to summarize the notes, PDF documents or lecture material attached to a chat. A **Download PDF** button appears below each completed answer (including previously saved answers). The PDF contains the generated answer, headings, lists, page numbers, and any cited document page or video timestamp. It is generated in the browser, without another AI request or a database change. Any coverage warning in the original summary is preserved in the PDF.

## Video upload with FFmpeg and Whisper (v6.1)

The authenticated composer has a dedicated **Video** button with two modes.
- **Speech only · Whisper:** the bundled FFmpeg binary extracts 16 kHz mono PCM audio; multilingual quantized Whisper tiny (whisper.cpp via pywhispercpp) translates speech into English with timestamps. It runs in a bounded, single-threaded child process, one speech job at a time. The model is pinned and SHA-256 verified, with no raw media or audio stored. Use short clips (up to 3 minutes and 20 MiB); tiny can mishear technical words or mixed languages.
- **Speech + visuals:** existing AI video analysis handles speech, slides, and visible content. It remains the full-video method and the default for ordinary file uploads. The existing per-file and total limits remain.
- Both routes embed and store the resulting text in the same private, chat-scoped vector database. Speech-only and visual versions of the same video have separate deduplication keys. No database migration is required. Speech extraction avoids a video-model transcription request, but embeddings and chat still use the configured AI service.
- Render builds with `pip install -r requirements.txt && python -m teach_buddy.whisper_video --prepare` to cache the verified quantized model. A missing cache is fetched on first speech request. The health endpoint reports package/binary and cache availability. No account upgrade is required; latency and recognition quality vary on free CPU.
