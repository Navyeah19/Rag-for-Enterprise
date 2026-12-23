"""Structured query intent → retrieval requirements.

``analyze_query`` turns a free-text question into explicit retrieval
requirements so a multi-source question (e.g. "which employee works on which
project?") is answered with retrieval across *each* required source rather
than one global top-k. Requirements are derived deterministically from the
existing intent signals (``query_routing``, explicit sources, entity hints);
no model call is made, so behaviour is reproducible and cheap.
"""

from dataclasses import dataclass
import re

from backend.config import settings
from backend.services.query_intent import classify_query_intent, decompose_query
from backend.services.query_routing import classify_query

# Known document titles / source names in the knowledge base, used to steer
# retrieval toward the right source even when the phrase differs slightly.
_SOURCE_ALIASES: dict[str, tuple[str, ...]] = {
    "employees": ("employee directory", "employees", "employee master", "roster", "staff list"),
    "projects": ("project portfolio", "projects", "project master", "portfolio", "initiatives"),
    "allocations": ("project allocation", "allocation", "allocations", "resource allocation"),
    "leave": ("leave policy", "leave", "annual leave", "time off", "pto", "vacation"),
    "laptops": ("laptop assignment", "laptop", "laptops", "device assignment", "hardware", "it assets", "asset"),
    "floor_plan": ("floor plan", "floorplan", "floor map", "office layout", "facility layout", "hq map"),
    "employee_handbook": ("employee handbook", "hr handbook"),
    "security_policy": ("security policy", "security guidelines", "security rules", "information security", "cybersecurity"),
    "vendor_contract": ("vendor contract", "vendor agreement", "supplier contract", "supplier agreement"),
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
                aliases[0],
                visual=(is_visual_route and key == "floor_plan"),
            )

    # A bare "handbook" in a generated search query may be an expansion term
    # for a different policy question. Only bind it to the HR source when the
    # user explicitly refers to "the/our/this handbook"; named employee/HR
    # handbook references continue to match through the aliases above.
    if re.search(r"\b(?:the|our|this)\s+handbook\b", lowered):
        add("employee_handbook", "employee handbook")

    for token, key in _EXPLICIT_SOURCES.items():
        if key == "employees" and re.search(r"\b(?:employee|hr)\s+handbook\b", lowered):
            continue
        if token in lowered:
            add(
                key,
                key.replace("_", " "),
                visual=(is_visual_route and key == "floor_plan"),
            )

    # Incident-response questions span several evidence classes. A single
    # general query tends to return incident-log rows while missing the policy,
    # escalation procedure, and employee reporting responsibilities. Run
    # focused, additive searches for each class; none of these queries changes
    # what counts as grounded evidence.
    incident_response_process = (
        (
            re.search(r"\b(?:incident\s+response|incident\s+handling)\b", lowered)
            and re.search(
                r"\b(?:process|procedure|policy|escalat\w*|responsibilit\w*|report\w*|respond\w*|handle\w*)\b",
                lowered,
            )
        )
        or (
            re.search(r"\b(?:security|breach)\b", lowered)
            and re.search(r"\b(?:incident|incidents|incident\s+log)\b", lowered)
            and re.search(r"\b(?:polic\w*|procedur\w*|escalat\w*|responsibilit\w*)\b", lowered)
        )
    )
    if incident_response_process:
        # In a process/policy question, a generic directory lookup is not
        # evidence of employee reporting duties; the focused responsibility
        # search below should own that question.
        if "employees" in seen:
            requirements = [item for item in requirements if item.key != "employees"]
            seen.discard("employees")
        add("security_policy", "security incident response policy escalation procedure")
        add("incident_records", "incident log severity status assigned team resolution")
        add(
            "employee_responsibilities",
            "employee responsibilities reporting suspected security incidents; IT Service Desk incident security escalation priority handoff communication procedure",
        )

    # Staffing contingencies need more than an allocation table. Preserve the
    # allocation lookup, and add focused searches for recorded qualifications /
    # availability and project actions / due dates. If those records do not
    # exist, downstream answer safeguards must say so rather than nominate a
    # replacement from a title or allocation percentage alone.
    staffing_contingency = re.search(
        r"\b(?:unavailable|availability|replace(?:ment)?|substitute|backup|coverage)\b",
        lowered,
    )
    if staffing_contingency:
        # The allocation and capability searches carry the employee dimension;
        # the generic employee alias mostly retrieves handbook noise here.
        if "employees" in seen:
            requirements = [item for item in requirements if item.key != "employees"]
            seen.discard("employees")
        add(
            "staffing_scenario_evidence",
            "employee engineering skills qualifications availability workload project sprint meeting minutes action owner milestone due date status",
        )

    if is_visual_route:
        from backend.services.query_routing import detect_requested_visual_types
        v_types = detect_requested_visual_types(query)
        if "floor_plan" in v_types or (
            not v_types and any(kw in lowered for kw in ("floor", "room", "office map", "layout", "where is", "located", "hq map"))
        ):
            add("floor_plan", "floor plan", visual=True)
        elif "architecture_diagram" in v_types:
            add("architecture_diagram", "architecture diagram", visual=True)
        elif v_types & {"chart", "graph", "dashboard", "report"}:
            add("chart_dashboard", "charts and dashboards", visual=True)
        else:
            add("visual_evidence", "visual evidence", visual=True)

    # Multi-demand questions (comparisons and explicit second asks) are split
    # into focused subqueries so each demand earns its own retrieval pass. A
    # component already represented by a named-source requirement is skipped:
    # that requirement's text is the stronger retrieval query, and duplicating
    # it would consume the requirement cap.
    # Hand-authored multi-source rules (incident response, staffing
    # contingency) already name each evidence class explicitly. Splitting the
    # question again would add less focused queries and could push those
    # classes past the requirement cap.
    specialized_requirements = bool(incident_response_process or staffing_contingency)
    components = (
        [] if specialized_requirements
        else decompose_query(query, max_parts=settings.requirement_max)
    )
    if len(components) >= 2:
        normalized_existing = [
            " ".join(item.text.casefold().split()) for item in requirements
        ]

        def covered_by_existing(candidate: str) -> bool:
            normalized = " ".join(candidate.casefold().split())
            return any(
                normalized == existing
                or normalized in existing
                or existing in normalized
                for existing in normalized_existing
            )

        intent = classify_query_intent(query)
        leading = intent.kind in {"comparison", "cross_document", "multi_part"}
        decomposed: list[RetrievalRequirement] = []
        for index, component in enumerate(components, start=1):
            if covered_by_existing(component):
                continue
            key = f"component_{index}"
            if key in seen:
                continue
            seen.add(key)
            decomposed.append(RetrievalRequirement(key=key, text=component))
        if decomposed:
            # A comparison's two subjects are the question; keep them ahead of
            # broader source requirements so the cap cannot drop either side.
            requirements = (
                decomposed + requirements if leading else requirements + decomposed
            )

    if not requirements:
        requirements.append(RetrievalRequirement(key="general", text=query))

    # Keep deterministic ordering; never exceed the configured requirement cap.
    capped = requirements[: settings.requirement_max]
    return QueryRequirements(original=query, requirements=capped)
