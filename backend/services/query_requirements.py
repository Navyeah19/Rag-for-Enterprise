"""Structured query intent → retrieval requirements.

``analyze_query`` turns a free-text question into explicit retrieval
requirements so a multi-source question (e.g. "which employee works on which
project?") is answered with retrieval across *each* required source rather
than one global top-k. Requirements are derived deterministically from the
existing intent signals (``query_routing``, explicit sources, entity hints);
no model call is made, so behaviour is reproducible and cheap.
"""

from dataclasses import dataclass

from backend.config import settings
from backend.services.query_routing import classify_query

# Known document titles / source names in the knowledge base, used to steer
# retrieval toward the right source even when the phrase differs slightly.
_SOURCE_ALIASES: dict[str, tuple[str, ...]] = {
    "employees": ("employees", "employee directory", "employee master", "roster", "staff list"),
    "projects": ("projects", "project portfolio", "project master", "portfolio", "initiatives"),
    "allocations": ("allocation", "allocations", "project allocation", "resource allocation"),
    "leave": ("leave", "leave policy", "annual leave", "time off", "pto", "vacation"),
    "laptops": ("laptop", "laptops", "device assignment", "hardware", "it assets", "asset"),
    "floor_plan": ("floor plan", "floorplan", "floor map", "office layout", "facility layout", "hq map"),
}

# Lowercased source tokens that a user can name explicitly.
_EXPLICIT_SOURCES = {
    "employee": "employees",
    "employees": "employees",
    "project": "projects",
    "projects": "projects",
    "portfolio": "projects",
    "allocation": "allocations",
    "allocations": "allocations",
    "leave": "leave",
    "leave policy": "leave",
    "laptop": "laptops",
    "laptops": "laptops",
    "laptop assignment": "laptops",
    "floor plan": "floor_plan",
    "floorplan": "floor_plan",
    "office layout": "floor_plan",
}


@dataclass
class RetrievalRequirement:
    """One named source that must be represented in the retrieved context."""

    key: str
    text: str
    visual: bool = False


@dataclass
class QueryRequirements:
    """The full retrieval requirements for a single question."""

    original: str
    requirements: list[RetrievalRequirement]

    @property
    def keys(self) -> list[str]:
        return [r.key for r in self.requirements]

    def for_visual(self) -> bool:
        return any(r.visual for r in self.requirements)


def analyze_query(query: str) -> QueryRequirements:
    """Compute retrieval requirements for ``query``."""
    lowered = " ".join(query.lower().split())
    requirements: list[RetrievalRequirement] = []
    seen: set[str] = set()

    intent = classify_query(query)
    is_visual_route = intent != "text_only"

    def add(key: str, text: str, visual: bool = False) -> None:
        if key in seen:
            return
        seen.add(key)
        requirements.append(RetrievalRequirement(key=key, text=text, visual=visual))

    for key, aliases in _SOURCE_ALIASES.items():
        if any(alias in lowered for alias in aliases):
            add(
                key,
                key.replace("_", " "),
                visual=(is_visual_route and key == "floor_plan"),
            )

    for token, key in _EXPLICIT_SOURCES.items():
        if token in lowered:
            add(
                key,
                key.replace("_", " "),
                visual=(is_visual_route and key == "floor_plan"),
            )

    if is_visual_route:
        add("floor_plan", "floor plan", visual=True)

    if not requirements:
        requirements.append(RetrievalRequirement(key="general", text=query))

    # Keep deterministic ordering; never exceed the configured requirement cap.
    capped = requirements[: settings.requirement_max]
    return QueryRequirements(original=query, requirements=capped)
