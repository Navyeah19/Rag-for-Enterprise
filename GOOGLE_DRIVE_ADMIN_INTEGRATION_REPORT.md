# Google Drive import in Admin → Connectors, handing over to Upload File chat

Date: 2026-10-22
Scope: RAG1 (`C:\Users\Navya\Desktop\Rag1\Rag1`)

## Summary

The Google Drive connector card was moved out of the Upload File chat sidebar and into
Admin → Connectors. From Admin, an operator connects Drive with the existing server-side
OAuth popup, browses Drive, selects files and/or folders, and imports them. On a successful
import the app creates (or reuses) an Upload File conversation, ingests the files into that
conversation's upload workspace through the existing manual-upload path, and navigates the
user straight to `/chat/upload` with that conversation selected, so the documents are
immediately queryable with the normal chat/citation flow.

No backend endpoint, service, index or RAG stage was changed. The existing
`POST /connectors/google-drive/import-to-conversation` route already funnels Drive files
through `upload_workspace_service.upload_file(...)`, the exact function local uploads use.

## Files changed

Frontend only:

- `frontend/src/components/GoogleDriveConnector.jsx` (**new**) — the Drive card relocated from
  `UploadPanel`. Props: `conversationId` (optional) and `onImported({ conversationId, result })`.
  Same OAuth popup flow, same API functions, same file/folder browsing and selection.
  Additional behaviour:
  - When no `conversationId` is supplied (the Admin case) it calls
    `createConversation('upload', 'Google Drive import')` once and reuses that id for later
    imports in the same session.
  - Success/failure reporting names the failed files (up to three in the toast) and still hands
    off when some files imported.
  - When `imported_count === 0` it does **not** call `onImported`, so Admin never navigates to an
    empty chat.
  - Fixed a real pagination defect found by the new tests: the folder-load effect used to depend
    on `driveNextPageToken`, so "Load more" results were replaced by a re-fired first page. The
    page token now lives in a ref and `loadDriveFolder` has a stable identity.
- `frontend/src/components/UploadPanel.jsx` — Google Drive section removed (−196 lines, now
  249 lines). Dropzone, accepted-format list, storage bar, "Documents indexed & ready" banner,
  file list with re-index/remove, ingestion reports and Clear All / Clear Uploads are unchanged.
  It no longer imports `services/api` at all.
- `frontend/src/pages/Chat.jsx` — reads `location.state.driveImportConversationId` on the upload
  workspace, calls `selectConversation(id)`, then replaces the route with cleared state. The
  existing `activeConversationId` effect then fetches the file list. Dropped the two now-unused
  Drive props on `<UploadPanel />`.
- `frontend/src/pages/Admin.jsx` — `ConnectorsTab` renders `<GoogleDriveConnector />` above the
  existing "Create connector" form and connector grid (untouched), and navigates to
  `/chat/upload` with the handed-over conversation id.

Unchanged on purpose: `frontend/src/services/api.js` (Drive client functions reused as-is),
`backend/routers/connector_router.py`, `backend/services/google_drive_service.py`,
`backend/services/upload_workspace_service.py`, ingestion/zip/code loaders, retrieval,
reranking, embeddings, Pinecone config, LLM provider, cache, streaming and citation code.

Tests added:

- `frontend/src/components/__tests__/GoogleDriveConnector.test.jsx` — 18 tests
- `frontend/src/pages/__tests__/AdminConnectors.test.jsx` — 5 tests
- `frontend/src/pages/__tests__/ChatDriveHandoff.test.jsx` — 4 tests
- `frontend/src/components/__tests__/UploadPanel.test.jsx` — 4 tests
- `tests/test_google_drive_connector.py` — 6 tests appended (16 total in that file)

## Requirement mapping

1. **Drive removed from Upload chat, backend intact** — the connector UI lives only in Admin now;
   `UploadPanel` renders no Drive markup and makes no Drive calls. OAuth, the connector service,
   all five Drive routes and the import endpoint are untouched.
2. **Admin → Connectors** — the Drive card sits in the same tab as the existing connectors UI,
   which still renders and behaves as before (create form, run/delete, status, progress polling).
   Status badge (`Not connected / Connecting / Connected / Connection expired / Connection
   failed`), browse, breadcrumbs, multi-select, and import with loading + result panel.
   Credentials come only from the server environment (`GOOGLE_DRIVE_CLIENT_ID`,
   `GOOGLE_DRIVE_CLIENT_SECRET`, `GOOGLE_DRIVE_REDIRECT_URI`,
   `GOOGLE_DRIVE_TOKEN_ENCRYPTION_KEY`); there is no field to paste a secret — the new tests
   assert the card contains no password/secret inputs. If the env vars are missing the backend
   answers 503 with "Google Drive OAuth is not configured. Set GOOGLE_DRIVE_CLIENT_ID and
   GOOGLE_DRIVE_CLIENT_SECRET." and the card shows that text verbatim. No browser-cookie
   extraction anywhere.
3. **File types** — the gate is the same registry the manual uploader uses
   (`ingestion_service.is_supported` + `zip_loader`): PDF, DOCX, PPTX, XLSX, CSV/TSV, Parquet,
   TXT/LOG/MD/RST/RTF, JSON/XML/YAML/TOML/INI/properties, images (PNG/JPG/WEBP/GIF), source and
   config files (the full `CODE_EXTENSIONS` list plus `Dockerfile`, `Makefile`, `CMakeLists.txt`,
   `go.mod`, `go.sum`, `requirements.txt`, `.env.example`), and ZIP archives. Google-native Docs
   / Slides / Sheets / Drawings are exported by the backend to PDF/PPTX/XLSX/PNG. Unsupported
   items are listed as `· unsupported for import` with the checkbox disabled, and anything that
   still reaches the backend fails per-file with the server's own "Unsupported file type" message.
   ZIP members keep their relative paths (`src/util/helper.py`) and pass the existing safety
   checks; a traversal member makes the whole archive rejected rather than partially imported.
4. **After import** — conversation created/reused in the `upload` workspace, files ingested into
   that conversation, navigation to `/chat/upload` with the conversation selected, document list
   populated, content available to the existing retrieval path. Partial failures name the failed
   files while keeping the imported ones; zero imports never navigate.
5. **Isolation and security** — unchanged backend guards are what make this safe:
   `_require_workspace_access` + `_require_upload_conversation_access` (403 for another user's
   conversation, 400 for an enterprise conversation), per-conversation Pinecone namespace
   `upload-{conversation_id}` and BM25 collection of the same id, single-use hashed OAuth `state`,
   Fernet-encrypted tokens keyed per (user, workspace), and disconnect clearing the stored token.
   Responses and logs carry no access/refresh tokens or client secrets (asserted by the tests,
   which scan the bodies for those strings).
6. **Pipeline untouched** — imports reuse manual-upload ingestion, so there is exactly one
   upload RAG path and no Drive-specific index.

## Test results (actually run)

Frontend:

```
npm test -- --run
Test Files  20 passed (20)
     Tests  157 passed (157)
```

Baseline before this work was 16 files / 126 tests; the 4 new files add 31 tests. Includes the
pre-existing chat, citation, evidence, dashboard, evaluation, login and workspace suites — no
regressions.

```
npm run build   →  ✓ built in 9.85s
```

Backend (isolated per file; the repo's dev database is shared, see limitations):

```
tests/test_google_drive_connector.py    16 passed
tests/test_zip_ingestion.py              7 passed
tests/test_file_type_registry.py        78 passed
```

New backend coverage: 503 + exact message when OAuth env vars are missing (and no token material
in the response), connection status still readable without OAuth config, per-file failure
reporting with successes preserved, multi-file import landing only in the chosen conversation
while another user's conversation is untouched, ZIP import preserving archive-relative paths in
the ingestion report, and a traversal ZIP rejected with zero state left behind.

Live checks that were performed:

- Running backend (`127.0.0.1:8000`) serves all Drive routes and `GET …/oauth/start` returns
  401 without a token, so the auth wall is intact.
- Frontend production build compiles the relocated component.

## Limitations and pre-existing issues

- **No live Google Drive round trip.** Valid `GOOGLE_DRIVE_CLIENT_ID` / `GOOGLE_DRIVE_CLIENT_SECRET`
  and a reachable Google account are not available here, so the consent popup and a real
  download were not exercised end to end. Everything Drive-related above is mocked at the HTTP
  boundary, exactly the way the pre-existing backend suite does it.
- **The running backend is older than the code.** Its OpenAPI shows
  `/connectors/google-drive/import` but not `/import-to-conversation` (which exists at
  `backend/routers/connector_router.py:130`). A restart is needed before the flow can be
  verified against the live server; the dev server for the frontend was also not running, and
  Admin/Upload pages were not driven in a browser because they sit behind the login wall.
- **Pre-existing failures, unrelated to this change.** `tests/test_connectors.py` (7 failed) and
  `tests/test_code_ingestion_upload.py` (7 failed) fail against the repo's live
  `data/querya.db`, which already contains connector rows from earlier runs
  (`sqlite3.IntegrityError: UNIQUE constraint failed: connectors.name`) and BM25/vector path
  assertions that mismatch on absolute temp paths. Both files exercise backend code I did not
  modify. Separately, `backend/services/change_impact_service.py:1327` still raises
  `NameError: name 'scenario_lower' is not defined` (pre-existing; left alone because the Change
  Impact backend was declared out of scope).
- **Folder imports flatten names.** `download_selected` preserves Drive folder structure on disk,
  but `upload_file` records `Path(filename).name`, so a Drive *folder* of loose source files is
  stored by base filename; relative paths are preserved for ZIP archives, which is the supported
  way to import a project tree.
- **Stale hint text in the backend.** `connector_router.py:144` still says "Connect Google Drive
  in Upload File mode before importing files." Drive is now connected from Admin. Left as-is to
  honour "backend behavior unchanged"; it only surfaces when a user imports while disconnected,
  and the frontend card already explains where to connect. Worth a one-word follow-up.
- The two UI screenshots referenced in the request were not delivered to this session, so the
  card's look follows the existing Admin connector-card styling and the previous Drive markup.
- Nothing was committed or pushed.
