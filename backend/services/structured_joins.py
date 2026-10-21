"""Generic joins between related structured sources.

Given the structured tables already indexed in the persisted corpus, this
module discovers joinable key columns purely from the data — a column that
appears in two or more tables — and performs an equi-join on the actual
values (IDs). A joined record keeps the base record's own values plus every
matching related record's values under their own column names, so a project
role from one source is never conflated with a department from another. When
no related record matches, the related values are simply absent and are
rendered as unknown — nothing is ever guessed. Each side keeps its own source
metadata, so citations from both sources survive.

Nothing is hardcoded: no project, employee, department, filename, or answer.
The join is driven entirely by the column names and values present in the
corpus tables.
"""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any


def _norm(value: Any = None) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _basename(filename: str) -> str:
    return re.split(r"[/\\]", filename or "Unknown")[-1]


# Only identifier-like columns may drive a join. Free-text or attribute columns
# that merely happen to share a name across tables (a "Status" column on both an
# incident log and an allocation sheet, a project *name*, a date, a job title)
# are NOT identifiers: equi-joining on them matches unrelated rows. Restricting
# keys to identifiers is what keeps an incident joined to *its own* allocation
# row instead of every allocation row that shares a status word or a project.
_IDENTIFIER_SUFFIXES = ("id", "uuid", "code", "key", "number")
_IDENTIFIER_EXACT = {"id", "uuid", "key", "code"}


def _is_identifier_column(norm_name: str) -> bool:
    """True when a normalized column name denotes an identifier, not an attribute."""
    if not norm_name:
        return False
    if norm_name in _IDENTIFIER_EXACT:
        return True
    return any(norm_name.endswith(suffix) for suffix in _IDENTIFIER_SUFFIXES)


@dataclass
class RelatedRecord:
    """A single structured record (base or related) with its source identity."""

    sid: str
    filename: str
    title: str
    row: Any
    chunk_id: str
    headers: list[str]
    values: dict[str, str]
    record: dict

    @property
    def source_name(self) -> str:
        return _basename(self.filename)

    def value_for(self, header: str) -> str:
        return self.values.get(_norm(header), "")


@dataclass
class JoinedRecord:
    """A base record plus every related record that matches on shared keys.

    Related records are preserved in full under their own column names, so a
    role from one source is never conflated with a department from another.
    Missing related records are simply absent — nothing is ever guessed.
    """

    base: RelatedRecord
    related: list[RelatedRecord]
    keys: list[str]

    @property
    def has_matches(self) -> bool:
        return bool(self.related)

    @property
    def sources(self) -> list[str]:
        sources = [self.base.source_name]
        for related in self.related:
            if related.source_name not in sources:
                sources.append(related.source_name)
        return sources


@dataclass
class JoinResult:
    """All joined records for one base table."""

    base_sid: str
    keys: list[str]
    records: list[JoinedRecord]
    related_headers: list[str] = field(default_factory=list)

    @property
    def has_joins(self) -> bool:
        return any(record.has_matches for record in self.records)

    def all_sources(self) -> list[str]:
        sources: list[str] = []
        for record in self.records:
            for source in record.sources:
                if source not in sources:
                    sources.append(source)
        return sources


def discover_join_keys(tables: dict[str, dict]) -> dict[str, set[str]]:
    """Map a normalized identifier column to the set of tables that have it.

    Only *identifier* columns present in two or more tables are returned — those
    are the only columns that can legitimately relate one record to another.
    Attribute columns that coincidentally share a name across tables (a status
    word, a project name, a date) are never join keys. The choice is driven by
    the data, never by an assumed column name.
    """
    column_tables: dict[str, set[str]] = defaultdict(set)
    for sid, table in tables.items():
        for header in table.get("headers") or []:
            normalized = _norm(header)
            if _is_identifier_column(normalized):
                column_tables[normalized].add(sid)
    return {
        column: sids
        for column, sids in column_tables.items()
        if len(sids) >= 2
    }


def _as_related(sid: str, table: dict, entry: dict) -> RelatedRecord:
    record = entry.get("record") or {}
    return RelatedRecord(
        sid=sid,
        filename=record.get("filename", ""),
        title=table.get("title", ""),
        row=entry.get("row"),
        chunk_id=str(entry.get("id", "")),
        headers=list(table.get("headers") or []),
        values=dict(entry.get("values") or {}),
        record=record,
    )


def _composite_key(values: dict, key_columns: list[str]) -> tuple[str, ...] | None:
    """Normalized composite key over ``key_columns``, or None if any is missing.

    A record only participates in a join when it carries a value for *every*
    identifier column in the composite key. A missing/blank identifier means the
    relationship is unknown, so the record is never matched on a partial key.
    """
    composite: list[str] = []
    for column in key_columns:
        raw = values.get(column, "")
        if raw is None or not str(raw).strip():
            return None
        composite.append(_norm(raw))
    return tuple(composite)


def join_table(tables: dict[str, dict], base_sid: str) -> JoinResult:
    """Join every row of ``base_sid`` with related tables on shared identifiers.

    For each related table the join key is the *full set* of identifier columns
    shared with the base table, and a related row matches only when every one of
    those identifiers is equal (a composite equi-join). This is what keeps a
    record related to the rows that identify the *same* entity: an incident
    sharing both ``Employee ID`` and ``Project ID`` with an allocation table
    matches only the allocation for that employee on that project — never every
    allocation row that happens to share the project. Duplicates are prevented by
    de-duplicating on the related chunk id across all related tables.
    """
    shared = discover_join_keys(tables)
    keys = sorted(column for column, sids in shared.items() if base_sid in sids)

    # Composite identifier key between the base and each related table.
    related_keysets: dict[str, list[str]] = {}
    for sid in tables:
        if sid == base_sid:
            continue
        common = sorted(
            column
            for column, sids in shared.items()
            if base_sid in sids and sid in sids
        )
        if common:
            related_keysets[sid] = common

    # Index each related table's rows by its composite key.
    index: dict[str, dict[tuple[str, ...], list[dict]]] = {}
    for sid, common in related_keysets.items():
        value_index: dict[tuple[str, ...], list[dict]] = defaultdict(list)
        for entry in tables[sid]["rows"]:
            composite = _composite_key(entry.get("values", {}), common)
            if composite is not None:
                value_index[composite].append(entry)
        index[sid] = value_index

    base_table = tables[base_sid]
    records: list[JoinedRecord] = []
    for entry in base_table["rows"]:
        base = _as_related(base_sid, base_table, entry)
        base_values = entry.get("values", {})
        related_by_id: dict[str, RelatedRecord] = {}
        used_keys: set[str] = set()
        for sid, common in related_keysets.items():
            composite = _composite_key(base_values, common)
            if composite is None:
                continue
            for related_entry in index[sid].get(composite, []):
                related_by_id[str(related_entry.get("id", ""))] = _as_related(
                    sid, tables[sid], related_entry
                )
                used_keys.update(common)
        records.append(
            JoinedRecord(
                base=base,
                related=sorted(
                    related_by_id.values(),
                    key=lambda record: (record.sid, str(record.row)),
                ),
                keys=sorted(used_keys),
            )
        )

    related_sids = set(related_keysets)
    all_related_headers: list[str] = []
    seen_rel_norms = {_norm(k) for k in keys}
    for sid in sorted(related_sids):
        for h in tables[sid].get("headers", []):
            hn = _norm(h)
            if hn not in seen_rel_norms:
                seen_rel_norms.add(hn)
                all_related_headers.append(h)

    return JoinResult(base_sid=base_sid, keys=keys, records=records, related_headers=all_related_headers)


def render_join_block(result: JoinResult, exclude_columns: set[str] | None = None) -> str:
    """Render joined records as labelled lines, one block per base record.

    Related fields are labelled with their own column name and source, so a
    role and a department from different sources stay distinct. Records with
    no match are marked unknown rather than guessed. ``exclude_columns``
    names normalized base-table columns to omit — the foreign-key
    identifiers that relate the base record to another entity, which are
    not part of the base record's own evidence.
    """
    if not result.records:
        return ""
    key_headers = {_norm(key) for key in result.keys}
    excluded = {_norm(column) for column in (exclude_columns or set())}
    label = ", ".join(result.keys) if result.keys else "shared key"
    lines = [f"[JOINED STRUCTURED RECORDS - joined on {label}]"]
    for record in result.records:
        key_labels = []
        for key in result.keys:
            val = record.base.value_for(key)
            if val:
                orig_header = next((h for h in record.base.headers if _norm(h) == _norm(key)), key)
                key_labels.append(f"{orig_header}: {val}")
        lines.append(
            f"- {' | '.join(key_labels) if key_labels else f'row {record.base.row}'}"
        )
        for header in record.base.headers:
            norm = _norm(header)
            if norm in key_headers or norm in excluded:
                continue
            value = record.base.value_for(header)
            if value:
                lines.append(f"    {header}: {value}")
        for related in record.related:
            for header in related.headers:
                if _norm(header) in key_headers:
                    continue
                value = related.value_for(header)
                if value:
                    lines.append(f"    {header}: {value} (from {related.source_name})")
        if not record.related:
            lines.append("    (no matching related record; related fields are unknown)")
    return "\n".join(lines)


def _format_column_name(header: str) -> str:
    """Format a raw column header into a clean display name dynamically."""
    h = str(header or "").strip()
    if not h:
        return "Unknown"
    norm = _norm(h)
    special = {
        "employeeid": "Employee ID",
        "projectid": "Project ID",
        "projectname": "Project Name",
        "employeename": "Employee Name",
        "projectrole": "Project Role",
        "department": "Department",
        "location": "Location",
        "officefloor": "Office Floor",
        "manager": "Manager",
        "recordid": "Record ID",
        "teamid": "Team ID",
    }
    if norm in special:
        return special[norm]
    parts = h.replace("_", " ").split()
    formatted = []
    for part in parts:
        if part.lower() == "id":
            formatted.append("ID")
        else:
            formatted.append(part.capitalize())
    return " ".join(formatted)


def render_join_table(result: JoinResult, title: str | None = None, exclude_columns: set[str] | None = None) -> str:
    """Render joined records as a Markdown table with a concise heading.

    Columns are derived dynamically from actual source schemas.
    One record per row. Missing values are rendered as 'unknown'.
    ``exclude_columns`` names normalized base-table columns to omit —
    the foreign-key identifiers that relate the base record to another
    entity — so a base record renders only its own descriptive fields.
    """
    if not result.records:
        return ""

    first_base = result.records[0].base
    heading_title = title or first_base.title or _basename(first_base.filename).rsplit(".", 1)[0].capitalize()
    if not heading_title.lower().startswith("###"):
        heading = f"### {heading_title}"
    else:
        heading = heading_title

    # Determine unique columns dynamically:
    # 1. Shared keys
    # 2. Base table remaining columns
    # 3. Related tables remaining columns
    key_norms = {_norm(k) for k in result.keys}
    excluded = {_norm(column) for column in (exclude_columns or set())}
    col_order: list[tuple[str, str]] = []
    seen_col_norms: set[str] = set()

    for k in result.keys:
        kn = _norm(k)
        if kn not in seen_col_norms and kn not in excluded:
            orig = next((h for h in first_base.headers if _norm(h) == kn), k)
            col_order.append((kn, _format_column_name(orig)))
            seen_col_norms.add(kn)

    for h in first_base.headers:
        hn = _norm(h)
        if hn not in seen_col_norms and hn not in excluded:
            col_order.append((hn, _format_column_name(h)))
            seen_col_norms.add(hn)

    for h in getattr(result, "related_headers", []):
        hn = _norm(h)
        if hn not in seen_col_norms:
            col_order.append((hn, _format_column_name(h)))
            seen_col_norms.add(hn)

    for record in result.records:
        for related in record.related:
            for h in related.headers:
                hn = _norm(h)
                if hn not in seen_col_norms:
                    col_order.append((hn, _format_column_name(h)))
                    seen_col_norms.add(hn)

    header_row = "| " + " | ".join(disp for _, disp in col_order) + " |"
    sep_row = "|" + "|".join("---" for _ in col_order) + "|"

    rows: list[str] = []
    for record in result.records:
        cells = []
        for col_norm, _ in col_order:
            val = record.base.values.get(col_norm)
            if not val or not str(val).strip():
                for rel in record.related:
                    rel_val = rel.values.get(col_norm)
                    if rel_val and str(rel_val).strip():
                        val = rel_val
                        break
            if not val or not str(val).strip():
                val = "unknown"
            cells.append(str(val).strip())
        rows.append("| " + " | ".join(cells) + " |")

    return f"{heading}\n\n{header_row}\n{sep_row}\n" + "\n".join(rows)

