"""Deterministic relational grounding for entity-filtered questions.

Resolves the entity a question names (a project or a department) against the
structured tables already indexed in the persisted corpus, filters the
retrieved chunk set so no record contradicts the resolved entity, re-attaches
every authoritative record for it (allocation rows, joined employee-directory
rows, and the visual floor-plan evidence), and emits a compact
[AUTHORITATIVE STRUCTURED EVIDENCE] block the generation prompt treats as
ground truth. ``validate_answer`` then checks the generated answer against the
filtered allocation set and the floor-plan evidence.

Everything is derived at query time from corpus metadata and row text — no
filenames, project names, department names, or employee IDs are hardcoded.
When no entity is resolved, the retrieval result passes through unchanged and
validation is a no-op.
"""
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.retrieval_models import (
    APPLIED_PREDICATES_KEY,
    RetrievedChunk,
    RetrievalResult,
    authoritative_table_note,
    build_source_aware_context,
    detail_from_chunk,
    is_record_engine_chunk,
)

logger = logging.getLogger(__name__)

_PROJECT_ID_RE = re.compile(r"\bPRJ\d+\b", re.I)
_PROJECT_PHRASE_RE = re.compile(
    r"\bprojects?\s+([A-Za-z][A-Za-z0-9 _&()-]{1,40}?)(?=[,.;:!?]|\s|$)", re.I
)
_DEPT_BEFORE_RE = re.compile(r"\b([A-Z][A-Za-z0-9 &()-]{1,40}?)\s+departments?\b")
_DEPT_OF_RE = re.compile(r"\bdepartments?\s+(?:of\s+)?([A-Z][A-Za-z0-9 &()-]{1,40}?)\b")
_CAPITALIZED_RE = re.compile(r"\b([A-Z][A-Za-z0-9&.-]*(?:\s+[A-Z][A-Za-z0-9&.-]*)*)\b")
_DEPT_SIGNAL_RE = re.compile(
    r"\b(?:who works in|works in|work in|located|which floor|where is|where are|"
    r"department|dept\.?|team|staff|works at|belong to|belongs to|belong in|belong|member of|part of)\b",
    re.I,
)
_FLOOR_HEADER_RE = re.compile(r"FLOOR\s+(\d+)(?:\s*\(([^)]*)\))?", re.I)
_ROOM_ITEM_RE = re.compile(r"^\s*[-*•]?\s*([^:]{2,60}?):\s*Room\s*(\d+)\s*$", re.I)
_EMP_RE = re.compile(r"\bEMP\d{2,4}\b", re.I)
_ROOM_CLAIM_RE = re.compile(r"\bRoom\s*(\d+)\b", re.I)
_FLOOR_CLAIM_RE = re.compile(r"\bFloor\s+(\d+)\b", re.I)
_VISUAL_ORIGINS = ("vision", "ocr_and_vision", "ocr", "embedded_image_metadata")

_MEMBERSHIP_HINTS = (
    r"\bwho\s+works?\s+on\b",
    r"\bwho\s+is\s+on\b",
    r"\b(?:are|is)\s+working\s+on\b",
    r"\bworks?\s+on\s+(?:the\s+)?(?:project|team)\b",
    r"\bwhich\s+employees?\b",
    r"\bemployees?\s+(?:assigned|working|listed|included|on|in|belonging|belong)\b",
    r"\bassigned\s+to\b",
    r"\bbelong(?:s|ing)?\s+to\b",
    r"\bproject\s+(?:team|members?|roster|roles?)\b",
    r"\blist\s+(?:all\s+)?(?:the\s+)?employees?\b",
    r"\bteam\s+members\b",
    r"\bmembers?\s+(?:of|on)\s+(?:the\s+)?project\b",
    r"\bwho\s+is\s+part\s+of\b",
    r"\b(?:who|which)\b.*\bwork(?:ing|s)?\b.*\b(?:project|team)\b",
    # SPRINT 3 FIX: Role-lookup patterns (sponsor, manager, lead, contact, responsible)
    r"\bwho\s+is\s+(?:the\s+)?(?:sponsor|lead|leader|manager|point\s+of\s+contact|poc|head)\b",
    r"\b(?:sponsor|lead|leader|manager|point\s+of\s+contact|poc|head)\s+(?:of|for)\b",
    r"\b(?:led|run|managed?|headed?)\s+by\b",
    r"\bresponsible\s+for\b",
    r"\bwho\s+(?:leads?|manages?|heads?|runs?)\b",
    r"\bcontact\s+(?:person|for|information)\b",
)

_OVERVIEW_HINTS = (
    r"\bwhat\s+is\s+(?:a\s+|the\s+)?project\b",
    r"\btell\s+me\s+about\s+(?:the\s+)?project\b",
    r"\bdescribe\s+(?:the\s+)?project\b",
    r"\bproject\s+overview\b",
    r"\boverview\s+of\s+(?:the\s+)?project\b",
    r"\bsummar(?:ize|ise)\s+(?:the\s+)?project\b",
    r"\bintroduction\s+to\s+(?:the\s+)?project\b",
    r"\babout\s+(?:the\s+)?project\b",
    r"\bwhat\s+does\s+the\s+project\b",
)


def _norm(value: Any = None) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _document_name(filename: Any) -> str:
    return re.split(r"[/\\]", filename or "Unknown")[-1]


def _is_visual_evidence(chunk: RetrievedChunk) -> bool:
    metadata = getattr(chunk, "metadata", None) or {}
    source_type = metadata.get("source_type") or metadata.get("content_type")
    return source_type == "image" or metadata.get("text_origin") in _VISUAL_ORIGINS


def _parse_row(record: dict) -> tuple[list[str], dict[str, str]]:
    """Re-derive (headers, {header: value}) from a persisted row record.

    A row labels each value with the column's display name, and every consumer
    reads the result back through ``_norm``, so the label is matched the same
    way: a header that differs from the label by case, spacing or punctuation
    still binds. Matching them literally instead leaves the record with no
    values at all, and an identifier it does state then reads as absent.
    """
    metadata = record.get("metadata") or {}
    headers = [header for header in (metadata.get("headers") or []) if header]
    by_label = {}
    for header in headers:
        by_label.setdefault(_norm(header), header)
    text = record.get("text") or ""
    values: dict[str, str] = {}
    for line in text.splitlines():
        label, separator, value = line.partition(":")
        if not separator:
            continue
        header = by_label.get(_norm(label))
        if header is not None:
            values[header] = value.strip()
    return headers, values


from collections import defaultdict
from threading import RLock

_STORE_CACHE: dict[tuple[str, str, int], "RelationalStore"] = {}
_STORE_LOCK = RLock()


def clear_relational_store_cache() -> None:
    """Clear in-memory RelationalStore cache."""
    with _STORE_LOCK:
        _STORE_CACHE.clear()


def get_relational_store(cache: BM25CorpusCache | None = None, collection_id: str = "enterprise") -> "RelationalStore":
    """Return a cached or newly initialized RelationalStore for the collection."""
    c = cache or BM25CorpusCache()
    path_key = str(getattr(c, "_path", id(c)))
    version = getattr(c, "get_version", lambda cid: 0)(collection_id)
    cache_key = (path_key, collection_id, version)
    with _STORE_LOCK:
        store = _STORE_CACHE.get(cache_key)
        if store is None:
            store = RelationalStore(c, collection_id)
            store._load()
            _STORE_CACHE[cache_key] = store
        return store


class RelationalStore:
    """Structured tables + image records loaded from the persisted corpus."""

    def __init__(self, cache: BM25CorpusCache | None = None, collection_id: str = "enterprise"):
        self._cache = cache or BM25CorpusCache()
        self._collection_id = collection_id
        self._tables: dict[str, dict] = {}
        self._rows_by_sid_row: dict[tuple[str, Any], dict] = {}
        self._image_records: list[dict] = []
        self._allocation_sids: set[str] = set()
        self._directory_sids: set[str] = set()
        self._alloc_rows_by_pid: dict[str, list[dict]] = defaultdict(list)
        self._alloc_rows_by_emp: dict[str, list[dict]] = defaultdict(list)
        self._dir_rows_by_emp: dict[str, list[dict]] = defaultdict(list)
        self._departments: dict[str, dict] = {}
        self._project_by_id: dict[str, tuple[str, str]] = {}
        self._project_by_name: dict[str, tuple[str, str]] = {}
        self._loaded = False

    @staticmethod
    def _has_column(headers: list[str], name: str) -> bool:
        return _norm(name) in {_norm(header) for header in headers}

    def _load(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        for record in self._cache.get_collection(self._collection_id):
            metadata = record.get("metadata") or {}
            source_type = metadata.get("source_type") or metadata.get("content_type")
            if source_type == "image":
                self._image_records.append(record)
                continue
            if metadata.get("doc_type") != "table_row":
                continue
            sid = metadata.get("structured_id")
            if not sid:
                continue
            table = self._tables.setdefault(
                sid,
                {
                    "filename": record.get("filename", ""),
                    "sheet": metadata.get("sheet"),
                    "title": metadata.get("document_title") or "",
                    "headers": [header for header in (metadata.get("headers") or []) if header],
                    "rows": [],
                },
            )
            headers, values = _parse_row(record)
            norm_values = {_norm(key): value for key, value in values.items()}
            entry = {
                "row": metadata.get("row"),
                "id": record.get("id"),
                "record": record,
                "values": norm_values,
            }
            table["rows"].append(entry)
            self._rows_by_sid_row[(sid, metadata.get("row"))] = entry

        for sid, table in self._tables.items():
            headers = table["headers"]
            has_emp = self._has_column(headers, "employeeid")
            has_proj = self._has_column(headers, "projectid")
            has_role = self._has_column(headers, "projectrole")
            has_dept = self._has_column(headers, "department")
            if has_emp and has_proj and has_role:
                self._allocation_sids.add(sid)
                for entry in table["rows"]:
                    pid = _norm(entry["values"].get("projectid", ""))
                    empid = _norm(entry["values"].get("employeeid", ""))
                    pname = entry["values"].get("projectname", "")
                    orig_pid = entry["values"].get("projectid", "")
                    if pid:
                        self._alloc_rows_by_pid[pid].append(entry)
                    if empid:
                        self._alloc_rows_by_emp[empid].append(entry)
                    if orig_pid and pname:
                        self._project_by_id.setdefault(_norm(orig_pid), (orig_pid, pname))
                        self._project_by_name.setdefault(_norm(pname), (orig_pid, pname))
            elif has_emp and has_dept and not has_proj:
                self._directory_sids.add(sid)
                for entry in table["rows"]:
                    empid = _norm(entry["values"].get("employeeid", ""))
                    dept = entry["values"].get("department", "").strip()
                    orig_empid = entry["values"].get("employeeid", "").strip()
                    if empid:
                        self._dir_rows_by_emp[empid].append(entry)
                    if dept and orig_empid:
                        key = _norm(dept)
                        group = self._departments.setdefault(key, {"department": dept, "employees": []})
                        if orig_empid not in group["employees"]:
                            group["employees"].append(orig_empid)

    def tables(self) -> dict[str, dict]:
        self._load()
        return self._tables

    def row_lookup(self) -> dict[tuple[str, Any], dict]:
        self._load()
        return self._rows_by_sid_row

    def image_records(self) -> list[dict]:
        self._load()
        return self._image_records

    def allocation_structured_ids(self) -> set[str]:
        self._load()
        return self._allocation_sids

    def directory_structured_ids(self) -> set[str]:
        self._load()
        return self._directory_sids

    def allocation_row_count(self) -> int:
        self._load()
        return sum(len(self._tables[sid]["rows"]) for sid in self._allocation_sids)

    def allocation_rows_for_project(self, project_id: str) -> list[dict]:
        self._load()
        return self._alloc_rows_by_pid.get(_norm(project_id), [])

    def allocation_rows_for_employees(self, emp_ids: set[str]) -> list[dict]:
        self._load()
        out: list[dict] = []
        for emp in emp_ids:
            out.extend(self._alloc_rows_by_emp.get(_norm(emp), []))
        return out

    def directory_rows_for_employees(self, emp_ids: set[str]) -> list[dict]:
        self._load()
        out: list[dict] = []
        for emp in emp_ids:
            out.extend(self._dir_rows_by_emp.get(_norm(emp), []))
        return out

    def departments(self) -> dict[str, dict]:
        self._load()
        return self._departments

    def employee(self, emp_id: str) -> dict | None:
        self._load()
        rows = self._dir_rows_by_emp.get(_norm(emp_id))
        return rows[0]["values"] if rows else None

    def resolve_project(self, hint: str) -> tuple[str, str] | None:
        self._load()
        hint_norm = _norm(hint)
        if not hint_norm:
            return None
        if hint_norm in self._project_by_id:
            return self._project_by_id[hint_norm]
        if hint_norm in self._project_by_name:
            return self._project_by_name[hint_norm]
        if len(hint_norm) >= 3:
            for key, value in self._project_by_name.items():
                if hint_norm in key or key in hint_norm:
                    return value
        return None

    def resolve_departments(self, hint: str) -> list[dict]:
        self._load()
        hint_norm = _norm(hint)
        if not hint_norm:
            return []
        depts = self.departments()
        if hint_norm in depts:
            return [depts[hint_norm]]
        matches: list[dict] = []
        for key, dept in depts.items():
            tokens = re.split(r"[^a-z0-9]+", key)
            if any(token and token == hint_norm for token in tokens):
                matches.append(dept)
            elif len(hint_norm) >= 3 and (hint_norm in key or key in hint_norm):
                matches.append(dept)
        matches.sort(key=lambda dept: len(_norm(dept["department"])))
        return matches


def _resolve_entity(question: str, store: RelationalStore) -> dict | None:
    text = (question or "").strip()
    if not text:
        return None

    match = _PROJECT_ID_RE.search(text)
    if match:
        resolved = store.resolve_project(match.group(0))
        if resolved:
            return {
                "kind": "project",
                "project_id": resolved[0],
                "project_name": resolved[1],
                "hint": match.group(0),
            }

    match = _PROJECT_PHRASE_RE.search(text)
    if match:
        resolved = store.resolve_project(match.group(1).strip())
        if resolved:
            return {
                "kind": "project",
                "project_id": resolved[0],
                "project_name": resolved[1],
                "hint": match.group(1).strip(),
            }

    candidates: list[dict] = []
    for match in _DEPT_BEFORE_RE.finditer(text):
        candidates.extend(store.resolve_departments(match.group(1)))
    for match in _DEPT_OF_RE.finditer(text):
        candidates.extend(store.resolve_departments(match.group(1)))
    if not candidates and _DEPT_SIGNAL_RE.search(text):
        for match in _CAPITALIZED_RE.finditer(text):
            resolved = store.resolve_departments(match.group(1))
            for d in resolved:
                if _norm(d["department"]) == _norm(match.group(1)):
                    candidates = [d]
                    break
            if candidates:
                break
        if not candidates:
            for match in _CAPITALIZED_RE.finditer(text):
                candidates.extend(store.resolve_departments(match.group(1)))
    if not candidates:
        return None

    seen: dict[str, dict] = {}
    for dept in candidates:
        seen.setdefault(_norm(dept["department"]), dept)
    departments = list(seen.values())
    return {
        "kind": "department",
        "departments": departments,
        "hint": ", ".join(dept["department"] for dept in departments),
    }


def _is_membership_question(question: str) -> bool:
    """True when the question asks for the complete set of people on a project.

    Semantic overview questions ("what is project X?") are explicitly
    recognized and excluded so they keep semantic retrieval instead of the
    strict structured filter.
    """
    lowered = (question or "").lower()
    if any(re.search(hint, lowered) for hint in _OVERVIEW_HINTS):
        return False
    return any(re.search(hint, lowered) for hint in _MEMBERSHIP_HINTS)


def _parse_floor_plan(text: str) -> tuple[list[dict], set[str]]:
    items: list[dict] = []
    floors: set[str] = set()
    current_floor: int | None = None
    current_label = ""
    for line in (text or "").splitlines():
        stripped = line.strip()
        match = _FLOOR_HEADER_RE.search(stripped)
        if match:
            current_floor = int(match.group(1))
            current_label = (match.group(2) or "").strip()
            floors.add(str(current_floor))
            continue
        if current_floor is None:
            continue
        match = _ROOM_ITEM_RE.match(stripped)
        if match:
            items.append(
                {
                    "floor": current_floor,
                    "label": current_label,
                    "item": match.group(1).strip(),
                    "room": int(match.group(2)),
                }
            )
            floors.add(str(current_floor))
    return items, floors


def _build_locations(
    dept_names: list[str],
    floor_plan_text: str,
    project_name: str | None,
    office_floor_by_dept: dict[str, int] | None = None,
) -> tuple[dict[str, dict], list[str]]:
    items, floors = _parse_floor_plan(floor_plan_text)
    project_tokens = [
        token
        for token in re.split(r"[^a-z0-9]+", _norm(project_name))
        if token and token != "project"
    ]
    office_floor_by_dept = office_floor_by_dept or {}
    locations: dict[str, dict] = {}
    unsupported: list[str] = []

    for dept in dept_names:
        dept_norm = _norm(dept)
        best: dict | None = None
        for item in items:
            item_norm = _norm(item["item"]) + " " + _norm(item["label"])
            if dept_norm and (dept_norm in item_norm or item_norm in dept_norm):
                if best is None or len(item_norm) < best["_len"]:
                    best = {
                        "floor": item["floor"],
                        "room": item["room"],
                        "label": item["item"],
                        "_len": len(item_norm),
                    }
        if best is None:
            for item in items:
                label_norm = _norm(item["label"])
                if dept_norm and dept_norm in label_norm:
                    best = {
                        "floor": item["floor"],
                        "room": None,
                        "label": item["label"] or item["item"],
                        "_len": len(label_norm),
                    }
                    break
        if best is None and project_tokens:
            for item in items:
                item_norm = _norm(item["item"])
                if any(token and token in item_norm for token in project_tokens):
                    best = {
                        "floor": item["floor"],
                        "room": item["room"],
                        "label": item["item"],
                        "_len": len(item_norm),
                    }
                    break
        if best is None:
            directory_floor = office_floor_by_dept.get(dept)
            if directory_floor is not None:
                best = {
                    "floor": directory_floor,
                    "room": None,
                    "label": "employee directory office floor",
                    "_len": 0,
                }
        if best is None:
            unsupported.append(dept)
        else:
            locations[dept] = {
                "floor": best["floor"],
                "room": best["room"],
                "label": best["label"],
            }
    return locations, unsupported


def _dedupe_members(alloc_rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """Deduplicate allocation rows by canonical Employee ID.

    Returns (unique member records in source order, role-conflict records).
    A role conflict is reported when the same employee appears with more than
    one project role across the allocation rows; the first row in source order
    wins.
    """
    seen: dict[str, dict] = {}
    conflicts: list[dict] = []
    ordered: list[dict] = []
    for entry in alloc_rows:
        employee_id = entry["values"].get("employeeid", "")
        role = entry["values"].get("projectrole", "")
        key = _norm(employee_id)
        if key not in seen:
            seen[key] = entry
            ordered.append(entry)
        else:
            role_a = seen[key]["values"].get("projectrole", "")
            role_b = role
            if _norm(role_a) != _norm(role_b) and not any(
                record.get("employee_id") == key for record in conflicts
            ):
                conflicts.append(
                    {"employee_id": employee_id, "role_a": role_a, "role_b": role_b}
                )
    return ordered, conflicts


def _source_names(store: RelationalStore, entity: dict) -> list[str]:
    """Authoritative source metadata (filenames) for the grounded tables."""
    names: list[str] = []
    seen_names: set[str] = set()
    if entity["kind"] == "project":
        for sid in store.allocation_structured_ids():
            name = _document_name(store.tables()[sid]["filename"])
            if name and name not in seen_names:
                seen_names.add(name)
                names.append(name)
    for sid in store.directory_structured_ids():
        name = _document_name(store.tables()[sid]["filename"])
        if name and name not in seen_names:
            seen_names.add(name)
            names.append(name)
    for record in store.image_records():
        name = _document_name(record.get("filename", ""))
        if name and name not in seen_names:
            seen_names.add(name)
            names.append(name)
    return names


_MISSING_ROSTER_CELL = "—"
_ROSTER_ORIGIN_NOTE = (
    "Each value is taken from the indexed record of the employee on that row; "
    "a dash means no indexed record states it."
)


def _roster_table_lines(roster: list[dict[str, str]]) -> list[str]:
    """Markdown lines for a roster, showing only the columns some member fills.

    A column no record states would render as a full column of placeholders,
    which reads as evidence about the records rather than as the absence of one,
    so it is left out. A gap in an otherwise useful column stays, marked with a
    dash and explained by the note printed under the table.
    """
    if not roster:
        return []
    columns = [name for name in roster[0] if any(row[name] for row in roster)]
    lines = [
        "| " + " | ".join(columns) + " |",
        "|" + "|".join("---" for _ in columns) + "|",
    ]
    for row in roster:
        lines.append(
            "| "
            + " | ".join(row.get(column) or _MISSING_ROSTER_CELL for column in columns)
            + " |"
        )
    return lines


def _structured_block(
    entity: dict,
    verified_members: list[dict],
    alloc_rows: list[dict],
    dir_rows: list[dict],
    locations: dict[str, dict],
    unsupported_depts: list[str],
    floor_plan_text: str,
    source_names: list[str],
) -> str:
    lines: list[str] = []
    lines.append(
        "[AUTHORITATIVE STRUCTURED EVIDENCE - treat this as ground truth for "
        "membership, roles, departments, and locations]"
    )
    lines.append("")

    member_count = len(verified_members)
    emp_to_dept = {
        entry["values"].get("employeeid", ""): entry["values"].get("department", "")
        for entry in dir_rows
        if entry["values"].get("employeeid")
    }
    emp_to_mgr = {
        entry["values"].get("employeeid", ""): entry["values"].get("manager", "")
        for entry in dir_rows
        if entry["values"].get("employeeid") and entry["values"].get("manager")
    }
    if entity["kind"] == "project":
        project_name = entity["project_name"]
        project_id = entity["project_id"]
        lines.append(f"PROJECT: {project_name} ({project_id})")
        lines.append("")
        lines.append(f"MEMBER_COUNT: {member_count}")
        lines.append(
            "MEMBERS (Employee ID | Employee Name | Project Role) - complete "
            "verified set from the project allocation:"
        )
        for member in verified_members:
            employee = member["values"].get("employeeid", "?")
            role = member["values"].get("projectrole", "")
            name = member.get("employee_name", "")
            lines.append(f"- {employee} | {name} | {role}")
        lines.append("")
        lines.append("EMPLOYEE DEPARTMENTS (joined by Employee ID from the employee directory):")
        for member in verified_members:
            employee = member["values"].get("employeeid", "?")
            dept = emp_to_dept.get(employee)
            if dept:
                lines.append(f"- {employee}: {dept}")
            else:
                lines.append(f"- {employee}: (no employee-directory record, so no department is known)")
    else:
        dept_names = entity["hint"]
        lines.append(f"DEPARTMENT(S): {dept_names}")
        lines.append("")
        lines.append(f"EMPLOYEES ({len(dir_rows)} records from the employee directory):")
        for entry in sorted(
            dir_rows,
            key=lambda entry: _norm(entry["values"].get("employeeid", "")),
        ):
            employee = entry["values"].get("employeeid", "?")
            name = entry["values"].get("employeename", "")
            dept = entry["values"].get("department", "")
            lines.append(f"- {employee}: {name} ({dept})")
        lines.append("")
        lines.append("PROJECT ASSIGNMENTS (from the project allocation, joined by Employee ID):")
        if alloc_rows:
            for entry in sorted(
                alloc_rows,
                key=lambda entry: _norm(entry["values"].get("employeeid", "")),
            ):
                employee = entry["values"].get("employeeid", "?")
                role = entry["values"].get("projectrole", "")
                project_name = entry["values"].get("projectname", "")
                project_id = entry["values"].get("projectid", "")
                lines.append(f"- {employee}: {role} on {project_name} ({project_id})")
        else:
            lines.append("- (no project-allocation record for these employees)")

    lines.append("")
    source_hint = (
        "from the floor plan visual evidence"
        if floor_plan_text.strip()
        else "from the floor plan visual evidence and the employee directory"
    )
    lines.append(f"DEPARTMENT LOCATIONS ({source_hint}):")
    for dept in sorted(locations):
        location = locations[dept]
        if location["room"] is not None:
            lines.append(
                f"- {dept}: Floor {location['floor']}, Room {location['room']} ({location['label']})"
            )
        else:
            lines.append(f"- {dept}: Floor {location['floor']} ({location['label']})")
    for dept in sorted(unsupported_depts):
        lines.append(
            f"- {dept}: (the department location was not found in the available "
            "visual evidence)"
        )
    if not floor_plan_text.strip():
        lines.append(
            "- (no visual floor-plan evidence was retrieved; department "
            "locations could not be determined)"
        )

    if entity.get("kind") == "project" and verified_members:
        project_title = project_name if project_name.lower().startswith("project") else f"Project {project_name}"
        lines.append("")
        lines.append("AUTHORITATIVE TABLE (render this markdown table with its concise heading for structured cross-table questions):")
        lines.append(f"### {project_title} Team")
        lines.append("")
        roster: list[dict[str, str]] = []
        for member in verified_members:
            employee = member["values"].get("employeeid", "?")
            name = member.get("employee_name") or ""
            dept = emp_to_dept.get(employee) or ""
            loc_str = ""
            if dept and dept in locations:
                loc_info = locations[dept]
                if loc_info.get("room") is not None:
                    loc_str = f"Floor {loc_info['floor']}, Room {loc_info['room']}"
                else:
                    loc_str = f"Floor {loc_info['floor']}"
            roster.append({
                "Employee ID": employee,
                "Employee Name": "" if name == "-" else name,
                "Project Role": member["values"].get("projectrole") or "",
                "Department": dept,
                "Location": loc_str,
                "Manager": emp_to_mgr.get(employee) or "",
            })
        lines.extend(_roster_table_lines(roster))
        lines.append("")
        lines.append(_ROSTER_ORIGIN_NOTE)
    elif entity.get("kind") == "department" and dir_rows:
        dept_name = entity.get("hint") or "Department"
        lines.append("")
        lines.append("AUTHORITATIVE TABLE (render this markdown table with its concise heading for structured cross-table questions):")
        lines.append(f"### Employees Who Belong to {dept_name}")
        lines.append("")
        roster = []
        emp_to_alloc = {}
        for entry in alloc_rows:
            emp = entry["values"].get("employeeid")
            if emp and emp not in emp_to_alloc:
                emp_to_alloc[emp] = entry["values"]
        for entry in sorted(dir_rows, key=lambda e: _norm(e["values"].get("employeeid", ""))):
            vals = entry.get("values") or {}
            employee = vals.get("employeeid", "?")
            dept = vals.get("department") or dept_name
            loc_str = ""
            if dept in locations:
                loc_info = locations[dept]
                if loc_info.get("room") is not None:
                    loc_str = f"Floor {loc_info['floor']}, Room {loc_info['room']}"
                else:
                    loc_str = f"Floor {loc_info['floor']}"
            alloc_val = emp_to_alloc.get(employee, {})
            roster.append({
                "Employee ID": employee,
                "Employee Name": vals.get("employeename") or "",
                "Department": dept,
                "Project Role": alloc_val.get("projectrole") or "",
                "Location": loc_str,
                "Manager": vals.get("manager") or "",
            })
        lines.extend(_roster_table_lines(roster))
        lines.append("")
        lines.append(_ROSTER_ORIGIN_NOTE)

        lines.append("")
        lines.append(
            "AUTHORITATIVE MEMBER RECORDS (format: - ID, Employee Name, Project Role, Department, Location[, Manager] - one per bullet):"
        )
        for member in verified_members:
            employee = member["values"].get("employeeid", "?")
            role = member["values"].get("projectrole") or "unknown"
            name = member.get("employee_name")
            if not name or name == "-":
                name = "unknown"
            dept = emp_to_dept.get(employee) or "unknown"
            if dept != "unknown" and dept in locations:
                loc_info = locations[dept]
                if loc_info.get("room") is not None:
                    loc_str = f"Floor {loc_info['floor']}, Room {loc_info['room']}"
                else:
                    loc_str = f"Floor {loc_info['floor']}"
            else:
                loc_str = "unknown"
            parts = [employee, name, role, dept, loc_str]
            if any(emp_to_mgr.values()):
                mgr = emp_to_mgr.get(employee) or "unknown"
                parts.append(mgr)
            lines.append(f"- {', '.join(parts)}")

    if source_names:
        lines.append("")
        lines.append(f"SOURCE: {', '.join(source_names)}")
    return "\n".join(lines)


def _compose_result(chunks: list[RetrievedChunk]) -> RetrievalResult:
    budget = settings.context_character_limit
    selected: list[RetrievedChunk] = []
    total = 0
    visual_admitted = False
    for chunk in chunks:
        text = chunk.text or ""
        is_structured = (
            chunk.metadata.get("doc_type") in ("table_row", "table_join", "table_schema", "table_count", "table_sum")
            or chunk.metadata.get("requirement") == "structured"
        )
        if _is_visual_evidence(chunk) and not visual_admitted:
            visual_admitted = True
            selected.append(chunk)
            total += len(text)
            continue
        if is_structured:
            selected.append(chunk)
            total += len(text)
            continue
        if total + len(text) > budget:
            continue
        selected.append(chunk)
        total += len(text)

    citations: list[str] = []
    details: list[dict] = []
    seen_detail: set[tuple[str, str | None]] = set()
    for chunk in selected:
        name = _document_name(chunk.filename)
        if name not in citations:
            citations.append(name)
        detail = detail_from_chunk(chunk)
        detail["relevance"] = None
        detail["semantic_score"] = chunk.semantic_score
        detail["keyword_score"] = chunk.keyword_score
        detail["rerank_score"] = chunk.rerank_score
        if _is_visual_evidence(chunk):
            detail["evidenceType"] = "visual"
            detail["location"] = "Visual Evidence"
            detail["sourceType"] = chunk.metadata.get("source_type") or chunk.metadata.get("content_type")
            detail["textOrigin"] = chunk.metadata.get("text_origin")
        key = (name.casefold(), detail.get("location"))
        if key in seen_detail:
            continue
        seen_detail.add(key)
        details.append(detail)
    return RetrievalResult(
        chunks=selected,
        context=build_source_aware_context(selected),
        citations=citations,
        citation_details=details,
    )


def _header_for(table: dict, name: str) -> str | None:
    """The table's own header that normalizes to ``name``, in its stored spelling."""
    for header in table.get("headers") or []:
        if _norm(header) == _norm(name):
            return header
    return None


def _grounded_predicates(
    store: "RelationalStore",
    entity_kind: str,
    project_id: str | None,
    project_name: str | None,
    dept_names: list[str],
    alloc_rows: list[dict],
    dir_rows: list[dict],
) -> list[dict[str, Any]]:
    """The filters grounding executed to assemble this roster, and the rows each kept.

    Grounding selects records by the resolved entity's own key column — the
    allocation table's project column, or the directory's department column — so
    those are the predicates it can report. Row numbers come from the selected
    records' stored metadata, never re-derived from the question's wording, which
    is what lets a later stage check the rendered roster against the execution.
    """
    tables = store.tables()

    def rows_by_sid(entries: list[dict]) -> dict[str, list[int]]:
        selected = {entry.get("id") for entry in entries}
        grouped: dict[str, list[int]] = {}
        for sid, table in tables.items():
            for row in table.get("rows") or []:
                if row.get("id") not in selected or not isinstance(row.get("row"), int):
                    continue
                rows = grouped.setdefault(sid, [])
                if row["row"] not in rows:
                    rows.append(row["row"])
        return grouped

    recorded: list[dict[str, Any]] = []
    if entity_kind == "project":
        grouped = rows_by_sid(alloc_rows)
        for sid, table in tables.items():
            rows = grouped.get(sid)
            if not rows:
                continue
            header = _header_for(table, "projectid") or _header_for(table, "projectname")
            if not header:
                continue
            recorded.append(
                {
                    "column": header,
                    "operator": "=",
                    "value": (project_id or project_name or ""),
                    "structured_id": sid,
                    "source": table.get("filename") or "",
                    "row_numbers": sorted(rows),
                }
            )
        return recorded

    grouped = rows_by_sid(dir_rows)
    department_key = _norm("department")
    for sid, table in tables.items():
        rows = grouped.get(sid)
        header = _header_for(table, "department")
        if not rows or not header:
            continue
        for dept in dept_names:
            dept_rows = sorted(
                {
                    row["row"]
                    for row in (table.get("rows") or [])
                    if row.get("id") in {entry.get("id") for entry in dir_rows}
                    and (row.get("values") or {}).get(department_key) == dept
                    and isinstance(row.get("row"), int)
                }
            )
            if not dept_rows:
                continue
            recorded.append(
                {
                    "column": header,
                    "operator": "=",
                    "value": dept,
                    "structured_id": sid,
                    "source": table.get("filename") or "",
                    "row_numbers": dept_rows,
                }
            )
    return recorded


def _ground(
    entity: dict,
    retrieval: RetrievalResult,
    store: RelationalStore,
    include_visual: bool,
) -> "EntityGrounding":
    entity_kind = entity["kind"]
    alloc_sids = store.allocation_structured_ids()
    dir_sids = store.directory_structured_ids()

    if entity_kind == "project":
        project_id = entity["project_id"]
        project_name = entity["project_name"]
        alloc_rows = store.allocation_rows_for_project(project_id)
        unique_members, role_conflicts = _dedupe_members(alloc_rows)
        for member in unique_members:
            employee = member["values"].get("employeeid", "")
            directory = store.employee(employee)
            member["employee_name"] = (directory or {}).get("employeename", "") or "-"
        verified_members = unique_members
        emp_ids = {_norm(member["values"].get("employeeid", "")) for member in verified_members}
        dir_rows = store.directory_rows_for_employees(emp_ids)
        dept_names = sorted(
            {
                entry["values"].get("department", "").strip()
                for entry in dir_rows
                if entry["values"].get("department", "").strip()
            }
        )
    else:
        project_id = None
        project_name = None
        emp_ids: set[str] = set()
        for dept in entity["departments"]:
            emp_ids.update(_norm(employee) for employee in dept["employees"])
        dir_rows = store.directory_rows_for_employees(emp_ids)
        alloc_rows = store.allocation_rows_for_employees(emp_ids)
        dept_names = [dept["department"] for dept in entity["departments"]]
        verified_members, role_conflicts = _dedupe_members(alloc_rows)

    lookup = store.row_lookup()
    dropped_input: list[RetrievedChunk] = []
    categorized: dict[str, list[RetrievedChunk]] = {
        "alloc": [],
        "dir": [],
        "visual": [],
        "other": [],
    }
    excluded_records = 0
    for chunk in retrieval.chunks:
        sid = chunk.metadata.get("structured_id")
        doc_type = chunk.metadata.get("doc_type")
        keep = True
        if doc_type == "table_count":
            keep = False
        elif doc_type == "table_row":
            entry = lookup.get((sid, chunk.metadata.get("row")))
            values = entry["values"] if entry else {}
            if sid in alloc_sids:
                if entity_kind == "project":
                    if _norm(values.get("projectid", "")) != _norm(project_id or ""):
                        keep = False
                        excluded_records += 1
                elif _norm(values.get("employeeid", "")) not in emp_ids:
                    keep = False
                    excluded_records += 1
            elif sid in dir_sids and _norm(values.get("employeeid", "")) not in emp_ids:
                keep = False
        if keep:
            if sid in alloc_sids:
                categorized["alloc"].append(chunk)
            elif sid in dir_sids:
                categorized["dir"].append(chunk)
            elif _is_visual_evidence(chunk):
                categorized["visual"].append(chunk)
            else:
                categorized["other"].append(chunk)
        else:
            dropped_input.append(chunk)

    input_ids = {chunk.id for chunk in retrieval.chunks}
    best_semantic = 0.0
    semantic_by_sid: dict[str, float] = {}
    semantic_by_filename: dict[str, float] = {}
    for chunk in retrieval.chunks:
        score = chunk.semantic_score
        if score is None:
            continue
        best_semantic = max(best_semantic, score)
        sid = chunk.metadata.get("structured_id")
        if sid:
            semantic_by_sid[sid] = max(semantic_by_sid.get(sid, 0.0), score)
        semantic_by_filename[chunk.filename] = max(
            semantic_by_filename.get(chunk.filename, 0.0), score
        )

    def inherited(chunk: RetrievedChunk) -> RetrievedChunk:
        anchor = semantic_by_sid.get(chunk.metadata.get("structured_id"))
        if anchor is None:
            anchor = semantic_by_filename.get(chunk.filename)
        if anchor is None:
            anchor = best_semantic
        if anchor > 0:
            chunk.semantic_score = anchor
        return chunk

    added_alloc: list[RetrievedChunk] = []
    for entry in alloc_rows:
        record = entry["record"]
        if record.get("id") in input_ids:
            continue
        added_alloc.append(inherited(RetrievedChunk.from_cache_record(record)))
    added_dir: list[RetrievedChunk] = []
    for entry in dir_rows:
        record = entry["record"]
        if record.get("id") in input_ids:
            continue
        added_dir.append(inherited(RetrievedChunk.from_cache_record(record)))

    visual_chunks: list[RetrievedChunk] = []
    if include_visual:
        for record in store.image_records():
            chunk = RetrievedChunk.from_cache_record(record)
            if chunk.id in input_ids:
                continue
            visual_chunks.append(inherited(chunk))

    for chunk in added_alloc:
        categorized["alloc"].append(chunk)
    for chunk in added_dir:
        categorized["dir"].append(chunk)
    for chunk in visual_chunks:
        categorized["visual"].append(chunk)

    ordered: list[RetrievedChunk] = []
    seen_ids: set[str] = set()
    for group in ("alloc", "dir", "visual", "other"):
        for chunk in sorted(
            categorized[group],
            key=lambda chunk: (
                chunk.metadata.get("structured_id", ""),
                chunk.metadata.get("row") or 0,
            ),
        ):
            if chunk.id in seen_ids:
                continue
            seen_ids.add(chunk.id)
            ordered.append(chunk)

    composed = _compose_result(ordered)
    composed_sources = sorted(
        {
            _document_name(chunk.filename)
            for chunk in composed.chunks
            if chunk.filename
        }
    )
    floor_plan_text = "\n".join(
        chunk.text for chunk in composed.chunks if _is_visual_evidence(chunk)
    )
    office_floor_by_dept: dict[str, int] = {}
    for entry in dir_rows:
        department = (entry["values"].get("department", "") or "").strip()
        office_floor = entry["values"].get("officefloor", "")
        match = re.search(r"floor\s*(\d+)", office_floor or "", re.I)
        if department and match:
            floor_num = int(match.group(1))
            current = office_floor_by_dept.get(department)
            if current is None or current == floor_num:
                office_floor_by_dept[department] = floor_num
            else:
                office_floor_by_dept.pop(department, None)
    locations, unsupported = _build_locations(
        dept_names,
        floor_plan_text,
        project_name,
        office_floor_by_dept=office_floor_by_dept,
    )

    structured_context = _structured_block(
        entity,
        verified_members,
        alloc_rows,
        dir_rows,
        locations,
        unsupported,
        floor_plan_text,
        composed_sources,
    )

    supported_rooms: set[str] = set()
    supported_floors: set[str] = set()
    items, floors = _parse_floor_plan(floor_plan_text)
    for item in items:
        supported_rooms.add(str(item["room"]))
    supported_floors.update(floors)
    for entry in dir_rows:
        office_floor = entry["values"].get("officefloor", "")
        match = re.search(r"floor\s*(\d+)", office_floor or "", re.I)
        if match:
            supported_floors.add(match.group(1))

    grounded_predicates = _grounded_predicates(
        store, entity_kind, project_id, project_name, dept_names, alloc_rows, dir_rows
    )
    for chunk in composed.chunks:
        if is_record_engine_chunk(chunk) or authoritative_table_note(chunk):
            chunk.metadata = {**chunk.metadata, APPLIED_PREDICATES_KEY: grounded_predicates}

    meta = {
        "entity_kind": entity_kind,
        "entity_hint": entity.get("hint"),
        "resolved_project_id": project_id,
        "resolved_project_name": project_name,
        "resolved_departments": dept_names,
        "candidate_records": store.allocation_row_count(),
        "filtered_records": len(verified_members),
        "member_count": len(verified_members),
        "role_conflicts": role_conflicts,
        "excluded_records": excluded_records,
        "excluded_chunks": len(dropped_input),
        "input_chunk_count": len(retrieval.chunks),
        "final_chunk_count": len(composed.chunks),
        "final_chunk_ids": [chunk.id for chunk in composed.chunks],
        "visual_chunk_count": len(categorized["visual"]),
        "final_sources": sorted({_document_name(chunk.filename) for chunk in composed.chunks}),
        "departments_with_location": sorted(locations),
        "departments_without_location": sorted(unsupported),
    }

    logger.info(
        "entity_grounding",
        extra={
            "entity_kind": entity_kind,
            "entity_hint": entity.get("hint"),
            "resolved_project_id": project_id,
            "candidate_records": meta["candidate_records"],
            "filtered_records": meta["filtered_records"],
            "excluded_records": meta["excluded_records"],
            "excluded_chunks": meta["excluded_chunks"],
        },
    )

    return EntityGrounding(
        applied=True,
        retrieval=composed,
        structured_context=structured_context,
        entity=entity,
        allowed_emp_ids=frozenset(emp_ids),
        supported_rooms=frozenset(supported_rooms),
        supported_floors=frozenset(supported_floors),
        verified_members=verified_members,
        resolved=True,
        meta=meta,
    )


@dataclass
class EntityGrounding:
    applied: bool
    retrieval: RetrievalResult
    structured_context: str = ""
    entity: dict | None = None
    allowed_emp_ids: frozenset[str] = frozenset()
    supported_rooms: frozenset[str] = frozenset()
    supported_floors: frozenset[str] = frozenset()
    verified_members: list[dict] = field(default_factory=list)
    resolved: bool = True
    meta: dict = field(default_factory=dict)


def _passthrough(retrieval: RetrievalResult) -> EntityGrounding:
    return EntityGrounding(applied=False, retrieval=retrieval)


_LIMITATION_BLOCK = (
    "[AUTHORITATIVE STRUCTURED EVIDENCE - treat this as ground truth]\n\n"
    "Complete project membership could not be determined from the available "
    "knowledge base because the authoritative project-allocation source was not "
    "found.\n\n"
    "Do NOT present a partial or semantic-similarity-based employee list as "
    "complete."
)


def _limitation(entity: dict, retrieval: RetrievalResult) -> EntityGrounding:
    return EntityGrounding(
        applied=True,
        retrieval=retrieval,
        structured_context=_LIMITATION_BLOCK,
        entity=entity,
        resolved=False,
        meta={
            "entity_kind": entity["kind"],
            "entity_hint": entity.get("hint"),
            "resolved": False,
            "reason": "authoritative project-allocation source not found",
        },
    )


def apply_entity_grounding(
    question: str,
    retrieval: RetrievalResult,
    store: RelationalStore | None = None,
) -> EntityGrounding:
    """Filter ``retrieval`` to the resolved entity and attach structured evidence.

    When the question does not name a resolvable project or department, when it
    is a semantic project overview rather than a membership question, or when
    grounding is disabled, the retrieval result is returned unchanged. A
    membership question whose project cannot be resolved yields an explicit
    limitation instead of a partial list.
    """
    if not settings.grounding_enabled:
        return _passthrough(retrieval)
    store = store or RelationalStore()
    entity = _resolve_entity(question, store)
    if entity is None:
        return _passthrough(retrieval)
    if entity["kind"] == "project":
        if not _is_membership_question(question):
            return _passthrough(retrieval)
        if not store.resolve_project(entity["hint"]):
            return _limitation(entity, retrieval)
    from backend.services.query_routing import classify_query

    include_visual = classify_query(question) != "text_only" or entity["kind"] == "department"
    return _ground(entity, retrieval, store, include_visual=include_visual)


def join_grounded_context(grounding: EntityGrounding | None, retrieval: RetrievalResult) -> str:
    """Prepend the structured-evidence block to the generation context."""
    if grounding is not None and grounding.structured_context:
        return grounding.structured_context + "\n\n" + retrieval.context
    return retrieval.context


def validate_answer(grounding: EntityGrounding | None, answer: str) -> list[dict]:
    """Return deterministic violations between the answer and the grounded set.

    * every employee ID named in the answer must belong to the verified
      membership set;
    * for complete-membership (project) questions, every verified member must be
      mentioned and, when mentioned, its exact project role must appear in the
      answer;
    * every ``Room N`` / ``Floor N`` claimed in the answer must be supported by
      the visual floor-plan evidence (or the employee directory).
    """
    if not grounding or not grounding.applied or not grounding.resolved:
        return []
    violations: list[dict] = []
    answer = answer or ""
    answer_norm = _norm(answer)

    all_mentioned = [_norm(employee) for employee in _EMP_RE.findall(answer)]
    mentioned = set(all_mentioned)
    foreign = mentioned - set(grounding.allowed_emp_ids)
    for employee in sorted(foreign):
        violations.append(
            {
                "type": "employee",
                "value": employee.upper(),
                "reason": "employee is not in the verified membership set",
            }
        )

    seen_emp: set[str] = set()
    for employee in all_mentioned:
        if employee in seen_emp:
            violations.append(
                {
                    "type": "duplicate_employee",
                    "value": employee.upper(),
                    "reason": "duplicate employee record in answer",
                }
            )
        seen_emp.add(employee)

    kind = (grounding.entity or {}).get("kind")
    if kind == "project" and grounding.verified_members:
        for member in grounding.verified_members:
            employee = member["values"].get("employeeid", "")
            employee_norm = _norm(employee)
            name = member.get("employee_name", "")
            present = employee_norm in mentioned or (
                name and name != "-" and _norm(name) in answer_norm
            )
            if not present:
                violations.append(
                    {
                        "type": "employee_omitted",
                        "value": employee.upper(),
                        "reason": "verified member is missing from the answer",
                    }
                )
                continue
            role = member["values"].get("projectrole", "")
            if role and employee_norm in mentioned and _norm(role) not in answer_norm:
                violations.append(
                    {
                        "type": "role",
                        "value": f"{employee.upper()}: {role}",
                        "reason": "verified project role is missing from the answer",
                    }
                )

    claimed_rooms = {room for room in _ROOM_CLAIM_RE.findall(answer)}
    for room in sorted(claimed_rooms - set(grounding.supported_rooms)):
        violations.append(
            {
                "type": "room",
                "value": f"Room {room}",
                "reason": "room is not supported by the visual floor-plan evidence",
            }
        )

    claimed_floors = {floor for floor in _FLOOR_CLAIM_RE.findall(answer)}
    for floor in sorted(claimed_floors - set(grounding.supported_floors)):
        violations.append(
            {
                "type": "floor",
                "value": f"Floor {floor}",
                "reason": "floor is not supported by the visual floor-plan evidence",
            }
        )
    return violations


def render_grounding_table(grounding: EntityGrounding | None) -> str:
    """Render verified grounded entity records as a Markdown table with a heading."""
    if not grounding or not grounding.applied or not grounding.resolved:
        return ""
    entity = grounding.entity or {}
    kind = entity.get("kind")
    members = grounding.verified_members
    if not members:
        return ""

    if kind == "project":
        project_name = entity.get("project_name") or "Project"
        title = project_name if project_name.lower().startswith("project") else f"Project {project_name}"
        heading = f"### {title} Team"
    else:
        dept_name = entity.get("hint") or "Department"
        heading = f"### {dept_name} Department Team"

    roster: list[dict[str, str]] = []
    for member in members:
        values = member.get("values") or {}
        dept = values.get("department") or member.get("department") or ""
        loc_str = member.get("location") or ""
        if not loc_str and dept:
            dept_locs = grounding.meta.get("departments_with_location") or []
            if dept in dept_locs and grounding.supported_floors:
                floor = sorted(grounding.supported_floors)[0]
                loc_str = f"Floor {floor}"
        name = member.get("employee_name") or ""
        roster.append({
            "Employee ID": values.get("employeeid") or "",
            "Employee Name": "" if name == "-" else name,
            "Project Role": values.get("projectrole") or "",
            "Department": dept,
            "Location": loc_str,
            "Manager": values.get("manager") or member.get("manager") or "",
        })

    return "\n".join([heading, "", *_roster_table_lines(roster), "", _ROSTER_ORIGIN_NOTE])

