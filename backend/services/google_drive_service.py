"""Google Drive read-only OAuth and explicit-selection ingestion helpers."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken

from backend.config import settings
from backend.services.storage_service import storage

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


def oauth_start(user_id: str, workspace: str) -> str:
    client_id, _, redirect_uri = _oauth_config()
    _cipher()  # Fail before sending the user to Google if token encryption isn't configured.
    state = secrets.token_urlsafe(32)
    expires_at = time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(time.time() + 300))
    storage.create_google_drive_oauth_state(hashlib.sha256(state.encode()).hexdigest(), user_id, workspace, expires_at)
    return GOOGLE_AUTH_URL + "?" + urlencode({
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": DRIVE_SCOPE,
        "access_type": "offline",
        "prompt": "consent select_account",
        "include_granted_scopes": "true",
        "state": state,
    })


async def oauth_finish(code: str, state: str) -> dict:
    consumed = storage.consume_google_drive_oauth_state(hashlib.sha256(state.encode()).hexdigest())
    if not consumed:
        raise ValueError("OAuth state is invalid or expired. Start the connection again.")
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
    return {"user_id": consumed["user_id"], "workspace": consumed["workspace"]}


def _load_token(user_id: str, workspace: str) -> dict:
    ciphertext = storage.get_google_drive_credentials(user_id, workspace)
    if not ciphertext:
        raise ValueError("Connect Google Drive for this workspace first.")
    token = _open_token(ciphertext)
    if float(token.get("expires_at", 0)) <= time.time() + 60:
        refresh_token = token.get("refresh_token")
        if not refresh_token:
            storage.delete_google_drive_credentials(user_id, workspace)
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
        token["expires_at"] = time.time() + int(token.get("expires_in", 3600))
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


def _request_json(user_id: str, workspace: str, url: str, params: dict | None = None) -> dict:
    token = _load_token(user_id, workspace)
    response = httpx.get(url, params=params, headers={"Authorization": f"Bearer {token['access_token']}"}, timeout=30)
    response.raise_for_status()
    return response.json()


def list_files(user_id: str, workspace: str, parent_id: str = "root", page_token: str | None = None) -> dict:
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
    return {"files": result.get("files", []), "next_page_token": result.get("nextPageToken")}


def _get_file(user_id: str, workspace: str, file_id: str) -> dict:
    return _request_json(user_id, workspace, f"{DRIVE_API}/files/{file_id}", {
        "fields": "id,name,mimeType,size,parents,modifiedTime",
        "supportsAllDrives": "true",
    })


def _download_one(user_id: str, workspace: str, file: dict, destination: Path) -> None:
    token = _load_token(user_id, workspace)
    mime = file.get("mimeType", "")
    if mime.startswith("application/vnd.google-apps."):
        export_mime, suffix = GOOGLE_EXPORTS.get(mime, ("text/plain", ".txt"))
        url = f"{DRIVE_API}/files/{file['id']}/export"
        params = {"mimeType": export_mime}
        destination = destination.with_suffix(suffix)
    else:
        url = f"{DRIVE_API}/files/{file['id']}"
        params = {"alt": "media", "supportsAllDrives": "true"}
    with httpx.stream("GET", url, params=params, headers={"Authorization": f"Bearer {token['access_token']}"}, timeout=60) as response:
        response.raise_for_status()
        total = 0
        with destination.open("wb") as output:
            for block in response.iter_bytes(1024 * 1024):
                total += len(block)
                if total > MAX_DRIVE_FILE_BYTES:
                    raise ValueError(f"Drive file exceeds the 32 MB import limit: {file.get('name', 'unnamed')}")
                output.write(block)


def download_selected(user_id: str, workspace: str, selected: list[dict], destination: Path) -> tuple[list[Path], list[dict]]:
    """Download only explicitly selected Drive IDs (recursing only chosen folders)."""
    destination.mkdir(parents=True, exist_ok=True)
    if not selected or len(selected) > MAX_DRIVE_ITEMS:
        raise ValueError("Select between 1 and 5000 Drive files or folders to import.")
    files: list[Path] = []
    failures: list[dict] = []
    visited: set[str] = set()

    def collect(file_id: str, relative_parent: Path, depth: int = 0) -> None:
        if file_id in visited:
            return
        if depth > 24 or len(visited) >= MAX_DRIVE_ITEMS:
            raise ValueError("Selected Drive folders exceed the maximum import depth or file count.")
        visited.add(file_id)
        remote = _get_file(user_id, workspace, file_id)
        name = Path(remote.get("name", "file")).name
        if remote.get("mimeType") == GOOGLE_FOLDER_MIME:
            page_token = None
            children = []
            while True:
                page = list_files(user_id, workspace, file_id, page_token)
                children.extend(page["files"])
                page_token = page.get("next_page_token")
                if not page_token:
                    break
            for child in children:
                collect(child["id"], relative_parent / name, depth + 1)
            return
        target = destination / relative_parent / name
        if remote.get("mimeType", "").startswith("application/vnd.google-apps.") and Path(name).suffix == "":
            target = target.with_suffix(".txt")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            _download_one(user_id, workspace, remote, target)
            files.append(target)
        except Exception as exc:
            failures.append({"file_id": file_id, "file_name": name, "error": str(exc)})

    for selected_item in selected:
        file_id = str(selected_item.get("id", ""))
        if not file_id or len(file_id) > 256:
            failures.append({"file_id": file_id, "error": "Invalid Drive file selection."})
            continue
        try:
            collect(file_id, Path())
        except Exception as exc:
            failures.append({"file_id": file_id, "error": str(exc)})
    return files, failures
