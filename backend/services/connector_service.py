"""Connector framework.

Connectors ingest files from an external/local source (a local folder or a git
repository) into a workspace-scoped Pinecone namespace and BM25 collection so
the content is searchable with the existing hybrid pipeline. The framework is
fully generic: every connector carries its own name, type and JSON config, and
no document, repository, employee, company or query is hardcoded anywhere.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import re
import shutil
import socket
import subprocess
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from langchain_core.documents import Document

from backend.config import settings
from backend.services.chunking import chunk_documents
from backend.services.embedding_service import generate_embeddings
from backend.services.evidence_filter import filter_by_relevance
from backend.services.hybrid_search import hybrid_search_service
from backend.services.ingestion_service import load_file
from backend.services.pinecone_service import delete_by_filter, upload_chunks
from backend.services.storage_service import storage
from backend.services.code_loader import is_secret_or_excluded_file

logger = logging.getLogger(__name__)

CONNECTOR_WORK_DIR = Path(settings.connector_work_dir)

# Directories that are never crawled for any connector (generic, not
# project-specific).
EXCLUDED_DIRS = {
    ".git",
    ".svn",
    ".hg",
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    ".tox",
    ".idea",
    ".vscode",
    "dist",
    "build",
    ".next",
    "target",
    ".pytest_cache",
    ".mypy_cache",
}


def _workspace_collection(workspace: str) -> str:
    return f"{settings.connector_namespace_prefix}{workspace}"


def _extension_allowed(ext: str) -> bool:
    return ext.lower() in {allowed.lower() for allowed in settings.connector_supported_extensions}


_BLOCKED_NETWORKS = tuple(
    ipaddress.ip_network(network)
    for network in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.0.0.0/24",
        "192.168.0.0/16",
        "198.18.0.0/15",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
)

_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")

_ALLOWED_GIT_SCHEMES = {"https", "http"}

_BRANCH_PATTERN = re.compile(r"^[A-Za-z0-9._/-]+$")


def _reject_internal_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> None:
    if any(ip.version == network.version and ip in network for network in _BLOCKED_NETWORKS):
        raise ValueError("Git connector URL must not target a private or internal address")
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_reserved
        or ip.is_unspecified
        or ip.is_multicast
    ):
        raise ValueError("Git connector URL must not target a private or internal address")


def _reject_internal_host(host: str) -> None:
    normalized = host.strip().strip("[]").rstrip(".").lower()
    if not normalized:
        raise ValueError("Git connector URL is missing a host")
    if normalized == "localhost" or normalized.endswith(_BLOCKED_HOST_SUFFIXES):
        raise ValueError("Git connector URL must not target an internal host")
    try:
        literal = ipaddress.ip_address(normalized)
    except ValueError:
        literal = None
    if literal is not None:
        _reject_internal_ip(literal)
        return
    try:
        infos = socket.getaddrinfo(normalized, None, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, OSError) as exc:
        raise ValueError("Git connector host could not be resolved") from exc
    addresses = {str(info[4][0]).split("%", 1)[0] for info in infos if info[4]}
    if not addresses:
        raise ValueError("Git connector host could not be resolved")
    for address in addresses:
        _reject_internal_ip(ipaddress.ip_address(address))


def validate_git_url(repo_url: str) -> str:
    """Validate a git remote URL against scheme and SSRF rules.

    Called when a connector is created/updated and again immediately before
    every clone/fetch so DNS changes (rebinding) are re-checked.
    """
    url = (repo_url or "").strip()
    if not url:
        raise ValueError("Git connector requires a repo URL in its config.")
    parsed = urlsplit(url)
    if parsed.scheme.lower() not in _ALLOWED_GIT_SCHEMES:
        raise ValueError("Git connector URL must use http:// or https://")
    if not parsed.hostname:
        raise ValueError("Git connector URL is missing a host")
    _reject_internal_host(parsed.hostname)
    return url


def validate_branch(branch: str | None) -> str | None:
    name = (branch or "").strip()
    if not name:
        return None
    if name.startswith("-") or not _BRANCH_PATTERN.match(name) or ".." in name:
        raise ValueError("Git connector branch name is invalid")
    return name


def _allowed_roots() -> list[Path]:
    roots: list[Path] = []
    for raw in settings.connector_allowed_roots:
        try:
            resolved = Path(raw).expanduser().resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if resolved.is_dir():
            roots.append(resolved)
    return roots


def resolve_local_folder(folder: str) -> Path:
    """Resolve a local connector path and enforce the configured root allowlist."""
    raw = (folder or "").strip()
    if not raw:
        raise ValueError("Local folder connector requires a path in its config.")
    try:
        resolved = Path(raw).expanduser().resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Local folder does not exist or cannot be resolved") from exc
    if not resolved.is_dir():
        raise ValueError("Local folder must be an existing directory")
    roots = _allowed_roots()
    if not roots:
        raise ValueError(
            "Local folder connectors are disabled: configure CONNECTOR_ALLOWED_ROOTS on the server"
        )
    if not any(resolved == root or resolved.is_relative_to(root) for root in roots):
        raise ValueError("Local folder is outside the configured allowed roots")
    return resolved


def validate_connector_config(connector_type: str, config: dict) -> dict:
    """Validate and normalize connector config before it is persisted."""
    config = dict(config or {})
    if connector_type == "local_folder":
        config["path"] = str(resolve_local_folder(str(config.get("path") or "")))
    elif connector_type == "git":
        config["repo"] = validate_git_url(str(config.get("repo") or ""))
        branch = validate_branch(str(config.get("branch") or ""))
        if branch:
            config["branch"] = branch
        else:
            config.pop("branch", None)
    return config


def _scan_folder(root: Path) -> list[Path]:
    try:
        resolved_root = root.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError("Connector folder does not exist or cannot be resolved") from exc
    files: list[Path] = []
    for path in resolved_root.rglob("*"):
        if path.is_symlink():
            continue
        if path.is_dir():
            continue
        relative_parts = path.relative_to(resolved_root).parts
        if any(part in EXCLUDED_DIRS for part in relative_parts) or is_secret_or_excluded_file(path):
            continue
        try:
            resolved_path = path.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        if not resolved_path.is_relative_to(resolved_root):
            continue
        if _extension_allowed(resolved_path.suffix):
            files.append(resolved_path)
    return files


def _git_available() -> bool:
    return shutil.which("git") is not None


def _git_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update(
        {
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_ASKPASS": "",
            "SSH_ASKPASS": "",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": os.devnull,
            "GIT_ALLOW_PROTOCOL": "https:http",
        }
    )
    return env


def _git_command() -> list[str]:
    return [
        "git",
        "-c", "http.followRedirects=false",
        "-c", "protocol.allow=never",
        "-c", "protocol.https.allow=always",
        "-c", "protocol.http.allow=always",
        "-c", "core.symlinks=false",
    ]


def _run_git(args: list[str], timeout: int) -> None:
    subprocess.run(
        _git_command() + args,
        check=True,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=_git_env(),
    )


def _sync_git_repo(connector_id: str, config: dict) -> Path:
    """Clone or update a git repository into a per-connector working directory."""
    repo_url = validate_git_url(str(config.get("repo") or ""))
    branch = validate_branch(str(config.get("branch") or ""))
    target = CONNECTOR_WORK_DIR / connector_id
    if target.exists() and (target / ".git").exists():
        _run_git(["-C", str(target), "fetch", "--all"], timeout=600)
        if branch:
            _run_git(["-C", str(target), "checkout", "--detach", f"origin/{branch}"], timeout=120)
        _run_git(
            ["-C", str(target), "reset", "--hard", f"origin/{branch}" if branch else "origin/HEAD"],
            timeout=600,
        )
    else:
        if target.exists():
            shutil.rmtree(target, ignore_errors=True)
        target.mkdir(parents=True, exist_ok=True)
        args = ["clone", "--depth", "1"]
        if branch:
            args += ["--branch", branch]
        args += ["--", repo_url, str(target)]
        _run_git(args, timeout=1200)
    return target


def collect_source_files(connector_id: str, connector_type: str, config: dict) -> tuple[list[Path], Path]:
    """Resolve the files a connector points at. Pure scanning + git sync."""
    if connector_type == "local_folder":
        base = resolve_local_folder(str(config.get("path") or ""))
        return _scan_folder(base), base
    if connector_type == "git":
        if not _git_available():
            raise ValueError("Git is not installed on this host; a git connector cannot run.")
        base = _sync_git_repo(connector_id, config)
        return _scan_folder(base), base
    if connector_type == "google_drive":
        owner_id = str(config.get("owner_id", ""))
        selected = config.get("selected_items") or []
        if not owner_id or not selected:
            raise ValueError("Google Drive imports require authorization and explicit file or folder selections.")
        base = CONNECTOR_WORK_DIR / connector_id
        if base.exists():
            shutil.rmtree(base, ignore_errors=True)
        base.mkdir(parents=True, exist_ok=True)
        from backend.services.google_drive_service import download_selected

        downloaded, failures = download_selected(owner_id, str(config.get("workspace", "enterprise")), selected, base)
        if failures:
            import json

            (base / ".connector_failures.json").write_text(json.dumps(failures), encoding="utf-8")
        return downloaded, base
    raise ValueError(f"Unsupported connector type: {connector_type}")


def _load_connector_file(file: Path, base_dir: Path, workspace: str = "enterprise") -> list[Document]:
    """Load one connector file through the central ingestion dispatcher."""
    return load_file(file, base_dir=base_dir, workspace=workspace)


def _embed_chunks(
    chunks: list[dict],
    connector_id: str | None = None,
    job_manager: ConnectorJobManager | None = None,
) -> list[dict]:
    """Generate embeddings in batches while reporting progress and logging."""
    if not chunks:
        return chunks
    total = len(chunks)
    logger.info(f"[CONNECTOR] Embedding progress: 0/{total}")
    if connector_id:
        storage.set_connector_progress(connector_id, 0, total, "embedding")
        if job_manager:
            job_manager._update_progress(connector_id, 0, total, "embedding", "running")

    texts = [chunk["text"] for chunk in chunks]
    batch_size = max(1, getattr(settings, "embedding_batch_size", 64))
    all_embeddings: list[list[float]] = []

    for start in range(0, total, batch_size):
        if job_manager and job_manager.is_shutting_down():
            raise InterruptedError("Embedding interrupted by server shutdown.")
        batch_texts = texts[start : start + batch_size]
        batch_embs = generate_embeddings(batch_texts)
        all_embeddings.extend(batch_embs)
        processed = len(all_embeddings)
        logger.info(f"[CONNECTOR] Embedding progress: {processed}/{total}")
        if connector_id:
            storage.set_connector_progress(connector_id, processed, total, "embedding")
            if job_manager:
                job_manager._update_progress(connector_id, processed, total, "embedding", "running")

    for index, chunk in enumerate(chunks):
        chunk["embedding"] = all_embeddings[index]
    return chunks


class ConnectorJobManager:
    """Thread-safe manager for long-running connector ingestion jobs."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active_threads: dict[str, threading.Thread] = {}
        self._job_progress: dict[str, dict[str, Any]] = {}
        self._shutdown_event = threading.Event()

    def is_shutting_down(self) -> bool:
        return self._shutdown_event.is_set()

    def is_running(self, connector_id: str) -> bool:
        with self._lock:
            thread = self._active_threads.get(connector_id)
            if thread is not None:
                if thread.is_alive():
                    return True
                # Thread finished; clean up
                self._active_threads.pop(connector_id, None)
            return False

    def _update_progress(
        self,
        connector_id: str,
        processed_chunks: int,
        total_chunks: int,
        step: str,
        status: str,
        error: str | None = None,
    ) -> None:
        with self._lock:
            self._job_progress[connector_id] = {
                "connector_id": connector_id,
                "status": status,
                "processed_chunks": processed_chunks,
                "total_chunks": total_chunks,
                "current_step": step,
                "error": error,
            }

    def get_progress(self, connector_id: str) -> dict[str, Any]:
        with self._lock:
            if connector_id in self._job_progress:
                return dict(self._job_progress[connector_id])
        connector = storage.get_connector(connector_id)
        if not connector:
            return {"status": "not_found", "error": "Connector not found."}
        return {
            "connector_id": connector_id,
            "status": connector.get("status", "pending"),
            "processed_chunks": connector.get("processed_chunks", 0),
            "total_chunks": connector.get("total_chunks", 0),
            "current_step": connector.get("current_step", ""),
            "error": connector.get("error"),
        }

    def start_job(self, connector_id: str, background: bool = True) -> dict:
        connector = storage.get_connector(connector_id)
        if not connector:
            return {"status": "error", "message": "Connector not found."}

        with self._lock:
            thread = self._active_threads.get(connector_id)
            if thread is not None and thread.is_alive():
                return {
                    "status": "already_running",
                    "message": "Connector ingestion is already running.",
                    "connector_id": connector_id,
                }

        # Reset status in storage
        storage.set_connector_run_result(
            connector_id,
            "running",
            processed_chunks=0,
            total_chunks=0,
            current_step="started",
            error=None,
        )
        self._update_progress(connector_id, 0, 0, "started", "running")

        if background:
            thread = threading.Thread(
                target=self._execute_job,
                args=(connector_id,),
                name=f"connector-worker-{connector_id}",
                daemon=True,
            )
            with self._lock:
                self._active_threads[connector_id] = thread
            thread.start()
            return {
                "status": "started",
                "message": "Connector ingestion started in background.",
                "connector_id": connector_id,
            }
        else:
            return self._execute_job(connector_id)

    def _execute_job(self, connector_id: str) -> dict:
        connector = storage.get_connector(connector_id)
        if not connector:
            return {"status": "error", "message": "Connector not found."}

        name = connector.get("name", connector_id)
        logger.info(f"[CONNECTOR] Started connector_id={connector_id} name={name}")
        self._update_progress(connector_id, 0, 0, "scanning", "running")

        try:
            files, base_dir = collect_source_files(
                connector_id, connector["type"], connector["config"]
            )
            drive_failures = []
            if connector["type"] == "google_drive":
                failure_file = base_dir / ".connector_failures.json"
                if failure_file.exists():
                    import json

                    drive_failures = json.loads(failure_file.read_text(encoding="utf-8"))
                    failure_file.unlink(missing_ok=True)
            logger.info(f"[CONNECTOR] Files discovered: {len(files)}")
            self._update_progress(connector_id, 0, 0, "chunking", "running")

            documents: list[Document] = []
            for file in files:
                if self._shutdown_event.is_set():
                    raise InterruptedError("Ingestion was interrupted by server shutdown.")
                try:
                    loaded = _load_connector_file(file, base_dir, connector["workspace"])
                    relative = file.relative_to(base_dir).as_posix()
                    for document in loaded:
                        metadata = dict(document.metadata)
                        metadata.update({
                            "connector": connector["type"],
                            "connector_id": connector_id,
                            "connector_name": name,
                            "source_name": name,
                            "workspace_id": connector["workspace"],
                            "original_path": relative,
                            "folder_path": str(Path(relative).parent) if str(Path(relative).parent) != "." else "",
                            "file_name": file.name,
                            "file_extension": file.suffix.lower(),
                            "source": relative,
                            "path": relative,
                            "relative_path": relative,
                        })
                        if connector["type"] == "google_drive":
                            metadata["content_type"] = "code" if metadata.get("code_file") else metadata.get("content_type", "document")
                            metadata["source_type"] = "google_drive"
                        documents.append(Document(page_content=document.page_content, metadata=metadata))
                except Exception as exc:  # one bad file must not abort the run
                    logger.warning(
                        "connector_file_load_failed",
                        extra={"file": str(file), "error": str(exc)},
                    )

            chunks = chunk_documents(documents)
            total_chunks = len(chunks)
            logger.info(f"[CONNECTOR] Chunks created: {total_chunks}")
            self._update_progress(connector_id, 0, total_chunks, "embedding", "running")

            embedded_chunks = _embed_chunks(
                chunks, connector_id=connector_id, job_manager=self
            )

            self._update_progress(connector_id, total_chunks, total_chunks, "indexing", "running")
            collection = _workspace_collection(connector["workspace"])
            # Keep the connector-specific collection while also making enterprise
            # imports available to the normal chat pipeline. Merge by connector
            # id so one connector can never replace another source's vectors.
            connector_namespace = collection
            workspace_collection = connector["workspace"]
            workspace_namespace = None if workspace_collection == "enterprise" else f"{settings.connector_namespace_prefix}{workspace_collection}"
            for target_collection, target_namespace in (
                (collection, connector_namespace),
                (workspace_collection, workspace_namespace),
            ):
                delete_by_filter(target_namespace, {"connector_id": connector_id})
                if embedded_chunks:
                    upload_chunks(embedded_chunks, namespace=target_namespace)
                prior = hybrid_search_service._cache.get_collection(target_collection)
                prior = [record for record in prior if (record.get("metadata") or {}).get("connector_id") != connector_id]
                hybrid_search_service.index_chunks(target_collection, prior + embedded_chunks)
            if connector["type"] == "google_drive":
                from backend.services.semantic_cache import semantic_cache

                semantic_cache.clear()
            logger.info(f"[CONNECTOR] Index persisted workspace={workspace_collection} connector_namespace={connector_namespace}")

            storage.set_connector_run_result(
                connector_id,
                "success",
                file_count=len(files),
                chunk_count=len(embedded_chunks),
                processed_chunks=len(embedded_chunks),
                total_chunks=len(embedded_chunks),
                current_step="completed",
                error=(f"{len(drive_failures)} Drive item(s) could not be imported." if drive_failures else None),
            )
            self._update_progress(
                connector_id,
                len(embedded_chunks),
                len(embedded_chunks),
                "completed",
                "success",
            )
            logger.info(f"[CONNECTOR] Completed connector_id={connector_id}")
            return {
                "status": "success",
                "connector_id": connector_id,
                "workspace": connector["workspace"],
                "files_indexed": len(files),
                "chunks_indexed": len(embedded_chunks),
                "files_failed": len(drive_failures),
                "failed_files": drive_failures,
            }
        except Exception as exc:
            logger.error(
                f"[CONNECTOR] Failed: {exc}",
                extra={"connector_id": connector_id, "error": str(exc)},
                exc_info=True,
            )
            storage.set_connector_run_result(
                connector_id,
                "failed",
                current_step="failed",
                error=str(exc),
            )
            self._update_progress(connector_id, 0, 0, "failed", "failed", error=str(exc))
            return {"status": "error", "message": str(exc)}
        finally:
            with self._lock:
                self._active_threads.pop(connector_id, None)

    def wait_for_job(self, connector_id: str, timeout: float | None = None) -> bool:
        """Wait for a background job to finish (primarily for testing)."""
        thread = None
        with self._lock:
            thread = self._active_threads.get(connector_id)
        if thread is not None:
            thread.join(timeout=timeout)
            return not thread.is_alive()
        return True

    def shutdown_all(self, timeout: float = 3.0) -> None:
        """Signal all jobs to stop and wait up to timeout seconds."""
        self._shutdown_event.set()
        with self._lock:
            threads = list(self._active_threads.values())
        for thread in threads:
            if thread.is_alive():
                thread.join(timeout=timeout)


job_manager = ConnectorJobManager()


def run_connector(connector_id: str, background: bool = False) -> dict:
    """Fetch, load, chunk, embed and index everything a connector points at.

    By default executes synchronously when called directly (e.g. from service or test).
    """
    return job_manager.start_job(connector_id, background=background)


def start_connector_job(connector_id: str, background: bool = True) -> dict:
    """Start connector ingestion job (background by default for API routes)."""
    return job_manager.start_job(connector_id, background=background)


def get_connector_progress(connector_id: str) -> dict:
    """Get live progress status for a connector."""
    return job_manager.get_progress(connector_id)


def shutdown_connector_jobs(timeout: float = 3.0) -> None:
    """Graceful shutdown for background ingestion jobs."""
    job_manager.shutdown_all(timeout=timeout)


def search_connector(connector_id: str, question: str) -> dict:
    """Run the existing hybrid pipeline against a connector's collection."""
    connector = storage.get_connector(connector_id)
    if not connector:
        return {"status": "error", "message": "Connector not found."}
    collection = _workspace_collection(connector["workspace"])
    retrieval = hybrid_search_service.retrieve(
        question, collection_id=collection, semantic_namespace=collection
    )
    retrieval = filter_by_relevance(retrieval)
    return {
        "status": "success",
        "connector_id": connector_id,
        "workspace": connector["workspace"],
        "context": retrieval.context,
        "citations": retrieval.citations,
        "citation_details": retrieval.citation_details,
    }
