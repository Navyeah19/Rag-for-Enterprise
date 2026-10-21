"""Locate knowledge-base source files wherever the dataset currently sits.

``knowledge_base/`` is reorganized between dataset versions — the files move into
subdirectories such as ``New/``. Which folder a source lives in is not what these
tests assert: they check query behaviour against a file's own rows, so the lookup
searches under the knowledge base instead of pinning one path.
"""

from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
KNOWLEDGE_BASE = REPO_ROOT / "knowledge_base"


def knowledge_base_file(name: str) -> Path:
    """The path of the knowledge-base source called ``name``."""
    direct = KNOWLEDGE_BASE / name
    if direct.is_file():
        return direct
    for candidate in sorted(KNOWLEDGE_BASE.rglob(name)):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"{name} is not anywhere under {KNOWLEDGE_BASE}")
