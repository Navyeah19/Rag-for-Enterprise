"""Persistent conversation and workspace storage.

Everything is stored in a single SQLite database (``data/querya.db`` by
default) so conversations, messages, citations, per-conversation uploaded
files, knowledge-base document state and memory entries survive every kind of
restart. No in-memory state is used for persistence.

All access goes through the ``storage`` singleton so the schema is managed in
exactly one place. The schema is fully generic — there are no hardcoded
conversation, file, or workspace names.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path
import threading
from threading import RLock
from typing import Any

from backend.config import settings

_REFRESH_HASH_PREFIX = "sha256:"


def hash_refresh_token(token: str) -> str:
    """Hash an opaque refresh token before it is persisted.

    Refresh tokens are high-entropy random values, so a fast SHA-256 digest is
    sufficient and lets lookups stay indexed. The prefix distinguishes hashed
    rows from legacy plaintext rows during migration.
    """
    return f"{_REFRESH_HASH_PREFIX}{hashlib.sha256(token.encode('utf-8')).hexdigest()}"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL DEFAULT 'New Chat',
    workspace   TEXT NOT NULL DEFAULT 'enterprise',
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL,
    metadata    TEXT NOT NULL DEFAULT '{}',
    user_id     TEXT,
    archived_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL,
    content          TEXT NOT NULL,
    timestamp        TEXT NOT NULL,
    is_error         INTEGER NOT NULL DEFAULT 0,
    feedback         TEXT,
    metadata         TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, timestamp);

CREATE TABLE IF NOT EXISTS citations (
    id             TEXT PRIMARY KEY,
    message_id     TEXT NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
    document_name  TEXT NOT NULL,
    detail         TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_citations_message ON citations(message_id);

CREATE TABLE IF NOT EXISTS conversation_files (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    filename         TEXT NOT NULL,
    file_path        TEXT NOT NULL,
    size             INTEGER NOT NULL DEFAULT 0,
    content_hash     TEXT NOT NULL,
    status           TEXT NOT NULL DEFAULT 'indexed',
    uploaded_at      TEXT NOT NULL,
    metadata         TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_files_conversation ON conversation_files(conversation_id);

CREATE TABLE IF NOT EXISTS kb_documents (
    filename     TEXT PRIMARY KEY,
    path         TEXT NOT NULL,
    size         INTEGER NOT NULL DEFAULT 0,
    chunk_count  INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT 'indexed',
    indexed_at   TEXT,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_entries (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    text             TEXT NOT NULL,
    embedding        BLOB NOT NULL,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memory_conversation ON memory_entries(conversation_id);

CREATE TABLE IF NOT EXISTS users (
    id            TEXT PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    name          TEXT NOT NULL DEFAULT '',
    role          TEXT NOT NULL DEFAULT 'viewer',
    is_active     INTEGER NOT NULL DEFAULT 1,
    created_at    TEXT NOT NULL,
    updated_at    TEXT NOT NULL,
    metadata      TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

CREATE TABLE IF NOT EXISTS sessions (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    refresh_token TEXT NOT NULL,
    expires_at    TEXT NOT NULL,
    revoked       INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL,
    user_agent    TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_refresh ON sessions(refresh_token);

CREATE TABLE IF NOT EXISTS audit_log (
    id            TEXT PRIMARY KEY,
    user_id       TEXT,
    action        TEXT NOT NULL,
    resource_type TEXT,
    resource_id   TEXT,
    detail        TEXT NOT NULL DEFAULT '{}',
    ip            TEXT,
    created_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_audit_resource ON audit_log(resource_type, resource_id);
CREATE INDEX IF NOT EXISTS idx_audit_user ON audit_log(user_id);

CREATE TABLE IF NOT EXISTS agent_events (
    id               TEXT PRIMARY KEY,
    conversation_id  TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    message_id       TEXT,
    agent_action     TEXT,
    plan             TEXT NOT NULL DEFAULT '{}',
    confidence       REAL,
    relevance        REAL,
    self_rag_reason  TEXT,
    citations_count  INTEGER NOT NULL DEFAULT 0,
    risk_level       TEXT,
    risk_reason      TEXT,
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agent_events_conversation ON agent_events(conversation_id);
CREATE INDEX IF NOT EXISTS idx_agent_events_time ON agent_events(created_at);

CREATE TABLE IF NOT EXISTS email_log (
    id          TEXT PRIMARY KEY,
    user_id     TEXT,
    action      TEXT NOT NULL,
    recipient   TEXT,
    subject     TEXT,
    status      TEXT NOT NULL,
    error       TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_email_log_user ON email_log(user_id);

CREATE TABLE IF NOT EXISTS connectors (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL UNIQUE,
    type             TEXT NOT NULL,
    config           TEXT NOT NULL DEFAULT '{}',
    workspace        TEXT NOT NULL DEFAULT 'enterprise',
    status           TEXT NOT NULL DEFAULT 'pending',
    file_count       INTEGER NOT NULL DEFAULT 0,
    chunk_count      INTEGER NOT NULL DEFAULT 0,
    processed_chunks INTEGER NOT NULL DEFAULT 0,
    total_chunks     INTEGER NOT NULL DEFAULT 0,
    current_step     TEXT NOT NULL DEFAULT '',
    last_run_at      TEXT,
    error            TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS google_drive_credentials (
    user_id          TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace        TEXT NOT NULL,
    token_ciphertext TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    PRIMARY KEY (user_id, workspace)
);

CREATE TABLE IF NOT EXISTS google_drive_oauth_states (
    state_hash  TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace   TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS kb_versions (
    id          TEXT PRIMARY KEY,
    filename    TEXT NOT NULL,
    action      TEXT NOT NULL,
    size        INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_kb_versions_filename ON kb_versions(filename);

CREATE TABLE IF NOT EXISTS workspaces (
    name         TEXT PRIMARY KEY,
    display_name TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    is_isolated  INTEGER NOT NULL DEFAULT 1,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS workspace_members (
    workspace  TEXT NOT NULL REFERENCES workspaces(name) ON DELETE CASCADE,
    user_id    TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL DEFAULT 'viewer',
    PRIMARY KEY (workspace, user_id)
);

CREATE TABLE IF NOT EXISTS image_assets (
    asset_id         TEXT PRIMARY KEY,
    user_id          TEXT,
    workspace        TEXT NOT NULL DEFAULT 'enterprise',
    conversation_id  TEXT,
    kind             TEXT NOT NULL,
    filename         TEXT NOT NULL,
    path             TEXT NOT NULL,
    source_filename  TEXT,
    prompt           TEXT,
    created_at       TEXT NOT NULL,
    metadata         TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_image_assets_user ON image_assets(user_id);
CREATE INDEX IF NOT EXISTS idx_image_assets_conversation ON image_assets(conversation_id);
CREATE INDEX IF NOT EXISTS idx_image_assets_kind ON image_assets(kind, created_at);
"""

_WORKSPACES = ("enterprise", "upload")


def _now() -> str:
    import datetime
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


# Placeholder titles that carry no information about the conversation. Legacy
# rows (and conversations abandoned before the first message) still use these;
# they are the only titles the backfill is allowed to replace.
_GENERIC_TITLES = frozenset(
    {
        "new chat",
        "new conversation",
        "untitled",
        "chat",
        "conversation",
        "enterprise chat",
        "upload chat",
        "upload",
        "uploads",
        "enterprise",
        "private",
        "unrelated chat",
        "drive import",
    }
)
_GENERIC_TITLE_PREFIXES = ("google drive import", "drive import")


def is_generic_conversation_title(title: str) -> bool:
    normalized = " ".join((title or "").split()).strip().lower()
    return normalized in _GENERIC_TITLES or normalized.startswith(_GENERIC_TITLE_PREFIXES)


def derive_conversation_title(text: str, max_length: int = 80) -> str:
    """Deterministic title from the first user message (no model call)."""
    normalized = " ".join((text or "").split()).strip()
    if len(normalized) <= max_length:
        return normalized
    cut = normalized[:max_length].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    return (cut or normalized[:max_length].rstrip()) + "…"


def _new_id() -> str:
    return uuid.uuid4().hex


def _pack_embedding(values: list[float]) -> bytes:
    import struct
    return struct.pack(f"<{len(values)}f", *values)


def _unpack_embedding(payload: bytes) -> list[float]:
    import struct
    count = len(payload) // 4
    return list(struct.unpack(f"<{count}f", payload[: count * 4]))


def _doc_filename(filename: str) -> str:
    return Path(filename).name


class ConversationStore:
    """SQLite-backed persistence for conversations and related entities."""

    def __init__(self, path: str | None = None):
        self._path = Path(path or settings.database_path)
        self._lock = RLock()
        self._local = threading.local()
        self._init_db()

    def _init_db(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        conn.executescript(_SCHEMA)
        self._migrate(conn)
        conn.commit()
        conn.close()

    def _connect(self) -> sqlite3.Connection:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self._path), timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute("PRAGMA synchronous = NORMAL")
        conn.execute("PRAGMA busy_timeout = 30000")
        return conn

    @property
    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = self._connect()
            self._local.conn = conn
        return conn

    @staticmethod
    def _migrate(conn: sqlite3.Connection) -> None:
        """Additive migrations for databases created before later schema changes."""
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(conversations)")}
        if "user_id" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN user_id TEXT")
        if "archived_at" not in columns:
            conn.execute("ALTER TABLE conversations ADD COLUMN archived_at TEXT")

        kb_columns = {row["name"] for row in conn.execute("PRAGMA table_info(kb_documents)")}
        if "content_hash" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN content_hash TEXT")
        if "mtime" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN mtime REAL")
        if "source_type" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN source_type TEXT")
        if "last_synced_at" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN last_synced_at TEXT")
        if "ocr_status" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN ocr_status TEXT")
        if "vision_status" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN vision_status TEXT")
        if "vision_model" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN vision_model TEXT")
        if "error" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN error TEXT")
        if "failed_stage" not in kb_columns:
            conn.execute("ALTER TABLE kb_documents ADD COLUMN failed_stage TEXT")

        conn_columns = {row["name"] for row in conn.execute("PRAGMA table_info(connectors)")}
        if "processed_chunks" not in conn_columns:
            conn.execute("ALTER TABLE connectors ADD COLUMN processed_chunks INTEGER NOT NULL DEFAULT 0")
        if "total_chunks" not in conn_columns:
            conn.execute("ALTER TABLE connectors ADD COLUMN total_chunks INTEGER NOT NULL DEFAULT 0")
        if "current_step" not in conn_columns:
            conn.execute("ALTER TABLE connectors ADD COLUMN current_step TEXT NOT NULL DEFAULT ''")

        # The OAuth callback runs on the backend origin, so the state row carries
        # the validated frontend origin and return path that the callback may
        # postMessage/redirect to. Older rows keep NULL and get the legacy page.
        drive_state_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(google_drive_oauth_states)")
        }
        if "frontend_origin" not in drive_state_columns:
            conn.execute("ALTER TABLE google_drive_oauth_states ADD COLUMN frontend_origin TEXT")
        if "return_path" not in drive_state_columns:
            conn.execute("ALTER TABLE google_drive_oauth_states ADD COLUMN return_path TEXT")

        # Replace any plaintext refresh tokens with their SHA-256 digest. The
        # hash is computed from the existing value so live sessions survive the
        # migration instead of forcing every user to sign in again.
        for row in conn.execute("SELECT id, refresh_token FROM sessions").fetchall():
            value = row["refresh_token"] or ""
            if value and not value.startswith(_REFRESH_HASH_PREFIX):
                conn.execute(
                    "UPDATE sessions SET refresh_token = ? WHERE id = ?",
                    (hash_refresh_token(value), row["id"]),
                )

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass

    # ── Conversations ───────────────────────────────────────────────────────

    def create_conversation(self, workspace: str, title: str = "New Chat", user_id: str | None = None) -> dict:
        workspace = workspace if workspace in _WORKSPACES else "enterprise"
        now = _now()
        row = {
            "id": _new_id(),
            "title": title or "New Chat",
            "workspace": workspace,
            "created_at": now,
            "updated_at": now,
            "metadata": {},
            "user_id": user_id,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversations (id, title, workspace, created_at, updated_at, metadata, user_id) "
                "VALUES (:id, :title, :workspace, :created_at, :updated_at, :metadata, :user_id)",
                {**row, "metadata": json.dumps(row["metadata"])},
            )
            self._conn.commit()
        return self.get_conversation(row["id"])

    def get_conversation(self, conversation_id: str) -> dict | None:
        with self._lock:
            cur = self._conn.execute(
                "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
            )
            row = cur.fetchone()
        return self._row_to_conversation(row) if row else None

    def list_conversations(
        self,
        workspace: str | None = None,
        limit: int = 100,
        include_archived: bool = False,
        user_id: str | None = None,
    ) -> list[dict]:
        conditions: list[str] = []
        params: list[Any] = []
        if workspace:
            conditions.append("workspace = ?")
            params.append(workspace)
        if not include_archived:
            conditions.append("archived_at IS NULL")
        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)
        query = "SELECT * FROM conversations"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY updated_at DESC LIMIT ?"
        with self._lock:
            cur = self._conn.execute(query, params + [limit])
            rows = cur.fetchall()
        return [self._row_to_conversation(row) for row in rows]

    def list_archived_conversations(
        self, workspace: str | None = None, limit: int = 100, user_id: str | None = None
    ) -> list[dict]:
        conditions: list[str] = ["archived_at IS NOT NULL"]
        params: list[Any] = []
        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)
        if workspace:
            conditions.append("workspace = ?")
            params.append(workspace)
        query = "SELECT * FROM conversations WHERE " + " AND ".join(conditions)
        query += " ORDER BY archived_at DESC LIMIT ?"
        with self._lock:
            cur = self._conn.execute(query, params + [limit])
            rows = cur.fetchall()
        return [self._row_to_conversation(row) for row in rows]

    def archive_conversation(self, conversation_id: str) -> dict | None:
        now = _now()
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET archived_at = ?, updated_at = ? WHERE id = ?",
                (now, now, conversation_id),
            )
            self._conn.commit()
        return self.get_conversation(conversation_id)

    def unarchive_conversation(self, conversation_id: str) -> dict | None:
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET archived_at = NULL, updated_at = ? WHERE id = ?",
                (_now(), conversation_id),
            )
            self._conn.commit()
        return self.get_conversation(conversation_id)

    def search_conversations(
        self,
        query: str,
        workspace: str | None = None,
        include_archived: bool = False,
        user_id: str | None = None,
    ) -> list[dict]:
        needle = f"%{query.strip()}%"
        sql = (
            "SELECT DISTINCT c.* FROM conversations c "
            "LEFT JOIN messages m ON m.conversation_id = c.id "
            "WHERE c.title LIKE ? OR m.content LIKE ?"
        )
        params: list[Any] = [needle, needle]
        if not include_archived:
            sql += " AND c.archived_at IS NULL"
        if workspace:
            sql += " AND c.workspace = ?"
            params.append(workspace)
        if user_id:
            sql += " AND c.user_id = ?"
            params.append(user_id)
        sql += " ORDER BY c.updated_at DESC"
        with self._lock:
            cur = self._conn.execute(sql, params)
            rows = cur.fetchall()
        return [self._row_to_conversation(row) for row in rows]

    def rename_conversation(
        self, conversation_id: str, title: str, source: str = "manual"
    ) -> dict | None:
        conversation = self.get_conversation(conversation_id)
        if not conversation:
            return None
        metadata = dict(conversation.get("metadata") or {})
        metadata["title_source"] = "manual" if source == "manual" else "auto"
        now = _now()
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ?, metadata = ? WHERE id = ?",
                (title.strip() or "New Chat", now, json.dumps(metadata), conversation_id),
            )
            self._conn.commit()
        return self.get_conversation(conversation_id)

    def apply_auto_title(self, conversation_id: str, title: str) -> dict | None:
        """Title a conversation from its first message without clobbering renames.

        ``updated_at`` is deliberately left untouched so titling a message does
        not reshuffle the history list.
        """
        conversation = self.get_conversation(conversation_id)
        if not conversation:
            return None
        metadata = dict(conversation.get("metadata") or {})
        if metadata.get("title_source") == "manual":
            return conversation
        if not is_generic_conversation_title(conversation["title"]):
            return conversation
        derived = (title or "").strip()
        if not derived:
            return conversation
        metadata["title_source"] = "auto"
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET title = ?, metadata = ? WHERE id = ?",
                (derived, json.dumps(metadata), conversation_id),
            )
            self._conn.commit()
        return self.get_conversation(conversation_id)

    def backfill_conversation_titles(self) -> int:
        """Replace placeholder titles with the conversation's first user message.

        Only generic titles are touched, manual renames are skipped, and neither
        IDs, messages, timestamps, nor ordering change.
        """
        updated = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, title, metadata FROM conversations"
            ).fetchall()
            for row in rows:
                if not is_generic_conversation_title(row["title"]):
                    continue
                try:
                    metadata = json.loads(row["metadata"])
                except (json.JSONDecodeError, TypeError):
                    metadata = {}
                if metadata.get("title_source") == "manual":
                    continue
                first = self._conn.execute(
                    "SELECT content FROM messages WHERE conversation_id = ? AND role = 'user' "
                    "ORDER BY timestamp ASC, rowid ASC LIMIT 1",
                    (row["id"],),
                ).fetchone()
                if not first or not (first["content"] or "").strip():
                    continue
                title = derive_conversation_title(first["content"])
                if not title or title.lower() == (row["title"] or "").strip().lower():
                    continue
                metadata["title_source"] = "auto"
                self._conn.execute(
                    "UPDATE conversations SET title = ?, metadata = ? WHERE id = ?",
                    (title, json.dumps(metadata), row["id"]),
                )
                updated += 1
            if updated:
                self._conn.commit()
        return updated

    def touch_conversation(self, conversation_id: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (_now(), conversation_id),
            )
            self._conn.commit()

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM conversations WHERE id = ?", (conversation_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def set_conversation_metadata(self, conversation_id: str, key: str, value: Any) -> dict | None:
        conversation = self.get_conversation(conversation_id)
        if not conversation:
            return None
        metadata = dict(conversation.get("metadata") or {})
        metadata[key] = value
        with self._lock:
            self._conn.execute(
                "UPDATE conversations SET metadata = ?, updated_at = ? WHERE id = ?",
                (json.dumps(metadata), _now(), conversation_id),
            )
            self._conn.commit()
        return self.get_conversation(conversation_id)

    def count_conversations(self, workspace: str | None = None) -> int:
        sql = "SELECT COUNT(*) AS n FROM conversations"
        params: tuple = ()
        if workspace:
            sql += " WHERE workspace = ?"
            params = (workspace,)
        with self._lock:
            row = self._conn.execute(sql, params).fetchone()
        return int(row["n"] or 0)

    # ── Messages + citations ────────────────────────────────────────────────

    def add_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        metadata: dict | None = None,
        is_error: bool = False,
        feedback: str | None = None,
    ) -> dict:
        row = {
            "id": _new_id(),
            "conversation_id": conversation_id,
            "role": role,
            "content": content or "",
            "timestamp": _now(),
            "is_error": 1 if is_error else 0,
            "feedback": feedback,
            "metadata": metadata or {},
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages (id, conversation_id, role, content, timestamp, is_error, feedback, metadata) "
                "VALUES (:id, :conversation_id, :role, :content, :timestamp, :is_error, :feedback, :metadata)",
                {**row, "metadata": json.dumps(row["metadata"])},
            )
            self._conn.commit()
        self.touch_conversation(conversation_id)
        return self.get_message(row["id"])

    def get_message(self, message_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM messages WHERE id = ?", (message_id,)
            ).fetchone()
        if not row:
            return None
        message = self._row_to_message(row)
        message["citations"] = self.get_message_citations(message_id)
        return message

    def get_messages(self, conversation_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY timestamp ASC, rowid ASC",
                (conversation_id,),
            ).fetchall()
        messages = [self._row_to_message(row) for row in rows]
        for message in messages:
            message["citations"] = self.get_message_citations(message["id"])
        return messages

    def get_recent_history(self, conversation_id: str, turns: int) -> list[dict]:
        """Return the most recent message pairs (excluding errored entries)."""
        messages = self.get_messages(conversation_id)
        filtered = [m for m in messages if not m.get("is_error")]
        window = filtered[-(turns * 2):]
        return window

    def update_message_feedback(self, message_id: str, feedback: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE messages SET feedback = ? WHERE id = ?", (feedback, message_id)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def add_citations(self, message_id: str, citations: list[str], details: list[dict]) -> int:
        count = 0
        with self._lock:
            for citation in citations or []:
                matching = [d for d in (details or []) if d.get("documentName") == citation]
                detail = matching[0] if matching else {"documentName": citation}
                self._conn.execute(
                    "INSERT INTO citations (id, message_id, document_name, detail) VALUES (?, ?, ?, ?)",
                    (_new_id(), message_id, citation, json.dumps(detail, ensure_ascii=False)),
                )
                count += 1
            self._conn.commit()
        return count

    def get_message_citations(self, message_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT document_name, detail FROM citations WHERE message_id = ? ORDER BY rowid",
                (message_id,),
            ).fetchall()
        result = []
        for row in rows:
            detail = {}
            try:
                detail = json.loads(row["detail"])
            except (json.JSONDecodeError, TypeError):
                detail = {"documentName": row["document_name"]}
            detail.setdefault("documentName", row["document_name"])
            result.append(detail)
        return result

    # ── Conversation files (upload workspace) ───────────────────────────────

    def add_conversation_file(
        self,
        conversation_id: str,
        filename: str,
        file_path: str,
        size: int,
        content_hash: str,
        metadata: dict | None = None,
        status: str = "indexed",
    ) -> dict:
        row = {
            "id": _new_id(),
            "conversation_id": conversation_id,
            "filename": filename,
            "file_path": file_path,
            "size": size,
            "content_hash": content_hash,
            "status": status,
            "uploaded_at": _now(),
            "metadata": metadata or {},
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO conversation_files "
                "(id, conversation_id, filename, file_path, size, content_hash, status, uploaded_at, metadata) "
                "VALUES (:id, :conversation_id, :filename, :file_path, :size, :content_hash, :status, :uploaded_at, :metadata)",
                {**row, "metadata": json.dumps(row["metadata"])},
            )
            self._conn.commit()
        self.touch_conversation(conversation_id)
        return self.get_conversation_file(row["id"])

    def get_conversation_file(self, file_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversation_files WHERE id = ?", (file_id,)
            ).fetchone()
        return self._row_to_file(row) if row else None

    def list_conversation_files(self, conversation_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM conversation_files WHERE conversation_id = ? ORDER BY uploaded_at ASC",
                (conversation_id,),
            ).fetchall()
        return [self._row_to_file(row) for row in rows]

    def find_file_by_hash(self, conversation_id: str, content_hash: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversation_files WHERE conversation_id = ? AND content_hash = ?",
                (conversation_id, content_hash),
            ).fetchone()
        return self._row_to_file(row) if row else None

    def find_file_by_name(self, conversation_id: str, filename: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversation_files WHERE conversation_id = ? AND filename = ?",
                (conversation_id, filename),
            ).fetchone()
        return self._row_to_file(row) if row else None

    def remove_conversation_file(self, file_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM conversation_files WHERE id = ?", (file_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def delete_conversation_files(self, conversation_id: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM conversation_files WHERE conversation_id = ?", (conversation_id,)
            )
            self._conn.commit()
        return cur.rowcount

    def set_file_status(self, file_id: str, status: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE conversation_files SET status = ? WHERE id = ?", (status, file_id)
            )
            self._conn.commit()

    def merge_file_metadata(self, file_id: str, extra: dict) -> dict | None:
        """Merge ingestion details (report, counts) into a file record's metadata."""
        row = self.get_conversation_file(file_id)
        if not row:
            return None
        metadata = dict(row.get("metadata") or {})
        metadata.update(extra or {})
        with self._lock:
            self._conn.execute(
                "UPDATE conversation_files SET metadata = ? WHERE id = ?",
                (json.dumps(metadata), file_id),
            )
            self._conn.commit()
        return self.get_conversation_file(file_id)

    # ── Knowledge base documents ────────────────────────────────────────────

    def upsert_kb_document(self, filename: str, data: dict) -> dict:
        row = {
            "filename": _doc_filename(filename),
            "path": data.get("path", filename),
            "size": int(data.get("size", 0)),
            "chunk_count": int(data.get("chunk_count", 0)),
            "status": data.get("status", "indexed"),
            "indexed_at": data.get("indexed_at"),
            "updated_at": _now(),
            "content_hash": data.get("content_hash"),
            "mtime": data.get("mtime"),
            "source_type": data.get("source_type"),
            "last_synced_at": data.get("last_synced_at"),
            "ocr_status": data.get("ocr_status"),
            "vision_status": data.get("vision_status"),
            "vision_model": data.get("vision_model"),
            "error": data.get("error"),
            "failed_stage": data.get("failed_stage"),
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO kb_documents (filename, path, size, chunk_count, status, indexed_at, updated_at, content_hash, mtime, source_type, last_synced_at, ocr_status, vision_status, vision_model, error, failed_stage) "
                "VALUES (:filename, :path, :size, :chunk_count, :status, :indexed_at, :updated_at, :content_hash, :mtime, :source_type, :last_synced_at, :ocr_status, :vision_status, :vision_model, :error, :failed_stage) "
                "ON CONFLICT(filename) DO UPDATE SET "
                "path=excluded.path, size=excluded.size, chunk_count=excluded.chunk_count, "
                "status=excluded.status, indexed_at=excluded.indexed_at, updated_at=excluded.updated_at, "
                "content_hash=excluded.content_hash, mtime=excluded.mtime, source_type=excluded.source_type, "
                "last_synced_at=excluded.last_synced_at, ocr_status=excluded.ocr_status, "
                "vision_status=excluded.vision_status, vision_model=excluded.vision_model, "
                "error=excluded.error, failed_stage=excluded.failed_stage",
                row,
            )
            self._conn.commit()
        return self.get_kb_document(row["filename"])

    def get_kb_document(self, filename: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM kb_documents WHERE filename = ?", (_doc_filename(filename),)
            ).fetchone()
        return self._row_to_kb_document(row) if row else None

    def list_kb_documents(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM kb_documents ORDER BY updated_at DESC"
            ).fetchall()
        return [self._row_to_kb_document(row) for row in rows]

    def remove_kb_document(self, filename: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM kb_documents WHERE filename = ?", (_doc_filename(filename),)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def set_kb_document_status(
        self,
        filename: str,
        status: str,
        chunk_count: int | None = None,
        error: str | None = None,
        failed_stage: str | None = None,
    ) -> None:
        sql = "UPDATE kb_documents SET status = ?, updated_at = ?"
        params: list[Any] = [status, _now()]
        if chunk_count is not None:
            sql += ", chunk_count = ?"
            params.append(chunk_count)
        sql += ", error = ?, failed_stage = ?"
        params.extend([error, failed_stage])
        sql += " WHERE filename = ?"
        params.append(_doc_filename(filename))
        with self._lock:
            self._conn.execute(sql, params)
            self._conn.commit()

    # ── Memory entries ──────────────────────────────────────────────────────

    def save_memory_entry(self, conversation_id: str, text: str, embedding: list[float]) -> dict:
        now = _now()
        existing = self.get_memory_entry(conversation_id)
        row = {
            "id": existing["id"] if existing else _new_id(),
            "conversation_id": conversation_id,
            "text": text,
            "embedding": _pack_embedding(embedding),
            "created_at": existing["created_at"] if existing else now,
            "updated_at": now,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO memory_entries (id, conversation_id, text, embedding, created_at, updated_at) "
                "VALUES (:id, :conversation_id, :text, :embedding, :created_at, :updated_at) "
                "ON CONFLICT(id) DO UPDATE SET text=excluded.text, embedding=excluded.embedding, updated_at=excluded.updated_at",
                row,
            )
            self._conn.commit()
        return self.get_memory_entry(conversation_id)

    def get_memory_entry(self, conversation_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM memory_entries WHERE conversation_id = ?", (conversation_id,)
            ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "text": row["text"],
            "embedding": _unpack_embedding(row["embedding"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def list_memory_entries(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM memory_entries").fetchall()
        return [
            {
                "id": row["id"],
                "conversation_id": row["conversation_id"],
                "text": row["text"],
                "embedding": _unpack_embedding(row["embedding"]),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]

    def delete_memory_entry(self, conversation_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM memory_entries WHERE conversation_id = ?", (conversation_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    # ── Users ────────────────────────────────────────────────────────────────

    def create_user(
        self,
        email: str,
        password_hash: str,
        name: str = "",
        role: str = "viewer",
        is_active: bool = True,
        metadata: dict | None = None,
    ) -> dict:
        now = _now()
        row = {
            "id": _new_id(),
            "email": email.strip().lower(),
            "password_hash": password_hash,
            "name": name,
            "role": role,
            "is_active": 1 if is_active else 0,
            "created_at": now,
            "updated_at": now,
            "metadata": metadata or {},
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO users (id, email, password_hash, name, role, is_active, created_at, updated_at, metadata) "
                "VALUES (:id, :email, :password_hash, :name, :role, :is_active, :created_at, :updated_at, :metadata)",
                {**row, "metadata": json.dumps(row["metadata"])},
            )
            self._conn.commit()
        return self.get_user_by_id(row["id"])

    def get_user_by_id(self, user_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE id = ?", (user_id,)
            ).fetchone()
        return self._row_to_user(row) if row else None

    def get_user_by_email(self, email: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
        return self._row_to_user(row) if row else None

    def get_user_credentials(self, email: str) -> dict | None:
        """Return the user row including the password hash (internal use only)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM users WHERE email = ?", (email.strip().lower(),)
            ).fetchone()
        if not row:
            return None
        user = self._row_to_user(row)
        user["password_hash"] = row["password_hash"]
        return user

    def list_users(self, active_only: bool = False) -> list[dict]:
        sql = "SELECT * FROM users"
        params: tuple = ()
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY created_at ASC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_user(row) for row in rows]

    def update_user(
        self,
        user_id: str,
        name: str | None = None,
        role: str | None = None,
        password_hash: str | None = None,
        is_active: bool | None = None,
    ) -> dict | None:
        updates: list[str] = []
        params: list[Any] = []
        if name is not None:
            updates.append("name = ?")
            params.append(name)
        if role is not None:
            updates.append("role = ?")
            params.append(role)
        if password_hash is not None:
            updates.append("password_hash = ?")
            params.append(password_hash)
        if is_active is not None:
            updates.append("is_active = ?")
            params.append(1 if is_active else 0)
        if not updates:
            return self.get_user_by_id(user_id)
        updates.append("updated_at = ?")
        params.append(_now())
        params.append(user_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params
            )
            self._conn.commit()
        return self.get_user_by_id(user_id)

    def delete_user(self, user_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
            self._conn.commit()
        return cur.rowcount > 0

    # ── Sessions (refresh tokens) ────────────────────────────────────────────

    def create_session(
        self,
        user_id: str,
        refresh_token: str,
        expires_at: str,
        user_agent: str | None = None,
    ) -> dict:
        row = {
            "id": _new_id(),
            "user_id": user_id,
            "refresh_token": hash_refresh_token(refresh_token),
            "expires_at": expires_at,
            "revoked": 0,
            "created_at": _now(),
            "user_agent": user_agent,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id, user_id, refresh_token, expires_at, revoked, created_at, user_agent) "
                "VALUES (:id, :user_id, :refresh_token, :expires_at, :revoked, :created_at, :user_agent)",
                row,
            )
            self._conn.commit()
        return self.get_session(row["id"])

    def get_session(self, session_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        return self._row_to_session(row) if row else None

    def get_session_by_refresh(self, refresh_token: str) -> dict | None:
        """Look up a session by the presented token.

        Revoked sessions are returned too: the caller uses that to detect token
        reuse and revoke the whole family.
        """
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM sessions WHERE refresh_token = ?",
                (hash_refresh_token(refresh_token),),
            ).fetchone()
        return self._row_to_session(row) if row else None

    def revoke_session(self, session_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE sessions SET revoked = 1 WHERE id = ?", (session_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    def revoke_user_sessions(self, user_id: str) -> int:
        with self._lock:
            cur = self._conn.execute(
                "UPDATE sessions SET revoked = 1 WHERE user_id = ? AND revoked = 0",
                (user_id,),
            )
            self._conn.commit()
        return cur.rowcount

    def delete_expired_sessions(self) -> int:
        import datetime
        cutoff = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM sessions WHERE expires_at < ? OR revoked = 1",
                (cutoff,),
            )
            self._conn.commit()
        return cur.rowcount

    # ── Audit log ────────────────────────────────────────────────────────────

    def record_audit(
        self,
        action: str,
        user_id: str | None = None,
        resource_type: str | None = None,
        resource_id: str | None = None,
        detail: dict | None = None,
        ip: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log (id, user_id, action, resource_type, resource_id, detail, ip, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    _new_id(),
                    user_id,
                    action,
                    resource_type,
                    resource_id,
                    json.dumps(detail or {}, ensure_ascii=False),
                    ip,
                    _now(),
                ),
            )
            self._conn.commit()

    def list_audit_events(
        self,
        user_id: str | None = None,
        action: str | None = None,
        resource_type: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        conditions: list[str] = []
        params: list[Any] = []
        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)
        if action:
            conditions.append("action = ?")
            params.append(action)
        if resource_type:
            conditions.append("resource_type = ?")
            params.append(resource_type)
        query = "SELECT * FROM audit_log"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(query, params + [limit]).fetchall()
        return [self._row_to_audit(row) for row in rows]

    # ── Agent events ─────────────────────────────────────────────────────────

    def record_agent_event(self, event: dict) -> dict:
        row = {
            "id": _new_id(),
            "conversation_id": event.get("conversation_id"),
            "message_id": event.get("message_id"),
            "agent_action": event.get("agent_action"),
            "plan": json.dumps(event.get("plan") or {}, ensure_ascii=False),
            "confidence": event.get("confidence"),
            "relevance": event.get("relevance"),
            "self_rag_reason": event.get("self_rag_reason"),
            "citations_count": int(event.get("citations_count") or 0),
            "risk_level": event.get("risk_level"),
            "risk_reason": event.get("risk_reason"),
            "created_at": _now(),
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO agent_events "
                "(id, conversation_id, message_id, agent_action, plan, confidence, relevance, self_rag_reason, citations_count, risk_level, risk_reason, created_at) "
                "VALUES (:id, :conversation_id, :message_id, :agent_action, :plan, :confidence, :relevance, :self_rag_reason, :citations_count, :risk_level, :risk_reason, :created_at)",
                row,
            )
            self._conn.commit()
        return self.get_agent_event(row["id"])

    def get_agent_event(self, event_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM agent_events WHERE id = ?", (event_id,)
            ).fetchone()
        return self._row_to_agent_event(row) if row else None

    def list_agent_events(
        self,
        conversation_id: str | None = None,
        risk_level: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        conditions: list[str] = []
        params: list[Any] = []
        if conversation_id:
            conditions.append("conversation_id = ?")
            params.append(conversation_id)
        if risk_level:
            conditions.append("risk_level = ?")
            params.append(risk_level)
        query = "SELECT * FROM agent_events"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(query, params + [limit]).fetchall()
        return [self._row_to_agent_event(row) for row in rows]

    # ── Email log ────────────────────────────────────────────────────────────

    def record_email_log(
        self,
        action: str,
        recipient: str | None = None,
        subject: str | None = None,
        status: str = "sent",
        error: str | None = None,
        user_id: str | None = None,
    ) -> dict:
        row = {
            "id": _new_id(),
            "user_id": user_id,
            "action": action,
            "recipient": recipient,
            "subject": subject,
            "status": status,
            "error": error,
            "created_at": _now(),
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO email_log (id, user_id, action, recipient, subject, status, error, created_at) "
                "VALUES (:id, :user_id, :action, :recipient, :subject, :status, :error, :created_at)",
                row,
            )
            self._conn.commit()
        return self.get_email_log(row["id"])

    def get_email_log(self, log_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM email_log WHERE id = ?", (log_id,)
            ).fetchone()
        return self._row_to_email_log(row) if row else None

    def list_email_log(self, user_id: str | None = None, limit: int = 100) -> list[dict]:
        sql = "SELECT * FROM email_log"
        params: list[Any] = []
        if user_id:
            sql += " WHERE user_id = ?"
            params.append(user_id)
        sql += " ORDER BY created_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params + [limit]).fetchall()
        return [self._row_to_email_log(row) for row in rows]

    # ── Connectors ───────────────────────────────────────────────────────────

    def save_google_drive_credentials(self, user_id: str, workspace: str, ciphertext: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO google_drive_credentials (user_id, workspace, token_ciphertext, updated_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(user_id, workspace) DO UPDATE SET token_ciphertext = excluded.token_ciphertext, updated_at = excluded.updated_at",
                (user_id, workspace, ciphertext, _now()),
            )
            self._conn.commit()

    def get_google_drive_credentials(self, user_id: str, workspace: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT token_ciphertext FROM google_drive_credentials WHERE user_id = ? AND workspace = ?",
                (user_id, workspace),
            ).fetchone()
        return row["token_ciphertext"] if row else None

    def delete_google_drive_credentials(self, user_id: str, workspace: str) -> bool:
        with self._lock:
            cursor = self._conn.execute(
                "DELETE FROM google_drive_credentials WHERE user_id = ? AND workspace = ?",
                (user_id, workspace),
            )
            self._conn.commit()
        return cursor.rowcount > 0

    def create_google_drive_oauth_state(
        self,
        state_hash: str,
        user_id: str,
        workspace: str,
        expires_at: str,
        frontend_origin: str | None = None,
        return_path: str | None = None,
    ) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM google_drive_oauth_states WHERE expires_at < ?", (_now(),))
            self._conn.execute(
                "INSERT INTO google_drive_oauth_states "
                "(state_hash, user_id, workspace, expires_at, created_at, frontend_origin, return_path) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (state_hash, user_id, workspace, expires_at, _now(), frontend_origin, return_path),
            )
            self._conn.commit()

    def consume_google_drive_oauth_state(self, state_hash: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT user_id, workspace, expires_at, frontend_origin, return_path "
                "FROM google_drive_oauth_states WHERE state_hash = ?",
                (state_hash,),
            ).fetchone()
            self._conn.execute("DELETE FROM google_drive_oauth_states WHERE state_hash = ?", (state_hash,))
            self._conn.commit()
        if not row or row["expires_at"] < _now():
            return None
        return {
            "user_id": row["user_id"],
            "workspace": row["workspace"],
            "frontend_origin": row["frontend_origin"],
            "return_path": row["return_path"],
        }

    def create_connector(
        self,
        name: str,
        connector_type: str,
        config: dict,
        workspace: str = "enterprise",
    ) -> dict:
        now = _now()
        row = {
            "id": _new_id(),
            "name": name,
            "type": connector_type,
            "config": json.dumps(config, ensure_ascii=False),
            "workspace": workspace,
            "status": "pending",
            "file_count": 0,
            "chunk_count": 0,
            "processed_chunks": 0,
            "total_chunks": 0,
            "current_step": "",
            "last_run_at": None,
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO connectors (id, name, type, config, workspace, status, file_count, chunk_count, processed_chunks, total_chunks, current_step, last_run_at, error, created_at, updated_at) "
                "VALUES (:id, :name, :type, :config, :workspace, :status, :file_count, :chunk_count, :processed_chunks, :total_chunks, :current_step, :last_run_at, :error, :created_at, :updated_at)",
                row,
            )
            self._conn.commit()
        return self.get_connector(row["id"])

    def get_connector(self, connector_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM connectors WHERE id = ?", (connector_id,)
            ).fetchone()
        return self._row_to_connector(row) if row else None

    def get_connector_by_name(self, name: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM connectors WHERE name = ?", (name,)
            ).fetchone()
        return self._row_to_connector(row) if row else None

    def list_connectors(self, workspace: str | None = None) -> list[dict]:
        sql = "SELECT * FROM connectors"
        params: list[Any] = []
        if workspace:
            sql += " WHERE workspace = ?"
            params.append(workspace)
        sql += " ORDER BY created_at DESC"
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [self._row_to_connector(row) for row in rows]

    def update_connector(
        self,
        connector_id: str,
        name: str | None = None,
        config: dict | None = None,
        workspace: str | None = None,
    ) -> dict | None:
        updates: list[str] = []
        params: list[Any] = []
        if name is not None:
            updates.append("name = ?")
            params.append(name)
        if config is not None:
            updates.append("config = ?")
            params.append(json.dumps(config, ensure_ascii=False))
        if workspace is not None:
            updates.append("workspace = ?")
            params.append(workspace)
        if not updates:
            return self.get_connector(connector_id)
        updates.append("updated_at = ?")
        params.append(_now())
        params.append(connector_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE connectors SET {', '.join(updates)} WHERE id = ?", params
            )
            self._conn.commit()
        return self.get_connector(connector_id)

    def set_connector_run_result(
        self,
        connector_id: str,
        status: str,
        file_count: int | None = None,
        chunk_count: int | None = None,
        processed_chunks: int | None = None,
        total_chunks: int | None = None,
        current_step: str | None = None,
        error: str | None = None,
    ) -> dict | None:
        updates = ["status = ?", "updated_at = ?"]
        params: list[Any] = [status, _now()]
        if file_count is not None:
            updates.append("file_count = ?")
            params.append(file_count)
        if chunk_count is not None:
            updates.append("chunk_count = ?")
            params.append(chunk_count)
        if processed_chunks is not None:
            updates.append("processed_chunks = ?")
            params.append(processed_chunks)
        if total_chunks is not None:
            updates.append("total_chunks = ?")
            params.append(total_chunks)
        if current_step is not None:
            updates.append("current_step = ?")
            params.append(current_step)
        if error is not None:
            updates.append("error = ?")
            params.append(error)
        elif status == "success":
            updates.append("error = NULL")
        if status == "running":
            updates.append("last_run_at = ?")
            params.append(_now())
        params.append(connector_id)
        with self._lock:
            self._conn.execute(
                f"UPDATE connectors SET {', '.join(updates)} WHERE id = ?", params
            )
            self._conn.commit()
        return self.get_connector(connector_id)

    def set_connector_progress(
        self,
        connector_id: str,
        processed_chunks: int,
        total_chunks: int,
        current_step: str = "",
    ) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE connectors SET processed_chunks = ?, total_chunks = ?, current_step = ?, updated_at = ? WHERE id = ?",
                (processed_chunks, total_chunks, current_step, _now(), connector_id),
            )
            self._conn.commit()

    def reset_stale_running_connectors(self) -> int:
        """Reset any connectors stuck in 'running' status (e.g. after server restart)."""
        now = _now()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE connectors SET status = 'failed', error = 'Ingestion was interrupted by server restart.', updated_at = ? "
                "WHERE status = 'running'",
                (now,),
            )
            self._conn.commit()
        return cur.rowcount

    def delete_connector(self, connector_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM connectors WHERE id = ?", (connector_id,)
            )
            self._conn.commit()
        return cur.rowcount > 0

    # ── Knowledge base version history ───────────────────────────────────────

    def record_kb_version(
        self, filename: str, action: str, size: int = 0, chunk_count: int = 0
    ) -> dict:
        row = {
            "id": _new_id(),
            "filename": _doc_filename(filename),
            "action": action,
            "size": int(size),
            "chunk_count": int(chunk_count),
            "created_at": _now(),
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO kb_versions (id, filename, action, size, chunk_count, created_at) "
                "VALUES (:id, :filename, :action, :size, :chunk_count, :created_at)",
                row,
            )
            self._conn.commit()
        return self.get_kb_version(row["id"])

    def get_kb_version(self, version_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM kb_versions WHERE id = ?", (version_id,)
            ).fetchone()
        return self._row_to_kb_version(row) if row else None

    def list_kb_versions(self, filename: str | None = None, limit: int = 100) -> list[dict]:
        sql = "SELECT * FROM kb_versions"
        params: list[Any] = []
        if filename:
            sql += " WHERE filename = ?"
            params.append(_doc_filename(filename))
        sql += " ORDER BY created_at DESC LIMIT ?"
        with self._lock:
            rows = self._conn.execute(sql, params + [limit]).fetchall()
        return [self._row_to_kb_version(row) for row in rows]

    # ── Workspaces ───────────────────────────────────────────────────────────

    def ensure_workspace(self, name: str, display_name: str, description: str = "", is_isolated: bool = True) -> dict:
        now = _now()
        with self._lock:
            self._conn.execute(
                "INSERT INTO workspaces (name, display_name, description, is_isolated, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(name) DO NOTHING",
                (name, display_name, description, 1 if is_isolated else 0, now, now),
            )
            self._conn.commit()
        return self.get_workspace(name)

    def get_workspace(self, name: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM workspaces WHERE name = ?", (name,)
            ).fetchone()
        return self._row_to_workspace(row) if row else None

    def list_workspaces(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM workspaces ORDER BY created_at ASC"
            ).fetchall()
        return [self._row_to_workspace(row) for row in rows]

    def update_workspace(
        self,
        name: str,
        display_name: str | None = None,
        description: str | None = None,
        is_isolated: bool | None = None,
    ) -> dict | None:
        updates: list[str] = []
        params: list[Any] = []
        if display_name is not None:
            updates.append("display_name = ?")
            params.append(display_name)
        if description is not None:
            updates.append("description = ?")
            params.append(description)
        if is_isolated is not None:
            updates.append("is_isolated = ?")
            params.append(1 if is_isolated else 0)
        if not updates:
            return self.get_workspace(name)
        updates.append("updated_at = ?")
        params.append(_now())
        params.append(name)
        with self._lock:
            self._conn.execute(
                f"UPDATE workspaces SET {', '.join(updates)} WHERE name = ?", params
            )
            self._conn.commit()
        return self.get_workspace(name)

    def delete_workspace_record(self, name: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM workspace_members WHERE workspace = ?", (name,))
            cur = self._conn.execute("DELETE FROM workspaces WHERE name = ?", (name,))
            self._conn.commit()
        return cur.rowcount > 0

    def add_workspace_member(self, workspace: str, user_id: str, role: str = "viewer") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO workspace_members (workspace, user_id, role) VALUES (?, ?, ?) "
                "ON CONFLICT(workspace, user_id) DO UPDATE SET role = excluded.role",
                (workspace, user_id, role),
            )
            self._conn.commit()

    def remove_workspace_member(self, workspace: str, user_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM workspace_members WHERE workspace = ? AND user_id = ?",
                (workspace, user_id),
            )
            self._conn.commit()
        return cur.rowcount > 0

    def list_workspace_members(self, workspace: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT user_id, role FROM workspace_members WHERE workspace = ?",
                (workspace,),
            ).fetchall()
        return [{"user_id": row["user_id"], "role": row["role"]} for row in rows]

    def get_workspace_member_role(self, workspace: str, user_id: str) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT role FROM workspace_members WHERE workspace = ? AND user_id = ?",
                (workspace, user_id),
            ).fetchone()
        return row["role"] if row else None

    def get_user_workspace_roles(self, user_id: str) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT workspace, role FROM workspace_members WHERE user_id = ?",
                (user_id,),
            ).fetchall()
        return [{"workspace": row["workspace"], "role": row["role"]} for row in rows]

    # ── Image assets ─────────────────────────────────────────────────────────

    def create_image_asset(
        self,
        *,
        kind: str,
        filename: str,
        path: str,
        user_id: str | None = None,
        workspace: str = "enterprise",
        conversation_id: str | None = None,
        source_filename: str | None = None,
        prompt: str | None = None,
        metadata: dict | None = None,
    ) -> dict:
        """Record a produced image (generated, or an annotated copy) and its owner.

        Ownership lives here rather than in the caller so the download route can
        authorize an asset from its id alone.
        """
        workspace = workspace if workspace in _WORKSPACES else "enterprise"
        row = {
            "asset_id": _new_id(),
            "user_id": user_id,
            "workspace": workspace,
            "conversation_id": conversation_id,
            "kind": kind,
            "filename": filename,
            "path": path,
            "source_filename": source_filename,
            "prompt": prompt,
            "created_at": _now(),
            "metadata": metadata or {},
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO image_assets (asset_id, user_id, workspace, conversation_id, kind, filename, "
                "path, source_filename, prompt, created_at, metadata) "
                "VALUES (:asset_id, :user_id, :workspace, :conversation_id, :kind, :filename, "
                ":path, :source_filename, :prompt, :created_at, :metadata)",
                {**row, "metadata": json.dumps(row["metadata"])},
            )
            self._conn.commit()
        return self.get_image_asset(row["asset_id"])

    def get_image_asset(self, asset_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM image_assets WHERE asset_id = ?", (asset_id,)
            ).fetchone()
        return self._row_to_image_asset(row) if row else None

    def list_image_assets(
        self,
        *,
        user_id: str | None = None,
        conversation_id: str | None = None,
        kind: str | None = None,
        limit: int = 100,
    ) -> list[dict]:
        conditions: list[str] = []
        params: list[Any] = []
        if user_id:
            conditions.append("user_id = ?")
            params.append(user_id)
        if conversation_id:
            conditions.append("conversation_id = ?")
            params.append(conversation_id)
        if kind:
            conditions.append("kind = ?")
            params.append(kind)
        query = "SELECT * FROM image_assets"
        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        with self._lock:
            rows = self._conn.execute(query, tuple(params)).fetchall()
        return [self._row_to_image_asset(row) for row in rows]

    # ── Export / restore ─────────────────────────────────────────────────────

    def export_conversation(self, conversation_id: str) -> dict | None:
        """Serialize a conversation (with messages, citations, files) as JSON."""
        conversation = self.get_conversation(conversation_id)
        if not conversation:
            return None
        messages = []
        for message in self.get_messages(conversation_id):
            messages.append(
                {
                    "id": message["id"],
                    "role": message["role"],
                    "content": message["content"],
                    "timestamp": message["timestamp"],
                    "is_error": message["is_error"],
                    "feedback": message["feedback"],
                    "metadata": message.get("metadata") or {},
                    "citations": message["citations"],
                }
            )
        files = []
        for record in self.list_conversation_files(conversation_id):
            files.append(
                {
                    "filename": record["filename"],
                    "size": record["size"],
                    "content_hash": record["content_hash"],
                    "status": record["status"],
                    "uploaded_at": record["uploaded_at"],
                    "metadata": record.get("metadata") or {},
                }
            )
        return {
            "conversation": {
                "id": conversation["id"],
                "title": conversation["title"],
                "workspace": conversation["workspace"],
                "created_at": conversation["created_at"],
                "updated_at": conversation["updated_at"],
                "metadata": conversation.get("metadata") or {},
            },
            "messages": messages,
            "files": files,
        }

    def restore_conversation(
        self, payload: dict, user_id: str | None = None
    ) -> dict:
        """Recreate a conversation from an export payload."""
        conversation_data = payload.get("conversation") or {}
        workspace = conversation_data.get("workspace", "enterprise")
        if workspace not in _WORKSPACES:
            workspace = "enterprise"
        conversation = self.create_conversation(
            workspace,
            conversation_data.get("title", "New Chat"),
            user_id=user_id,
        )
        self.set_conversation_metadata(conversation["id"], "restored_from", conversation_data.get("id"))
        created = conversation_data.get("created_at")
        if created:
            with self._lock:
                self._conn.execute(
                    "UPDATE conversations SET created_at = ? WHERE id = ?",
                    (created, conversation["id"]),
                )
                self._conn.commit()
        for message in payload.get("messages") or []:
            saved = self.add_message(
                conversation["id"],
                message.get("role", "user"),
                message.get("content", ""),
                metadata=message.get("metadata"),
                is_error=bool(message.get("is_error")),
                feedback=message.get("feedback"),
            )
            if saved and message.get("citations"):
                self.add_citations(
                    saved["id"],
                    [c.get("documentName") or c.get("document_name") or str(c) for c in message["citations"]],
                    [c for c in message["citations"] if isinstance(c, dict)],
                )
        return self.get_conversation(conversation["id"])

    # ── Row mappers ─────────────────────────────────────────────────────────

    @staticmethod
    def _row_to_conversation(row: sqlite3.Row) -> dict:
        metadata = {}
        try:
            metadata = json.loads(row["metadata"])
        except (json.JSONDecodeError, TypeError):
            metadata = {}
        return {
            "id": row["id"],
            "title": row["title"],
            "workspace": row["workspace"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "metadata": metadata,
            "user_id": row["user_id"],
            "archived_at": row["archived_at"],
        }

    @staticmethod
    def _row_to_message(row: sqlite3.Row) -> dict:
        metadata = {}
        try:
            metadata = json.loads(row["metadata"])
        except (json.JSONDecodeError, TypeError):
            metadata = {}
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "role": row["role"],
            "content": row["content"],
            "timestamp": row["timestamp"],
            "is_error": bool(row["is_error"]),
            "feedback": row["feedback"],
            "metadata": metadata,
            "citations": [],
        }

    @staticmethod
    def _row_to_file(row: sqlite3.Row) -> dict:
        metadata = {}
        try:
            metadata = json.loads(row["metadata"])
        except (json.JSONDecodeError, TypeError):
            metadata = {}
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "filename": row["filename"],
            "file_path": row["file_path"],
            "size": row["size"],
            "content_hash": row["content_hash"],
            "status": row["status"],
            "uploaded_at": row["uploaded_at"],
            "metadata": metadata,
        }

    @staticmethod
    def _row_to_kb_document(row: sqlite3.Row) -> dict:
        keys = row.keys()
        return {
            "filename": row["filename"],
            "path": row["path"],
            "size": row["size"],
            "chunk_count": row["chunk_count"],
            "status": row["status"],
            "indexed_at": row["indexed_at"],
            "updated_at": row["updated_at"],
            "content_hash": row["content_hash"],
            "mtime": row["mtime"],
            "source_type": row["source_type"],
            "last_synced_at": row["last_synced_at"],
            "error": row["error"] if "error" in keys else None,
            "failed_stage": row["failed_stage"] if "failed_stage" in keys else None,
            "ocr_status": row["ocr_status"],
            "vision_status": row["vision_status"],
            "vision_model": row["vision_model"],
        }

    @staticmethod
    def _row_to_user(row: sqlite3.Row) -> dict:
        metadata = {}
        try:
            metadata = json.loads(row["metadata"])
        except (json.JSONDecodeError, TypeError):
            metadata = {}
        return {
            "id": row["id"],
            "email": row["email"],
            "name": row["name"],
            "role": row["role"],
            "is_active": bool(row["is_active"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "metadata": metadata,
        }

    @staticmethod
    def _row_to_session(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "refresh_token": row["refresh_token"],
            "expires_at": row["expires_at"],
            "revoked": bool(row["revoked"]),
            "created_at": row["created_at"],
            "user_agent": row["user_agent"],
        }

    @staticmethod
    def _row_to_audit(row: sqlite3.Row) -> dict:
        detail = {}
        try:
            detail = json.loads(row["detail"])
        except (json.JSONDecodeError, TypeError):
            detail = {}
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "action": row["action"],
            "resource_type": row["resource_type"],
            "resource_id": row["resource_id"],
            "detail": detail,
            "ip": row["ip"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_agent_event(row: sqlite3.Row) -> dict:
        plan = {}
        try:
            plan = json.loads(row["plan"])
        except (json.JSONDecodeError, TypeError):
            plan = {}
        return {
            "id": row["id"],
            "conversation_id": row["conversation_id"],
            "message_id": row["message_id"],
            "agent_action": row["agent_action"],
            "plan": plan,
            "confidence": row["confidence"],
            "relevance": row["relevance"],
            "self_rag_reason": row["self_rag_reason"],
            "citations_count": row["citations_count"],
            "risk_level": row["risk_level"],
            "risk_reason": row["risk_reason"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_email_log(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "user_id": row["user_id"],
            "action": row["action"],
            "recipient": row["recipient"],
            "subject": row["subject"],
            "status": row["status"],
            "error": row["error"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_connector(row: sqlite3.Row) -> dict:
        config = {}
        try:
            config = json.loads(row["config"])
        except (json.JSONDecodeError, TypeError):
            config = {}
        keys = row.keys()
        return {
            "id": row["id"],
            "name": row["name"],
            "type": row["type"],
            "config": config,
            "workspace": row["workspace"],
            "status": row["status"],
            "file_count": row["file_count"],
            "chunk_count": row["chunk_count"],
            "processed_chunks": row["processed_chunks"] if "processed_chunks" in keys else 0,
            "total_chunks": row["total_chunks"] if "total_chunks" in keys else 0,
            "current_step": row["current_step"] if "current_step" in keys else "",
            "last_run_at": row["last_run_at"],
            "error": row["error"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_kb_version(row: sqlite3.Row) -> dict:
        return {
            "id": row["id"],
            "filename": row["filename"],
            "action": row["action"],
            "size": row["size"],
            "chunk_count": row["chunk_count"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _row_to_workspace(row: sqlite3.Row) -> dict:
        return {
            "name": row["name"],
            "display_name": row["display_name"],
            "description": row["description"],
            "is_isolated": bool(row["is_isolated"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def _row_to_image_asset(row: sqlite3.Row) -> dict:
        try:
            metadata = json.loads(row["metadata"] or "{}")
        except (TypeError, ValueError):
            metadata = {}
        return {
            "asset_id": row["asset_id"],
            "user_id": row["user_id"],
            "workspace": row["workspace"],
            "conversation_id": row["conversation_id"],
            "kind": row["kind"],
            "filename": row["filename"],
            "path": row["path"],
            "source_filename": row["source_filename"],
            "prompt": row["prompt"],
            "created_at": row["created_at"],
            "metadata": metadata if isinstance(metadata, dict) else {},
        }


def file_content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def file_path_hash(path: str | Path, chunk_size: int = 1 << 20) -> str:
    """Streaming SHA-256 of a file without loading it fully into memory."""
    hasher = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk_size)
            if not block:
                break
            hasher.update(block)
    return hasher.hexdigest()


storage = ConversationStore()
