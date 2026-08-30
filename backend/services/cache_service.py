"""Persistent, query-time read-only cache for BM25 corpora."""

import json
import os
from pathlib import Path
from threading import RLock

from backend.config import settings


class BM25CorpusCache:
    """Stores collection chunks as JSON and atomically replaces updated collections."""

    def __init__(self, path: str | None = None):
        self._path = Path(path or settings.bm25_cache_path)
        self._lock = RLock()
        self._collections: dict[str, list[dict]] | None = None
        self._versions: dict[str, int] = {}

    def load(self) -> dict[str, list[dict]]:
        with self._lock:
            if self._collections is not None:
                return self._collections
            if not self._path.exists():
                self._collections = {}
                return self._collections
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
                self._collections = payload.get("collections", {})
            except (OSError, json.JSONDecodeError):
                self._collections = {}
            return self._collections

    def get_version(self, collection_id: str) -> int:
        with self._lock:
            return self._versions.get(collection_id, 0)

    def replace_collection(self, collection_id: str, records: list[dict]) -> None:
        with self._lock:
            collections = self.load()
            collections[collection_id] = records
            self._versions[collection_id] = self._versions.get(collection_id, 0) + 1
            self._path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = self._path.with_suffix(f"{self._path.suffix}.tmp")
            temporary_path.write_text(
                json.dumps({"collections": collections}, ensure_ascii=False),
                encoding="utf-8",
            )
            os.replace(temporary_path, self._path)

    def get_collection(self, collection_id: str) -> list[dict]:
        return list(self.load().get(collection_id, []))
