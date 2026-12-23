# Enterprise Multi-Source RAG — Final Report (12-Part)

Project: `Rag1` (working root `C:\Users\Navya\Desktop\Rag1\Rag1`)
Environment: Windows 11, CPU-only (no GPU), Ollama v0.32.5 (`qwen3:4b` generation,
`nomic-embed-text` embeddings), Pinecone vector store.

---

## 1. Executive Summary

Full-stack enterprise RAG application (FastAPI backend, React frontend) that
answers questions from PDFs/CSV/XLSX sources using Pinecone + BM25 hybrid
search, Reciprocal Rank Fusion (RRF), and a cross-encoder reranker, with local
Ollama generation. The goal was to run it correctly and acceptably fast on a
**CPU-only machine** while keeping the frozen retrieval architecture intact, and
to add a final **evidence/citation filtering** stage so only chunks that
materially grounded the answer are cited, with normalized confidence exposed to
the UI.

All objectives met: correct grounded answers, raw cross-encoder logits no longer
exposed, keyword-only hits dropped, cold/warm chat latency ~65 s / ~50 s on CPU.

## 2. Environment & Constraints

- **CPU-only**: no GPU; Ollama runs 100% CPU; `nvidia-smi` absent;
  `torch.cuda.is_available() == False`.
- **Ollama v0.32.5**: `qwen3:4b` (generation), `nomic-embed-text` (768-dim).
- **Pinecone**: index `querya-gemini-rag`, namespace `enterprise`; 7 KB files →
  81 pages → 149 chunks.
- **Frozen components**: Pinecone / BM25 / Hybrid / RRF / CrossEncoder pipeline
  must not change; filtering is layered on top.

## 3. Architecture

```
Frontend (React) ── axios ──> FastAPI backend
                              ├─ /knowledge/chat  (hybrid RAG)
                              ├─ /agent/chat      (planner + self-RAG)
                              └─ /knowledge/index (ingest)

Pipeline:
  Query → HybridRetrieval (Pinecone semantic + BM25 keyword)
       → RRF fusion → CrossEncoder rerank (top-k=8)
       → filter_by_relevance        (new — drop low-relevance tail)
       → LLM generate (Ollama qwen3:4b, /no_think, num_predict bound)
       → filter_by_grounding        (new — keep only chunks the answer cites)
       → citations + citation_details (normalized similarity_score)
```

Key services: `hybrid_search.py` (frozen pipeline), `providers/ollama.py`
(provider + `/no_think`), `evidence_filter.py` (new filter), `self_rag_service.py`
+ `agent_service.py` (agentic path), `structured_loader.py` (CSV/XLSX ingestion).

## 4. Retrieval Pipeline (frozen)

- **Semantic**: Pinecone cosine search with `nomic-embed-text` (768-dim).
- **Keyword**: BM25 over the indexed corpus (disk-cached).
- **Fusion**: Reciprocal Rank Fusion merges both result lists.
- **Rerank**: `cross-encoder/ms-marco-MiniLM-L-6-v2` scores the fused candidates;
  `HYBRID_RERANK_TOP_K=8` chunks are returned in context order.
- **Context budget**: `HYBRID_CONTEXT_CHARACTER_LIMIT` bounds what the LLM sees.

## 5. Evidence / Citation Filtering (newest task)

`backend/services/evidence_filter.py` — filename-agnostic, no hardcoded docs:

- **`filter_by_relevance`** — retain a chunk when it clears the rerank floor OR
  carries a strong semantic endorsement:
  - *Rerank endorsement*: sigmoid-normalized rerank confidence ≥
    `EVIDENCE_RELEVANCE_FLOOR` (0.10).
  - *Semantic endorsement*: `semantic_score` ≥ `EVIDENCE_SEMANTIC_ENDORSE_FLOOR`
    (0.60). This rescues dense table/section content the cross-encoder vetoes
    despite correct semantic retrieval (e.g. the PTO-tenure table ranks
    semantic #2 but rerank −4.44).
  - *Uniformly-low fallback*: when the reranker endorses nothing in the whole
    candidate set (best rerank confidence < floor), the semantic bar relaxes to
    `EVIDENCE_SEMANTIC_LOW_FLOOR` (0.50) so semantically retrieved evidence is
    kept. If nothing still clears a bar, the tightest relative cluster
    (`best × EVIDENCE_RELEVANCE_RELATIVE`) is kept.
  - Keyword-only BM25 hits (no semantic score, low rerank) are still dropped.
- **`filter_by_grounding`** — keep only chunks whose content terms overlap the
  generated answer at ≥ `EVIDENCE_GROUNDING_THRESHOLD` (0.10). The known
  "not found" fallback phrases always empty the citation list (generic words like
  "knowledge base"/"information" can no longer ground a citation).
- **`normalized_similarity`** — max of sigmoid-squashed rerank logits and clamped
  semantic score → a single 0..1 display confidence, consistent with the
  retention decision. The raw `rerank_score` is removed from the response.
- **Wiring**: `/knowledge/chat`, `chat_with_uploads`, `self_rag_service`, and
  `agent_service` all apply the filters and return only grounded `citation_details`.

## 6. Problems Found & Addressed

1. **Qwen3 reasoning trace** — `think:false` alone doesn't stop reasoning on
   Ollama; fixed with the `/no_think` suffix (confirmed via ollama/ollama#10809)
   plus `<think>` stripping in the provider.
2. **CPU latency** — unbounded decode + large prompts took minutes; bound
   `num_predict`, shrank context, raised timeouts.
3. **Unhelpful citations** — unbounded logits and keyword-only hits surfaced as
   citations; fixed by the evidence filter.
4. **Verbose answers** — qwen3:4b narrates; prompt hardened (residual is a model
   trait, see §10).
5. **Non-comparable scores** — semantic 0..1 vs unbounded logits; all evidence
   scores normalized to 0..1.
6. **Frontend assumed raw rerank score** — `citationUtils.js` now prefers
   normalized `similarity_score`.

## 7. Files Modified

| File | Change |
|---|---|
| `backend/services/evidence_filter.py` | **new** — relevance/grounding filters, normalized similarity |
| `backend/services/providers/ollama.py` | `/no_think`, think stripping, timing logs, `num_predict`/`temperature` |
| `backend/config.py` | `EVIDENCE_*`, `OLLAMA_NUM_PREDICT`, `OLLAMA_TEMPERATURE`, context limit |
| `backend/routers/knowledge_chat.py` | wired `filter_by_relevance` + `filter_by_grounding` |
| `backend/services/upload_session_service.py` | same wiring for uploads chat |
| `backend/services/self_rag_service.py` | `retrieve_fn` returns `(context, citations, citation_details)` |
| `backend/services/agent_service.py` | per-tool `citation_details` plumbing + grounding before response |
| `backend/services/chat_service.py` | hardened prompt (direct answer, no narration) |
| `frontend/src/utils/citationUtils.js` | prefer `similarity_score` over `rerank_score` |
| `frontend/src/services/api.js` | axios timeout 120 s → 600 s |
| `.env` / `.env.example` | tuning knobs documented |
| `tests/test_evidence_filter.py` | **new** — filter tests |
| `logs/measure_chat_latency.ps1`, `logs/verify_backend.ps1` | latency/verification scripts |

## 8. Verification

- **Unit tests**: `pytest` → **12 passed** (`test_hybrid_search.py`,
  `test_evidence_filter.py`, incl. semantic-endorsement rescue and relaxed
  low-floor retention).
- **E2E `/knowledge/chat`** (live, warm): "How many days of paid leave per year?"
  → answers **20/25/30 days by tenure**, citations `leave policy.pdf`,
  `HR handbook.pdf`; details expose `similarity_score` 0.61–1.0 (normalized),
  **no `rerank_score`** in the payload.
- **PTO-tenure regression (previously failing)**: "What is the annual PTO
  entitlement for a 5-year employee?" → **"25 Days (200 Hours)"**, citations
  `leave policy.pdf` + `HR handbook.pdf` (the `|20 Days (160 Hours)| 5 Days
  (40 Hours)` table chunk is retained via semantic endorsement, sim 0.706).
- **Employee directory**: "Who works in the HR department?" → answers
  **Rahul Sharma (HR Manager), Manoj Hegde, Aarav Sharma, Sneha Iyer,
  Nikhil Rao (Executive)**, cites `Employee_Directory.xlsx` + `HR handbook.pdf`.
- **Cross-domain rejection**: "What is the IT security policy for remote
  access?" cites only `ENTERPRISE IT SECURITY.pdf` + `HR handbook.pdf` — no
  leave/finance/doc leaks; leave queries never cite security docs.
- **Not-found handling**: queries the KB can't answer (e.g. "casual leave")
  return the exact fallback string and **empty citations** (generic-word
  overlap no longer grounds).
- **E2E `/agent/chat`**: "What is the annual PTO entitlement for a 5-year
  employee?" → `agent_action=rag`, answer **"25 Days (200 Hours)"**, grounded
  citations `leave policy.pdf` + `HR handbook.pdf`.

## 9. Performance & Latency

- **Measured**: cold ~65 s → warm ~50 s for a single `/knowledge/chat`
  (after tuning); 2-chat instrumented runs emitted exactly one
  `ollama_generate_completed` per chat — no duplicate app calls.
- **Bottleneck**: qwen3:4b CPU decode (~12–13 tok/s) dominates; prompt eval for
  the ~7k-char context is secondary.
- **Lever**: `OLLAMA_NUM_PREDICT=600` + `HYBRID_CONTEXT_CHARACTER_LIMIT=7000`
  keep generation bounded; `/no_think` removes reasoning-token overhead.

## 10. Known Limitations

- **Verbose narration**: qwen3:4b still writes preamble despite a strict prompt
  and `temperature=0.2`. Answers are correct and grounded; brevity is a model
  limitation (fix: better model or a summarization pass).
- **Reranker quality on tables**: ms-marco-MiniLM-L-6-v2 ranks structured table
  rows inconsistently (the PTO-tenure table scored rerank −4.44 while ranking
  semantic #2). The final filter treats the reranker as an endorsement signal,
  **not a veto**: semantic endorsement rescues the table chunk so the answer
  chunk is retained and cited. Residual risk remains if neither signal is strong
  (would improve with a table-aware reranker).
- **Directory "list-all" depth**: row chunks of `Employee_Directory.xlsx` often
  rerank below the top-8 context, so a generic "list all employees" query
  surfaces only the schema chunk; the model then correctly returns the
  fallback instead of hallucinating names. Queries targeting attributes
  (department, role) retrieve the rows and answer correctly.
- **Answer consistency**: depends on which chunks survive rerank + the context
  budget; the pipeline never hallucinates (prefers the fallback string).

## 11. Configuration Reference

| Env var | Default | Purpose |
|---|---|---|
| `OLLAMA_NUM_PREDICT` | unset | bound decode length (CPU) |
| `OLLAMA_TEMPERATURE` | unset | sampling temp (0.2 used) |
| `HYBRID_CONTEXT_CHARACTER_LIMIT` | 12000 | context budget sent to LLM |
| `EVIDENCE_RELEVANCE_FLOOR` | 0.10 | min rerank-normalized confidence to cite |
| `EVIDENCE_RELEVANCE_RELATIVE` | 0.25 | fallback cluster cutoff when nothing clears a bar |
| `EVIDENCE_SEMANTIC_ENDORSE_FLOOR` | 0.60 | semantic score that rescues a low-rerank chunk |
| `EVIDENCE_SEMANTIC_LOW_FLOOR` | 0.50 | relaxed semantic bar when reranker is uniformly low |
| `EVIDENCE_GROUNDING_THRESHOLD` | 0.10 | min answer/chunk content overlap |
| `EVIDENCE_MIN_CITATIONS` | 1 | fallback citation count |

## 12. How to Run & Next Steps

**Run**
```
python -m uvicorn backend.app:app --reload     # port 8000 (backend)
cd frontend && npm run dev                     # port 5173 (frontend)
powershell -File logs/measure_chat_latency.ps1 # timing/verification
python -m pytest -q                            # tests
```
Requires Ollama with `qwen3:4b` + `nomic-embed-text` and `PINECONE_API_KEY` in `.env`.

**Next steps**
- Swap qwen3:4b for a more instruction-following small model, or add a
  post-generation summarization pass for guaranteed concise answers.
- Table-aware reranking (or a structural prompt tweak) to fix table-chunk scoring.
- Frontend polish: render `similarity_score` as a confidence label in citation
  cards (field already wired).

---

# Sprint 3.1 — Enterprise AI Workspace (10-Part Deliverable)

## S1. Architecture Summary

Sprint 3.1 adds a persistent, workspace-isolated AI workspace on top of the
frozen Sprint 2 RAG core. The frontend now speaks to a single unified API,
`/workspace/*`, backed by SQLite persistence and the existing hybrid retrieval.

```
React (Enterprise/Upload workspace) ── axios ──> FastAPI /workspace/*
   ├─ conversations CRUD + search            → storage_service (SQLite)
   ├─ messages (persistent, memory-aware)    → chat + memory + evidence filter
   ├─ upload files per conversation          → upload_workspace_service
   ├─ memory search / recent                 → memory_service
   └─ KB manage (stats/add/replace/remove/reindex) → kb_service
```

Data flow for one message:

```
POST /conversations/{id}/messages
  → persist user msg → auto-title (first question)
  → build_memory_context (intent + cosine match + history)
  → workspace? upload → chat_with_conversation_files
               else  → hybrid retrieve → relevance filter
                      → generate_workspace_answer (memory-aware prompt)
                      → grounding filter → citations
  → persist assistant msg + citations → record_memory
```

## S2. Memory Architecture

- **Storage**: one digest `memory_entries` row per conversation in SQLite
  (`memory_entries.conversation_id` unique). Text = title + first user question
  + last 6 messages; embedding = packed float32 BLOB (`struct.pack`/`unpack`).
- **Intent**: `has_memory_intent` — generic regexes over "remember", "earlier",
  "we discussed", "yesterday/last session", "continue where" etc. No hardcoded
  topic/company strings.
- **Retrieval**: cosine similarity of the current question embedding against all
  stored entries (`MEMORY_TOP_K=3`); match list returned to the UI.
- **Use**: `build_memory_context` returns `memory_intent`, `memory_matches`,
  `history` (last `HISTORY_TURNS=4` exchanges) and `memory_context` (formatted
  digest), which is folded into `generate_workspace_answer`'s prompt.
- **Write**: `record_memory(conversation_id)` runs after every assistant answer,
  upserting the conversation's digest. One embedding per conversation per turn
  (CPU cost is the known tradeoff).

## S3. Storage Design

- **Engine**: stdlib SQLite at `data/querya.db` (`DATABASE_PATH`), single
  `ConversationStore` singleton with `check_same_thread=False` + `RLock`;
  `PRAGMA foreign_keys=ON` so conversation deletion cascades to messages,
  citations, files, and memory.
- **Schema**: `conversations`, `messages`, `citations`, `conversation_files`,
  `kb_documents`, `memory_entries`. `messages` stores `is_error` and metadata;
  `conversation_files` dedupes by SHA-256 content hash; `kb_documents` tracks
  per-file status/chunk_count/indexed_at.
- **API contract**: `storage` is the single source of truth for the whole
  workspace; upload filesystem (`uploads/{conversation_id}/`) mirrors DB rows.

## S4. Workspace Design

- **Enterprise workspace** = default Pinecone namespace + BM25 collection
  `enterprise`. Never sees uploads.
- **Upload workspace** = per-conversation folder `uploads/{conversation_id}/` +
  Pinecone namespace/BM25 collection `upload-{conversation_id}`. Never sees the
  enterprise index. Verified live both directions (Helios test: upload chat
  cited only the uploaded file; enterprise chat returned "couldn't find").
- **Isolation is enforced by collection/namespace identity**, not by filtering
  the prompt — no hardcoded names, keywords, or routing rules anywhere.

## S5. KB Management Design

- `kb_service`: `list_documents` (fs + persisted status), `get_stats` (with
  cheap `sync_status` from the persisted BM25 cache — no re-embed), `index_all`
  (clear default namespace + rebuild), `add_document`, `remove_document`,
  `replace_document`, `reindex_document` (cache-aware so reindexed files don't
  leave stale BM25 records).
- All operations are data-driven over `knowledge_base/`; unsupported extensions
  are rejected generically.

## S6. Files Modified (with reasons)

| File | Reason |
|---|---|
| `backend/services/storage_service.py` (new) | SQLite persistence core + `storage` singleton |
| `backend/services/memory_service.py` | semantic memory: intent/search/context/record |
| `backend/services/upload_workspace_service.py` (new) | per-conversation uploads, dedupe, auto-index |
| `backend/services/kb_service.py` (new) | enterprise KB add/remove/replace/reindex/stats |
| `backend/routers/workspace_router.py` (new) | unified 19-route workspace API |
| `backend/services/chat_service.py` | `generate_workspace_answer` (memory-aware) |
| `backend/services/pinecone_service.py` | `delete_by_filter`, `count_vectors` |
| `backend/services/agent_service.py`, `routers/agent_router.py` | email export uses persisted conversation transcript |
| `backend/app.py`, `backend/config.py`, `.env`, `.env.example` | router registration + persistence/memory knobs |
| `frontend/src/services/api.js` | workspace conversation/file/KB/memory calls |
| `frontend/src/context/AppContext.jsx` | workspace state replaces upload-session state |
| `frontend/src/hooks/useChat.js` | backend-backed conversations, persistence, memory-aware send |
| `frontend/src/hooks/useUploads.js` | per-conversation uploads + reindex |
| `frontend/src/components/{Sidebar,UploadPanel,KnowledgePanel,ChatWindow,MessageBubble,CitationCard,Header}.jsx`, `pages/{Chat,Landing}.jsx` | workspace UI, KB manager, evidence viewer wiring |
| `frontend/src/utils/citationUtils.js` | workspace-aware PDF URLs |
| `tests/test_workspace.py` (new) | storage/memory unit tests |

## S7. Validation Results

- **Backend tests**: `pytest -q` → **20 passed** (12 Sprint 2 + 8 new
  `tests/test_workspace.py` covering conversation CRUD/search, message+citation
  persistence, file dedupe, KB upsert, memory round-trip, intent detection).
- **Live smoke tests** (real backend): conversation create → auto-title →
  RAG answer with 2 citations persisted; upload workspace file → auto-index →
  isolated answer (1 citation = the uploaded file); enterprise chat did NOT cite
  the upload; memory search returned matching entries; KB stats 7/7 indexed,
  149 chunks.
- **Frontend**: `npm run build` clean; all 14 rewritten modules transform via
  vite dev without errors; both servers live (backend :8000, frontend :5173).

## S8. Limitations

- One memory digest per conversation, not per user (no auth/users yet).
- `record_memory` embeds each answer → extra CPU latency on CPU-only.
- Regenerate appends a new persisted user turn (no dedicated regenerate API).
- No pagination on conversation/message listing (limit defaults 100).
- `kb_service` reads `hybrid_search_service._cache` (private attr) to rebuild
  the BM25 corpus cheaply.

## S9. Sprint 3.2 Suggestions

- Per-user auth/tenancy over `storage` (foreign key `user_id` on conversations).
- Chunk-level (not digest-level) memory entries with BM25 + vector search.
- Streaming token responses for the persistent chat endpoint.
- Paginated conversation + message listing; message editing.
- Background index worker (queue) for KB `index_all` and uploads.
- `similarity_score` rendered as a confidence label in citation cards.

## S10. How to Run (Sprint 3.1)

```
python -m uvicorn backend.app:app --reload      # backend :8000 (DB auto-created)
cd frontend && npm run dev                       # frontend :5173
python -m pytest -q                              # 20 tests
```

DB file created at `data/querya.db` on first run; `data/` is auto-created.
Requires Ollama (`qwen3:4b`, `nomic-embed-text`), Pinecone, and the same `.env`
as Sprint 2 plus the new knobs documented in `.env.example`.

---

# Sprint 3.2 — Enterprise Security, Governance, Connectors & Admin (10-Part Deliverable)

## S3.2-1. Architecture Summary

Sprint 3.2 hardens the platform into a multi-tenant enterprise application:
authentication/RBAC/audit, prompt-injection defense, an extended SQLite
governance layer, knowledge-base versioning and health, long-term memory
lifecycle (expiry + dedup), workspace registry CRUD, a generic connector
framework with source-code ingestion, email-send logging, and a React admin
dashboard. All retrieval internals from Sprint 2 (Hybrid Search / BM25 / RRF /
CrossEncoder / Evidence Filtering / Self-RAG / Pinecone / citations / LLM
provider abstraction) are untouched.

```
Browser ── axios (JWT interceptor + refresh) ──> FastAPI
   ├─ /auth/login|refresh|logout|me|change-password        (scrypt + stdlib JWT)
   ├─ /workspace/*   conversations, memory, KB, workspaces  (RBAC-scoped)
   ├─ /connectors/*  CRUD + run + search                    (manager+)
   ├─ /email/*       send + log                             (auth; log manager+)
   └─ /admin/*       stats, users, audit, agent-events,     (admin)
                    email-log, session purge
   └─ SQLite `data/querya.db`: users, sessions, audit_log, agent_events,
      email_log, connectors, kb_versions, workspaces, workspace_members
```

Every protected route resolves the user via a dependency (`get_current_user`,
`get_optional_current_user`, `require_roles`, `require_rank`); the role ladder is
`viewer < employee < manager < admin`. All conversations carry `user_id` and are
scoped per user unless the caller is admin/manager.

## S3.2-2. Security Model

- **Password storage**: `hashlib.scrypt` with per-user random salt
  (`security_service.hash_password` / `verify_password`, constant-time compare).
- **Access tokens**: custom stdlib-only HMAC JWT (configurable `HS256`/`HS384`/
  `HS512` via `JWT_ALGORITHM`), expiring in `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`
  (15 by default; the legacy `JWT_ACCESS_TOKEN_MINUTES` name is still honoured).
  Tampered, malformed, expired, and algorithm-mismatched tokens are rejected.
  Tokens are accepted from `Authorization: Bearer` first, with the HttpOnly
  access cookie as a fallback.
- **Refresh tokens**: opaque 256-bit secrets stored server-side in `sessions`;
  rotated on every refresh (reuse of an old token invalidates the pair); revoked
  on logout, password change, password reset, and deactivation.
- **RBAC**: `require_rank("manager")` etc. enforced per endpoint; workspace
  membership is the second authorization dimension (`workspace_members`).
- **Audit trail**: `AuditMiddleware` records every non-GET request, and sensitive
  actions (login failures, user CRUD, password reset, KB writes) are recorded via
  `record_audit` — surfaced under `/admin/audit`.
- **Prompt-injection defense**: `defense_service.assess` classifies queries
  (instruction override, system-prompt reveal, context/data theft, separator
  spoofing, encoding evasion, role escalation, credential hunting). High-risk
  queries are blocked with a defensive response; medium-risk are flagged and
  allowed; the decision + reason persist to `agent_events`.

## S3.2-3. Storage & Schema (additions, additive migration)

New tables (auto-created by `_migrate` in `storage_service.py`):

| Table | Purpose |
|---|---|
| `users` | email (unique), scrypt hash, name, role, is_active, timestamps |
| `sessions` | opaque refresh tokens, expiry, user_agent, ip, revoked |
| `audit_log` | action, actor user_id, resource type/id, detail JSON, ip, timestamp |
| `agent_events` | agent action, plan, confidence, relevance, self-rag reason, citations count, risk level/reason, conversation |
| `email_log` | action, recipients, subject, status, error, sender user_id |
| `connectors` | name, type, JSON config, workspace, status, file/chunk counts, last_run_at, error |
| `kb_versions` | filename, action, chunk_count, size, timestamp |
| `workspaces` | name (unique), display_name, description, is_isolated, timestamps |
| `workspace_members` | workspace + user_id + role (PK: workspace,user_id) |

`conversations` gained `user_id` and `archived_at` (additive columns). New storage
methods: conversation archive/export/restore, user CRUD + credentials, session
lifecycle, audit/agent/email/connector/KB-version persistence, workspace
registry + membership, memory entry delete.

## S3.2-4. Long-Term Memory Lifecycle

- **Expiry**: `MEMORY_EXPIRY_DAYS` (90) — entries older than the window are
  excluded from search and removed by `prune_expired_memory`.
- **Dedup**: unchanged conversations are not re-embedded — `record_memory`
  refreshes only when the new digest differs (> 0.985 cosine from the stored
  entry); `search_memory` collapses near-duplicate hits (0.95 threshold) so
  results surface distinct conversations.
- **Relevance floor**: `MEMORY_MIN_SCORE` (0.18) drops low-similarity matches.

## S3.2-5. Workspace Registry & RBAC

- `GET /workspace/workspaces` returns the caller's workspaces (admins: all).
- Admin CRUD: `POST/PATCH/DELETE /workspace/workspaces` and
  `/workspace/workspaces/{name}/members` (add/list/remove). Data-plane
  workspaces (`enterprise`, `upload`) cannot be deleted or un-isolated.
- New workspaces are shared with every existing user at their global role.

## S3.2-6. Connectors & Source-Code Ingestion

- **`connector_service.py`**: generic `local_folder` and `git` connector types.
  Each run scans the source (excluded dirs always skipped: `.git`, `node_modules`,
  `venv`, `__pycache__`, build outputs), loads supported files (PDF/DOCX/TXT/
  CSV/XLSX + source code), chunks, embeds, and replaces the workspace-scoped
  namespace (`conn-{workspace}`) + BM25 collection.
- **`code_loader.py`**: extension-driven, language-agnostic source ingestion
  (Python, JS/TS, Java, Go, Rust, C/C++, C#, Ruby, PHP, SQL, JSON/YAML/TOML,
  HTML/CSS, Markdown) with UTF-8/latin-1 fallback and binary/empty-file skipping.
- **API**: `POST /connectors`, `GET /connectors`, `GET /connectors/{id}`,
  `PATCH/DELETE /connectors/{id}`, `POST /connectors/{id}/run`,
  `POST /connectors/{id}/search` (hybrid retrieval against the connector's
  collection). Create/run are manager+.

## S3.2-7. Knowledge-Base Versioning & Health

- `kb_service.get_health()`: live `pinecone` (via `count_vectors`), `bm25`
  (cache entries), `storage` status, and on-disk/vector document counts.
- Every `index_all` / `add` / `replace` / `reindex` / `remove` writes a
  `kb_versions` row; surfaced by `GET /workspace/kb/versions`.
- `GET /workspace/kb/health` exposes the health payload to the UI.

## S3.2-8. Frontend Changes

- **Auth**: `Login` page; `AuthContext` (token storage, user, theme); axios
  request interceptor attaches the bearer token, and the response interceptor
  performs one refresh-and-retry on 401, then clears tokens and routes to login.
  `ProtectedRoute` guards `/`, `/chat/:mode`, and `/admin`.
- **Dynamic workspaces**: `Landing` and `Sidebar` fetch `GET /workspace/workspaces`
  instead of hardcoding two modes; extra workspaces render as cards/buttons.
- **Admin dashboard** (`/admin`, admin-only): overview stats, user CRUD + reset
  password + enable/disable, workspace registry + membership management,
  connector CRUD + run, audit log, agent-event log (risk badges), email log, and
  expired-session purge.
- **Memory panel**: right-side tab (Knowledge | Memory) in the enterprise chat —
  recent digests + semantic memory search.
- **KB panel**: added system-health chips (pinecone/bm25/storage) and a version
  history list.
- **Theme toggle**: dark (default) ↔ light via `data-theme` on `<html>`; light
  mode inverts the rendered surface and re-inverts embedded media (a pre-render
  script in `index.html` prevents flash).
- **Header**: user chip, role, admin link (admin), theme toggle, sign-out.
- `npm run build` is clean (2325 modules).

## S3.2-9. Verification Results

- **Tests**: `pytest -q` → **45 passed** (previous 24 + 21 new: `test_security.py`
  [hashing, JWT round-trip/tamper/expiry, RBAC rank], `test_code_loader.py`
  [language mapping, empty/binary skip], `test_connectors.py` [scan filters,
  source collection, errors], `test_memory_expiry.py` [expiry bounds, dedup,
  prune]).
- **Live API smoke tests** (TestClient + real services): login (200),
  `GET /workspace/kb/health` (pinecone ok, bm25 149 entries, 7 documents),
  workspace create/list/members/patch/delete, connector run (2 files → 2 chunks,
  hybrid search + rerank returned the correct source), manager `GET /email/log`
  200 while viewer 403, admin endpoints 200 while viewer 403, `GET /workspace/kb/versions`
  200, `GET /workspace/memory/recent` 200.
- **RBAC**: viewer cannot access `/admin/*`, cannot write KB, cannot call
  `/email/log`; admin can. Refresh reuse after rotation → 401.

## S3.2-10. Limitations

- No cron/background scheduling for connectors — runs are manual via
  `POST /connectors/{id}/run` (a worker can be added later without API change).
- Session purge is manual (`DELETE /admin/sessions/expired`); a periodic sweep is
  a follow-up.
- Light theme is a rendered inversion, not a bespoke light palette; embedded PDF
  canvases are re-inverted so they read normally, but may look slightly shifted.
- Memory expiry is time-based only (no recency-boosted ranking yet).
- `kb_service.get_health` relies on Pinecone being reachable; on provider
  failure it reports `pinecone: error` but does not crash the endpoint.
- Connector run is synchronous and can be slow for large repos on CPU.

## S3.2-11. How to Run

```
python -m uvicorn backend.app:app --reload      # backend :8000 (auto-seeds users)
cd frontend && npm run dev                       # frontend :5173
python -m pytest -q                              # 45 tests
```

Sign in with a seeded account (provisioned from `data/seed_users.json`):
`admin@querya.local` / `admin-dev-password`, `manager@querya.local`,
`employee@querya.local`, `viewer@querya.local` (each `*-dev-password`).

# Sprint 4 - Multi-Source Enterprise RAG Ingestion & Automatic Synchronization

Built on the Sprint 3.2 platform (LLM: `nemotron-3-nano:30b-cloud`,
embeddings: `nomic-embed-text`, provider abstraction, hybrid retrieval, RBAC).

## S4-1. Central Ingestion Dispatcher

New `backend/services/ingestion_service.py` routes every file through a single
pipeline: detect → load → normalize → chunk → embed → index.

- **Supported formats (44 extensions, 6 categories)**
  - Documents: `.pdf`, `.docx`, `.txt`, `.rst`, `.md`
  - Data: `.csv`, `.xlsx`
  - Presentations: `.pptx`
  - Code: `.py .js .ts .jsx .tsx .java .c .cpp .h .hpp .cs .go .rs .rb .php
    .swift .kt .m .sh .bat .ps1 .sql .json .xml .yaml .yml .toml .ini .cfg
    .html .css .scss .less .vue .svelte`
  - Images: `.png .jpg .jpeg .webp`
- **Unified metadata**: every document is stamped with `source_file`,
  `source_type`, `content_type`, `file_extension`, `workspace`, `ingested_at`,
  and `content_hash` (SHA-256, streamed) — so citation metadata is consistent
  across every category.
- **Loaders**: new `image_loader.py` (PNG/JPG/JPEG/WEBP), `ppt_loader.py`
  (per-slide title/text/tables; was a 0-byte stub), `markdown_loader.py`
  (heading-section split for precise citations). Existing `pdf_loader`
  (evidence pages), `structured_loader` (CSV/XLSX schema + rows),
  `code_loader` (extension→language) are reused untouched.
- **Embedded image OCR**: images embedded in PDF pages, DOCX parts, and PPTX
  slides are OCR'd via `ocr_image_bytes` and surfaced as
  `text_origin=ocr|embedded_image_metadata`. When the OCR engine is absent the
  loader degrades gracefully to clearly-labeled metadata-only documents —
  the platform never claims visual understanding (text-only model).
- **Office lock files** (`~$*.docx` etc.) are excluded from ingestion.
- Unsupported files raise a generic error and never abort a batch
  (`load_files` skips per-file failures).

## S4-2. Automatic Synchronization (Content-Hash Re-Indexing)

`kb_service.compute_sync_plan` / `sync_knowledge_base` reconcile the filesystem
with the vector index, BM25 cache, and SQLite registry using streamed SHA-256:

- `add` — new file: chunk, embed, upload vectors, update BM25 cache + registry.
- `update` — modified file (hash differs): re-chunk, re-embed, replace vectors.
- `skip` — unchanged file: never re-embedded (no cost).
- `remove` — deleted file: vectors deleted by filter, BM25 cache entry dropped,
  registry record marked/removed, version history appended.

`GET /workspace/kb/sync-status` gives a cheap reconciliation report (new /
modified / deleted / unchanged counts, `needs_sync`); `POST /workspace/kb/sync`
executes the plan (manager+). All flows are generic — no document names,
paths, or query patterns are hardcoded.

## S4-3. Connector Integration Through the Dispatcher

`connector_service._load_connector_file` now delegates to
`ingestion_service.load_file`, so folder/Git/cloud connectors produce the same
normalized documents, category metadata, and embedded-image OCR as the KB
upload path. `config.connector_supported_extensions` default expanded to
include `.md .rst .pptx .png .jpg .jpeg .webp`. One bad file never aborts a
connector run.

## S4-4. API Endpoints (reuse existing auth/RBAC, no `/api` prefix)

- `GET  /workspace/kb/documents` — filesystem + registry merge with
  `status` (`indexed|pending|missing`), `source_type`, and `category`
  (Documents / Data / Presentations / Code / Images).
- `POST /workspace/kb/documents` — add (duplicate rejected), `.../replace`,
  `DELETE /workspace/kb/documents/{name}`, `POST .../reindex`.
- `GET  /workspace/kb/stats`, `GET /workspace/kb/health`,
  `GET /workspace/kb/versions`.
- `GET  /workspace/kb/sync-status` (authenticated),
  `POST /workspace/kb/sync` (manager+).

## S4-5. Frontend

- `KnowledgePanel`: documents show source category badges and source type;
  new **Auto Sync** card with new/modified/deleted counts, last check time, and
  a **Sync Now** button; upload/replace accept lists expanded to all 44
  extensions. `UploadPanel` (conversation-private workspace) is unchanged.

## S4-6. Storage

`kb_documents` gains additive columns `content_hash TEXT`, `mtime REAL`,
`source_type TEXT`, `last_synced_at TEXT` via additive migration; streaming
`file_path_hash` added beside `file_content_hash`; `upsert_kb_document` /
`_row_to_kb_document` extended.

## S4-7. Tests & Verification

- **New** `tests/test_ingestion_service.py` (20 tests): extension coverage,
  source-type/category mapping, and per-category loading (txt, markdown
  sections, code, image metadata fallback, pptx slides, csv/xlsx rows + schema,
  docx, pdf evidence pages, mixed `load_files`, unsupported → error); sync plan
  add/update/skip/remove including already-missing records; sync-status flags.
- **Full suite**: `pytest -q` → **65 passed** (45 prior + 20 new).
- **Frontend**: `npm run build` clean.
- **Live e2e** (TestClient + live Ollama + Pinecone): login → sync-status
  (200) → full `POST /kb/sync` (200) indexed 11 on-disk documents across all
  categories (PDF, DOCX, XLSX, PPTX, CSV, PNG, MD) → 0 pending → sync-status
  converges to `needs_sync: false`. Office `~$` lock file excluded.
- Model configuration unchanged: `nemotron-3-nano:30b-cloud` +
  `nomic-embed-text`.

## S4-8. How to Run

```
python -m uvicorn backend.app:app --reload      # backend :8000
cd frontend && npm run dev                       # frontend :5173
python -m pytest -q                              # 65 tests
```

Sign in as `admin@querya.local` → Chat → Knowledge Base panel → **Sync Now**,
or `POST /workspace/kb/sync` with a manager token.

---

# Sprint 5 — True Multimodal RAG (Qwen2.5-VL visual evidence)

## S5-1. Constraints honored

- **No platform replacement**: Nemotron (`nemotron-3-nano:30b-cloud`) stays the
  final answer generator, `nomic-embed-text` the embedding model, and Pinecone
  the only vector store. No second vector database was introduced.
- **Qwen2.5-VL is ingestion-time only**: it extracts visual evidence when a
  document/image is indexed. It never answers end-user questions.
- **OCR + vision together**: every image goes through both channels when the
  providers are reachable; results are merged into unified evidence chunks.
- **No fabrication**: answers are grounded in retrieved evidence; unreachable
  vision degrades to `vision_status=error`, never a crash or invented content.
- The existing hybrid retrieval (Pinecone semantic + BM25 + RRF + CrossEncoder
  rerank + evidence filter) and auto-sync pipeline are unchanged.

## S5-2. Configuration

- `backend/config.py`: `VISION_MODEL=qwen2.5vl:3b` (default), `VISION_CACHE_PATH=data/vision_cache.json`.
- `.env` unchanged (no `VISION_*` keys needed); live Ollama has
  `['qwen2.5vl:3b', 'nemotron-3-nano:30b-cloud', 'llama3.2:3b', 'nomic-embed-text:latest', 'qwen3:4b']`.

## S5-3. Files created / modified

| File | Change |
| --- | --- |
| `backend/services/providers/base.py` | vision provider protocol + registry |
| `backend/services/providers/ollama.py` | `OllamaVisionProvider` (base64 image → Qwen2.5-VL) |
| `backend/services/vision_service.py` | content-hash cache, fallback chain, timing |
| `backend/services/image_loader.py` | `_merge_evidence` / `extract_image_bytes_evidence` expose `text` + `text_origin`; OCR+vision merge; embedded-image extraction |
| `backend/services/ingestion_service.py` | embedded-image documents; pure-metadata embedded images skipped; OCR/vision origin tags |
| `backend/services/ppt_loader.py` | PPTX embedded-image evidence |
| `backend/services/query_routing.py` | `classify_query` (lightweight text/visual/mixed routing, no model calls) |
| `backend/services/agent_service.py` | `query_route` added to retrieval plan |
| `backend/services/evidence_filter.py` | `_is_visual_evidence`, labeled `[Visual Evidence]` blocks, `evidenceType` detail |
| `backend/services/hybrid_search.py` | `sourceType`/`textOrigin`/`evidenceType` on citation details; `location="Visual Evidence"` fallback |
| `backend/services/chat_service.py` | Nemotron prompt: TEXT vs VISUAL evidence rules (both generate paths) |
| `backend/services/storage_service.py` | `kb_documents` auto-migrated + `ocr_status`/`vision_status`/`vision_model` columns |
| `backend/services/kb_service.py` | `_image_status`, `_record_document` status propagation, `list_documents` exposure |
| `backend/routers/workspace_router.py` | `GET /workspace/kb/file/{filename}` (path-traversal-safe preview) |
| `frontend/src/services/api.js` | `kbFileUrl(filename)` |
| `frontend/src/components/KnowledgePanel.jsx` | image thumbnails, `StatusChip` OCR/Vision, `IMAGE_EXTENSIONS` |
| `frontend/src/components/CitationCard.jsx` | purple image icon + `Visual Evidence` badge |
| `tests/conftest.py` | autouse deterministic fake vision provider |
| `tests/test_vision.py` | 24 Sprint 5 tests |

## S5-4. Vision pipeline (ingestion time)

1. `image_loader` runs OCR and vision providers for every image (standalone or
   embedded in PDF/DOCX/PPTX); both can be live at once.
2. Vision output is cached by content hash (`data/vision_cache.json`) so
   unchanged images never re-infer.
3. Chunks are tagged `text_origin ∈ vision | ocr | ocr_and_vision |
   embedded_image_metadata`, `source_type=image`, and written through the
   existing embedding/Pinecone path with `vision_status` recorded in
   `kb_documents`.
4. Degradation contract: vision unreachable → `vision_status=error`; OCR
   unreachable → origin falls back to `vision`; image invalid → indexed empty,
   sync reports `failed`, no crash.

## S5-5. Retrieval / citation / sync / frontend

- **Evidence fusion**: visual chunks are wrapped as `[Visual Evidence]` blocks
  and carry `evidenceType: "visual"`; `_citation_location` returns
  `"Visual Evidence"` for image/vision chunks (after page/sheet/row/slide).
- **Routing**: `classify_query` tags the plan `text_only | visual | mixed` with
  no model calls; retrieval remains unchanged for all routes.
- **Sync**: unchanged add/update/skip/remove; `sync_status` preserves the new
  OCR/vision columns.
- **Frontend**: KB panel shows image thumbnails (open in new tab via
  `kbFileUrl`), per-document OCR/Vision `StatusChip`, and CitationCard renders a
  purple image icon + `Visual Evidence` badge for visual citations.

## S5-6. Tests & verification

- **New** `tests/test_vision.py` (24 tests) + `tests/conftest.py`: standalone
  image formats + unified evidence, metadata fallback, `vision_status=error`,
  cache-by-hash, PDF/DOCX/PPTX embedded images, routing, visual citation
  location + detail, Slide 5, mixed retrieval, workspace isolation, storage
  roundtrip, `list_documents` exposure, offline sync add/update/skip/remove,
  status preservation after resync, config defaults.
- **Full suite**: `pytest -q` → **89 passed** (65 prior + 24 new), 1 pre-existing
  langchain deprecation warning.
- `compileall backend` OK; `npm run build` OK (chunk-size warning only).

## S5-7. Live end-to-end validation (real Qwen2.5-VL + Pinecone + Nemotron)

- **A. Fresh Qwen run**: uncached analysis of `knowledge_base/floor_plan.png`
  (`qwen2.5vl:3b`, `status=ok`, `cached=False`, ~22–108 s inference; model
  output described the Querya floor map, per-floor departments, rooms,
  pantry/lounge, and common areas).
- **B. Re-index**: `reindex_document("floor_plan.png")` → 2 evidence chunks,
  `vision_status=ok`, `vision_model=qwen2.5vl:3b`, `ocr_status=unavailable`.
- **C. End-to-end query** ("Which floor is the Engineering department on?",
  same pipeline as `/knowledge/chat`): hybrid retrieval surfaced
  `Employee_Directory.xlsx` + `floor_plan.png`; Nemotron answered **"Floor 2"**;
  the `floor_plan.png` citation carried `location="Visual Evidence"`,
  `evidenceType="visual"`, `sourceType="image"`, `textOrigin="vision"`,
  `relevance=0.6329`.
- **D. Auto-sync roundtrip** against the real KB: add (1), skip-unchanged (12),
  update-modified (1), remove-deleted (1), 0 failed; clean state restored.

## S5-8. How to Run

```
python -m uvicorn backend.app:app --reload      # backend :8000
cd frontend && npm run dev                       # frontend :5173
python -m pytest -q                              # 89 tests
```

Sign in as `admin@querya.local` → Chat → upload/place an image in the
Knowledge Base → **Sync Now** → ask a question about what is visible in it; the
answer will cite the image with `location: Visual Evidence` and a purple
`Visual Evidence` badge in the citation card.

---

# Stabilization Sprint (Pre-Sprint 6 Master Fix)

## S6-1. Problem

Live validation exposed three failure classes on the real stack (Pinecone +
BM25/RRF/CrossEncoder + Nemotron + Qwen vision), all reproduced deterministically:

1. **Generation failures** — "Which employee works on which project?" and
   "Explain the leave policy in 200 words" returned *"The AI response service is
   temporarily unavailable. Please try again shortly."* Root cause: Nemotron is a
   reasoning model; with `OLLAMA_NUM_PREDICT=600` it spent the entire output
   budget on the `thinking` field and returned `response=''`,
   `done_reason=length`, `eval_count=600`. Raw Ollama returned HTTP 200 — so the
   failure was silent to the pipeline.
2. **Visual evidence dropped** — "Explain the floor plan" routed `visual` but the
   floor plan chunk (semantic rank 1, `rerank_score=-8.76`) never reached the
   model; "Where is AI Engineering located?" had semantic rank 18 and was cut by
   the rerank top-k. "Where is Security located?" worked (floorplan=True).
3. **Multi-source coverage** — complex questions could miss a required source
   when a single global top-k served all intents.

## S6-2. Root-cause verification (live diagnostics)

- Raw `/api/generate` for a routine question: `thinking` ≈ 2.4–4.4 k chars,
  `eval_count=600` (= `num_predict`), `response=""`.
- `num_predict=2048` → `response_len=1380`, `done_reason=stop`.
- `"think": false` (top-level payload key, accepted by Ollama) →
  `response_len=1354`, `eval_count=241`, `thinking_len=0` even at
  `num_predict=600` — the primary fix, no model change.
- Provider (`providers/ollama.py`) had no retry and raised a bare
  `RuntimeError` on empty responses; `llm_service.generate_text` retried
  unconditionally then wrapped everything in one undifferentiated message.

## S6-3. Fixes (no model / architecture / vector-store changes)

1. **Generation hardening** (`providers/ollama.py`, `providers/base.py`,
   `llm_service.py`):
   - Payload sends `"think": <OLLAMA_THINK_ENABLED>` (default `false`) so
     reasoning models spend the budget on the answer.
   - Output budget defaults to `OLLAMA_MAX_NUM_PREDICT` (2048) when unset and is
     floored at 512 so mid-answer truncation cannot silently produce empty text.
   - New error taxonomy on `ProviderError`: `EMPTY_RESPONSE`,
     `CONTEXT_TOO_LARGE`, `PROVIDER_UNAVAILABLE`, `INVALID_REQUEST`,
     `RATE_LIMITED`, `INVALID_RESPONSE`, `APPLICATION_ERROR` with a `retryable`
     flag. `llm_service` retries only transient codes (bounded); permanent
     failures (e.g. context overflow) surface immediately with a precise log.
2. **Visual preservation** (`hybrid_search.py`, `evidence_filter.py`):
   - `_rerank(..., visual_floor)` keeps image evidence whose *semantic* score
     clears `REQUIREMENT_VISUAL_SEMANTIC_FLOOR` even when the CrossEncoder ranks
     it below the top-k cut.
   - `_build_context(..., guarantee_visual=True)` admits the first visual chunk
     even when the context/chunk budget is exhausted, for `visual`/`mixed` routes.
   - `filter_by_relevance` judges visual evidence on the relaxed semantic floor
     (`min(EVIDENCE_SEMANTIC_LOW_FLOOR, REQUIREMENT_VISUAL_SEMANTIC_FLOOR)`),
     so image-understanding text is not vetoed by low CrossEncoder logits.
3. **Requirement-aware retrieval** (`query_requirements.py`, `hybrid_search.py`):
   - `analyze_query` derives deterministic retrieval requirements from the
     existing routing signals (sources named by the user + visual/mixed route),
     no model call. E.g. "which employee works on which project?" →
     `[employees, projects]`; "what does the floor plan show?" →
     `floor_plan (visual)`.
   - `retrieve(..., requirements=...)` runs one retrieval pass per requirement
     (top-k `REQUIREMENT_RETRIEVAL_K`) and *merges on top of* the global top-k so
     required sources are guaranteed representation without ever losing the
     standard result. Wired into `/knowledge/chat`, `/workspace/.../messages`,
     and the agent path.
4. **Word counts + no-source** (`chat_service.py`): `_length_directive` injects a
   bounded length rule when the question asks for N words/sentences/paragraphs;
   an empty context returns the not-found reply deterministically (no model
   call), honoring `MISSING_SOURCE_MESSAGE`.
5. **Diagnostics** (`routers/diagnostics_router.py`): manager-only
   `GET /diagnostics/trace?q=...` returns the full per-stage trace (semantic /
   keyword / rrf / reranked / ranked / final / post-filter) with scores, plus
   route, requirements, and effective settings — gated by `DIAGNOSTICS_ENABLED`.

## S6-4. Verification

- **Tests**: `pytest -q` → **105 passed** (89 prior + 16 new in
  `tests/test_stabilization.py`): think-flag payload, budget floor, empty/
  context-overflow/rate-limit error typing, retry semantics (transient retried,
  permanent not), requirement extraction (multi-source, visual route, general
  fallback), requirement-aware retrieval pulling both sources, visual-context
  guarantee, visual evidence retention past the CrossEncoder, word-count
  directive, deterministic no-source reply.
- **Live generation**: the two previously failing questions now return full
  non-empty answers (raw pipeline, real Ollama).
- **Live end-to-end** (real Pinecone + Ollama + CrossEncoder):
  - "Which employee works on which project?" → retrieved
    `project_allocation.xlsx` + `Employee_Directory.xlsx`; answered
    "EMP001 → Project Alpha, EMP002 → Project Alpha, ..." with grounded
    citations.
  - "Explain the floor plan" → answered with per-floor department/room layout,
    citing `floor_plan.png` (visual evidence).
  - "Where is AI Engineering located?" → "AI Engineering is located on Floor 2.",
    citing `floor_plan.png`.
- `npm run build` OK (existing chunk-size warning only).

## S6-5. New configuration

All new settings have defaults that preserve prior behavior unless overridden in
`.env`: `OLLAMA_THINK_ENABLED=false`, `OLLAMA_MAX_NUM_PREDICT=2048`,
`WORD_COUNT_TOLERANCE=0.25`, `MISSING_SOURCE_MESSAGE=""`,
`CONTEXT_DOCUMENT_SHARE=0.60`, `CONTEXT_VISUAL_GUARANTEE=true`,
`CONTEXT_MAX_CHUNKS=12`, `REQUIREMENT_MAX=4`, `REQUIREMENT_RETRIEVAL_K=4`,
`REQUIREMENT_VISUAL_SEMANTIC_FLOOR=0.45`, `DIAGNOSTICS_ENABLED=true`,
`DIAGNOSTICS_MAX_PREVIEW_CHARS=400`.




