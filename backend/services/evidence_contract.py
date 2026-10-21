"""The single authoritative contract between retrieved evidence and the answer.

Every answer path in this service (non-streaming chat, streaming chat, workspace,
agent) needs to agree on four things about a result: which sources actually
contributed it, which predicates were executed to build it, which rows it is
made of, and which source stands behind each individual claim. Until now each
path re-derived those from whatever the retrieval stage happened to leave behind,
so the same record set could be cited to the workbook that holds it in one
phrasing and to unrelated meeting minutes in another, and a streamed answer could
carry locators the non-streamed answer of the same turn did not.

This module states them once. It reads only what the record engine itself wrote
(its markers, its structured chunks, the predicates it recorded while executing
them), so it never re-runs retrieval, never re-derives a filter from the
question's wording, and never invents a value a source did not state.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from backend.services.retrieval_models import (
    SINGLE_RECORD_JOIN_MARKER,
    RetrievedChunk,
    RetrievalResult,
    applied_predicates,
    authoritative_table_note,
    citation_location,
    is_record_engine_chunk,
    record_row_numbers,
    record_rows_by_source,
)

# A claim's source as the record engine labels it inside a joined block.
_FROM_SOURCE = re.compile(r"\(from\s+([^)]+)\)\s*$")
# One labelled ``Field: value`` line of a joined record block.
_LABELLED_FIELD = re.compile(r"^\s{2,}(?P<field>[^:|\n]{1,60}):\s*(?P<value>.+?)\s*$")
# A markdown table's first row names its columns; the rows after it are records.
_TABLE_ROW = re.compile(r"^\|(?P<cells>.+)\|\s*$")
# The record engine's own headings, so the block it rendered can be read back
# out of the assembled context when it did not travel as a chunk of its own.
_AUTHORITATIVE_BLOCK = re.compile(
    r"AUTHORITATIVE (?:TABLE|STRUCTURED EVIDENCE|MEMBER RECORDS)[^\n]*\n(?:.*?)(?=\n\s*\n\s*SOURCE: |\Z)",
    re.DOTALL,
)

# Problems the contract can report. Kept as stable codes so a caller can log or
# assert on them without matching prose.
NO_CONTRIBUTING_SOURCE = "citation-without-contribution"
MISSING_ROW_LOCATOR = "authoritative-table-without-row-locators"
ANSWER_ROW_MISMATCH = "answer-table-not-equal-to-filtered-rows"
ANSWER_COUNT_MISMATCH = "answer-count-not-equal-to-filtered-rows"
ANSWERED_WITHOUT_RECORDS = "answered-from-unrelated-sources"
UNEXECUTED_PREDICATE = "planned-predicate-not-executed"
FOREIGN_CITATION = "answer-cites-source-outside-contract"
UNRESOLVED_CITATION = "citation-not-in-retrieved-evidence"


def basename(value: Any) -> str:
    return re.split(r"[/\\]", str(value or "").strip())[-1]


def _is_no_record(chunk: RetrievedChunk) -> bool:
    """The record engine's own report that no record matched."""
    text = chunk.text or ""
    return (chunk.metadata or {}).get("doc_type") in (
        "table_filter_no_match",
        "table_source_missing",
    ) or text.lstrip().startswith(("[STRUCTURED", "[NO MATCHING"))


# Doc types that report the engine's own state instead of a document it read:
# nothing reached the relational store, or a stated filter could not be bound to
# a column. They explain an answer, they are not evidence from a source, so they
# make no claim and cite no file.
_STATE_NOTE_DOC_TYPES = ("table_source_missing", "table_filter_unresolved")


def _is_state_note(chunk: RetrievedChunk) -> bool:
    return (chunk.metadata or {}).get("doc_type") in _STATE_NOTE_DOC_TYPES


def _is_engine_output(chunk: RetrievedChunk) -> bool:
    """Whether the record engine produced this chunk for this question.

    The doc type alone cannot tell the two apart: a workbook row indexed at
    ingestion carries ``table_row`` just like one the engine selected, and a
    prose question that ranked such a row would otherwise be held to a contract
    no engine ever wrote for it.
    """
    metadata = getattr(chunk, "metadata", None) or {}
    return metadata.get("requirement") == "structured" or authoritative_table_note(chunk)


def _structured_evidence(
    chunks: list[RetrievedChunk], *, context_authoritative: bool = False
) -> list[RetrievedChunk]:
    """The record evidence a result was actually built from.

    A roster grounded from the tables renders its table into the assembled
    context instead of marking each row, so when that block is present the
    result's own table rows are its records. Without it a workbook row that
    merely ranked high for a prose question is document evidence, not a record
    set, and holding the answer to it would strip the citations the question
    was really answered from.
    """
    return [
        chunk
        for chunk in chunks
        if not _is_state_note(chunk)
        and (
            _is_engine_output(chunk)
            or (context_authoritative and is_record_engine_chunk(chunk))
        )
    ]


def _table_cells(line: str) -> list[str] | None:
    """The cells of a markdown table line, or None when it is not one."""
    match = _TABLE_ROW.match(line.strip())
    if not match:
        return None
    return [cell.strip() for cell in match.group("cells").split("|")]


def _is_separator(cells: list[str]) -> bool:
    return bool(cells) and all(set(cell) <= set("-: ") for cell in cells)


def _answer_tables(text: str) -> list[list[list[str]]]:
    """The markdown tables of an answer, each with its own header row.

    An answer over several tables renders one table per source. Reading every
    row of all of them as a single list makes the second table's header a record
    and inflates the row count the evidence is held to.
    """
    lines = [line for line in (text or "").splitlines() if line.strip()]
    cells_by_line = [_table_cells(line) for line in lines]
    tables: list[list[list[str]]] = []
    for index, cells in enumerate(cells_by_line):
        if cells is None or _is_separator(cells) or len(cells) < 2:
            continue
        following = cells_by_line[index + 1] if index + 1 < len(cells_by_line) else None
        starts_table = following is not None and _is_separator(following)
        if starts_table or not tables:
            tables.append([])
        tables[-1].append(cells)
    return tables


def _claims_from(text: str, source: str, location: str | None) -> list[dict[str, Any]]:
    """Every claim a piece of record evidence states, with the source of each.

    Two renderings carry provenance in the record engine's own text: a joined
    block labels each field and appends ``(from <source>)`` when the value came
    from a related table, and a rendered table puts each surviving record on its
    own row attributed to the table it was read from. Anything else in the text
    is prose, not a claim, and is skipped.
    """
    claims: list[dict[str, Any]] = []
    header: list[str] = []
    lines = [line for line in (text or "").splitlines() if line.strip()]
    cells_by_line = [_table_cells(line) for line in lines]
    for index, line in enumerate(lines):
        cells = cells_by_line[index]
        if cells is not None:
            if len(cells) < 2 or _is_separator(cells):
                continue
            following = cells_by_line[index + 1] if index + 1 < len(cells_by_line) else None
            # A row above a separator begins a table, so it names the columns.
            # Without that test the second table of a block reads its records
            # against the first table's header.
            if not header or (following is not None and _is_separator(following)):
                header = cells
                claims.append(
                    {
                        "kind": "table-header",
                        "fields": cells,
                        "source": source,
                        "location": location,
                    }
                )
                continue
            claims.append(
                {
                    "kind": "record",
                    "key": cells[0],
                    "values": dict(zip(header, cells)) if len(header) == len(cells) else {},
                    "source": source,
                    "location": location,
                }
            )
            continue
        field_match = _LABELLED_FIELD.match(line)
        if not field_match:
            continue
        value = field_match.group("value")
        source_match = _FROM_SOURCE.search(value)
        claims.append(
            {
                "kind": "field",
                "field": field_match.group("field").strip(),
                "value": re.sub(r"\s*\(from\s+[^)]+\)\s*$", "", value)[:200],
                "source": source_match.group(1).strip() if source_match else source,
                "location": location,
            }
        )
    return claims


@dataclass
class EvidenceContract:
    """What the retrieved evidence permits the answer to show, cite and claim."""

    question: str
    # True when the record engine produced this result itself. The answer then
    # belongs to those records, and retrieval that merely ranked near them
    # cannot be cited for it.
    authoritative: bool = False
    # What kind of result this is, so a check is only applied where it means
    # something: a record set is answered by its table, one record by the fields
    # it asked for, and a searched-but-empty result by its absence.
    kind: str = "record_set"
    # Sources that contributed a row, a joined field or the table itself.
    sources: list[str] = field(default_factory=list)
    # Predicates the engine recorded executing, with the rows each kept.
    predicates: list[dict[str, Any]] = field(default_factory=list)
    # The exact row set the filtered result is made of.
    row_numbers: list[int] = field(default_factory=list)
    # The same rows split by the source holding them. Row 22 of one workbook and
    # row 26 of another are different records; only one of them is the row the
    # displayed table renders, so the table is compared per source.
    rows_by_source: dict[str, list[int]] = field(default_factory=dict)
    # The sources that carry a table the answer renders. A lookup spanning two
    # tables renders one record from each, so the records a shown answer may
    # hold is the sum over these sources, not the union of their row numbers.
    marker_sources: list[str] = field(default_factory=list)
    record_count: int | None = None
    # The engine searched and found nothing; the answer must say so.
    no_record: bool = False
    claim_map: list[dict[str, Any]] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """Every recorded predicate was executed over rows or reported empty."""
        return all(
            predicate.get("row_numbers") or self.no_record or not self.row_numbers
            for predicate in self.predicates
        )

    @property
    def displayed_rows(self) -> list[int]:
        """The rows the answer's table is permitted to show.

        A single-record lookup that also verifies a related record has one row
        to render and two row numbers in the corpus; comparing the table against
        the union would report a mismatch the evidence does not contain.
        """
        if len(self.marker_sources) == 1:
            rows = self.rows_by_source.get(self.marker_sources[0])
            if rows:
                return list(rows)
        return list(self.row_numbers)

    @property
    def displayed_row_count(self) -> int | None:
        """The number of records the answer may render, per table."""
        if self.marker_sources:
            total = sum(
                len(self.rows_by_source.get(source, [])) for source in self.marker_sources
            )
            return total or None
        return len(self.row_numbers) or None

    def to_payload(self) -> dict[str, Any]:
        """The stable API shape every answer path serialises.

        Streaming and non-streaming responses both emit this one dict, so the
        citation metadata a user sees cannot depend on which transport carried
        the answer.
        """
        return {
            "question": self.question,
            "authoritative": self.authoritative,
            "kind": self.kind,
            "sources": list(self.sources),
            "predicates": [dict(predicate) for predicate in self.predicates],
            "row_numbers": list(self.row_numbers),
            "rows_by_source": {
                source: list(rows) for source, rows in self.rows_by_source.items()
            },
            "marker_sources": list(self.marker_sources),
            "displayed_rows": self.displayed_rows,
            "displayed_row_count": self.displayed_row_count,
            "record_count": self.record_count,
            "no_record": self.no_record,
            "complete": self.complete,
            "claim_map": [dict(claim) for claim in self.claim_map],
            "problems": list(self.problems),
        }


def build_contract(question: str, retrieval: RetrievalResult | None) -> EvidenceContract:
    """Read the contract out of a retrieval result.

    ``authoritative`` is set from the engine's own marker or a structured chunk,
    never from the question looking structured: a query the detector routed to
    the record engine but that produced no record evidence has no contract to
    enforce, and enforcing one would delete the citations of a genuinely
    document-answered question.
    """
    chunks = list(getattr(retrieval, "chunks", None) or [])
    context = getattr(retrieval, "context", "") or ""
    context_authoritative = any(
        marker in context for marker in ("AUTHORITATIVE TABLE", "AUTHORITATIVE STRUCTURED")
    ) or bool(_AUTHORITATIVE_BLOCK.search(context))
    structured = _structured_evidence(chunks, context_authoritative=context_authoritative)
    authoritative = bool(structured or context_authoritative)
    if not authoritative:
        return EvidenceContract(question=question)

    sources = list(dict.fromkeys(
        basename(chunk.filename) for chunk in structured if chunk.filename
    ))
    row_numbers = record_row_numbers(structured)
    rows_by_source = record_rows_by_source(structured)
    predicates = applied_predicates(structured)
    # A roster grounded from the tables renders its table into the assembled
    # context rather than into one of the chunks, so the block is read from there
    # when no chunk of its own carried it. The claims are the same either way.
    carriers = [chunk for chunk in structured if authoritative_table_note(chunk)]
    carrier_sources = list(dict.fromkeys(
        basename(chunk.filename) for chunk in carriers if chunk.filename
    ))
    displayed = (
        rows_by_source.get(carrier_sources[0]) if len(carrier_sources) == 1 else None
    )
    # A count is the size of the filtered set, never the union of every row
    # number the pipeline touched: a record read from a second table is a field
    # of the answer, not another answer, and the same number in two files names
    # two different records. Row 49 of one workbook and row 51 of another are one
    # employee read twice, and counting them as two would inflate the number the
    # answer states.
    filtered_source = next(
        (
            basename(str(predicate.get("source") or ""))
            for predicate in predicates
            if predicate.get("row_numbers")
        ),
        "",
    )
    filtered = rows_by_source.get(filtered_source) if filtered_source else None
    record_count = (
        len(displayed) if displayed
        else len(filtered) if filtered
        else (len(row_numbers) if row_numbers else None)
    )
    claims: list[dict[str, Any]] = []
    for chunk in carriers:
        claims.extend(
            _claims_from(chunk.text or "", basename(chunk.filename), citation_location(chunk))
        )
    if not claims and _AUTHORITATIVE_BLOCK.search(context):
        for block in _AUTHORITATIVE_BLOCK.findall(context):
            claims.extend(_claims_from(block, "", None))
    return EvidenceContract(
        question=question,
        authoritative=True,
        kind=(
            "no_record"
            if (any(_is_no_record(chunk) for chunk in chunks) and not row_numbers)
            else (
                "single_record"
                if any(SINGLE_RECORD_JOIN_MARKER in (chunk.text or "") for chunk in structured)
                else "record_set"
            )
        ),
        sources=sources,
        predicates=predicates,
        row_numbers=row_numbers,
        rows_by_source=rows_by_source,
        marker_sources=carrier_sources,
        record_count=record_count,
        no_record=any(_is_no_record(chunk) for chunk in chunks) and not row_numbers,
        claim_map=claims,
    )


def validate_retrieval(
    contract: EvidenceContract,
    retrieval: RetrievalResult | None,
    planned_predicates: list[dict[str, Any]] | None = None,
) -> EvidenceContract:
    """Pre-generation checks on the evidence itself.

    Run before the model sees the context, so an answer is never generated from
    evidence that cannot support it. Deterministic by construction: every test
    compares the contract against the retrieval result's own fields.
    """
    if not contract.authoritative:
        return contract
    details = list(getattr(retrieval, "citation_details", None) or [])
    chunk_names = {basename(detail.get("documentName") or detail.get("filename")) for detail in details}
    for name in contract.sources:
        if name not in chunk_names:
            contract.problems.append(f"{NO_CONTRIBUTING_SOURCE}:{name}")
    locators = {
        tuple(detail.get("row_numbers") or [])
        for detail in details
        if detail.get("row_numbers")
    }
    single_rows = {
        detail.get("row_number") for detail in details if isinstance(detail.get("row_number"), int)
    }
    if contract.row_numbers and not locators and not single_rows:
        contract.problems.append(MISSING_ROW_LOCATOR)
    for planned in planned_predicates or []:
        key = (
            str(planned.get("column", "")),
            str(planned.get("operator", "=")),
            str(planned.get("value", "")),
        )
        if not any(
            (str(predicate.get("column", "")), str(predicate.get("operator", "=")),
             str(predicate.get("value", ""))) == key
            for predicate in contract.predicates
        ):
            contract.problems.append(f"{UNEXECUTED_PREDICATE}:{key[0]}{key[1]}{key[2]}")
    return contract


def _answer_row_cells(answer: str) -> list[list[str]]:
    rows: list[list[str]] = []
    for table in _answer_tables(answer):
        rows.extend(table[1:])
    return rows


def validate_answer(
    contract: EvidenceContract,
    answer: str,
    citations: list[str] | None = None,
) -> EvidenceContract:
    """Post-generation checks: the answer may not outgrow its evidence.

    The displayed table is compared with the record set the engine actually
    built, a stated count with the number of filtered rows, an empty result with
    any record appearing in it, and every source the answer credits with the
    sources that contributed. All comparisons are set operations over data the
    pipeline already holds — no model call decides correctness.
    """
    if not contract.authoritative:
        return contract
    data_rows = _answer_row_cells(answer)
    expected_rows = contract.displayed_row_count
    if (
        contract.kind == "record_set"
        and expected_rows
        and data_rows
        and len(data_rows) != expected_rows
    ):
        contract.problems.append(
            f"{ANSWER_ROW_MISMATCH}:{len(data_rows)}!={expected_rows}"
        )
    if contract.no_record and data_rows:
        contract.problems.append(f"{ANSWERED_WITHOUT_RECORDS}:{len(data_rows)}")
    count = re.search(r"(?:how many|count|total(?:\s+number)?)\D{0,20}(\d+)", (answer or "").lower())
    if (
        contract.record_count is not None
        and count
        and int(count.group(1)) != contract.record_count
        and not data_rows
    ):
        contract.problems.append(f"{ANSWER_COUNT_MISMATCH}:{count.group(1)}!={contract.record_count}")
    allowed = set(contract.sources) | {basename(name) for name in contract.sources}
    for name in citations or []:
        if basename(name) not in allowed:
            contract.problems.append(f"{FOREIGN_CITATION}:{basename(name)}")
    return contract
