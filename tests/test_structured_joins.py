"""SPRINT 6.5-C — generic structured-data joins.

Synthetic tests for the generic join engine. Table column names, key values,
and filenames are neutral synthetic data; the engine itself hardcodes nothing.
"""

import pytest

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.entity_grounding import EntityGrounding, render_grounding_table, validate_answer
from backend.services.structured_joins import (
    discover_join_keys,
    join_table,
    render_join_block,
    render_join_table,
)


class _FakeReranker:
    def predict(self, pairs):
        return [len(document) for _, document in pairs]


def _table(sid, filename, title, headers, rows):
    """Build a RelationalStore-shaped table; value keys are normalized headers."""
    return {
        "filename": filename,
        "sheet": "Sheet1",
        "title": title,
        "headers": headers,
        "rows": [
            {
                "row": row,
                "id": chunk_id,
                "record": {
                    "id": chunk_id,
                    "filename": filename,
                    "path": filename,
                    "metadata": {"headers": headers, "structured_id": sid},
                },
                "values": values,
            }
            for chunk_id, row, values in rows
        ],
    }


# ── 1. successful join ──────────────────────────────────────────────────────

def test_successful_join_on_shared_key():
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["record_id", "project_role"],
            [("a1", 2, {"recordid": "R1", "projectrole": "Engineer"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["record_id", "department"],
            [("b1", 2, {"recordid": "R1", "department": "Engineering"})],
        ),
    }

    assert discover_join_keys(tables) == {"recordid": {"A", "B"}}
    result = join_table(tables, "A")

    assert len(result.records) == 1
    record = result.records[0]
    assert record.keys == ["recordid"]
    assert record.base.value_for("project_role") == "Engineer"
    assert len(record.related) == 1
    assert record.related[0].value_for("department") == "Engineering"


# ── 2. multiple matching records ────────────────────────────────────────────

def test_preserves_all_matching_related_records():
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["record_id", "project_role"],
            [("a1", 2, {"recordid": "R1", "projectrole": "Engineer"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["record_id", "department"],
            [
                ("b1", 2, {"recordid": "R1", "department": "Engineering"}),
                ("b2", 3, {"recordid": "R1", "department": "Research"}),
            ],
        ),
    }

    result = join_table(tables, "A")

    record = result.records[0]
    assert len(record.related) == 2
    assert {r.value_for("department") for r in record.related} == {
        "Engineering",
        "Research",
    }
    block = render_join_block(result)
    assert "department: Engineering (from directory.csv)" in block
    assert "department: Research (from directory.csv)" in block


# ── 3. missing related record ───────────────────────────────────────────────

def test_missing_related_record_remains_unknown():
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["record_id", "project_role"],
            [
                ("a1", 2, {"recordid": "R1", "projectrole": "Engineer"}),
                ("a2", 3, {"recordid": "R9", "projectrole": "Analyst"}),
            ],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["record_id", "department"],
            [("b1", 2, {"recordid": "R1", "department": "Engineering"})],
        ),
    }

    result = join_table(tables, "A")

    matched, missing = result.records
    assert matched.related
    assert missing.related == []
    assert not missing.has_matches
    assert missing.base.value_for("department") == ""
    block = render_join_block(result)
    assert "no matching related record; related fields are unknown" in block


# ── 4. role vs department separation ────────────────────────────────────────

def test_project_role_and_department_stay_separate():
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["record_id", "project_role"],
            [("a1", 2, {"recordid": "R1", "projectrole": "Engineer"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["record_id", "department"],
            [("b1", 2, {"recordid": "R1", "department": "Engineering"})],
        ),
    }

    result = join_table(tables, "A")
    record = result.records[0]

    assert record.base.value_for("project_role") == "Engineer"
    assert record.base.value_for("department") == ""
    assert record.related[0].value_for("department") == "Engineering"
    assert record.related[0].value_for("project_role") == ""

    block = render_join_block(result)
    assert "project_role: Engineer" in block
    assert "department: Engineering (from directory.csv)" in block


# ── 5. duplicate prevention ─────────────────────────────────────────────────

def test_duplicate_prevention_across_multiple_shared_keys():
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["record_id", "team_id", "project_role"],
            [("a1", 2, {"recordid": "R1", "teamid": "TeamA", "projectrole": "Engineer"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["record_id", "team_id", "department"],
            [("b1", 2, {"recordid": "R1", "teamid": "TeamA", "department": "Engineering"})],
        ),
    }

    result = join_table(tables, "A")

    assert len(result.records) == 1
    record = result.records[0]
    assert sorted(record.keys) == ["recordid", "teamid"]
    assert len(record.related) == 1
    assert record.related[0].chunk_id == "b1"


# ── 6. metadata / citation preservation ─────────────────────────────────────

def test_related_record_keeps_its_own_source_identity():
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["record_id", "project_role"],
            [("a1", 2, {"recordid": "R1", "projectrole": "Engineer"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["record_id", "department"],
            [("b1", 2, {"recordid": "R1", "department": "Engineering"})],
        ),
    }

    result = join_table(tables, "A")
    record = result.records[0]
    related = record.related[0]

    assert related.filename == "directory.csv"
    assert related.source_name == "directory.csv"
    assert related.chunk_id == "b1"
    assert related.row == 2
    assert related.sid == "B"
    assert record.sources == ["assignments.csv", "directory.csv"]
    assert result.all_sources() == ["assignments.csv", "directory.csv"]


def test_join_is_noop_when_tables_share_no_column():
    tables = {
        "A": _table("A", "a.csv", "Alpha", ["name"], [("a1", 2, {"name": "x"})]),
        "B": _table("B", "b.csv", "Beta", ["status"], [("b1", 2, {"status": "on"})]),
    }
    assert discover_join_keys(tables) == {}
    result = join_table(tables, "A")
    assert result.keys == []
    assert all(record.related == [] for record in result.records)


# ── Integration through the retrieval pipeline ──────────────────────────────

def _schema_chunk(chunk_id, title, headers, filename, sid):
    return {
        "id": chunk_id,
        "text": f"{title}\nColumns\n" + "\n".join(headers),
        "filename": filename,
        "path": filename,
        "metadata": {
            "doc_type": "table_schema",
            "structured_id": sid,
            "headers": headers,
            "document_title": title,
            "sheet": "Sheet1",
        },
    }


def _row_chunk(chunk_id, text, headers, filename, sid, row, title=None):
    if title is None:
        title = "Assignments" if sid == "sid-a" and "assignments" in filename else (
            "Directory" if sid == "sid-b" and "directory" in filename else filename.split(".")[0].capitalize()
        )
    return {
        "id": chunk_id,
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": {
            "doc_type": "table_row",
            "structured_id": sid,
            "headers": headers,
            "document_title": title,
            "sheet": "Sheet1",
            "row": row,
        },
    }


def _assignments_and_directory_corpus(with_second_related=False):
    a_headers = ["record_id", "project_role"]
    b_headers = ["record_id", "department"]
    chunks = [
        _schema_chunk("a-schema", "Assignments", a_headers, "assignments.csv", "sid-a"),
        _row_chunk(
            "a1",
            "This record comes from the Assignments.\nrecord_id: R1\nproject_role: Engineer\nSheet: Sheet1",
            a_headers, "assignments.csv", "sid-a", row=2,
        ),
        _row_chunk(
            "a2",
            "This record comes from the Assignments.\nrecord_id: R9\nproject_role: Analyst\nSheet: Sheet1",
            a_headers, "assignments.csv", "sid-a", row=3,
        ),
        _schema_chunk("b-schema", "Directory", b_headers, "directory.csv", "sid-b"),
        _row_chunk(
            "b1",
            "This record comes from the Directory.\nrecord_id: R1\ndepartment: Engineering\nSheet: Sheet1",
            b_headers, "directory.csv", "sid-b", row=2,
        ),
    ]
    if with_second_related:
        chunks.append(
            _row_chunk(
                "b2",
                "This record comes from the Directory.\nrecord_id: R1\ndepartment: Research\nSheet: Sheet1",
                b_headers, "directory.csv", "sid-b", row=3,
            )
        )
    return chunks


def _service(tmp_path, chunks):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", chunks)
    return service


def test_retrieve_joins_related_source_and_preserves_citations(tmp_path):
    """A structured query emits joined related records and both sources are cited."""
    service = _service(tmp_path, _assignments_and_directory_corpus())

    result = service.retrieve("list all assignments", use_semantic=False)

    join_notes = [c for c in result.chunks if c.metadata.get("doc_type") == "table_join"]
    assert join_notes
    assert "department: Engineering (from directory.csv)" in join_notes[0].text
    assert "record_id: R1" in join_notes[0].text

    related_rows = [
        c for c in result.chunks
        if c.metadata.get("doc_type") == "table_row" and c.metadata.get("join_of") == "sid-a"
    ]
    assert [c.id for c in related_rows] == ["b1"]

    assert {"assignments.csv", "directory.csv"} <= set(result.citations)


def test_retrieve_marks_missing_related_record_as_unknown(tmp_path):
    service = _service(tmp_path, _assignments_and_directory_corpus())

    result = service.retrieve("list all assignments", use_semantic=False)

    join_notes = [c for c in result.chunks if c.metadata.get("doc_type") == "table_join"]
    assert join_notes
    assert "record_id: R9" in join_notes[0].text
    assert "no matching related record" in join_notes[0].text


def test_retrieve_preserves_multiple_matching_related_records(tmp_path):
    service = _service(tmp_path, _assignments_and_directory_corpus(with_second_related=True))

    result = service.retrieve("list all assignments", use_semantic=False)

    join_notes = [c for c in result.chunks if c.metadata.get("doc_type") == "table_join"]
    assert join_notes
    assert "department: Engineering (from directory.csv)" in join_notes[0].text
    assert "department: Research (from directory.csv)" in join_notes[0].text
    related_rows = [
        c for c in result.chunks
        if c.metadata.get("doc_type") == "table_row" and c.metadata.get("join_of") == "sid-a"
    ]
    assert {c.id for c in related_rows} == {"b1", "b2"}
    assert "directory.csv" in result.citations


def test_retrieve_keeps_role_and_department_distinct(tmp_path):
    service = _service(tmp_path, _assignments_and_directory_corpus())

    result = service.retrieve("list all assignments", use_semantic=False)

    join_notes = [c for c in result.chunks if c.metadata.get("doc_type") == "table_join"]
    assert join_notes
    assert "project_role: Engineer" in join_notes[0].text
    assert "department: Engineering (from directory.csv)" in join_notes[0].text


def test_single_table_corpus_is_untouched_by_joins(tmp_path):
    """No shared columns → the join pass adds nothing."""
    service = _service(tmp_path, _assignments_and_directory_corpus()[:4])
    result = service.retrieve("list all assignments", use_semantic=False)
    assert not any(c.metadata.get("doc_type") == "table_join" for c in result.chunks)


# ── Regression tests for complete retrieval, exact joins & formatting ──────────

def test_complete_structured_set_retrieval_without_top_k_truncation(tmp_path):
    """Structured list queries must retrieve the complete record set regardless of top-k."""
    headers = ["item_id", "status", "category"]
    chunks = [
        _schema_chunk("items-schema", "Items", headers, "items.csv", "sid-items")
    ]
    # Create 25 rows (exceeding standard top-k = 8 and context_max_chunks = 10)
    for i in range(1, 26):
        chunks.append(
            _row_chunk(
                f"item-{i}",
                f"This record comes from the Items.\nitem_id: ITM{i:03d}\nstatus: Active\ncategory: CatA\nSheet: Sheet1",
                headers,
                "items.csv",
                "sid-items",
                row=i + 1,
            )
        )
    service = _service(tmp_path, chunks)

    result = service.retrieve("list all items", use_semantic=False)

    row_chunks = [c for c in result.chunks if c.metadata.get("doc_type") == "table_row"]
    assert len(row_chunks) == 25
    assert all(c.metadata.get("requirement") == "structured" for c in row_chunks)
    assert "items.csv" in result.citations


def test_exact_id_based_joins_and_deduplication(tmp_path):
    """Related sources join strictly on shared key with deduplication by stable ID."""
    table_a_headers = ["entity_id", "primary_role"]
    table_b_headers = ["entity_id", "unit_name"]
    chunks = [
        _schema_chunk("a-schema", "Allocations", table_a_headers, "alloc.csv", "sid-a"),
        _row_chunk(
            "a1",
            "This record comes from the Allocations.\nentity_id: E101\nprimary_role: Lead\nSheet: Sheet1",
            table_a_headers, "alloc.csv", "sid-a", row=2, title="Allocations",
        ),
        _row_chunk(
            "a2",
            "This record comes from the Allocations.\nentity_id: E102\nprimary_role: Member\nSheet: Sheet1",
            table_a_headers, "alloc.csv", "sid-a", row=3, title="Allocations",
        ),
        _schema_chunk("b-schema", "Units", table_b_headers, "units.csv", "sid-b"),
        _row_chunk(
            "b1",
            "This record comes from the Units.\nentity_id: E101\nunit_name: AlphaUnit\nSheet: Sheet1",
            table_b_headers, "units.csv", "sid-b", row=2, title="Units",
        ),
    ]
    service = _service(tmp_path, chunks)

    result = service.retrieve("list all allocations", use_semantic=False)

    join_notes = [c for c in result.chunks if c.metadata.get("doc_type") == "table_join"]
    assert join_notes
    text = join_notes[0].text
    # Exact join on E101
    assert "entity_id: E101" in text
    assert "primary_role: Lead" in text
    assert "unit_name: AlphaUnit (from units.csv)" in text
    # Missing related record for E102 explicitly unknown
    assert "entity_id: E102" in text
    assert "no matching related record; related fields are unknown" in text
    # Both sources independently cited
    assert "alloc.csv" in result.citations
    assert "units.csv" in result.citations


def test_missing_data_never_invented_or_guessed():
    """Unmatched join records never guess or invent field values."""
    tables = {
        "A": _table(
            "A", "t1.csv", "T1",
            ["code", "attr1"],
            [("row1", 2, {"code": "C100", "attr1": "Val1"})],
        ),
        "B": _table(
            "B", "t2.csv", "T2",
            ["code", "attr2"],
            [("row2", 2, {"code": "C999", "attr2": "Val2"})],
        ),
    }
    result = join_table(tables, "A")
    assert len(result.records) == 1
    record = result.records[0]
    assert record.base.value_for("code") == "C100"
    assert record.related == []
    assert not record.has_matches
    block = render_join_block(result)
    assert "no matching related record; related fields are unknown" in block
    assert "Val2" not in block


def test_normal_non_structured_top_k_retrieval_remains_unchanged(tmp_path):
    """Normal unstructured questions keep standard semantic/hybrid top-k behavior."""
    corpus = [
        {"id": f"doc-{i}", "text": f"Policy document section {i} covering operational guidelines.", "filename": f"policy{i}.txt", "path": f"policy{i}.txt", "metadata": {}}
        for i in range(1, 20)
    ]
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", corpus)

    result = service.retrieve("operational guidelines overview", use_semantic=False)

    # Standard top-k budget applies without full table expansion
    assert len(result.chunks) <= settings.context_max_chunks
    assert not any(c.metadata.get("doc_type") in ("table_row", "table_join") for c in result.chunks)


def test_validation_flags_foreign_ids_and_missing_members():
    """validate_answer flags foreign/hallucinated IDs and omitted verified records."""
    grounding = EntityGrounding(
        applied=True,
        resolved=True,
        retrieval=None,
        allowed_emp_ids=frozenset({"emp001", "emp002"}),
        verified_members=[
            {"values": {"employeeid": "EMP001", "projectrole": "DevOps Engineer"}, "employee_name": "Dev One"},
            {"values": {"employeeid": "EMP002", "projectrole": "QA Lead"}, "employee_name": "Dev Two"},
        ],
        entity={"kind": "project"},
    )
    # Answer has foreign EMP999 and misses EMP002
    answer = "- EMP001, DevOps Engineer, IT Infrastructure\n- EMP999, Fake Role, Unknown Dept"
    violations = validate_answer(grounding, answer)
    types = [v["type"] for v in violations]
    assert "employee" in types  # foreign ID EMP999
    assert "employee_omitted" in types  # missing EMP002


def test_validation_flags_duplicate_employee_records():
    """validate_answer catches duplicate employee records in the final answer."""
    grounding = EntityGrounding(
        applied=True,
        resolved=True,
        retrieval=None,
        allowed_emp_ids=frozenset({"emp001"}),
        verified_members=[
            {"values": {"employeeid": "EMP001", "projectrole": "DevOps Engineer"}, "employee_name": "Dev One"},
        ],
        entity={"kind": "project"},
    )
    answer = "- EMP001, DevOps Engineer, IT Infrastructure\n- EMP001, DevOps Engineer, IT Infrastructure"
    violations = validate_answer(grounding, answer)
    assert any(v["type"] == "duplicate_employee" for v in violations)


def test_validation_passes_when_all_records_grounded_and_separated():
    """validate_answer succeeds when all members are present with correct separate fields."""
    grounding = EntityGrounding(
        applied=True,
        resolved=True,
        retrieval=None,
        allowed_emp_ids=frozenset({"emp022", "emp023"}),
        verified_members=[
            {"values": {"employeeid": "EMP022", "projectrole": "DevOps Engineer"}, "employee_name": "-"},
            {"values": {"employeeid": "EMP023", "projectrole": "Security Analyst"}, "employee_name": "-"},
        ],
        entity={"kind": "project"},
        supported_floors=frozenset({"2"}),
    )
    answer = (
        "- EMP022, DevOps Engineer, IT Infrastructure, Floor 2\n"
        "- EMP023, Security Analyst, Cybersecurity, unknown"
    )
    violations = validate_answer(grounding, answer)
    assert violations == []


# ── SPRINT 6.5-A: Employee Name Join Synthetic Tests ─────────────────────────

def test_sprint_6_5_a_id_to_name_join(tmp_path):
    """1. ID-to-name join: Exact join between allocation and directory maps Employee ID to Name."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "alloc.csv", "sid-alloc"),
        _row_chunk(
            "a1",
            "This record comes from the Project Allocations.\nemployee_id: E701\nproject_role: AI Lead\nproject_name: Horizon\nproject_id: P700\nSheet: Sheet1",
            alloc_headers, "alloc.csv", "sid-alloc", row=2, title="Project Allocations",
        ),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers, "directory.csv", "sid-dir"),
        _row_chunk(
            "d1",
            "This record comes from the Employee Directory.\nemployee_id: E701\nemployee_name: Alice Smith\ndepartment: Engineering\nSheet: Sheet1",
            dir_headers, "directory.csv", "sid-dir", row=2, title="Employee Directory",
        ),
    ]
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Horizon?", use_semantic=False)

    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" in result.context
    assert "E701" in result.context
    assert "Alice Smith" in result.context
    assert "AI Lead" in result.context


def test_sprint_6_5_a_all_project_members_returned(tmp_path):
    """2. All project members returned: Complete set of allocation rows is preserved without truncation."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "alloc.csv", "sid-alloc"),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers, "directory.csv", "sid-dir"),
    ]
    for i in range(1, 15):
        chunks.append(
            _row_chunk(
                f"a{i}",
                f"This record comes from the Project Allocations.\nemployee_id: E8{i:02d}\nproject_role: Role{i}\nproject_name: Cosmos\nproject_id: P800\nSheet: Sheet1",
                alloc_headers, "alloc.csv", "sid-alloc", row=i + 1, title="Project Allocations",
            )
        )
        chunks.append(
            _row_chunk(
                f"d{i}",
                f"This record comes from the Employee Directory.\nemployee_id: E8{i:02d}\nemployee_name: Name{i}\ndepartment: Dept{i}\nSheet: Sheet1",
                dir_headers, "directory.csv", "sid-dir", row=i + 1, title="Employee Directory",
            )
        )
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Cosmos?", use_semantic=False)

    assert "MEMBER_COUNT: 14" in result.context
    for i in range(1, 15):
        assert f"E8{i:02d}" in result.context
        assert f"Name{i}" in result.context
        assert f"Role{i}" in result.context


def test_sprint_6_5_a_missing_directory_record_unknown(tmp_path):
    """3. Missing directory record → unknown: If an employee has no directory record, Name is unknown."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "alloc.csv", "sid-alloc"),
        _row_chunk(
            "a1",
            "This record comes from the Project Allocations.\nemployee_id: E999\nproject_role: Specialist\nproject_name: Nebula\nproject_id: P900\nSheet: Sheet1",
            alloc_headers, "alloc.csv", "sid-alloc", row=2, title="Project Allocations",
        ),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers, "directory.csv", "sid-dir"),
    ]
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Nebula?", use_semantic=False)

    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" in result.context
    assert "E999" in result.context
    assert "Specialist" in result.context
    assert "E999, unknown, Specialist" in result.context or "- E999 | - | Specialist" in result.context


def test_sprint_6_5_a_role_and_name_not_mixed(tmp_path):
    """4. Role/name not mixed: Project role and employee name remain distinct separate fields."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "alloc.csv", "sid-alloc"),
        _row_chunk(
            "a1",
            "This record comes from the Project Allocations.\nemployee_id: E702\nproject_role: Chief Architect\nproject_name: Pulse\nproject_id: P702\nSheet: Sheet1",
            alloc_headers, "alloc.csv", "sid-alloc", row=2, title="Project Allocations",
        ),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers, "directory.csv", "sid-dir"),
        _row_chunk(
            "d1",
            "This record comes from the Employee Directory.\nemployee_id: E702\nemployee_name: Bob Builder\ndepartment: Platform\nSheet: Sheet1",
            dir_headers, "directory.csv", "sid-dir", row=2, title="Employee Directory",
        ),
    ]
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Pulse?", use_semantic=False)

    # Name and role stay distinct in the authoritative block
    assert "Chief Architect" in result.context
    assert "Bob Builder" in result.context
    assert "- E702 | Bob Builder | Chief Architect" in result.context or "E702, Bob Builder, Chief Architect" in result.context


def test_sprint_6_5_a_duplicate_ids_deduplicated(tmp_path):
    """5. Duplicate IDs deduplicated: Multiple identical allocation rows for an ID are collapsed to one."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "alloc.csv", "sid-alloc"),
        _row_chunk(
            "a1",
            "This record comes from the Project Allocations.\nemployee_id: E703\nproject_role: Lead\nproject_name: Aurora\nproject_id: P703\nSheet: Sheet1",
            alloc_headers, "alloc.csv", "sid-alloc", row=2, title="Project Allocations",
        ),
        _row_chunk(
            "a1_dup",
            "This record comes from the Project Allocations.\nemployee_id: E703\nproject_role: Lead\nproject_name: Aurora\nproject_id: P703\nSheet: Sheet1",
            alloc_headers, "alloc.csv", "sid-alloc", row=3, title="Project Allocations",
        ),
    ]
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Aurora?", use_semantic=False)

    assert "MEMBER_COUNT: 1" in result.context


def test_sprint_6_5_a_source_and_citation_preservation(tmp_path):
    """6. Source/citation preservation: Both allocation and directory sources appear in citations."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "alloc.csv", "sid-alloc"),
        _row_chunk(
            "a1",
            "This record comes from the Project Allocations.\nemployee_id: E704\nproject_role: Lead\nproject_name: Zenith\nproject_id: P704\nSheet: Sheet1",
            alloc_headers, "alloc.csv", "sid-alloc", row=2, title="Project Allocations",
        ),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers, "directory.csv", "sid-dir"),
        _row_chunk(
            "d1",
            "This record comes from the Employee Directory.\nemployee_id: E704\nemployee_name: Carol Danvers\ndepartment: Security\nSheet: Sheet1",
            dir_headers, "directory.csv", "sid-dir", row=2, title="Employee Directory",
        ),
    ]
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Zenith?", use_semantic=False)

    assert "alloc.csv" in result.citations
    assert "directory.csv" in result.citations


def test_sprint_6_5_a_normal_non_structured_queries_unchanged(tmp_path):
    """7. Normal non-structured queries unchanged: Semantic top-k questions do not inject entity grounding."""
    corpus = [
        {"id": f"doc-{i}", "text": f"Technical whitepaper section {i} describing architecture.", "filename": f"whitepaper{i}.txt", "path": f"whitepaper{i}.txt", "metadata": {}}
        for i in range(1, 15)
    ]
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", corpus)

    result = service.retrieve("architecture overview and technical whitepaper", use_semantic=False)

    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" not in result.context
    assert len(result.chunks) <= settings.context_max_chunks


# ── SPRINT 6.5-B: Cross-Table Answer Table Format Synthetic Tests ───────────

def test_sprint_6_5_b_cross_table_result_renders_as_table():
    """1. Cross-table result renders as a table: Verified joined records render as a Markdown table."""
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["employee_id", "project_role"],
            [("a1", 2, {"employeeid": "EMP021", "projectrole": "Cloud Architect"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["employee_id", "employee_name", "department"],
            [("b1", 2, {"employeeid": "EMP021", "employeename": "Alice", "department": "Cloud Engineering"})],
        ),
    }
    result = join_table(tables, "A")
    table_str = render_join_table(result, title="Project Orion Team")

    assert "| Employee ID | Project Role | Employee Name | Department |" in table_str
    assert "|---|---|---|---|" in table_str
    assert "| EMP021 | Cloud Architect | Alice | Cloud Engineering |" in table_str


def test_sprint_6_5_b_heading_appears_before_table():
    """2. Heading appears before the table: Concise heading precedes the Markdown table."""
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["employee_id", "project_role"],
            [("a1", 2, {"employeeid": "EMP022", "projectrole": "DevOps Engineer"})],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["employee_id", "department"],
            [("b1", 2, {"employeeid": "EMP022", "department": "Cloud Engineering"})],
        ),
    }
    result = join_table(tables, "A")
    table_str = render_join_table(result, title="Project Orion Team")

    lines = [line.strip() for line in table_str.strip().splitlines() if line.strip()]
    assert lines[0] == "### Project Orion Team"
    assert lines[1].startswith("| ")
    assert lines[2].startswith("|---")


def test_sprint_6_5_b_all_joined_records_included():
    """3. All joined records are included: Every matching record appears with one record per row."""
    rows_a = [
        (f"a{i}", i + 1, {"employeeid": f"EMP{i:03d}", "projectrole": f"Role{i}"})
        for i in range(1, 6)
    ]
    rows_b = [
        (f"b{i}", i + 1, {"employeeid": f"EMP{i:03d}", "department": f"Dept{i}"})
        for i in range(1, 6)
    ]
    tables = {
        "A": _table("A", "assignments.csv", "Assignments", ["employee_id", "project_role"], rows_a),
        "B": _table("B", "directory.csv", "Directory", ["employee_id", "department"], rows_b),
    }
    result = join_table(tables, "A")
    table_str = render_join_table(result, title="Team Roster")

    data_lines = [line for line in table_str.splitlines() if line.startswith("| EMP")]
    assert len(data_lines) == 5
    for i in range(1, 6):
        assert f"EMP{i:03d}" in table_str
        assert f"Role{i}" in table_str
        assert f"Dept{i}" in table_str


def test_sprint_6_5_b_missing_joined_fields_show_unknown():
    """4. Missing joined fields show unknown: Unmatched related fields render explicitly as unknown."""
    tables = {
        "A": _table(
            "A", "assignments.csv", "Assignments",
            ["employee_id", "project_role"],
            [
                ("a1", 2, {"employeeid": "EMP101", "projectrole": "Tech Lead"}),
                ("a2", 3, {"employeeid": "EMP102", "projectrole": "Tester"}),
            ],
        ),
        "B": _table(
            "B", "directory.csv", "Directory",
            ["employee_id", "department"],
            [("b1", 2, {"employeeid": "EMP101", "department": "Engineering"})],
        ),
    }
    result = join_table(tables, "A")
    table_str = render_join_table(result, title="Team Summary")

    # EMP101 has department Engineering
    assert "| EMP101 | Tech Lead | Engineering |" in table_str
    # EMP102 has missing department -> unknown
    assert "| EMP102 | Tester | unknown |" in table_str


def test_sprint_6_5_b_no_guessed_values():
    """5. No guessed values: Never infer or borrow values from other records."""
    tables = {
        "A": _table(
            "A", "alloc.csv", "Allocations",
            ["member_id", "assignment"],
            [("a1", 2, {"memberid": "M901", "assignment": "Core Dev"})],
        ),
        "B": _table(
            "B", "info.csv", "Info",
            ["member_id", "location_zone"],
            [("b1", 2, {"memberid": "M902", "locationzone": "Building 5"})],
        ),
    }
    result = join_table(tables, "A")
    table_str = render_join_table(result, title="Allocations")

    assert "M901" in table_str
    assert "Core Dev" in table_str
    assert "Building 5" not in table_str
    assert "| M901 | Core Dev | unknown |" in table_str


def test_sprint_6_5_b_dynamic_schemas_columns():
    """6. Dynamic schemas/columns: Column headers are dynamically derived from source schemas."""
    tables = {
        "A": _table(
            "A", "hardware.csv", "Hardware",
            ["device_uuid", "firmware_rev", "zone_tag"],
            [("h1", 2, {"deviceuuid": "DEV-001", "firmwarerev": "v2.1", "zonetag": "Zone-A"})],
        ),
        "B": _table(
            "B", "network.csv", "Network",
            ["device_uuid", "ip_subnet", "cluster_node"],
            [("n1", 2, {"deviceuuid": "DEV-001", "ipsubnet": "10.0.0.0/24", "clusternode": "Node-9"})],
        ),
    }
    result = join_table(tables, "A")
    table_str = render_join_table(result, title="Hardware Network Map")

    assert "### Hardware Network Map" in table_str
    assert "| Device Uuid | Firmware Rev | Zone Tag | Ip Subnet | Cluster Node |" in table_str
    assert "| DEV-001 | v2.1 | Zone-A | 10.0.0.0/24 | Node-9 |" in table_str


def test_sprint_6_5_b_source_citation_preservation(tmp_path):
    """7. Source/citation preservation: All participating structured sources are preserved in citations."""
    alloc_headers = ["employee_id", "project_role", "project_name", "project_id"]
    dir_headers = ["employee_id", "employee_name", "department"]
    chunks = [
        _schema_chunk("alloc-schema", "Project Allocations", alloc_headers, "allocations.csv", "sid-alloc"),
        _row_chunk(
            "a1",
            "This record comes from the Project Allocations.\nemployee_id: E601\nproject_role: Architect\nproject_name: Hyperion\nproject_id: P600\nSheet: Sheet1",
            alloc_headers, "allocations.csv", "sid-alloc", row=2, title="Project Allocations",
        ),
        _schema_chunk("dir-schema", "Employee Directory", dir_headers, "directory.csv", "sid-dir"),
        _row_chunk(
            "d1",
            "This record comes from the Employee Directory.\nemployee_id: E601\nemployee_name: Dana Scully\ndepartment: Field Ops\nSheet: Sheet1",
            dir_headers, "directory.csv", "sid-dir", row=2, title="Employee Directory",
        ),
    ]
    service = _service(tmp_path, chunks)
    result = service.retrieve("Who works on Project Hyperion?", use_semantic=False)

    assert "allocations.csv" in result.citations
    assert "directory.csv" in result.citations
    assert "AUTHORITATIVE TABLE" in result.context
    # Every participating source contributes its own columns; a column no record
    # in this corpus fills is left out rather than shown as a placeholder.
    assert "| Employee ID | Employee Name | Project Role | Department |" in result.context
    assert "| E601 | Dana Scully | Architect | Field Ops |" in result.context


def test_sprint_6_5_b_normal_non_structured_answers_remain_unchanged(tmp_path):
    """8. Normal non-structured answers remain unchanged: Non-structured queries do not output tables."""
    corpus = [
        {"id": f"doc-{i}", "text": f"Standard operational policy section {i}.", "filename": f"policy{i}.txt", "path": f"policy{i}.txt", "metadata": {}}
        for i in range(1, 10)
    ]
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: _FakeReranker()
    service.index_chunks("enterprise", corpus)

    result = service.retrieve("operational policy overview", use_semantic=False)

    assert "AUTHORITATIVE TABLE" not in result.context
    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" not in result.context
    assert not any(c.metadata.get("doc_type") in ("table_row", "table_join") for c in result.chunks)


def test_sprint_6_5_b_grounding_table_rendering():
    """Verify render_grounding_table renders the verified team table, marking unfilled fields."""
    grounding = EntityGrounding(
        applied=True,
        resolved=True,
        retrieval=None,
        allowed_emp_ids=frozenset({"emp021", "emp022"}),
        verified_members=[
            {"values": {"employeeid": "EMP021", "projectrole": "Cloud Architect", "department": "Cloud Engineering"}, "employee_name": "Alice Smith"},
            {"values": {"employeeid": "EMP022", "projectrole": "DevOps Engineer"}, "employee_name": "-"},
        ],
        entity={"kind": "project", "project_name": "Orion", "project_id": "PRJ001"},
        supported_floors=frozenset({"2"}),
        meta={"departments_with_location": ["Cloud Engineering"]},
    )
    table_str = render_grounding_table(grounding)

    assert "### Project Orion Team" in table_str
    assert "| Employee ID | Employee Name | Project Role | Department | Location |" in table_str
    assert "| EMP021 | Alice Smith | Cloud Architect | Cloud Engineering | Floor 2 |" in table_str
    # A field no indexed record states renders as a dash with the note under the
    # table explaining it, not as an "unknown" that reads like a recorded value.
    assert "| EMP022 | — | DevOps Engineer | — | — |" in table_str

    # Table format passes validate_answer
    violations = validate_answer(grounding, table_str)
    assert violations == []


# ── Relational-integrity regressions: incident fan-out ───────────────────────
#
# These reproduce the reported defect where a single incident (INC003,
# EMP013, PRJ001) was repeated across every project role in its project
# (Backend/Frontend/QA/API Engineer ...), each carrying a different reporting
# manager, because the join treated every shared column name — including the
# unrelated "Status" column and "Project ID" on its own — as an independent
# join key and unioned all of their matches.


def _incident_corpus():
    incident_headers = ["incident_id", "employee_id", "project_id", "status"]
    alloc_headers = [
        "employee_id", "project_id", "project_role", "reporting_manager", "status",
    ]
    dir_headers = ["employee_id", "employee_name", "department", "designation"]
    return {
        "INC": _table(
            "INC", "incident_log.csv", "Incidents", incident_headers,
            [("i3", 4, {"incidentid": "INC003", "employeeid": "EMP013",
                        "projectid": "PRJ001", "status": "Investigating"})],
        ),
        "ALLOC": _table(
            "ALLOC", "project_allocation.xlsx", "Allocations", alloc_headers,
            [
                ("a13", 14, {"employeeid": "EMP013", "projectid": "PRJ001",
                             "projectrole": "Backend Engineer",
                             "reportingmanager": "EMP011", "status": "Active"}),
                ("a14", 15, {"employeeid": "EMP014", "projectid": "PRJ001",
                             "projectrole": "Frontend Engineer",
                             "reportingmanager": "EMP011", "status": "Active"}),
                ("a16", 16, {"employeeid": "EMP016", "projectid": "PRJ001",
                             "projectrole": "QA Engineer",
                             "reportingmanager": "EMP011", "status": "Active"}),
                ("a99", 17, {"employeeid": "EMP013", "projectid": "PRJ001",
                             "projectrole": "Backend Engineer",
                             "reportingmanager": "EMP011", "status": "Investigating"}),
            ],
        ),
        "DIR": _table(
            "DIR", "employee_directory.xlsx", "Directory", dir_headers,
            [
                ("d13", 14, {"employeeid": "EMP013", "employeename": "Siddharth Kapoor",
                             "department": "Software Engineering",
                             "designation": "Software Engineer"}),
                ("d14", 15, {"employeeid": "EMP014", "employeename": "Other Person",
                             "department": "Software Engineering",
                             "designation": "Frontend Engineer"}),
            ],
        ),
    }


def test_incident_keeps_correct_employee_and_project_ids():
    """1. The incident base record retains its own Employee ID and Project ID."""
    result = join_table(_incident_corpus(), "INC")
    base = result.records[0].base
    assert base.value_for("incident_id") == "INC003"
    assert base.value_for("employee_id") == "EMP013"
    assert base.value_for("project_id") == "PRJ001"


def test_incident_does_not_fan_out_across_project_roles():
    """2. One incident never becomes many identities via its project's other roles."""
    result = join_table(_incident_corpus(), "INC")
    record = result.records[0]
    related_ids = {rel.chunk_id for rel in record.related}
    # Only EMP013's own allocation rows on PRJ001 and EMP013's directory record.
    assert related_ids == {"a13", "a99", "d13"}
    roles = {rel.value_for("project_role") for rel in record.related if rel.value_for("project_role")}
    assert roles == {"Backend Engineer"}
    managers = {rel.value_for("reporting_manager") for rel in record.related if rel.value_for("reporting_manager")}
    assert managers == {"EMP011"}
    block = render_join_block(result)
    # Foreign project members and their roles must never surface for INC003.
    for foreign in ("Frontend Engineer", "QA Engineer", "EMP014", "EMP016", "Other Person"):
        assert foreign not in block


def test_shared_status_column_is_not_a_join_key():
    """A coincidentally shared attribute column (Status) never drives a join."""
    tables = {
        "INC": _table("INC", "incident_log.csv", "Incidents", ["incident_id", "status"],
                      [("i1", 2, {"incidentid": "INC001", "status": "Active"})]),
        "ALLOC": _table("ALLOC", "project_allocation.xlsx", "Allocations", ["employee_id", "status"],
                        [("a1", 2, {"employeeid": "EMP001", "status": "Active"})]),
    }
    assert discover_join_keys(tables) == {}
    result = join_table(tables, "INC")
    assert result.keys == []
    assert result.records[0].related == []


def test_composite_join_requires_all_shared_identifiers():
    """A related row matches only when every shared identifier matches together."""
    tables = {
        "INC": _table("INC", "incident_log.csv", "Incidents",
                      ["incident_id", "employee_id", "project_id"],
                      [("i3", 2, {"incidentid": "INC003", "employeeid": "EMP013", "projectid": "PRJ001"})]),
        "ALLOC": _table("ALLOC", "project_allocation.xlsx", "Allocations",
                        ["employee_id", "project_id", "project_role"],
                        [
                            ("right", 2, {"employeeid": "EMP013", "projectid": "PRJ001", "projectrole": "Backend Engineer"}),
                            ("wrong_proj", 3, {"employeeid": "EMP013", "projectid": "PRJ002", "projectrole": "Contractor"}),
                            ("wrong_emp", 4, {"employeeid": "EMP999", "projectid": "PRJ001", "projectrole": "QA Engineer"}),
                        ]),
    }
    result = join_table(tables, "INC")
    assert {rel.chunk_id for rel in result.records[0].related} == {"right"}


def test_missing_identifier_is_not_matched_on_partial_key():
    """A base row missing one identifier is not joined on the remaining one."""
    tables = {
        "INC": _table("INC", "incident_log.csv", "Incidents",
                      ["incident_id", "employee_id", "project_id"],
                      [("i9", 2, {"incidentid": "INC009", "employeeid": "EMP013", "projectid": ""})]),
        "ALLOC": _table("ALLOC", "project_allocation.xlsx", "Allocations",
                        ["employee_id", "project_id", "project_role"],
                        [("a13", 2, {"employeeid": "EMP013", "projectid": "PRJ001", "projectrole": "Backend Engineer"})]),
    }
    result = join_table(tables, "INC")
    assert result.records[0].related == []
    assert "no matching related record" in render_join_block(result)


def test_multiple_legitimate_allocations_are_preserved():
    """Genuine multiple assignments for the same composite key are all kept."""
    tables = {
        "INC": _table("INC", "incident_log.csv", "Incidents",
                      ["incident_id", "employee_id", "project_id"],
                      [("i5", 2, {"incidentid": "INC005", "employeeid": "EMP048", "projectid": "PRJ002"})]),
        "ALLOC": _table("ALLOC", "project_allocation.xlsx", "Allocations",
                        ["employee_id", "project_id", "project_role"],
                        [
                            ("a", 2, {"employeeid": "EMP048", "projectid": "PRJ002", "projectrole": "System Administrator"}),
                            ("b", 3, {"employeeid": "EMP048", "projectid": "PRJ002", "projectrole": "On-call Engineer"}),
                        ]),
    }
    result = join_table(tables, "INC")
    assert {rel.chunk_id for rel in result.records[0].related} == {"a", "b"}


def test_designation_and_project_role_stay_separate():
    """Employee designation (directory) is never conflated with project role."""
    result = join_table(_incident_corpus(), "INC")
    block = render_join_block(result)
    assert "designation: Software Engineer (from employee_directory.xlsx)" in block
    assert "project_role: Backend Engineer (from project_allocation.xlsx)" in block




