"""Google Drive read-only OAuth and explicit-selection ingestion helpers."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import os
import random
import secrets
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from backend.config import settings
from backend.services.storage_service import storage

logger = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
DRIVE_API = "https://www.googleapis.com/drive/v3"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
GOOGLE_FOLDER_MIME = "application/vnd.google-apps.folder"
GOOGLE_EXPORTS = {
    "application/vnd.google-apps.document": (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".docx",
    ),
    "application/vnd.google-apps.presentation": (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".pptx",
    ),
    "application/vnd.google-apps.spreadsheet": (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".xlsx",
    ),
    "application/vnd.google-apps.drawing": ("image/png", ".png"),
}
MAX_DRIVE_ITEMS = 5000
MAX_DRIVE_FILE_BYTES = 32 * 1024 * 1024
MAX_DRIVE_DEPTH = 24
DRIVE_MAX_CONCURRENCY = max(1, min(8, int(os.getenv("GOOGLE_DRIVE_MAX_CONCURRENCY", "4") or 4)))
DRIVE_RETRY_ATTEMPTS = 3
FOLDER_CACHE_TTL_SECONDS = 60
IMPORT_JOB_RETENTION_SECONDS = 3600
MANIFEST_NAME = ".querya-drive-manifest.json"
TRANSIENT_STATUS_CODES = {408, 425, 429, 500, 502, 503, 504}


def _missing_oauth_variables() -> list[str]:
    """Names of required OAuth settings that are absent or blank. Never the values."""
    return [
        name
        for name in ("GOOGLE_DRIVE_CLIENT_ID", "GOOGLE_DRIVE_CLIENT_SECRET")
        if not os.getenv(name, "").strip()
    ]


def _oauth_config() -> tuple[str, str, str]:
    client_id = os.getenv("GOOGLE_DRIVE_CLIENT_ID", "").strip()
    client_secret = os.getenv("GOOGLE_DRIVE_CLIENT_SECRET", "").strip()
    redirect_uri = os.getenv(
        "GOOGLE_DRIVE_REDIRECT_URI",
        "http://127.0.0.1:8000/connectors/google-drive/oauth/callback",
    ).strip()
    missing = _missing_oauth_variables()
    if missing:
        raise RuntimeError("Google Drive OAuth is not configured. Set " + " and ".join(missing) + ".")
    return client_id, client_secret, redirect_uri


def _cipher() -> Fernet:
    secret = (os.getenv("GOOGLE_DRIVE_TOKEN_ENCRYPTION_KEY") or settings.jwt_secret_key or "").encode("utf-8")
    if not secret:
        raise RuntimeError("Set GOOGLE_DRIVE_TOKEN_ENCRYPTION_KEY or JWT_SECRET_KEY to encrypt Drive credentials.")
    key = base64.urlsafe_b64encode(hashlib.sha256(secret).digest())
    return Fernet(key)


def _seal_token(token: dict) -> str:
    return _cipher().encrypt(json.dumps(token, separators=(",", ":")).encode("utf-8")).decode("ascii")


def _open_token(ciphertext: str) -> dict:
    try:
        return json.loads(_cipher().decrypt(ciphertext.encode("ascii")))
    except (InvalidToken, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("Stored Google Drive credentials could not be decrypted. Check the token encryption key.") from exc


def allowed_frontend_origins() -> set[str]:
    """Origins the OAuth callback is allowed to talk back to.

    Only explicitly configured CORS origins qualify; the callback never accepts
    an origin supplied by an unauthenticated third party.
    """
    return {
        origin.strip().rstrip("/")
        for origin in settings.cors_allow_origins
        if origin and origin.strip() and origin.strip() != "*"
    }


def _validated_frontend_origin(origin: str | None) -> str | None:
    if not origin:
        return None
    candidate = origin.strip().rstrip("/")
    return candidate if candidate in allowed_frontend_origins() else None


def _validated_return_path(path: str | None) -> str | None:
    """A same-origin path only: no scheme, host, protocol-relative or control chars."""
    if not path:
        return None
    candidate = path.strip()
    if not candidate.startswith("/") or candidate.startswith("//"):
        return None
    if any(char in candidate for char in ("\r", "\n", "\\")) or len(candidate) > 512:
        return None
    return candidate


def oauth_start(
    user_id: str,
    workspace: str,
    frontend_origin: str | None = None,
    return_path: str | None = None,
) -> dict:
    client_id, _, redirect_uri = _oauth_config()
    _cipher()  # Fail before sending the user to Google if token encryption isn't configured.
    state = secrets.token_urlsafe(32)
    expires_at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 300))
    storage.create_google_drive_oauth_state(
        hashlib.sha256(state.encode()).hexdigest(),
        user_id,
        workspace,
        expires_at,
        _validated_frontend_origin(frontend_origin),
        _validated_return_path(return_path),
    )
    url = GOOGLE_AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": DRIVE_SCOPE,
        "access_type": "offline",
        "prompt": "consent select_account",
        "include_granted_scopes": "true",
        "state": state,
    })
    return {"authorization_url": url, "state": state}


async def oauth_finish(code: str, state: str) -> dict:
    consumed = storage.consume_google_drive_oauth_state(hashlib.sha256(state.encode()).hexdigest())
    if not consumed:
        raise ValueError("OAuth state is invalid or expired. Start the connection again.")
    try:
        client_id, client_secret, redirect_uri = _oauth_config()
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.post(GOOGLE_TOKEN_URL, data={
                "code": code,
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            })
            response.raise_for_status()
            token = response.json()
        if not token.get("access_token"):
            raise ValueError("Google did not return an access token.")
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
        storage.save_google_drive_credentials(consumed["user_id"], consumed["workspace"], _seal_token(token))
    except Exception as exc:
        # The state is single-use, so carry the callback target on the error for
        # the popup/redirect page instead of losing it.
        exc.drive_frontend_origin = consumed.get("frontend_origin")
        exc.drive_return_path = consumed.get("return_path")
        raise
    return {
        "user_id": consumed["user_id"],
        "workspace": consumed["workspace"],
        "frontend_origin": consumed.get("frontend_origin"),
        "return_path": consumed.get("return_path"),
    }


def oauth_cancel(state: str) -> dict | None:
    """Consume a state after Google reports denial, so the opener can be told."""
    if not state:
        return None
    return storage.consume_google_drive_oauth_state(hashlib.sha256(state.encode()).hexdigest())


def _refresh_token(token: dict) -> dict:
    """Exchange the stored refresh token for a fresh access token (blocking)."""
    refresh_token = token.get("refresh_token")
    if not refresh_token:
        raise ValueError("Google Drive authorization expired. Reconnect the account.")
    client_id, client_secret, _ = _oauth_config()
    response = httpx.post(GOOGLE_TOKEN_URL, data={
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }, timeout=20)
    response.raise_for_status()
    refreshed = response.json()
    token.update(refreshed)
    token["refresh_token"] = refresh_token
    token["expires_at"] = time.time() + int(refreshed.get("expires_in", 3600))
    return token


def _load_token(user_id: str, workspace: str) -> dict:
    ciphertext = storage.get_google_drive_credentials(user_id, workspace)
    if not ciphertext:
        raise ValueError("Connect Google Drive for this workspace first.")
    try:
        token = _open_token(ciphertext)
    except RuntimeError as exc:
        # Ciphertext from an older key can never be recovered; drop it so the
        # UI shows a reconnect prompt instead of a permanent hard error.
        storage.delete_google_drive_credentials(user_id, workspace)
        raise ValueError("Google Drive authorization is no longer readable. Reconnect Google Drive.") from exc
    if float(token.get("expires_at", 0)) <= time.time() + 60:
        try:
            token = _refresh_token(token)
        except ValueError:
            storage.delete_google_drive_credentials(user_id, workspace)
            raise
        storage.save_google_drive_credentials(user_id, workspace, _seal_token(token))
    return token


def _force_refresh_token(user_id: str, workspace: str) -> dict:
    """Refresh even when the recorded expiry looks valid (used after a 401)."""
    ciphertext = storage.get_google_drive_credentials(user_id, workspace)
    if not ciphertext:
        raise ValueError("Connect Google Drive for this workspace first.")
    token = _refresh_token(_open_token(ciphertext))
    storage.save_google_drive_credentials(user_id, workspace, _seal_token(token))
    return token


def is_connected(user_id: str, workspace: str) -> bool:
    return storage.get_google_drive_credentials(user_id, workspace) is not None


def get_connection_status(user_id: str, workspace: str) -> dict:
    # Presence-only diagnostic so the UI can tell "server not configured" apart from
    # "this user has not connected yet". Booleans only; values never leave the backend.
    oauth_configured = not _missing_oauth_variables()
    ciphertext = storage.get_google_drive_credentials(user_id, workspace)
    if not ciphertext:
        return {"connected": False, "status": "not_connected", "oauth_configured": oauth_configured}
    try:
        _load_token(user_id, workspace)
        return {"connected": True, "status": "connected", "oauth_configured": oauth_configured}
    except ValueError as exc:
        return {"connected": False, "status": "expired", "oauth_configured": oauth_configured, "message": str(exc)}
    except Exception as exc:
        return {"connected": False, "status": "error", "oauth_configured": oauth_configured, "message": str(exc)}


def _retry_delay(attempt: int, response: httpx.Response | None = None) -> float:
    delay = 0.5 * (2 ** attempt) + random.uniform(0, 0.25)
    if response is not None:
        header = response.headers.get("Retry-After")
        if header:
            try:
                delay = max(delay, float(header))
            except ValueError:
                pass
    return min(30.0, delay)


def _request_json(user_id: str, workspace: str, url: str, params: dict | None = None) -> dict:
    last_error: Exception | None = None
    for attempt in range(DRIVE_RETRY_ATTEMPTS):
        token = _load_token(user_id, workspace)
        try:
            response = httpx.get(
                url,
                params=params,
                headers={"Authorization": f"Bearer {token['access_token']}"},
                timeout=30,
            )
            if response.status_code in TRANSIENT_STATUS_CODES and attempt < DRIVE_RETRY_ATTEMPTS - 1:
                time.sleep(_retry_delay(attempt, response))
                continue
            response.raise_for_status()
            return response.json()
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = exc
            if attempt == DRIVE_RETRY_ATTEMPTS - 1:
                raise
            time.sleep(_retry_delay(attempt))
    raise last_error or RuntimeError("Google Drive request failed.")


_folder_cache: dict[tuple[str, str, str], tuple[float, dict]] = {}
_folder_cache_lock = threading.Lock()


def invalidate_folder_cache(user_id: str | None = None, workspace: str | None = None) -> None:
    with _folder_cache_lock:
        for key in list(_folder_cache):
            if (user_id is None or key[0] == user_id) and (workspace is None or key[1] == workspace):
                _folder_cache.pop(key, None)


def list_files(user_id: str, workspace: str, parent_id: str = "root", page_token: str | None = None) -> dict:
    """List one Drive folder page, short-caching first pages to cut repeat calls."""
    cache_key = (user_id, workspace, parent_id)
    if not page_token:
        with _folder_cache_lock:
            cached = _folder_cache.get(cache_key)
        if cached and time.time() - cached[0] < FOLDER_CACHE_TTL_SECONDS:
            return cached[1]
    query = f"'{parent_id.replace(chr(39), '')}' in parents and trashed = false"
    params = {
        "q": query,
        "pageSize": 100,
        "orderBy": "folder,name",
        "fields": "nextPageToken,files(id,name,mimeType,size,modifiedTime,parents,webViewLink)",
        "supportsAllDrives": "true",
        "includeItemsFromAllDrives": "true",
    }
    if page_token:
        params["pageToken"] = page_token
    result = _request_json(user_id, workspace, f"{DRIVE_API}/files", params)
    page = {"files": result.get("files", []), "next_page_token": result.get("nextPageToken")}
    if not page_token:
        with _folder_cache_lock:
            _folder_cache[cache_key] = (time.time(), page)
    return page


def _get_file(user_id: str, workspace: str, file_id: str) -> dict:
    return _request_json(user_id, workspace, f"{DRIVE_API}/files/{file_id}", {
        "fields": "id,name,mimeType,size,parents,modifiedTime",
        "supportsAllDrives": "true",
    })


def get_account(user_id: str, workspace: str) -> dict:
    """Connected Google account identity, for display only."""
    result = _request_json(
        user_id,
        workspace,
        f"{DRIVE_API}/about",
        {"fields": "user(displayName,emailAddress)"},
    )
    user = result.get("user") or {}
    return {"name": user.get("displayName", ""), "email": user.get("emailAddress", "")}


def _list_all_children(user_id: str, workspace: str, folder_id: str) -> list[dict]:
    children: list[dict] = []
    page_token = None
    while True:
        page = list_files(user_id, workspace, folder_id, page_token)
        children.extend(page["files"])
        if len(children) > MAX_DRIVE_ITEMS:
            raise ValueError("Selected Drive folders contain more than 5000 items.")
        page_token = page.get("next_page_token")
        if not page_token:
            return children


def _target_for(remote: dict, relative_parent: Path, destination: Path) -> Path:
    name = Path(remote.get("name") or "file").name or "file"
    mime = remote.get("mimeType", "")
    target = destination / relative_parent / name
    if mime in GOOGLE_EXPORTS:
        target = target.with_suffix(GOOGLE_EXPORTS[mime][1])
    elif mime.startswith("application/vnd.google-apps."):
        target = target.with_suffix(".txt")
    return target


class _RetryableDriveError(Exception):
    def __init__(self, message: str, response: httpx.Response | None = None):
        super().__init__(message)
        self.response = response


class _TokenProvider:
    """One token per import run, refreshed once even under concurrent 401s."""

    def __init__(self, user_id: str, workspace: str):
        self._user_id = user_id
        self._workspace = workspace
        self._token: dict | None = None
        self._generation = 0
        self._lock = asyncio.Lock()

    @property
    def generation(self) -> int:
        return self._generation

    async def get(self) -> str:
        token = self._token
        if token and float(token.get("expires_at", 0)) > time.time() + 30:
            return token["access_token"]
        async with self._lock:
            if not self._token or float(self._token.get("expires_at", 0)) <= time.time() + 30:
                self._token = await asyncio.to_thread(_load_token, self._user_id, self._workspace)
            return self._token["access_token"]

    async def force_refresh(self, seen_generation: int) -> str:
        async with self._lock:
            if seen_generation != self._generation and self._token:
                return self._token["access_token"]
            self._token = await asyncio.to_thread(_force_refresh_token, self._user_id, self._workspace)
            self._generation += 1
            return self._token["access_token"]


async def _download_one_async(
    client: httpx.AsyncClient,
    provider: _TokenProvider,
    remote: dict,
    destination: Path,
) -> None:
    mime = remote.get("mimeType", "")
    if mime.startswith("application/vnd.google-apps."):
        export_mime, _ = GOOGLE_EXPORTS.get(mime, ("text/plain", ".txt"))
        url = f"{DRIVE_API}/files/{remote['id']}/export"
        params = {"mimeType": export_mime}
    else:
        url = f"{DRIVE_API}/files/{remote['id']}"
        params = {"alt": "media", "supportsAllDrives": "true"}
    destination.parent.mkdir(parents=True, exist_ok=True)
    partial = destination.with_name(destination.name + ".part")
    last_error: Exception | None = None
    for attempt in range(DRIVE_RETRY_ATTEMPTS):
        generation = provider.generation
        token = await provider.get()
        try:
            async with client.stream(
                "GET",
                url,
                params=params,
                headers={"Authorization": f"Bearer {token}"},
                timeout=httpx.Timeout(connect=15, read=120, write=60, pool=30),
            ) as response:
                if response.status_code == 401:
                    await response.aread()
                    await provider.force_refresh(generation)
                    raise _RetryableDriveError("Google Drive rejected the access token; refreshed it.")
                if response.status_code in TRANSIENT_STATUS_CODES:
                    retryable = _RetryableDriveError(
                        f"Google Drive is temporarily unavailable (HTTP {response.status_code}).",
                        response,
                    )
                    await response.aread()
                    raise retryable
                response.raise_for_status()
                total = 0
                with partial.open("wb") as output:
                    async for block in response.aiter_bytes(1024 * 1024):
                        total += len(block)
                        if total > MAX_DRIVE_FILE_BYTES:
                            raise ValueError(
                                f"Drive file exceeds the 32 MB import limit: {remote.get('name', 'unnamed')}"
                            )
                        output.write(block)
            partial.replace(destination)
            return
        except ValueError:
            partial.unlink(missing_ok=True)
            raise
        except (httpx.TimeoutException, httpx.TransportError, _RetryableDriveError) as exc:
            partial.unlink(missing_ok=True)
            last_error = exc
            if attempt == DRIVE_RETRY_ATTEMPTS - 1:
                raise
            await asyncio.sleep(_retry_delay(attempt, getattr(exc, "response", None)))
    raise last_error or RuntimeError("Drive download failed.")


async def _download_selected_async(
    user_id: str,
    workspace: str,
    selected: list[dict],
    destination: Path,
    on_progress=None,
    should_skip=None,
    stats: dict | None = None,
    max_concurrency: int = DRIVE_MAX_CONCURRENCY,
) -> tuple[list[Path], list[dict]]:
    """Download only explicitly selected Drive IDs (recursing only chosen folders).

    Metadata is resolved with bounded concurrency, files are streamed with
    bounded concurrency, and transient Google errors are retried with backoff.
    """
    destination.mkdir(parents=True, exist_ok=True)
    if not selected or len(selected) > MAX_DRIVE_ITEMS:
        raise ValueError("Select between 1 and 5000 Drive files or folders to import.")
    files: list[Path] = []
    failures: list[dict] = []
    skipped: list[dict] = []
    visited: set[str] = set()
    pending: list[tuple[dict, Path]] = []
    semaphore = asyncio.Semaphore(max_concurrency)
    provider = _TokenProvider(user_id, workspace)

    def emit(**fields) -> None:
        if on_progress:
            try:
                on_progress(fields)
            except Exception:  # progress must never abort an import
                logger.debug("drive_progress_callback_failed", exc_info=True)

    def manifest_entry(remote: dict, relative: str) -> dict:
        return {
            "id": remote.get("id", ""),
            "name": remote.get("name", ""),
            "mime_type": remote.get("mimeType", ""),
            "size": remote.get("size"),
            "modified_time": remote.get("modifiedTime", ""),
            "relative_path": relative,
        }

    async def walk(file_id: str, relative_parent: Path, depth: int) -> None:
        if file_id in visited:
            return
        visited.add(file_id)
        if depth > MAX_DRIVE_DEPTH or len(visited) > MAX_DRIVE_ITEMS:
            raise ValueError("Selected Drive folders exceed the maximum import depth or file count.")
        async with semaphore:
            remote = await asyncio.to_thread(_get_file, user_id, workspace, file_id)
        name = Path(remote.get("name") or "file").name or "file"
        if remote.get("mimeType") == GOOGLE_FOLDER_MIME:
            children = await asyncio.to_thread(_list_all_children, user_id, workspace, file_id)
            emit(phase="discovering", discovered=len(visited) + len(pending))
            results = await asyncio.gather(
                *(walk(child["id"], relative_parent / name, depth + 1) for child in children),
                return_exceptions=True,
            )
            for child, result in zip(children, results):
                if isinstance(result, Exception):
                    failures.append({
                        "file_id": child.get("id", ""),
                        "file_name": Path(child.get("name") or "file").name,
                        "error": str(result),
                    })
            return
        if should_skip and should_skip(remote):
            skipped.append({
                "file_id": file_id,
                "file_name": name,
                "reason": "unchanged",
            })
            emit(phase="discovering", skipped=len(skipped))
            return
        pending.append((remote, relative_parent))

    roots = [str(item.get("id", "")) for item in selected]
    for file_id in roots:
        if not file_id or len(file_id) > 256:
            failures.append({"file_id": file_id, "error": "Invalid Drive file selection."})
            continue
        try:
            await walk(file_id, Path(), 0)
        except Exception as exc:
            failures.append({"file_id": file_id, "error": str(exc)})

    total = len(pending)
    emit(phase="downloading", total=total, completed=0, failed=len(failures), skipped=len(skipped))
    manifest: dict[str, dict] = {}
    download_semaphore = asyncio.Semaphore(max_concurrency)
    progress_lock = asyncio.Lock()

    async def download(remote: dict, relative_parent: Path) -> None:
        target = _target_for(remote, relative_parent, destination)
        async with download_semaphore:
            try:
                await _download_one_async(client, provider, remote, target)
                relative = target.relative_to(destination).as_posix()
                manifest[relative] = manifest_entry(remote, relative)
                files.append(target)
            except Exception as exc:
                failures.append({
                    "file_id": remote.get("id", ""),
                    "file_name": remote.get("name", "unnamed"),
                    "error": str(exc),
                })
            async with progress_lock:
                emit(
                    phase="downloading",
                    total=total,
                    completed=len(files),
                    failed=len(failures),
                    skipped=len(skipped),
                    current_file=remote.get("name", ""),
                )

    async with httpx.AsyncClient(follow_redirects=True) as client:
        await asyncio.gather(*(download(remote, parent) for remote, parent in pending))

    if manifest:
        manifest_path = destination / MANIFEST_NAME
        try:
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        except OSError:
            logger.debug("drive_manifest_write_failed", exc_info=True)
    if stats is not None:
        stats["skipped"] = skipped
        stats["discovered"] = len(visited)
    emit(phase="downloaded", total=total, completed=len(files), failed=len(failures), skipped=len(skipped))
    return files, failures


def _run_sync(coroutine):
    """Run an async helper from sync callers (routes, worker threads, tests)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    outcome: dict = {}

    def runner() -> None:
        try:
            outcome["value"] = asyncio.run(coroutine)
        except BaseException as exc:  # re-raised in the caller's thread
            outcome["error"] = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


def download_selected(
    user_id: str,
    workspace: str,
    selected: list[dict],
    destination: Path,
    on_progress=None,
    should_skip=None,
    stats: dict | None = None,
    max_concurrency: int = DRIVE_MAX_CONCURRENCY,
) -> tuple[list[Path], list[dict]]:
    """Synchronous entry point used by connectors and the import routes."""
    return _run_sync(
        _download_selected_async(
            user_id,
            workspace,
            selected,
            destination,
            on_progress=on_progress,
            should_skip=should_skip,
            stats=stats,
            max_concurrency=max_concurrency,
        )
    )


def _read_manifest(destination: Path) -> dict:
    path = destination / MANIFEST_NAME
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _existing_drive_files(conversation_id: str) -> dict[str, dict]:
    existing: dict[str, dict] = {}
    for record in storage.list_conversation_files(conversation_id):
        if record.get("status") != "indexed":
            continue
        info = (record.get("metadata") or {}).get("google_drive") or {}
        if info.get("file_id"):
            existing[info["file_id"]] = info
    return existing


def import_selected_into_conversation(
    user_id: str,
    conversation_id: str,
    selected: list[dict],
    destination: Path,
    on_progress=None,
) -> dict:
    """Download the selection, then ingest it through the shared upload pipeline.

    The upload path supplies validation, ZIP safety, format-aware extraction,
    chunking, embeddings, Pinecone and BM25 indexing. Nothing here bypasses it.
    """
    from backend.services.upload_workspace_service import upload_file

    def emit(**fields) -> None:
        if on_progress:
            try:
                on_progress(fields)
            except Exception:
                logger.debug("drive_progress_callback_failed", exc_info=True)

    existing = _existing_drive_files(conversation_id)

    def should_skip(remote: dict) -> bool:
        info = existing.get(remote.get("id", ""))
        modified = remote.get("modifiedTime")
        return bool(info and modified and info.get("modified_time") == modified)

    emit(phase="discovering", total=0, completed=0, failed=0, skipped=0)
    stats: dict = {}
    downloaded, download_failures = download_selected(
        user_id,
        "upload",
        selected,
        destination,
        on_progress=on_progress,
        should_skip=should_skip,
        stats=stats,
    )
    manifest = _read_manifest(destination)
    skipped_files = list(stats.get("skipped") or [])
    imported: list[dict] = []
    failed: list[dict] = list(download_failures)
    total = len(downloaded)

    for index, file_path in enumerate(downloaded, start=1):
        relative = file_path.relative_to(destination).as_posix()
        info = manifest.get(relative) or {}
        try:
            result = upload_file(conversation_id, file_path.name, file_path.read_bytes())
            file_info = result.get("file") or {}
            if result.get("status") == "indexed":
                if file_info.get("id"):
                    storage.merge_file_metadata(
                        file_info["id"],
                        {
                            "source": "google_drive",
                            "workspace": "upload",
                            "google_drive": {
                                "imported_via": "google_drive",
                                "original_name": file_path.name,
                                "file_id": info.get("id", ""),
                                "mime_type": info.get("mime_type", ""),
                                "modified_time": info.get("modified_time", ""),
                                "relative_path": relative,
                            },
                        },
                    )
                imported.append({
                    "filename": file_path.name,
                    "size": file_path.stat().st_size,
                    "chunks_indexed": result.get("chunks_indexed", 0),
                    "message": result.get("message", "Imported successfully."),
                })
            elif result.get("status") == "duplicate":
                skipped_files.append({
                    "file_id": info.get("id", ""),
                    "file_name": file_path.name,
                    "reason": result.get("message", "Already imported."),
                })
            else:
                failed.append({
                    "file_id": info.get("id", ""),
                    "file_name": file_path.name,
                    "error": result.get("message", "Import failed."),
                })
        except Exception as exc:
            failed.append({
                "file_id": info.get("id", ""),
                "file_name": file_path.name,
                "error": str(exc),
            })
        emit(
            phase="ingesting",
            total=total,
            completed=min(index, total),
            failed=len(failed),
            skipped=len(skipped_files),
            current_file=file_path.name,
        )

    result = {
        "conversation_id": conversation_id,
        "imported_count": len(imported),
        "failed_count": len(failed),
        "skipped_count": len(skipped_files),
        "imported_files": imported,
        "failed_files": failed,
        "skipped_files": skipped_files,
    }
    emit(phase="completed", status="completed", **{k: v for k, v in result.items() if k != "conversation_id"})
    return result


TERMINAL_JOB_STATUSES = {"success", "partial", "failed"}


class DriveImportJobManager:
    """In-process tracker for background Drive imports.

    Long imports (folders, ZIPs, large selections) run on a worker thread so the
    request returns immediately and the UI can poll real progress.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._threads: dict[str, threading.Thread] = {}

    def _prune(self) -> None:
        cutoff = time.time() - IMPORT_JOB_RETENTION_SECONDS
        for job_id in [
            job_id
            for job_id, job in self._jobs.items()
            if job["updated_at"] < cutoff and job["status"] in TERMINAL_JOB_STATUSES
        ]:
            self._jobs.pop(job_id, None)
            self._threads.pop(job_id, None)

    def start(self, user_id: str, conversation_id: str, selected: list[dict]) -> dict:
        job_id = uuid.uuid4().hex
        now = time.time()
        with self._lock:
            self._prune()
            self._jobs[job_id] = {
                "job_id": job_id,
                "user_id": user_id,
                "conversation_id": conversation_id,
                "status": "queued",
                "phase": "queued",
                "total": 0,
                "completed": 0,
                "failed": 0,
                "skipped": 0,
                "imported_count": 0,
                "failed_count": 0,
                "skipped_count": 0,
                "current_file": "",
                "message": "Queued.",
                "imported_files": [],
                "failed_files": [],
                "skipped_files": [],
                "created_at": now,
                "updated_at": now,
            }
            thread = threading.Thread(
                target=self._run,
                args=(job_id, user_id, conversation_id, selected),
                name=f"drive-import-{job_id[:8]}",
                daemon=True,
            )
            self._threads[job_id] = thread
        thread.start()
        return self.get(job_id) or {}

    def _run(self, job_id: str, user_id: str, conversation_id: str, selected: list[dict]) -> None:
        from tempfile import TemporaryDirectory

        def progress(event: dict) -> None:
            with self._lock:
                job = self._jobs.get(job_id)
                if not job:
                    return
                for key in ("phase", "total", "completed", "failed", "skipped", "current_file"):
                    if key in event and event[key] is not None:
                        job[key] = event[key]
                job["status"] = "failed" if event.get("phase") == "failed" else "running"
                job["updated_at"] = time.time()

        try:
            with TemporaryDirectory(prefix="querya-drive-import-") as tmpdir:
                result = import_selected_into_conversation(
                    user_id,
                    conversation_id,
                    selected,
                    Path(tmpdir),
                    on_progress=progress,
                )
            status = "partial" if (result["failed_count"] or result["skipped_count"]) else "success"
            message = (
                f"Imported {result['imported_count']} file(s), "
                f"failed {result['failed_count']}, skipped {result['skipped_count']}."
            )
            with self._lock:
                job = self._jobs.get(job_id)
                if not job:
                    return
                job.update(result)
                job.update({
                    "status": status,
                    "phase": "completed",
                    "message": message,
                    "updated_at": time.time(),
                })
        except Exception as exc:
            logger.error(
                "drive_import_job_failed",
                extra={"job_id": job_id, "conversation_id": conversation_id, "error": str(exc)},
                exc_info=True,
            )
            with self._lock:
                job = self._jobs.get(job_id)
                if job:
                    job.update({
                        "status": "failed",
                        "phase": "failed",
                        "message": str(exc),
                        "updated_at": time.time(),
                    })

    def get(self, job_id: str, user_id: str | None = None) -> dict | None:
        with self._lock:
            self._prune()
            job = self._jobs.get(job_id)
            if not job or (user_id is not None and job.get("user_id") != user_id):
                return None
            return {key: value for key, value in job.items() if key != "user_id"}

    def is_running(self, job_id: str) -> bool:
        with self._lock:
            thread = self._threads.get(job_id)
        return bool(thread and thread.is_alive())

    def wait_for_job(self, job_id: str, timeout: float = 60.0) -> dict | None:
        with self._lock:
            thread = self._threads.get(job_id)
        if thread:
            thread.join(timeout)
        return self.get(job_id)


drive_import_jobs = DriveImportJobManager()


