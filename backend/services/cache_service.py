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
        self._fingerprint: tuple[float, int] | None = None

    def _file_fingerprint(self) -> tuple[float, int] | None:
        try:
            stat = self._path.stat()
        except OSError:
            return None
        return (stat.st_mtime, stat.st_size)

    def load(self) -> dict[str, list[dict]]:
        """Return the persisted corpus, re-reading it whenever it changed on disk.

        A long-lived server must not keep answering from the corpus it happened
        to read first: indexing a document from another worker, or restoring the
        cache file, otherwise leaves the record-scoped retriever working from
        tables that no longer exist. A corpus that cannot be read is reported by
        keeping the previous contents rather than pretending it is empty.
        """
        with self._lock:
            fingerprint = self._file_fingerprint()
            if self._collections is not None and fingerprint == self._fingerprint:
                return self._collections
            if fingerprint is None:
                if self._collections is None:
                    self._collections = {}
                self._fingerprint = None
                return self._collections
            try:
                payload = json.loads(self._path.read_text(encoding="utf-8"))
                collections = payload.get("collections", {})
            except (OSError, json.JSONDecodeError):
                return self._collections or {}
            previous = self._collections
            self._collections = collections
            self._fingerprint = fingerprint
            if previous is not None:
                for collection_id in set(previous) | set(collections):
                    if previous.get(collection_id) != collections.get(collection_id):
                        self._versions[collection_id] = self._versions.get(collection_id, 0) + 1
            return self._collections

    def get_version(self, collection_id: str) -> int:
        with self._lock:
            self.load()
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
            self._fingerprint = self._file_fingerprint()

    def get_collection(self, collection_id: str) -> list[dict]:
        with self._lock:
            return list(self.load().get(collection_id, []))
