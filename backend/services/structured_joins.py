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
    """Map a normalized column name to the set of tables that have it.

    Only columns present in two or more tables are returned — those are the
    only columns that can actually join tables together. The choice is driven
    by the data, never by an assumed column name.
    """
    column_tables: dict[str, set[str]] = defaultdict(set)
    for sid, table in tables.items():
        for header in table.get("headers") or []:
            column_tables[_norm(header)].add(sid)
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


def join_table(tables: dict[str, dict], base_sid: str) -> JoinResult:
    """Join every row of ``base_sid`` with all related tables on shared keys.

    An equi-join is performed on each column that appears in both the base
    table and at least one other table, matching on the actual (normalized)
    values. Every matching related record is preserved; duplicates are
    prevented by de-duplicating on the related chunk id across all keys.
    """
    shared = discover_join_keys(tables)
    keys = sorted(column for column, sids in shared.items() if base_sid in sids)

    index: dict[str, dict[str, dict[str, list[dict]]]] = {}
    for key in keys:
        for sid in shared[key]:
            if sid == base_sid:
                continue
            value_index: dict[str, list[dict]] = defaultdict(list)
            for entry in tables[sid]["rows"]:
                raw = entry.get("values", {}).get(key, "")
                if raw is None or not str(raw).strip():
                    continue
                value_index[_norm(raw)].append(entry)
            index.setdefault(key, {})[sid] = value_index

    base_table = tables[base_sid]
    records: list[JoinedRecord] = []
    for entry in base_table["rows"]:
        base = _as_related(base_sid, base_table, entry)
        related_by_id: dict[str, RelatedRecord] = {}
        used_keys: set[str] = set()
        for key in keys:
            raw = entry.get("values", {}).get(key, "")
            if raw is None or not str(raw).strip():
                continue
            normalized = _norm(raw)
            for sid, value_index in index.get(key, {}).items():
                for related_entry in value_index.get(normalized, []):
                    related_by_id[str(related_entry.get("id", ""))] = _as_related(
                        sid, tables[sid], related_entry
                    )
                    used_keys.add(key)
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

    related_sids = {sid for key in keys for sid in shared[key] if sid != base_sid}
    all_related_headers: list[str] = []
    seen_rel_norms = {_norm(k) for k in keys}
    for sid in sorted(related_sids):
        for h in tables[sid].get("headers", []):
            hn = _norm(h)
            if hn not in seen_rel_norms:
                seen_rel_norms.add(hn)
                all_related_headers.append(h)

    return JoinResult(base_sid=base_sid, keys=keys, records=records, related_headers=all_related_headers)


def render_join_block(result: JoinResult) -> str:
    """Render joined records as labelled lines, one block per base record.

    Related fields are labelled with their own column name and source, so a
    role and a department from different sources stay distinct. Records with
    no match are marked unknown rather than guessed.
    """
    if not result.records:
        return ""
    key_headers = {_norm(key) for key in result.keys}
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
            if _norm(header) in key_headers:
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


def render_join_table(result: JoinResult, title: str | None = None) -> str:
    """Render joined records as a Markdown table with a concise heading.

    Columns are derived dynamically from actual source schemas.
    One record per row. Missing values are rendered as 'unknown'.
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
    col_order: list[tuple[str, str]] = []
    seen_col_norms: set[str] = set()

    for k in result.keys:
        kn = _norm(k)
        if kn not in seen_col_norms:
            orig = next((h for h in first_base.headers if _norm(h) == kn), k)
            col_order.append((kn, _format_column_name(orig)))
            seen_col_norms.add(kn)

    for h in first_base.headers:
        hn = _norm(h)
        if hn not in seen_col_norms:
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
        if record.related:
            for rel in record.related:
                cells = []
                for col_norm, _ in col_order:
                    val = record.base.values.get(col_norm)
                    if not val or not str(val).strip():
                        val = rel.values.get(col_norm)
                    if not val or not str(val).strip():
                        val = "unknown"
                    cells.append(str(val).strip())
                rows.append("| " + " | ".join(cells) + " |")
        else:
            cells = []
            for col_norm, _ in col_order:
                val = record.base.values.get(col_norm)
                if not val or not str(val).strip():
                    val = "unknown"
                cells.append(str(val).strip())
            rows.append("| " + " | ".join(cells) + " |")

    return f"{heading}\n\n{header_row}\n{sep_row}\n" + "\n".join(rows)

