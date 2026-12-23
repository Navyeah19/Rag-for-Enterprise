# Querya AI – Agentic AI-Based Multi-Source Retrieval-Augmented Generation System for Enterprise Knowledge Management

Querya AI is a full-stack enterprise knowledge management and Retrieval-Augmented Generation (RAG) platform built with **FastAPI** and **React**. It ingests heterogeneous enterprise documents, codebases, spreadsheets, presentations, and images, retrieves evidence using a hybrid **Pinecone (dense) + BM25 (sparse)** pipeline with **Reciprocal Rank Fusion (RRF)** and **cross-encoder reranking**, and generates grounded, citation-backed answers with interactive PDF evidence highlighting.

Beyond standard Q&A, Querya AI includes an **Agentic RAG** orchestrator (dynamic retrieval planning, Self-RAG verification, and long-term semantic conversation memory), an advisory **Change Impact & Risk Analyzer**, a **Google Drive** read-only OAuth connector, a **Gmail SMTP Email Assistant**, **semantic response caching**, and a built-in **Evaluation & Diagnostics Dashboard**.

---

## Table of Contents

- [Project Overview](#project-overview)
- [Problem Statement](#problem-statement)
- [Project Objectives](#project-objectives)
- [Key Features](#key-features)
- [System Architecture](#system-architecture)
- [Technology Stack](#technology-stack)
- [Project Folder Structure](#project-folder-structure)
- [System Requirements](#system-requirements)
- [Installation and Setup](#installation-and-setup)
  - [1. Clone the Repository](#1-clone-the-repository)
  - [2. Backend Setup](#2-backend-setup)
  - [3. Frontend Setup](#3-frontend-setup)
- [Environment Variable Configuration](#environment-variable-configuration)
  - [Backend Environment (`.env`)](#backend-environment-env)
  - [Frontend Environment (`frontend/.env`)](#frontend-environment-frontendenv)
  - [Required API Keys and External Services](#required-api-keys-and-external-services)
- [How to Run the Application](#how-to-run-the-application)
- [How to Use the Application](#how-to-use-the-application)
- [API Documentation](#api-documentation)
- [Testing Instructions](#testing-instructions)
- [Evaluation Framework](#evaluation-framework)
- [Security Considerations](#security-considerations)
- [Troubleshooting](#troubleshooting)
- [Screenshots & Demonstration Video](#screenshots--demonstration-video)
- [Future Enhancements](#future-enhancements)
- [Contributors](#contributors)
- [License](#license)

---

## Project Overview

Enterprise teams store operational knowledge across fragmented formats—PDF policies, Word contracts, Excel allocations, CSV incident logs, PowerPoint decks, Markdown notes, source code repositories, and diagrams. Traditional keyword search misses semantic intent, while naive LLM chatbots hallucinate or lack verifiable citations.

Querya AI unifies these sources into workspace-scoped retrieval pipelines backed by **Pinecone** and disk-cached **BM25**, paired with configurable local (**Ollama**, **Sentence-Transformers**) or cloud (**Google Gemini**, **Groq**) inference providers. Every answer is filtered for relevance and grounding, linked to exact document citations, and inspectable in an interactive evidence viewer.

---

## Problem Statement

1. **Fragmented Enterprise Knowledge:** Critical organizational data is spread across unstructured documents (PDF, DOCX, PPTX), structured tables (CSV, XLSX, Parquet), source code, and cloud drives.
2. **Retrieval Blind Spots:** Pure vector search struggles with exact identifiers (e.g., employee IDs, error codes, policy clauses), while pure keyword search misses paraphrased questions.
3. **LLM Hallucinations & Lack of Traceability:** Standard generative models can fabricate facts without linking claims back to verifiable source pages or bounding boxes.
4. **Operational Silos:** Teams need not only Q&A, but also impact analysis for proposed policy/project changes, email drafting from verified context, and quantitative evaluation of retrieval quality.

---

## Project Objectives

- Build a unified, multi-source ingestion pipeline supporting documents, spreadsheets, presentations, source code, images, and ZIP archives.
- Implement a hybrid retrieval architecture combining dense vector search (Pinecone) and sparse lexical search (BM25) via Reciprocal Rank Fusion (RRF) and cross-encoder reranking.
- Enforce evidence-based generation with citation filtering, entity grounding, and visual PDF evidence highlighting.
- Provide Agentic RAG capabilities (query planning, Self-RAG retries, and semantic conversation memory) alongside an advisory Change Impact Analyzer.
- Integrate enterprise workflows including Role-Based Access Control (RBAC), Google Drive OAuth import, Gmail SMTP drafting/sending, and deterministic RAG evaluation metrics.

---

## Key Features

### Multi-Source Document Ingestion
Centralized ingestion dispatcher (`backend/services/ingestion_service.py`) normalizing all supported formats into LangChain `Document` objects before chunking, embedding, and indexing:
- **Documents:** `.pdf` (via PyMuPDF with page, section, and bounding-box metadata), `.docx`, `.rtf`, `.md` / `.markdown`, `.txt`, `.rst`, `.log`
- **Structured Data:** `.csv`, `.tsv`, `.xlsx`, `.parquet` (with structured schema/row metadata for table-level and join queries)
- **Presentations:** `.pptx`
- **Source Code:** Multi-language code loader (`code_loader.py` supporting Python, JS/TS, Java, Kotlin, C/C++, etc.)
- **Images:** `.png`, `.jpg`, `.jpeg`, `.webp` with optional ingestion-time visual evidence extraction (`vision_service.py`)
- **Archives:** `.zip` ingestion with configurable size, file-count, depth, and compression-ratio safety limits (`zip_loader.py`)
- **Connectors & Uploads:** Enterprise knowledge base (`knowledge_base/`), per-conversation uploads (`/workspace/conversations/{id}/files`), and local folder / Git repository connectors (`connector_service.py`).

### Hybrid Retrieval (BM25 + Semantic Search)
- **Semantic Search:** Dense embeddings (default `models/all-MiniLM-L6-v2`, 384 dimensions via `sentence-transformers`; configurable for Ollama or Gemini) queried against Pinecone.
- **Keyword Search:** `BM25Okapi` (`rank-bm25`) persisted to `cache/bm25_corpus.json`.
- **Adaptive & Structured Retrieval:** Complexity-aware depth/context bonuses, multi-requirement sub-query splitting, and schema-planned structured record/join retrieval (`structured_query_planner.py`, `structured_joins.py`).

### Reciprocal Rank Fusion (RRF)
- Merges dense semantic hits and sparse BM25 hits using RRF (`HYBRID_RRF_K=60`, `HYBRID_FUSION_CANDIDATE_LIMIT=30`) so exact-match identifiers and semantic matches reinforce each other.

### Cross-Encoder Reranking
- Re-scores fused candidates using `cross-encoder/ms-marco-MiniLM-L-6-v2` (`HYBRID_RERANK_TOP_K=8`).
- Layered **evidence filtering** (`evidence_filter.py`) drops low-relevance tails and keyword-only noise while retaining strong semantic endorsements.

### Evidence-Based Response Generation
- Strict grounding prompts, entity grounding checks, and evidence contract validation (`evidence_contract.py`, `entity_grounding.py`).
- Supports **Server-Sent Events (SSE) streaming** via `/knowledge/chat/stream` and **automatic provider fallback chains** (e.g., Ollama → Groq → Gemini) via `llm_reliability.py`.

### Source Citations
- Normalizes citation metadata (`CitationCard.jsx`, `EvidenceViewer.jsx`) with filename, page/section location, and normalized relevance scores.
- Generates **full-page PDF evidence packets** (`/knowledge/evidence-pdf`, `/workspace/evidence-pdf`) with pale-pink (`#F8DDE6`) bounding-box highlights and traceability headers via `pdf_evidence_service.py`.

### Agentic RAG Capabilities
- **Dynamic Retrieval Planning (`planner_service.py`):** Decomposes queries and selects appropriate retrieval tools (vector, BM25, structured/join, visual, hybrid).
- **Self-RAG (`self_rag_service.py`):** Evaluates retrieved context sufficiency against configurable thresholds (`SELF_RAG_CONFIDENCE_THRESHOLD=0.55`, `SELF_RAG_RELEVANCE_THRESHOLD=0.50`) and retries retrieval up to `SELF_RAG_MAX_RETRIES=2` times.
- **Multi-Step Agent Orchestrator (`agent_service.py`):** Exposed at `/agent/chat`, combining voice/spell correction, planning, sufficiency checks, and email intent detection.
- **Long-Term Semantic Memory (`memory_service.py`):** Embeds conversation digests in SQLite so users can resume or recall earlier discussions across sessions.

### Change Impact Analyzer
- Read-only advisory service (`change_impact_service.py`, `/impact/analyze`, `/impact/compare`, `/change-impact` UI) that evaluates proposed changes or hypothetical scenarios against the knowledge base.
- Classifies impacts as `confirmed`, `inferred`, `potential`, or `unresolved` with full chunk traceability.
- Evaluates **7 explainable risk factors** using a deterministic heuristic (`0–100` score) while keeping evidence confidence (`HIGH` / `MEDIUM` / `LOW` / `NOT ASSESSED`) separate from risk.

### Semantic Caching
- `semantic_cache.py` caches grounded RAG responses using cosine similarity over MiniLM query embeddings to bypass retrieval, reranking, and LLM generation on repeat or paraphrased queries.
- Enforces strict safety exclusions: never caches user-specific upload sessions, memory queries, email commands, dynamic time/date queries, or record-predicate queries with differing identifiers/quantities.

### Evaluation and Monitoring
- **Deterministic Evaluation (`evaluation_metrics.py`):** Computes Faithfulness, Answer Relevancy, Context Precision, Context Recall, Citation Correctness, and measured Response Latency without requiring external judge dependencies.
- **Benchmark Runner & Admin UI (`EvaluationTab.jsx`, `/admin/evaluation/*`):** Run individual evaluation questions or full benchmark suites, inspect per-stage timings, and view persisted run results.
- **Diagnostics & Audit:** Request-level audit logging (`AuditMiddleware`), agent event logs, and retrieval trace diagnostics (`/diagnostics/trace`).

### Google Drive Integration
- Read-only OAuth 2.0 integration (`https://www.googleapis.com/auth/drive.readonly`) in `google_drive_service.py` and `GoogleDriveConnector.jsx`.
- Supports connecting an account, browsing Drive folders, exporting Google Workspace files (Docs → `.docx`, Sheets → `.xlsx`, Slides → `.pptx`, Drawings → `.png`), and importing selected files into the enterprise knowledge base or a specific conversation.

### Email Assistant
- Integrated Gmail SMTP client with `STARTTLS` (`email_service.py`, `EmailTab.jsx`, `/email/*`).
- Supports RAG-assisted email draft generation (`/email/generate-draft`), sending plain/HTML emails, emailing citations or conversation transcripts, and running non-destructive SMTP diagnostics (`/email/smtp-diagnostic`).

---

## System Architecture

```text
+-----------------------------------------------------------------------------+
|                        Frontend (React 18 + Vite + Tailwind)                |
|  Login | Workspaces | Chat (Enterprise/Upload/Agent) | Change Impact | Admin|
+--------------------------------------+--------------------------------------+
                                       | Axios + SSE (HttpOnly JWT + CSRF)
                                       v
+-----------------------------------------------------------------------------+
|                         FastAPI Backend (backend/app.py)                    |
|  AuditMiddleware  |  CORSMiddleware  |  RBAC (viewer/employee/manager/admin)|
+------+------------------+------------------+------------------+-------------+
       |                  |                  |                  |
       v                  v                  v                  v
+--------------+  +---------------+  +---------------+  +---------------------+
| Ingestion &  |  | Hybrid &      |  | Change Impact |  | Connectors & Tools  |
| Workspaces   |  | Agentic RAG   |  | Analyzer      |  | - Google Drive OAuth|
| - PDF/DOCX/  |  | - Semantic    |  | - 7-Factor    |  | - Local/Git Sync    |
|   CSV/XLSX/  |  |   Cache       |  |   Risk Score  |  | - Gmail SMTP Client |
|   PPTX/Code/ |  | - Planner &   |  | - Scenario    |  | - Image Gen/Annotate|
|   Img/ZIP    |  |   Self-RAG    |  |   Compare     |  | - Evaluation Runner |
+------+-------+  +-------+-------+  +-------+-------+  +----------+----------+
       |                  |                  |                     |
       +------------------+------------------+---------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|                    Retrieval, Reranking & Storage Layer                     |
|  - Dense Search: Pinecone (all-MiniLM-L6-v2, 384-dim)                       |
|  - Sparse Search: BM25Okapi (cache/bm25_corpus.json)                        |
|  - Fusion & Rerank: RRF (k=60) -> Cross-Encoder (ms-marco-MiniLM-L-6-v2)    |
|  - Persistence: SQLite (data/querya.db) for users, chats, memory, audits    |
+-----------------------------------------------------------------------------+
                                       |
                                       v
+-----------------------------------------------------------------------------+
|                        LLM & Vision Inference Providers                     |
|  Primary: Ollama (local HTTP) | Fallbacks: Groq (OpenAI-compat) / Gemini    |
+-----------------------------------------------------------------------------+
```

---

## Technology Stack

| Layer | Technologies |
| :--- | :--- |
| **Backend Framework** | Python 3.11+, FastAPI, Uvicorn, Pydantic |
| **Frontend Framework** | React 18, Vite 6, React Router DOM 7, Tailwind CSS 3 |
| **UI & Visualization** | Lucide React, Framer Motion, React Markdown, `remark-gfm`, `react-pdf`, `pdfjs-dist`, `react-dropzone`, `react-hot-toast` |
| **Vector Store & Retrieval** | Pinecone, `rank-bm25` (`BM25Okapi`), `sentence-transformers` (`all-MiniLM-L6-v2`, `cross-encoder/ms-marco-MiniLM-L-6-v2`), LangChain Core / Community / Text Splitters |
| **LLM & Vision Providers** | Ollama (local HTTP), Google GenAI (`google-genai`), Groq (OpenAI-compatible REST) |
| **Document Parsing** | PyMuPDF (`pymupdf`), `pypdf`, `docx2txt`, `openpyxl`, `pandas`, `python-pptx`, `Pillow` |
| **Database & Caching** | SQLite (`data/querya.db`), JSON disk cache (`cache/bm25_corpus.json`), in-memory semantic cache |
| **Security & Auth** | Standard-library `hashlib.scrypt` password hashing, HMAC-SHA256 JWT + HttpOnly cookies + CSRF protection |
| **Testing** | `pytest` (backend), `vitest` + `@testing-library/react` + `jsdom` (frontend) |

---

## Project Folder Structure

```text
Rag1/
├── backend/
│   ├── app.py                     # FastAPI application entrypoint & router registration
│   ├── config.py                  # Centralized environment configuration (Settings)
│   ├── benchmarks/
│   │   └── retrieval_benchmark.py # Retrieval-stage latency & relevance benchmark
│   ├── models/
│   │   └── evaluation.py          # Evaluation data models and metric definitions
│   ├── routers/                   # FastAPI route handlers
│   │   ├── admin_router.py        # Admin stats, users, audit logs, evaluation & benchmarks
│   │   ├── agent_router.py        # /agent/chat endpoint
│   │   ├── auth.py                # Login, refresh, logout, user management
│   │   ├── change_impact.py       # /impact/analyze & /impact/compare
│   │   ├── connector_router.py    # Google Drive OAuth & generic local/git connectors
│   │   ├── diagnostics_router.py  # /diagnostics/trace
│   │   ├── email_router.py        # /email/* drafting, sending, and SMTP diagnostics
│   │   ├── image_router.py        # /images/* generation and annotation
│   │   ├── knowledge_chat.py      # /knowledge/* indexing, chat, SSE streaming, evidence PDF
│   │   ├── upload.py              # /upload endpoint
│   │   ├── upload_session.py      # /upload/* session-scoped file endpoints
│   │   └── workspace_router.py    # /workspace/* conversations, files, KB, memory, workspaces
│   └── services/                  # Core business logic & providers
│       ├── providers/             # ollama.py, gemini.py, groq.py, sentence_transformers.py
│       ├── agent_service.py       # Agentic RAG orchestrator
│       ├── change_impact_service.py
│       ├── document_loader.py & *_loader.py  # Format-specific loaders
│       ├── email_service.py       # Gmail SMTP STARTTLS client
│       ├── evaluation_metrics.py & evaluation_service.py
│       ├── evidence_filter.py, evidence_contract.py, entity_grounding.py
│       ├── google_drive_service.py
│       ├── hybrid_search.py       # Semantic + BM25 + RRF + Cross-Encoder Reranking
│       ├── ingestion_service.py   # Central multi-source ingestion dispatcher
│       ├── llm_service.py & llm_reliability.py
│       ├── memory_service.py      # Long-term semantic conversation memory
│       ├── pdf_evidence_service.py# Pale-pink PDF evidence highlighting
│       ├── planner_service.py & self_rag_service.py
│       ├── security_service.py & defense_service.py
│       ├── semantic_cache.py
│       └── storage_service.py     # SQLite persistence layer
├── frontend/
│   ├── .env.example               # Frontend environment template
│   ├── package.json               # Node dependencies & Vite/Vitest scripts
│   ├── vite.config.js             # Vite dev server config (127.0.0.1:5173)
│   ├── vitest.config.js           # Vitest unit test config
│   └── src/
│       ├── App.jsx                # React Router routes & Auth/App providers
│       ├── components/            # ChatWindow, EvidenceViewer, CitationCard, EmailTab, EvaluationTab, GoogleDriveConnector, etc.
│       ├── context/               # AuthContext.jsx, AppContext.jsx
│       ├── hooks/                 # useChat.js, useUploads.js, useSpeechRecognition.js
│       ├── pages/                 # Login, Landing, Chat, ChangeImpact, Admin, About, Home
│       └── services/api.js        # Axios API client
├── Evaluation/                    # Evaluation datasets, audit scripts, and run outputs
├── docs/                          # Technical reports (FINAL_REPORT.md, HYBRID_SEARCH.md)
├── knowledge_base/                # Enterprise knowledge base source files
├── tests/                         # Pytest backend unit & integration test suite
├── .env.example                   # Backend environment template
├── requirements.txt               # Python dependencies
└── netlify.toml                   # Netlify frontend deployment configuration
```

---

## System Requirements

- **Operating System:** Windows 10/11, macOS, or Linux
- **Python:** 3.11 or higher (verified in this workspace with Python 3.11.9)
- **Node.js & npm:** Node.js 18+ (verified with Node v24.18.0)
- **Local LLM Runtime (if using default `LLM_PROVIDER=ollama`):** [Ollama](https://ollama.com/) running locally on port `11434`
- **External Accounts (as needed):**
  - **Pinecone** account and index (mandatory for vector retrieval)
  - **Google AI Studio** (`GOOGLE_API_KEY`) and/or **Groq** (`GROQ_API_KEY`) if using cloud LLM providers or fallbacks
  - **Google Cloud OAuth 2.0** credentials if using Google Drive integration
  - **Gmail Account with 16-character App Password** if using the Email Assistant

---

## Installation and Setup

### 1. Clone the Repository

```bash
git clone <your-repository-url>
cd Rag1
```

### 2. Backend Setup

Create and activate a Python virtual environment, then install the backend dependencies:

**Windows (PowerShell):**
```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

> **Note:** `sentence-transformers` and `pymupdf` are included in `requirements.txt`. By default, `EMBEDDING_MODEL=models/all-MiniLM-L6-v2` and `RERANKER_MODEL=cross-encoder/ms-marco-MiniLM-L-6-v2`. If the model directory is not already present under `models/`, `sentence-transformers` will download it from Hugging Face on first run.

### 3. Frontend Setup

Navigate to the `frontend` directory and install Node.js dependencies:

```bash
cd frontend
npm install
```

*(On Windows PowerShell, if script execution is restricted, use `npm.cmd install` instead of `npm install`.)*

---

## Environment Variable Configuration

### Backend Environment (`.env`)

Create a `.env` file in the project root directory by copying `.env.example`:

**Windows (PowerShell):**
```powershell
Copy-Item .env.example .env
```

**macOS / Linux:**
```bash
cp .env.example .env
```

Review and update `.env` with your credentials and provider choices:

| Variable | Description | Default / Example |
| :--- | :--- | :--- |
| `LLM_PROVIDER` | Primary generation provider (`ollama`, `gemini`, `groq`) | `ollama` |
| `LLM_MODEL` / `GENERATION_MODEL` | Primary chat model name | `nemotron-3-nano:30b-cloud` (or e.g. `qwen3:4b`) |
| `OLLAMA_BASE_URL` | Local Ollama server URL | `http://localhost:11434` |
| `EMBEDDING_PROVIDER` | Embedding backend (`sentence-transformers`, `ollama`, `gemini`) | `sentence-transformers` |
| `EMBEDDING_MODEL` | Embedding model path or ID | `models/all-MiniLM-L6-v2` |
| `EMBEDDING_DIMENSIONS` | Vector dimensions (must match Pinecone index!) | `384` |
| `PINECONE_API_KEY` | **Required** Pinecone API key | *(your key)* |
| `PINECONE_INDEX` | **Required** Pinecone index name | `querya-minilm-rag` |
| `RERANKER_MODEL` | Cross-encoder reranker model | `cross-encoder/ms-marco-MiniLM-L-6-v2` |
| `LLM_FALLBACK_CHAIN` | Optional ordered fallback providers | `groq,gemini` |
| `GOOGLE_API_KEY` | Required if using `gemini` as primary or fallback | *(your key)* |
| `GROQ_API_KEY` | Required if using `groq` as primary or fallback | *(your key)* |
| `JWT_SECRET_KEY` | Secret key for signing JWTs (recommended for persistence) | *(random secret)* |
| `AUTO_SEED_USERS` | Enable bootstrapping users from env/JSON on startup | `false` |
| `CORS_ALLOW_ORIGINS` | Allowed frontend origins for credentialed CORS | `http://127.0.0.1:5173,...` |
| `GOOGLE_DRIVE_CLIENT_ID` | Optional Google OAuth Client ID for Drive connector | *(optional)* |
| `GOOGLE_DRIVE_CLIENT_SECRET` | Optional Google OAuth Client Secret | *(optional)* |
| `GOOGLE_DRIVE_REDIRECT_URI` | OAuth callback URL | `http://127.0.0.1:8000/connectors/google-drive/oauth/callback` |
| `GMAIL_USERNAME` | Optional Gmail address for Email Assistant | *(optional)* |
| `GMAIL_APP_PASSWORD` | Optional 16-character Gmail App Password | *(optional)* |

### Frontend Environment (`frontend/.env`)

Create `frontend/.env` from `frontend/.env.example`:

**Windows (PowerShell):**
```powershell
Copy-Item frontend\.env.example frontend\.env
```

**macOS / Linux:**
```bash
cp frontend/.env.example frontend/.env
```

Contents of `frontend/.env.example`:
```env
VITE_API_URL=http://127.0.0.1:8000
```

> **Important:** Keep both the frontend (`127.0.0.1:5173`) and `VITE_API_URL` (`http://127.0.0.1:8000`) on `127.0.0.1` (rather than mixing `localhost` and `127.0.0.1`) so `SameSite=lax` HttpOnly auth cookies work reliably.

### Required API Keys and External Services

1. **Pinecone (Required):** Create an index in Pinecone with **cosine** metric and dimensions matching `EMBEDDING_DIMENSIONS` (`384` for `all-MiniLM-L6-v2`). Set `PINECONE_API_KEY` and `PINECONE_INDEX` in `.env`.
2. **LLM Provider (At least one required):**
   - **Local (Ollama):** Install Ollama, ensure it is running, and pull your configured `LLM_MODEL` (and `VISION_MODEL`, default `qwen2.5vl:3b`, if `VISION_ENABLED=true`).
   - **Cloud (Gemini / Groq):** Obtain API keys from Google AI Studio (`GOOGLE_API_KEY`) or Groq Console (`GROQ_API_KEY`).
3. **Google Drive (Optional):** Create an OAuth 2.0 Web Application client in Google Cloud Console with the Drive API enabled and add `http://127.0.0.1:8000/connectors/google-drive/oauth/callback` as an authorized redirect URI.
4. **Gmail SMTP (Optional):** Enable 2-Step Verification on your Google account, generate a 16-character App Password, and set `GMAIL_USERNAME` and `GMAIL_APP_PASSWORD` in `.env`.

---

## How to Run the Application

Run the backend and frontend in **two separate terminals** (plus Ollama if using local inference).

### Terminal 1: Start the Backend (FastAPI)

From the project root (`Rag1/`), with your Python virtual environment activated:

```bash
uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload
```

- Backend API will be available at: `http://127.0.0.1:8000`
- Health check: `http://127.0.0.1:8000/health`

### Terminal 2: Start the Frontend (React + Vite)

From the `frontend/` directory:

```bash
cd frontend
npm run dev
```
*(On Windows PowerShell if scripts are restricted: `npm.cmd run dev`)*

- Vite automatically opens `http://127.0.0.1:5173`.

---

## How to Use the Application

1. **Authentication & Seeding Users:**
   - By default, `AUTO_SEED_USERS` is `false` for security. To create an initial admin account locally, set `AUTO_SEED_USERS=true` along with `ADMIN_EMAIL`, `ADMIN_PASSWORD`, and `ADMIN_NAME` in `.env` (or configure `SEED_USERS_FILE` / `SEED_USERS_JSON`), start the backend once, and then sign in at `http://127.0.0.1:5173/login`.
2. **Workspaces (`/workspaces`):**
   - Choose between the **Enterprise Knowledge Base** workspace, **Upload Workspace** (per-conversation files), or custom team workspaces created by admins.
3. **Knowledge & Agentic Chat (`/chat/:mode`):**
   - Ask questions across ingested enterprise documents or upload files (PDF, DOCX, CSV, XLSX, PPTX, code, images, ZIP) directly into a conversation.
   - Inspect returned **Citation Cards**, open the **Evidence Viewer**, or export highlighted **PDF Evidence** packets.
   - Use the **Memory Panel** to recall past conversation digests or switch to **Agentic RAG** mode for multi-step planning and Self-RAG verification.
4. **Change Impact Analyzer (`/change-impact`):**
   - Enter a proposed policy change, resource reallocation, or incident scenario (or compare two scenarios) to generate a structured impact report with 7-factor deterministic risk scoring and chunk-level evidence.
5. **Admin & Integrations (`/admin`):**
   - **Users & Workspaces:** Manage RBAC roles (`viewer`, `employee`, `manager`, `admin`) and workspace memberships.
   - **Knowledge Base & Connectors:** Trigger KB indexing/sync, configure local/git connectors, or connect **Google Drive** via OAuth to browse and import Drive files.
   - **Email Assistant:** Generate RAG-backed email drafts, send citations/answers via Gmail SMTP, and test SMTP connectivity.
   - **Evaluation & Monitoring:** Run evaluation datasets, launch benchmarks, and inspect audit logs and agent events.

---

## API Documentation

FastAPI automatically generates interactive API documentation when the backend is running:

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **ReDoc:** `http://127.0.0.1:8000/redoc`

### Key API Route Groups

| Prefix | Router File | Key Endpoints |
| :--- | :--- | :--- |
| `/` & `/health` | `backend/app.py` | Service status and health check |
| `/auth` | `backend/routers/auth.py` | `POST /login`, `POST /refresh`, `POST /logout`, `GET /me`, user CRUD |
| `/knowledge` | `backend/routers/knowledge_chat.py` | `GET /documents`, `POST /index`, `POST /chat`, `POST /chat/stream` (SSE), `POST /evidence-pdf` |
| `/agent` | `backend/routers/agent_router.py` | `POST /chat` (Agentic RAG orchestrator) |
| `/workspace` | `backend/routers/workspace_router.py` | Conversations, per-conversation files, memory search, KB management, workspace RBAC |
| `/upload` | `backend/routers/upload.py`, `upload_session.py` | File upload, session indexing, session chat |
| `/impact` | `backend/routers/change_impact.py` | `POST /analyze`, `POST /compare` |
| `/connectors` | `backend/routers/connector_router.py` | Google Drive OAuth & import (`/google-drive/*`), local/git connector CRUD & sync |
| `/email` | `backend/routers/email_router.py` | `GET /config-status`, `GET /smtp-diagnostic`, `POST /generate-draft`, `POST /send`, `POST /send-citations` |
| `/images` | `backend/routers/image_router.py` | `GET /status`, `POST /generate`, `POST /annotate`, `GET /assets/{asset_id}` |
| `/admin` | `backend/routers/admin_router.py` | `/stats`, `/audit`, `/agent-events`, `/evaluation/*`, `/evaluation/benchmark/*` |
| `/diagnostics` | `backend/routers/diagnostics_router.py` | `GET /trace` |

---

## Testing Instructions

The repository includes automated test suites for both backend and frontend. *(Note: Full test execution requires your local virtual environment and Node dependencies; tests were not executed during documentation generation.)*

### Backend Tests (`pytest`)

From the project root (`Rag1/`) with `.venv` activated:

```bash
pytest
```

To run a specific test file:

```bash
pytest tests/test_semantic_cache.py
```

### Frontend Tests (`vitest`)

From the `frontend/` directory:

```bash
cd frontend
npm test
```

For watch mode:

```bash
npm run test:watch
```

### Retrieval Stage Benchmark

Measure vector, BM25, RRF, and reranker latencies using:

```bash
python -m backend.benchmarks.retrieval_benchmark
```

---

## Evaluation Framework

Querya AI implements a deterministic, local evaluation pipeline in `backend/services/evaluation_metrics.py` and `backend/services/evaluation_service.py` (without external judge dependencies like Ragas):

| Metric | Description |
| :--- | :--- |
| **Faithfulness** | Fraction of answer claim sentences whose content tokens are supported by retrieved context. |
| **Answer Relevancy** | Lexical coverage of query-scope content tokens in the generated answer. |
| **Context Precision** | Fraction of retrieved chunks relevant to the query tokens. |
| **Context Recall** | Fraction of usable ground-truth answer tokens present in retrieved context. |
| **Citation Correctness** | Verifies that cited sources match retrieved filenames or evidence text. |
| **Response Latency** | Measured end-to-end RAG latency in milliseconds. |

Datasets and reference ground-truth files are stored under `Evaluation/`. You can trigger single-question evaluations or full benchmark runs via the **Admin → Evaluation** tab or `/admin/evaluation/benchmark/start`.

---

## Security Considerations

- **Authentication & Sessions:** Uses HMAC-SHA256 JWT access tokens (`JWT_ALGORITHM=HS256` / `HS384` / `HS512`) paired with SHA-256 hashed refresh tokens stored in SQLite (`data/querya.db`), HttpOnly cookies, and CSRF token cookies.
- **Password Hashing:** Standard-library `hashlib.scrypt` with per-user 16-byte random salts (`security_service.py`).
- **Role-Based Access Control (RBAC):** Hierarchical roles (`viewer < employee < manager < admin`) enforced via FastAPI dependencies on protected routes.
- **Prompt-Injection Defense:** `defense_service.py` scans queries and untrusted retrieved content for instruction-override, system-prompt-reveal, and attack patterns, logging events and returning safe neutral responses for high-risk inputs.
- **Audit Trail:** `AuditMiddleware` records non-GET requests, and sensitive operations (logins, KB mutations, user changes, email sends) are explicitly logged.
- **Archive & Upload Safety:** `zip_loader.py` enforces maximum archive size, extracted size, file count, nesting depth, and compression-ratio limits to mitigate ZIP bombs.
- **CORS & Secret Hygiene:** Wildcard `*` CORS origins are rejected when credentials are enabled; `AUTO_SEED_USERS` defaults to `false` so no hardcoded demo credentials ship active by default.

---

## Troubleshooting

- **PowerShell blocks `npm` (`running scripts is disabled on this system`):**
  - Run `npm.cmd install` / `npm.cmd run dev` instead of `npm`, or enable local scripts for your user:
    ```powershell
    Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
    ```
- **Auth cookies not sticking / 401 after login in browser:**
  - Ensure you access the frontend at `http://127.0.0.1:5173` (not `localhost:5173`) to match `VITE_API_URL=http://127.0.0.1:8000`. Mixing `localhost` and `127.0.0.1` causes `SameSite` cookie mismatches.
- **Pinecone dimension mismatch error:**
  - Verify your Pinecone index dimension matches `EMBEDDING_DIMENSIONS` in `.env` (`384` for `models/all-MiniLM-L6-v2`, `768` for `nomic-embed-text`).
- **Ollama connection refused (`http://localhost:11434`):**
  - Confirm the Ollama service is running and the configured `LLM_MODEL` has been pulled (`ollama list`), or configure `LLM_PROVIDER=gemini` / `groq` with a valid API key.
- **Gmail SMTP authentication failed:**
  - Gmail requires a 16-character **App Password** (not your regular account password) with 2-Step Verification enabled. Use `GET /email/smtp-diagnostic` to verify `CONNECT → STARTTLS → AUTH`.
- **Google Drive OAuth `redirect_uri_mismatch`:**
  - Ensure `GOOGLE_DRIVE_REDIRECT_URI` in `.env` exactly matches the Authorized Redirect URI in Google Cloud Console (default: `http://127.0.0.1:8000/connectors/google-drive/oauth/callback`).

---

## Screenshots & Demonstration Video

> *Add screenshots and a walkthrough video of your running application here.*

- **Workspace & Chat UI:** `![Chat Interface](docs/screenshots/chat-ui.png)` *(placeholder)*
- **PDF Evidence Highlighting:** `![Evidence Viewer](docs/screenshots/evidence-viewer.png)` *(placeholder)*
- **Change Impact Analyzer:** `![Change Impact](docs/screenshots/change-impact.png)` *(placeholder)*
- **Admin & Evaluation Dashboard:** `![Admin Dashboard](docs/screenshots/admin-evaluation.png)` *(placeholder)*
- **Demonstration Video:** `[Watch Demo Video](https://your-video-link-here)` *(placeholder)*

---

## Future Enhancements

- Containerized deployment (`Dockerfile` and `docker-compose.yml`) for one-command backend, frontend, and Ollama orchestration.
- Additional cloud storage connectors (e.g., SharePoint, Confluence, Notion, Slack) using the existing `connector_service.py` framework.
- Automated CI/CD workflow (GitHub Actions) running `pytest` and `vitest` on every pull request.
- Asynchronous background worker queue (e.g., Celery or ARQ) for large-scale multi-gigabyte knowledge base indexing.

---

## Contributors

- Navyashri U H
- D M Moidin Mashook
- Monisha
- Venkat Sai N S

Project Guide: Dr. Anil B V

---

