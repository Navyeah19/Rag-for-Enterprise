"""Deterministic reliability metrics over the real knowledge base (§11).

Run it against the working tree:

    python Evaluation/reliability_report.py
    python Evaluation/reliability_report.py --compare-with Evaluation/evaluation_results/reliability/<earlier>.json

Every expectation is read out of the source file the question names through
``backend.services.reliability_corpus``, so this measures the retrieval and
record pipeline against the data rather than against a model's opinion of it,
and no LLM is involved in deciding what is correct. Questions that name a real
identifier keep that wording only when the file actually contains it; otherwise
the same shape is generated from the file's own most-repeated values, so the
suite cannot go stale when the dataset changes.

Nothing here is read by a request path, nothing is written inside
``knowledge_base/``, and existing evaluation datasets are left untouched:
results land in ``Evaluation/evaluation_results/reliability/``.

What each metric asserts:

``structured_row_set_exact_match``  the records kept are the file's own matching
    rows, per source, not a top-k slice of them.
``predicate_correctness``  every condition is in the engine's own record of what
    it executed, under the column it ran or the file's other name for the same
    records.
``filter_effect_correctness``  every kept row satisfies every condition, so a
    filter that was reported but not applied cannot pass. Conditions that name
    one column and one operator with different values are the wordings of one
    "or", so a row satisfying any of them passes; everything else must hold.
``count_exact_match``  the number stated is the size of the filtered set.
``paraphrase_consistency``  wordings of one question produce identical rows,
    predicates, counts and citations.
``citation_source_precision``  a table answer cites only the tables of its
    question.
``citation_contributed_rows``  and every cited file contributed a record.
``unrelated_source_citation_rate``  no document is cited for a filtered table.
``unsupported_claim_rate``  every rendered field's value is a value the source
    states.
``cache_consistency`` / ``cache_bypass_for_record_questions``  a rerun repeats,
    and a record question is never served from the answer cache.
``document_answers_cite_no_table_rows`` / ``unstructured_answers_not_authoritative``
    a document answer claims no row set it never filtered.
``latency_ms`` / ``error_rate``  measured per run.

A pre-change baseline is rebuilt with ``--from-recorded <probe log>``: it scores
output captured before the fixes against the same file-derived expectations, and
only reports the metrics that log carries.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import sys
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.services.cache_service import BM25CorpusCache
from backend.services import entity_grounding
from backend.services.evidence_contract import build_contract, validate_retrieval
from backend.services.hybrid_search import HybridSearchService
from backend.services.reliability_corpus import SourceTable, in_period
from backend.services.semantic_cache import is_cacheable
from backend.services.structured_query_detector import detect_structured_intent

WORKSPACE = "enterprise"
RESULTS_DIR = ROOT / "Evaluation" / "evaluation_results" / "reliability"
KNOWLEDGE_BASE = ROOT / "knowledge_base"

# A question is a real question about this dataset only while the value it names
# is in the file. Named-or-derived keeps the spec's wording when it resolves and
# generates an equivalent one from the file's own data when it does not.
SPEC_ALLOCATION = "project_allocation.xlsx"
SPEC_INCIDENTS = "incident_log.csv"

_SECRET_SHAPE = re.compile(
    r"(?i)\b(api[_-]?key|secret|password|passwd|token|authorization|bearer)\b[\s:=]*\S+"
)


def redact(value: str) -> str:
    """Never carry a credential-shaped run of characters into a report."""
    return _SECRET_SHAPE.sub(lambda match: f"{match.group(1)}=<redacted>", str(value))


def find_source(name: str) -> Path:
    direct = KNOWLEDGE_BASE / name
    if direct.is_file():
        return direct
    for candidate in sorted(KNOWLEDGE_BASE.rglob(name)):
        if candidate.is_file():
            return candidate
    raise FileNotFoundError(f"{name} is not under {KNOWLEDGE_BASE}")


def named_or_derived(table: SourceTable, column: str, named: str, derived: Callable[[SourceTable], str]) -> str:
    values = table.values(column)
    return named if named in values else derived(table)


@dataclass
class Case:
    """One question, the rows its own source file says it should keep, and how that was derived."""

    id: str
    group: str
    kind: str  # structured | unstructured
    question: str
    source: str = ""
    id_column: str = ""
    expected_rows: list[int] = field(default_factory=list)
    expected_predicates: list[dict[str, Any]] = field(default_factory=list)
    expected_count: int | None = None
    allowed_sources: tuple[str, ...] = ()
    expects_no_record: bool = False
    derive_note: str = ""

    @property
    def expected_ids(self) -> list[str]:
        """The records the file says the answer should render, as it identifies them.

        A rendered table names rows by their key column, so an expectation held
        as identifiers still maps back to the file's own rows.
        """
        table = TABLES.get(self.source)
        if table is None or not self.id_column:
            return []
        return [
            str(table.rows[number][self.id_column]).strip()
            for number in sorted(self.expected_rows)
            if table.rows[number].get(self.id_column)
        ]

    def normalized(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "group": self.group,
            "kind": self.kind,
            "question": redact(self.question),
            "source": self.source,
            "expected_rows": sorted(self.expected_rows),
            "expected_ids": self.expected_ids,
            "expected_predicates": self.expected_predicates,
            "expected_count": self.expected_count,
            "allowed_sources": sorted(self.allowed_sources),
            "expects_no_record": self.expects_no_record,
            "derived_from": self.derive_note,
        }


def predicate(source: str, column: str, value: str, operator: str = "=", **rows_on: Any) -> dict[str, Any]:
    return {
        "source": source,
        "column": column,
        "operator": operator,
        "value": value,
        "rows": rows_on.get("rows", []),
    }


def code_family_sources(code: str, own: str) -> tuple[str, ...]:
    """The tables that record codes shaped like ``code``.

    An absent record is proven absent only by looking in every table that could
    hold that kind of code, so a result that names those tables reports where it
    searched rather than citing an unrelated source. The shape comes from the
    knowledge base's own identifiers: a code's family is the letters it starts
    with, and a table is a home for it when some column records codes that start
    with the same letters.
    """
    match = re.match(r"^([^\d]+)", code.strip().upper())
    if not match:
        return (own,)
    family = match.group(1)
    homes = [own]
    for name, table in TABLES.items():
        if name == own:
            continue
        if any(
            str(cell).strip().upper().startswith(family)
            for row in table.rows.values()
            for cell in row.values()
        ):
            homes.append(name)
    return tuple(dict.fromkeys(homes))


def build_cases(alloc: SourceTable, incidents: SourceTable) -> list[Case]:
    """The §10 question shapes, with expectations computed from the files."""
    cases: list[Case] = []
    allocation_column = alloc.column("Allocation (%)")
    manager_column = alloc.column("Reporting Manager")
    project_column = alloc.column("Project Name")
    employee_column = alloc.column("Employee ID")
    status_column = alloc.column("Status")
    severity_column = incidents.column("Severity")
    incident_id_column = incidents.column("Incident ID")
    month, year, date_column = incidents.first_period()

    def add(case: Case) -> None:
        cases.append(case)

    # 1-3, 19: a manager's roster, three wordings.
    manager = named_or_derived(alloc, "Reporting Manager", "EMP021", alloc.value_with_several_rows)
    roster = alloc.rows_matching(**{manager_column: manager})
    for suffix, question in (
        ("a", f"Which employees report to {manager}?"),
        ("b", f"Who reports to {manager}?"),
        ("c", f"List the employees whose reporting manager is {manager}."),
    ):
        add(Case(
            id=f"manager-roster-{suffix}", group="manager-roster", kind="structured",
            question=question, source=SPEC_ALLOCATION, expected_rows=roster,
            expected_predicates=[predicate(SPEC_ALLOCATION, manager_column, manager, "=", rows=roster)],
            expected_count=len(roster), allowed_sources=(SPEC_ALLOCATION,),
            derive_note=f"{manager_column} == {manager}",
        ))

    # 4-5: an exact allocation.
    quantities = {str(value) for value in alloc.numeric_values(allocation_column)}
    quantity = "40" if "40" in quantities else alloc.value_with_several_rows(allocation_column)
    exact = alloc.rows_matching(**{allocation_column: quantity})
    for suffix, question in (
        ("a", f"Which employees have exactly {quantity}% allocation?"),
        ("b", f"Find employees allocated at exactly {quantity} percent."),
    ):
        add(Case(
            id=f"exact-allocation-{suffix}", group="exact-allocation", kind="structured",
            question=question, source=SPEC_ALLOCATION, expected_rows=exact,
            expected_predicates=[predicate(SPEC_ALLOCATION, allocation_column, quantity, "=", rows=exact)],
            expected_count=len(exact), allowed_sources=(SPEC_ALLOCATION,),
            derive_note=f"{allocation_column} == {quantity}",
        ))

    # 6-7: a project and a quantity together.
    project = named_or_derived(
        alloc, "Project Name", "Project Orion",
        lambda table: table.value_with_several_rows("Project Name"),
    )
    project_quantities = sorted(
        {row[allocation_column] for row in alloc.rows.values() if row.get(project_column) == project and row[allocation_column].isdigit()},
        key=int, reverse=True,
    )
    pair_quantity = "100" if "100" in project_quantities else (project_quantities[0] if project_quantities else quantity)
    pair = alloc.rows_matching(**{project_column: project, allocation_column: pair_quantity})
    for suffix, question in (
        ("a", f"Which employees are allocated to {project} at {pair_quantity}%?"),
        ("b", f"List {project} allocations where the percentage is exactly {pair_quantity}."),
    ):
        add(Case(
            id=f"project-quantity-{suffix}", group="project-quantity", kind="structured",
            question=question, source=SPEC_ALLOCATION, expected_rows=pair,
            expected_predicates=[
                predicate(SPEC_ALLOCATION, project_column, project, "=", rows=pair),
                predicate(SPEC_ALLOCATION, allocation_column, pair_quantity, "=", rows=pair),
            ],
            expected_count=len(pair), allowed_sources=(SPEC_ALLOCATION,),
            derive_note=f"{project_column} == {project} and {allocation_column} == {pair_quantity}",
        ))

    # 8: a record asked by its own identifier.
    employee = named_or_derived(alloc, "Employee ID", "EMP021", lambda table: table.values("Employee ID")[0])
    by_id = alloc.rows_matching(**{employee_column: employee})
    add(Case(
        id="identifier-lookup", group="identifier-lookup", kind="structured",
        question=f"Which projects is {employee} allocated to?", source=SPEC_ALLOCATION,
        expected_rows=by_id,
        expected_predicates=[predicate(SPEC_ALLOCATION, employee_column, employee, "=", rows=by_id)],
        expected_count=len(by_id), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"{employee_column} == {employee}",
    ))

    # 9: a whole project roster, which must not stop at top-k.
    roster_project = named_or_derived(
        alloc, "Project Name", "Project Phoenix",
        lambda table: table.value_with_several_rows("Project Name"),
    )
    project_rows = alloc.rows_matching(**{project_column: roster_project})
    for suffix, question in (
        ("a", f"Which employees are allocated to {roster_project}?"),
        ("b", f"List all employees allocated to {roster_project}."),
    ):
        add(Case(
            id=f"project-roster-{suffix}", group="project-roster", kind="structured",
            question=question, source=SPEC_ALLOCATION, expected_rows=project_rows,
            expected_predicates=[predicate(SPEC_ALLOCATION, project_column, roster_project, "=", rows=project_rows)],
            expected_count=len(project_rows), allowed_sources=(SPEC_ALLOCATION,),
            derive_note=f"{project_column} == {roster_project} (all {len(project_rows)} rows)",
        ))

    # 10-11: incidents by severity and period, and by period alone.
    severity = named_or_derived(incidents, "Severity", "High", incidents.value_with_several_rows)
    by_severity_period = incidents.rows_matching(
        **{severity_column: severity, date_column: in_period(month, year)}
    )
    add(Case(
        id="incidents-severity-period", group="incidents", kind="structured",
        question=f"Which {severity.lower()}-severity incidents occurred in {month} {year}?",
        source=SPEC_INCIDENTS, expected_rows=by_severity_period,
        expected_predicates=[
            predicate(SPEC_INCIDENTS, severity_column, severity, "=", rows=by_severity_period),
            predicate(SPEC_INCIDENTS, date_column, f"{month} {year}", "in", rows=by_severity_period),
        ],
        expected_count=len(by_severity_period), allowed_sources=(SPEC_INCIDENTS,),
        derive_note=f"{severity_column} == {severity} and {date_column} in {month} {year}",
    ))
    by_period = incidents.rows_matching(**{date_column: in_period(month, year)})
    add(Case(
        id="incidents-period", group="incidents", kind="structured",
        question=f"Which incidents were reported in {month} {year}?",
        source=SPEC_INCIDENTS, expected_rows=by_period,
        expected_predicates=[predicate(SPEC_INCIDENTS, date_column, f"{month} {year}", "in", rows=by_period)],
        expected_count=len(by_period), allowed_sources=(SPEC_INCIDENTS,),
        derive_note=f"{date_column} in {month} {year}",
    ))

    # 12: one field of one record.
    lookup_employee = named_or_derived(
        alloc, "Employee ID", "EMP025",
        lambda table: next(
            row["Employee ID"]
            for row in sorted(table.rows.values(), key=lambda item: item[table.column("Employee ID")])
            if row[table.column("Reporting Manager")] not in ("", "-")
        ),
    )
    lookup_rows = alloc.rows_matching(**{employee_column: lookup_employee})
    stated_manager = alloc.row(lookup_rows[0])[manager_column] if lookup_rows else ""
    add(Case(
        id="single-field-lookup", group="single-field-lookup", kind="structured",
        question=f"Who is the reporting manager of {lookup_employee}?", source=SPEC_ALLOCATION,
        expected_rows=lookup_rows,
        expected_predicates=[predicate(SPEC_ALLOCATION, employee_column, lookup_employee, "=", rows=lookup_rows)],
        expected_count=len(lookup_rows), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"{employee_column} == {lookup_employee}; {manager_column} states {stated_manager}",
    ))

    # 13: a comparison that must exclude its boundary.
    boundary = max(alloc.numeric_values(allocation_column))
    below = alloc.rows_matching(**{allocation_column: lambda value: value.isdigit() and int(value) < boundary})
    for suffix, question in (
        ("a", f"Which employees have allocation below {boundary}%?"),
        ("b", f"Show me all allocations below {boundary} percent."),
    ):
        add(Case(
            id=f"below-comparison-{suffix}", group="below-comparison", kind="structured",
            question=question, source=SPEC_ALLOCATION, expected_rows=below,
            expected_predicates=[predicate(SPEC_ALLOCATION, allocation_column, str(boundary), "<", rows=below)],
            expected_count=len(below), allowed_sources=(SPEC_ALLOCATION,),
            derive_note=f"{allocation_column} < {boundary} (boundary excluded)",
        ))

    # 14 + 18: identifiers the file does not contain.
    absent_employee = alloc.absent_code("Employee ID")
    absent_project = alloc.absent_code("Project ID")
    add(Case(
        id="unknown-identifier", group="unknown-identifier", kind="structured",
        question=f"Which employees report to {absent_employee}?", source=SPEC_ALLOCATION,
        expected_rows=[], expected_predicates=[], expected_count=0,
        allowed_sources=(SPEC_ALLOCATION, "Employee_Directory.xlsx", SPEC_INCIDENTS),
        expects_no_record=True,
        derive_note=f"{employee_column} == {absent_employee} (absent by construction)",
    ))
    add(Case(
        id="no-matching-rows", group="no-matching-rows", kind="structured",
        question=f"Which employees are allocated to {absent_project}?", source=SPEC_ALLOCATION,
        expected_rows=[], expected_predicates=[], expected_count=0,
        allowed_sources=code_family_sources(absent_project, SPEC_ALLOCATION),
        expects_no_record=True,
        derive_note=f"{alloc.column('Project ID')} == {absent_project} (absent by construction)",
    ))

    # 15: a join across two files, keyed on an incident's own employee.
    join_incident = next(
        row["Incident ID"]
        for _, row in sorted(incidents.rows.items())
        if row.get(incident_id_column) and row.get(employee_column) not in (None, "", "-")
    )
    join_rows = incidents.rows_matching(**{incident_id_column: join_incident})
    add(Case(
        id="join-single-key", group="join", kind="structured",
        question=f"What is the department of the employee involved in {join_incident}?",
        source=SPEC_INCIDENTS, expected_rows=join_rows,
        expected_predicates=[predicate(SPEC_INCIDENTS, incident_id_column, join_incident, "=", rows=join_rows)],
        expected_count=len(join_rows),
        allowed_sources=(SPEC_INCIDENTS, "Employee_Directory.xlsx", SPEC_ALLOCATION),
        derive_note=f"{incident_id_column} == {join_incident}; one incident names one employee",
    ))

    # 16: two conditions joined by AND.
    active_quantities = sorted(
        {
            row[allocation_column]
            for row in alloc.rows.values()
            if row.get(status_column) == "Active" and row[allocation_column].isdigit()
        },
        key=int, reverse=True,
    )
    and_quantity = active_quantities[0] if active_quantities else quantity
    and_rows = alloc.rows_matching(**{allocation_column: and_quantity, status_column: "Active"})
    add(Case(
        id="and-conditions", group="and-conditions", kind="structured",
        question=f"Which employees have {and_quantity}% allocation and status Active?",
        source=SPEC_ALLOCATION, expected_rows=and_rows,
        expected_predicates=[
            predicate(SPEC_ALLOCATION, allocation_column, and_quantity, "=", rows=and_rows),
            predicate(SPEC_ALLOCATION, status_column, "Active", "=", rows=and_rows),
        ],
        expected_count=len(and_rows), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"{allocation_column} == {and_quantity} and {status_column} == Active",
    ))

    # 17: one column, two alternatives.
    names = sorted({row[project_column] for row in alloc.rows.values() if row.get(project_column)})
    first, second = names[0], names[-1]
    or_rows = sorted(
        set(alloc.rows_matching(**{project_column: first})) | set(alloc.rows_matching(**{project_column: second}))
    )
    add(Case(
        id="or-condition", group="or-condition", kind="structured",
        question=f"Which employees are allocated to {first} or {second}?", source=SPEC_ALLOCATION,
        expected_rows=or_rows,
        expected_predicates=[
            predicate(SPEC_ALLOCATION, project_column, first, "=", rows=or_rows),
            predicate(SPEC_ALLOCATION, project_column, second, "=", rows=or_rows),
        ],
        expected_count=len(or_rows), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"{project_column} in ({first}, {second})",
    ))

    # 20: a count that must come from the filtered rows.
    add(Case(
        id="count-manager", group="count-manager", kind="structured",
        question=f"How many employees report to {manager}?", source=SPEC_ALLOCATION,
        expected_rows=roster,
        expected_predicates=[predicate(SPEC_ALLOCATION, manager_column, manager, "=", rows=roster)],
        expected_count=len(roster), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"count of {manager_column} == {manager}",
    ))
    add(Case(
        id="count-allocation", group="count-allocation", kind="structured",
        question=f"How many employees have exactly {quantity}% allocation?", source=SPEC_ALLOCATION,
        expected_rows=exact,
        expected_predicates=[predicate(SPEC_ALLOCATION, allocation_column, quantity, "=", rows=exact)],
        expected_count=len(exact), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"count of {allocation_column} == {quantity}",
    ))

    # Unstructured: documents answer their own questions, and no table is claimed.
    for case_id, question, source in (
        ("doc-security", "What is the incident response policy?", "03_IT_Information_Security_Policy_Revised.pdf"),
        ("doc-minutes", "Summarize the sprint meeting minutes.", "05_Sprint_Meeting_Minutes_Revised.md"),
        ("doc-runbook", "What are the steps to deploy a release?", "06_software_release_and_deployment_runbook.pdf"),
    ):
        add(Case(
            id=case_id, group=case_id, kind="unstructured", question=question,
            source=source, allowed_sources=(source,),
            derive_note="document question: no filtered row set is expected",
        ))

    # A record question asked while document evidence ranks beside it: the answer
    # belongs to the table, so nothing else may be cited for it.
    add(Case(
        id="distractor-roster", group="distractor-roster", kind="structured",
        question=f"Which employees report to {manager} in the allocation table?",
        source=SPEC_ALLOCATION, expected_rows=roster,
        expected_predicates=[predicate(SPEC_ALLOCATION, manager_column, manager, "=", rows=roster)],
        expected_count=len(roster), allowed_sources=(SPEC_ALLOCATION,),
        derive_note=f"{manager_column} == {manager}, asked beside document evidence",
    ))

    # The spec's own wordings, kept only while the identifiers they name exist
    # in the file, so a dataset change drops them instead of making them wrong.
    if "EMP9999" not in alloc.values("Employee ID"):
        add(Case(
            id="unknown-identifier-spec", group="unknown-identifier", kind="structured",
            question="Which employees report to EMP9999?", source=SPEC_ALLOCATION,
            expected_rows=[], expected_predicates=[], expected_count=0,
            allowed_sources=(SPEC_ALLOCATION, "Employee_Directory.xlsx", SPEC_INCIDENTS),
            expects_no_record=True, derive_note="EMP9999 verified absent from " + employee_column,
        ))
    or_named = {name for name in ("Project Phoenix", "Project Atlas") if name in alloc.values("Project Name")}
    if len(or_named) == 2:
        left, right = sorted(or_named)
        union = sorted(
            set(alloc.rows_matching(**{project_column: left})) | set(alloc.rows_matching(**{project_column: right}))
        )
        # The same two alternatives named in the opposite order: an OR over one
        # column has to answer the same either way.
        for suffix, (first_side, second_side) in (("a", (left, right)), ("b", (right, left))):
            add(Case(
                id=f"or-condition-spec-{suffix}", group="or-condition-spec", kind="structured",
                question=f"Which employees are allocated to {first_side} or {second_side}?",
                source=SPEC_ALLOCATION, expected_rows=union,
                expected_predicates=[
                    predicate(SPEC_ALLOCATION, project_column, first_side, "=", rows=union),
                    predicate(SPEC_ALLOCATION, project_column, second_side, "=", rows=union),
                ],
                expected_count=len(union), allowed_sources=(SPEC_ALLOCATION,),
                derive_note=f"{project_column} in ({left}, {right})",
            ))
    spec_month, spec_year = "March", 2026
    if any(in_period(spec_month, spec_year)(row[date_column]) for row in incidents.rows.values()):
        severity_and_period = incidents.rows_matching(
            **{severity_column: severity, date_column: in_period(spec_month, spec_year)}
        )
        add(Case(
            id="incidents-severity-period-spec", group="incidents-severity-period-spec",
            kind="structured",
            question=f"Which {severity.lower()}-severity incidents occurred in {spec_month} {spec_year}?",
            source=SPEC_INCIDENTS, expected_rows=severity_and_period,
            expected_predicates=[
                predicate(SPEC_INCIDENTS, severity_column, severity, "=", rows=severity_and_period),
                predicate(SPEC_INCIDENTS, date_column, f"{spec_month} {spec_year}", "in", rows=severity_and_period),
            ],
            expected_count=len(severity_and_period), allowed_sources=(SPEC_INCIDENTS,),
            derive_note=f"{severity_column} == {severity} and {date_column} in {spec_month} {spec_year}",
        ))
        only_period = incidents.rows_matching(**{date_column: in_period(spec_month, spec_year)})
        add(Case(
            id="incidents-period-spec", group="incidents-period-spec", kind="structured",
            question=f"Which incidents were reported in {spec_month} {spec_year}?",
            source=SPEC_INCIDENTS, expected_rows=only_period,
            expected_predicates=[
                predicate(SPEC_INCIDENTS, date_column, f"{spec_month} {spec_year}", "in", rows=only_period)
            ],
            expected_count=len(only_period), allowed_sources=(SPEC_INCIDENTS,),
            derive_note=f"{date_column} in {spec_month} {spec_year}",
        ))
    and_named = {name for name in ("Project Orion",) if name in alloc.values("Project Name")}
    if and_named and any(
        row[project_column] in and_named and row[status_column] == "Active" for row in alloc.rows.values()
    ):
        scoped = sorted(
            set(alloc.rows_matching(**{project_column: next(iter(and_named))}))
            & set(alloc.rows_matching(**{status_column: "Active"}))
        )
        add(Case(
            id="and-conditions-spec", group="and-conditions", kind="structured",
            question=f"Which employees are allocated to {next(iter(and_named))} with status Active?",
            source=SPEC_ALLOCATION, expected_rows=scoped,
            expected_predicates=[
                predicate(SPEC_ALLOCATION, project_column, next(iter(and_named)), "=", rows=scoped),
                predicate(SPEC_ALLOCATION, status_column, "Active", "=", rows=scoped),
            ],
            expected_count=len(scoped), allowed_sources=(SPEC_ALLOCATION,),
            derive_note=f"{project_column} == {next(iter(and_named))} and {status_column} == Active",
        ))
    if lookup_rows and alloc.row(lookup_rows[0])[manager_column] not in ("", "-"):
        add(Case(
            id="join-lookup-and-department", group="join", kind="structured",
            question=(
                f"Who is the reporting manager of {lookup_employee} and what is their department?"
            ),
            source=SPEC_ALLOCATION, expected_rows=lookup_rows,
            expected_predicates=[
                predicate(SPEC_ALLOCATION, employee_column, lookup_employee, "=", rows=lookup_rows)
            ],
            expected_count=len(lookup_rows),
            allowed_sources=(SPEC_ALLOCATION, "Employee_Directory.xlsx"),
            derive_note=(
                f"{employee_column} == {lookup_employee}; the manager's own record supplies the department"
            ),
        ))

    key_column = {SPEC_ALLOCATION: employee_column, SPEC_INCIDENTS: incident_id_column}
    # A table answer may only be cited from a table. Employee records live in the
    # directory and incident records name employees and projects, so those files
    # can hold a record the roster shows; no document can.
    enrichable = {
        SPEC_ALLOCATION: (SPEC_ALLOCATION, "Employee_Directory.xlsx"),
        SPEC_INCIDENTS: (SPEC_INCIDENTS, "Employee_Directory.xlsx", SPEC_ALLOCATION),
    }
    for case in cases:
        case.id_column = key_column.get(case.source, "")
        if case.kind == "structured" and case.source in enrichable and not case.expects_no_record:
            case.allowed_sources = tuple(enrichable[case.source])
    # Wordings of one question only: a group is a paraphrase test, and two
    # different questions in one group would measure a difference that is real.
    alone = {
        "incidents-severity-period",
        "incidents-period",
        "join-single-key",
        "join-lookup-and-department",
    }
    for case in cases:
        if case.id.endswith("-spec") or case.id in alone:
            case.group = case.id
    return cases


def _basename(value: Any) -> str:
    return str(value or "").split("/")[-1].split("\\")[-1]


def normalize_column(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


TABULAR_SUFFIXES = (".xlsx", ".xlsm", ".csv")


def is_tabular(name: Any) -> bool:
    """Whether a cited file is a record table, so it can hold a row at all."""
    return str(name or "").lower().endswith(TABULAR_SUFFIXES)


def difference(expected: list[Any], got: list[Any]) -> str:
    """What a correct result would have to add and drop, without printing a table."""
    wanted, have = list(expected), list(got)
    missing = [value for value in wanted if value not in have][:6]
    extra = [value for value in have if value not in wanted][:6]
    return (
        f"n={len(wanted)}/{len(have)} missing={missing} extra={extra}"
        if missing or extra
        else f"same values, different order (n={len(have)})"
    )


def run_case(service: HybridSearchService, case: Case, repeats: int = 2) -> dict[str, Any]:
    """Ask the question ``repeats`` times and record what the pipeline decided."""
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    for _ in range(repeats):
        started = time.perf_counter()
        try:
            result = service.retrieve(case.question, collection_id=WORKSPACE, use_semantic=False)
            contract = validate_retrieval(build_contract(case.question, result), result)
        except Exception as exc:  # an error is a measured outcome, not a crash of the report
            errors.append(f"{type(exc).__name__}: {redact(exc)}")
            continue
        latency_ms = round((time.perf_counter() - started) * 1000, 2)
        intent = detect_structured_intent(case.question)
        rows_by_source = {
            _basename(source): sorted(int(row) for row in rows)
            for source, rows in (contract.rows_by_source or {}).items()
        }
        locators: dict[str, list[int]] = {}
        for detail in result.citation_details or []:
            name = _basename(detail.get("documentName") or detail.get("filename"))
            stated = (
                detail.get("row_numbers")
                or ([detail["row_number"]] if detail.get("row_number") else [])
                or (detail.get("metadata") or {}).get("row_numbers")
                or []
            )
            for row in stated:
                if str(row).isdigit() and name:
                    locators.setdefault(name, []).append(int(row))
        comparable = {
            "sources": sorted(contract.sources),
            "rows_by_source": rows_by_source,
            "predicates": sorted(
                (
                    _basename(str(p.get("source"))),
                    normalize_column(p.get("column")),
                    str(p.get("operator")),
                    str(p.get("value")).lower(),
                    tuple(sorted(int(row) for row in (p.get("row_numbers") or []))),
                )
                for p in contract.predicates
            ),
            "record_count": contract.record_count,
            "no_record": contract.no_record,
            "kind": contract.kind,
            "authoritative": contract.authoritative,
            "claims": sorted(
                f"{_basename(c.get('source'))}|{str(c.get('field') or '').strip().lower()}={str(c.get('value') or '').strip()}"
                for c in contract.claim_map
                if c.get("kind") == "field"
            ),
            "citations": sorted({_basename(d.get("documentName") or d.get("filename")) for d in (result.citation_details or [])} - {""}),
            "locators": {source: sorted(set(rows)) for source, rows in sorted(locators.items())},
            "citation_names": sorted(str(name) for name in (result.citations or [])),
            "problems": list(contract.problems),
        }
        runs.append({
            "query": redact(case.question),
            "normalized_intent": {
                "structured": bool(intent),
                "operation": getattr(intent, "operation", None),
                "hints": sorted(getattr(intent, "hints", ()) or ()),
            },
            "route": "record_engine" if contract.authoritative else "document_retrieval",
            "predicates": [dict(p) for p in contract.predicates],
            "source_ids": sorted({str(c.metadata.get("structured_id")) for c in result.chunks if (c.metadata or {}).get("structured_id")}),
            "retrieved_evidence": {
                "chunks": len(result.chunks),
                "doc_types": sorted({str((c.metadata or {}).get("doc_type")) for c in result.chunks}),
            },
            "filtered_row_count": contract.record_count,
            "answer": {
                "marker_rows": len(contract.displayed_rows),
                "context_characters": len(result.context or ""),
            },
            "citations": comparable["citations"],
            "cache_status": {
                "cacheable": is_cacheable(case.question, workspace=WORKSPACE),
                "states_record_predicate": not is_cacheable(case.question, workspace=WORKSPACE),
            },
            "latency_ms": latency_ms,
            "comparable": comparable,
        })
    return {"case": case.normalized(), "runs": runs, "errors": errors}


def condition_rows(table: SourceTable, want: dict[str, Any]) -> list[int]:
    """The rows the file itself says satisfy one stated condition."""
    column = want["column"]
    value = str(want["value"])
    operator = want["operator"]
    if operator == "<":
        return table.rows_matching(**{column: lambda cell: cell.isdigit() and int(cell) < int(value)})
    if operator == ">":
        return table.rows_matching(**{column: lambda cell: cell.isdigit() and int(cell) > int(value)})
    if operator == "in":
        month, _, year = value.partition(" ")
        return table.rows_matching(**{column: in_period(month, int(year))})
    return table.rows_matching(**{column: value})


def predicate_executed(
    recorded: list[tuple[str, str, str, str, tuple[int, ...]]],
    want: dict[str, Any],
    table: SourceTable | None,
) -> bool:
    """Did the engine record running this condition over the rows it kept?

    The row set is the proof: a predicate that names the column and kept exactly
    the rows the file keeps cannot have ignored the condition. A predicate under
    the file's other name for the same records counts too — "Project ID =
    PRJ002" is how the allocation table records "Project Name = Project Orion" —
    and that equivalence is read from the file, not from a lookup table.
    """
    wanted_column = normalize_column(want["column"])
    wanted_rows = sorted(want["rows"] or [])
    for _source, column, _operator, value, row_numbers in recorded:
        if column == wanted_column and (not wanted_rows or sorted(row_numbers) == wanted_rows):
            return True
        if not wanted_rows or sorted(row_numbers) != wanted_rows or table is None:
            continue
        try:
            header = table.column(column)
            selected = table.rows_matching(
                **{header: lambda cell, stated=value: cell.strip().lower() == stated}
            )
        except KeyError:
            continue
        if sorted(selected) == wanted_rows:
            return True
    return False


def claim_supported(claim_source: str, value: str, case: dict[str, Any]) -> bool:
    """Is a rendered field's value a value the knowledge base actually states?

    A claim read from the case's own filtered rows is checked against those
    rows; one attributed to another table (a join's second side) is checked
    against that table, because the join is allowed to answer from it.
    """
    if not value:
        return True
    table = TABLES.get(_basename(claim_source))
    if table is None or case["kind"] != "structured":
        return True
    numbers = case["expected_rows"] if claim_source == case["source"] else list(table.rows)
    stated = str(value).strip().lower()
    return any(
        stated in str(cell).strip().lower() or str(cell).strip().lower() in stated
        for number in numbers
        for cell in (table.rows.get(number) or {}).values()
        if str(cell).strip()
    )


def score(runs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Every §11 metric, each reported as ``passed / measured`` with the misses."""
    measured: dict[str, dict[str, Any]] = {}

    def record(metric: str, ok: bool, detail: str) -> None:
        entry = measured.setdefault(metric, {"passed": 0, "measured": 0, "misses": []})
        entry["measured"] += 1
        if ok:
            entry["passed"] += 1
        else:
            entry["misses"].append(detail)

    structured = [item for item in runs if item["case"]["kind"] == "structured" and item["runs"]]
    unstructured = [item for item in runs if item["case"]["kind"] == "unstructured" and item["runs"]]

    for item in structured + unstructured:
        case, first = item["case"], item["runs"][0]
        comparable = first["comparable"]
        source = _basename(case["source"])
        if case["kind"] == "structured" and case["expected_rows"]:
            record(
                "structured_row_set_exact_match",
                comparable["rows_by_source"].get(source, []) == sorted(case["expected_rows"]),
                f"{case['id']}: {difference(sorted(case['expected_rows']), comparable['rows_by_source'].get(source, []))}",
            )
            record(
                "count_exact_match",
                comparable["record_count"] == case["expected_count"],
                f"{case['id']}: expected {case['expected_count']} got {comparable['record_count']}",
            )
            stated = comparable["locators"].get(source, [])
            record(
                "citation_locator_accuracy",
                stated == sorted(case["expected_rows"]),
                f"{case['id']}: cited locators {difference(sorted(case['expected_rows']), stated)}",
            )
        if case["kind"] == "structured" and case["expected_predicates"]:
            table = TABLES.get(source)
            # Two separate questions about the same filter: did the engine say it
            # ran the condition, and did the rows it kept obey it? A predicate
            # recorded but not applied, and a filter applied but not reported,
            # are different defects and cannot share one measure.
            missed = [
                f"{want['column']} {want['operator']} {want['value']}"
                for want in case["expected_predicates"]
                if not predicate_executed(comparable["predicates"], want, table)
            ]
            record(
                "predicate_correctness",
                not missed,
                f"{case['id']}: not recorded {missed}; engine recorded "
                f"{[(column, value) for _, column, _, value, _ in comparable['predicates']]}",
            )
            kept = comparable["rows_by_source"].get(source, [])
            ignored = []
            if table is not None and kept:
                # Conditions the question means as alternatives ("A or B") name the
                # same column with the same operator and only swap the value; every
                # other pair narrows the set. So a group of same-column, same-operator
                # conditions is satisfied when a row meets any one of them, and the
                # groups must all hold. Scoring each condition as an intersection
                # would call a correct "or" answer a filter violation.
                alternatives: dict[tuple[str, str], list[list[int]]] = {}
                labels: dict[tuple[str, str], list[str]] = {}
                for want in case["expected_predicates"]:
                    key = (normalize_column(want["column"]), want["operator"])
                    alternatives.setdefault(key, []).append(condition_rows(table, want))
                    labels.setdefault(key, []).append(
                        f"{want['column']} {want['operator']} {want['value']}"
                    )
                for key, sets in alternatives.items():
                    satisfying = {number for rows in sets for number in rows}
                    label = " or ".join(labels[key])
                    if not set(kept) <= satisfying:
                        ignored.append(
                            f"{label} ({difference(sorted(set(kept) & satisfying), kept)})"
                        )
                record(
                    "filter_effect_correctness",
                    not ignored,
                    f"{case['id']}: kept rows that do not satisfy {ignored}",
                )
        if comparable["citations"] and case["kind"] == "structured":
            allowed = {_basename(s).lower() for s in case["allowed_sources"]}
            extra = [name for name in comparable["citations"] if name.lower() not in allowed]
            record(
                "citation_source_precision",
                not extra,
                f"{case['id']}: cited {comparable['citations']}, tables of this question {sorted(allowed)}",
            )
            # A table file is only unrelated if it contributed nothing: the
            # roster's employee records live in the directory, and a document
            # cannot hold a record the filtered table showed.
            contributed = {
                _basename(name).lower() for name, rows in comparable["rows_by_source"].items() if rows
            } | {
                str(name).lower() for name, *_ in comparable["predicates"]
            }
            free_riding = [name for name in comparable["citations"] if name.lower() not in contributed]
            record(
                "citation_contributed_rows",
                not free_riding,
                f"{case['id']}: cited without a record {free_riding}",
            )
            record(
                "unrelated_source_citation_rate",
                not [name for name in comparable["citations"] if not is_tabular(name)],
                f"{case['id']}: {comparable['citations']}",
            )
        if case["kind"] == "unstructured":
            # A page or slide locator is fine; a spreadsheet row number attached to
            # a document answer is provenance the source cannot hold.
            record(
                "document_answers_cite_no_table_rows",
                not any(rows for rows in comparable["locators"].values()),
                f"{case['id']}: row locators {comparable['locators']}",
            )
        if case["expects_no_record"]:
            record(
                "empty_result_stays_empty",
                comparable["no_record"] is True and not comparable["rows_by_source"].get(source, []),
                f"{case['id']}: no_record={comparable['no_record']} rows={comparable['rows_by_source']}",
            )
        for claim in comparable["claims"]:
            claim_source, _, value = claim.partition("|")
            record(
                "unsupported_claim_rate",
                claim_supported(claim_source, value, case),
                f"{case['id']}: {claim} states no value the source holds",
            )
        record(
            "contract_problems",
            not comparable["problems"],
            f"{case['id']}: {comparable['problems']}",
        )
        # The same question asked again is the same answer — rows, predicates,
        # count and citations — whichever cache state the run met.
        record(
            "cache_consistency",
            not item["errors"] and all(run["comparable"] == comparable for run in item["runs"]),
            f"{case['id']}: {len(item['runs'])} run(s) of one question disagreed"
            + (f" / errors {item['errors']}" if item["errors"] else ""),
        )

    # Paraphrase consistency: wordings of one question must agree exactly.
    groups: dict[str, list[dict[str, Any]]] = {}
    for item in runs:
        if item["runs"]:
            groups.setdefault(item["case"]["group"], []).append(item)
    for group, items in sorted(groups.items()):
        if len(items) < 2:
            continue
        record(
            "paraphrase_consistency",
            all(item["runs"][0]["comparable"] == items[0]["runs"][0]["comparable"] for item in items),
            f"{group}: "
            + " | ".join(
                f"{item['case']['id']} -> {item['runs'][0]['comparable']['rows_by_source']}"
                for item in items
            )[:400],
        )

    # The answer cache must not be able to serve a record question a stale answer.
    for item in structured:
        record(
            "cache_bypass_for_record_questions",
            item["runs"][0]["cache_status"]["cacheable"] is False,
            f"{item['case']['id']}: cacheable={item['runs'][0]['cache_status']['cacheable']}",
        )
    for item in unstructured:
        record(
            "unstructured_answers_not_authoritative",
            item["runs"][0]["comparable"]["authoritative"] is False,
            f"{item['case']['id']}: authoritative table claimed for a document answer",
        )

    for metric, entry in measured.items():
        entry["rate"] = round(entry["passed"] / entry["measured"], 4) if entry["measured"] else None
    latencies = [run["latency_ms"] for item in runs for run in item["runs"]]
    total_runs = len(latencies)
    failed_runs = sum(len(item["errors"]) for item in runs)
    measured["latency_ms"] = {
        "runs": total_runs,
        "p50": round(statistics.median(latencies), 2) if latencies else None,
        "p95": round(statistics.quantiles(latencies, n=20)[-1], 2) if len(latencies) >= 20 else None,
        "max": round(max(latencies), 2) if latencies else None,
    }
    measured["error_rate"] = {
        "passed": total_runs - failed_runs,
        "measured": total_runs,
        "rate": round((total_runs - failed_runs) / total_runs, 4) if total_runs else None,
    }
    return measured


def recorded_items(path: Path, cases: list[Case]) -> tuple[list[dict[str, Any]], list[str]]:
    """Match a captured probe log to the cases the files define.

    The log is a record of what the pipeline decided at the moment it was
    captured, which is the only honest way to measure a pipeline that no longer
    exists. Questions the current case set does not ask are reported as unmatched
    rather than guessed at.
    """
    by_question: dict[str, Case] = {}
    for case in cases:
        by_question.setdefault(case.question, case)
    items: list[dict[str, Any]] = []
    unmatched: list[str] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if not (line.startswith("{") and '"q":' in line):
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        case = by_question.get(str(record.get("q") or ""))
        if case is None:
            unmatched.append(redact(str(record.get("q") or "")))
            continue
        items.append({"case": case.normalized(), "record": record})
    return items, unmatched


def score_recorded(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The metrics a captured log can answer; the rest stay unmeasured."""
    measured: dict[str, dict[str, Any]] = {}

    def record(metric: str, ok: bool, detail: str) -> None:
        entry = measured.setdefault(metric, {"passed": 0, "measured": 0, "misses": []})
        entry["measured"] += 1
        if ok:
            entry["passed"] += 1
        else:
            entry["misses"].append(detail)

    groups: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        case, shown = item["case"], item["record"]
        if case["kind"] != "structured":
            continue
        ids = sorted(str(value) for value in (shown.get("table_ids") or []))
        rows = sorted(int(value) for value in (shown.get("locator_rows") or []))
        citations = sorted({_basename(name) for name in (shown.get("citations") or [])})
        groups.setdefault(case["group"], []).append(item)
        if case["expected_ids"]:
            record(
                "structured_row_set_exact_match",
                ids == sorted(str(value) for value in case["expected_ids"]),
                f"{case['id']}: {difference(sorted(str(v) for v in case['expected_ids']), ids)}",
            )
            record(
                "count_exact_match",
                int(shown.get("table_rows_n") or 0) == len(case["expected_rows"]),
                f"{case['id']}: {shown.get('table_rows_n')} rows for {len(case['expected_rows'])} expected",
            )
            record(
                "citation_locator_accuracy",
                rows == sorted(case["expected_rows"]),
                f"{case['id']}: cited locators {difference(sorted(case['expected_rows']), rows)}",
            )
        if citations:
            allowed = {name.lower() for name in case["allowed_sources"]}
            extra = [name for name in citations if name.lower() not in allowed]
            record(
                "citation_source_precision",
                not extra,
                f"{case['id']}: cited {citations}, allowed {sorted(allowed)}",
            )
            record(
                "unrelated_source_citation_rate",
                not [name for name in citations if not is_tabular(name)],
                f"{case['id']}: {citations}",
            )
        if case["expects_no_record"]:
            record(
                "empty_result_stays_empty",
                not ids and not rows,
                f"{case['id']}: rendered {ids[:6]} rows {rows[:6]}",
            )

    for group, members in sorted(groups.items()):
        if len(members) < 2:
            continue
        fingerprint = [
            (
                sorted(str(value) for value in (m["record"].get("table_ids") or [])),
                sorted({_basename(name) for name in (m["record"].get("citations") or [])}),
            )
            for m in members
        ]
        record(
            "paraphrase_consistency",
            all(case == fingerprint[0] for case in fingerprint),
            f"{group}: {fingerprint}"[:400],
        )

    for metric, entry in measured.items():
        entry["rate"] = round(entry["passed"] / entry["measured"], 4) if entry["measured"] else None
    return measured


def load_tables() -> dict[str, SourceTable]:
    """The knowledge-base tables the §10 questions are answered from."""
    tables: dict[str, SourceTable] = {}
    for name in (SPEC_ALLOCATION, SPEC_INCIDENTS, "Employee_Directory.xlsx"):
        try:
            table = SourceTable(find_source(name))
        except FileNotFoundError:
            continue
        tables[table.name] = table
    return tables


TABLES = load_tables()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--compare-with", type=Path, help="An earlier report to diff against.")
    parser.add_argument("--out", type=Path, default=None, help="Where to write the JSON report.")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument(
        "--from-recorded",
        type=Path,
        help="Score a captured probe log instead of running the pipeline, to rebuild a pre-change baseline.",
    )
    args = parser.parse_args()

    alloc_table, incidents_table = TABLES[SPEC_ALLOCATION], TABLES[SPEC_INCIDENTS]
    cases = build_cases(alloc_table, incidents_table)
    started = time.perf_counter()

    if args.from_recorded:
        items, unmatched = recorded_items(args.from_recorded, cases)
        metrics = score_recorded(items)
        provenance = {
            "mode": "recorded",
            "log": str(args.from_recorded),
            "note": (
                "Scored from output captured before the reliability fixes; the pipeline itself was not "
                "re-run. Metrics a captured log does not carry are absent rather than assumed."
            ),
            "unmatched_questions": unmatched,
        }
        results = items
    else:
        entity_grounding.clear_relational_store_cache()
        service = HybridSearchService(BM25CorpusCache())
        runs = [run_case(service, case, repeats=args.repeats) for case in cases]
        metrics = score(runs)
        provenance = {"mode": "live", "repeats": args.repeats}
        results = runs

    elapsed = round(time.perf_counter() - started, 2)
    report = {
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "workspace": WORKSPACE,
        "cases": len(cases),
        "scored": len(results),
        "expected_from": [alloc_table.name, incidents_table.name],
        "elapsed_seconds": elapsed,
        "provenance": provenance,
        "metrics": metrics,
        "results": results,
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = args.out or RESULTS_DIR / f"reliability_{report['generated'].replace(':', '').replace('-', '')}.json"
    out.write_text(json.dumps(report, indent=1, default=str), encoding="utf-8")

    print(f"{len(cases)} cases, expectations read from {alloc_table.name} and {incidents_table.name}")
    if provenance["mode"] == "recorded":
        print(f"scored {len(results)} recorded answers from {args.from_recorded.name}"
              + (f"; {len(unmatched)} question(s) not in the case set" if unmatched else ""))
    print(f"\n{'metric':38} {'pass/measured':>16} {'rate':>8}")
    for metric, entry in sorted(metrics.items()):
        if entry.get("measured"):
            print(f"{metric:38} {entry['passed']:>7}/{entry['measured']:<8} {entry['rate']:>8.2%}")
        else:
            stats = " ".join(f"{key}={value}" for key, value in entry.items())
            print(f"{metric:38} {stats:>32}")
    print(f"\n{elapsed}s -> {out.name}")

    if args.compare_with:
        previous = json.loads(args.compare_with.read_text(encoding="utf-8"))
        print(f"\nbaseline {args.compare_with.name} ({previous['generated']}, {previous['provenance']['mode']})")
        print(f"{'metric':38} {'before':>10} {'after':>10} {'delta':>10}")
        for metric, entry in sorted(metrics.items()):
            old = previous["metrics"].get(metric)
            if not isinstance(old, dict) or old.get("rate") is None or entry.get("rate") is None:
                continue
            delta = entry["rate"] - old["rate"]
            flag = "  +" if delta > 0 else ("  -" if delta < 0 else "   =")
            print(f"{metric:38} {old['rate']:>10.2%} {entry['rate']:>10.2%} {delta:>+9.2%}{flag}")
        absent = sorted(set(previous["metrics"]) - set(metrics) - {"latency_ms", "error_rate"})
        if absent:
            print("\nnot comparable: " + ", ".join(absent))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
