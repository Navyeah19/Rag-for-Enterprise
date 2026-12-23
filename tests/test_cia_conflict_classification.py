"""CIA evidence-validation tests: conflict classification and report consistency.

These pin the refinements requested for the business-readable report:

* statements about different workflow stages are complementary, not conflicts;
* genuinely different numeric entitlements stay genuine conflicts;
* identical conflicts collapse to one canonical record;
* every conflict keeps its document, page, section and exact claim;
* displayed graph counts equal the rendered nodes and edges;
* only genuine unresolved conflicts defer the final decision, and the decision
  and authority sections reference the same canonical conflict records.
"""

import re

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import (
    CONFLICT_CLASS_COMPATIBLE,
    CONFLICT_CLASS_COMPLEMENTARY,
    CONFLICT_CLASS_GENUINE,
    EvidenceConflict,
    RetrievedChunk,
    classify_statements,
    detect_conflicts,
)


def _chunk(
    chunk_id,
    text,
    *,
    filename="leave_policy.pdf",
    page=2,
    section=None,
    chunk_index=0,
):
    metadata = {
        "document_title": filename,
        "source_type": "document",
        "content_type": "document",
        "page": page,
        "section": section,
    }
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata=metadata,
        page=page,
        page_index=page - 1,
        chunk_id=chunk_index,
        chunk_index=chunk_index,
        section=section,
    )


def _annual_days(days, *, filename, page, section, chunk_id):
    return _chunk(
        chunk_id,
        f"Employees receive {days} days of annual leave per calendar year.",
        filename=filename,
        page=page,
        section=section,
    )


def _sick_days(days, *, filename, page, section, chunk_id):
    return _chunk(
        chunk_id,
        f"Employees receive {days} days of sick leave per calendar year.",
        filename=filename,
        page=page,
        section=section,
    )


# ── 1. Compatible workflow statements ───────────────────────────────────────


UPDATE_STAGE = "HR or the leave system updates the balance."
REVIEW_AND_UPDATE_STAGE = (
    "Reporting Manager reviews the request; HR / Leave System updates the "
    "leave balance."
)
APPROVE_OR_REJECT_STAGE = (
    "The reporting manager approves or rejects the request; HR or the leave "
    "system updates the balance."
)


def test_compatible_workflow_statements_are_not_conflicts():
    assert (
        classify_statements(UPDATE_STAGE, REVIEW_AND_UPDATE_STAGE)
        == CONFLICT_CLASS_COMPLEMENTARY
    )

    left = _chunk("workflow-update", UPDATE_STAGE, filename="workflow_a.md")
    right = _chunk(
        "workflow-review-update", REVIEW_AND_UPDATE_STAGE, filename="workflow_b.md"
    )
    assert detect_conflicts([left, right]) == []


def test_approve_or_reject_clause_is_not_scoped_to_the_update_stage():
    # "rejects" belongs to the manager's clause ("approves or rejects"); it
    # must not negate the following HR/leave-system stage. The two statements
    # describe complementary stages of the same workflow.
    assert (
        classify_statements(APPROVE_OR_REJECT_STAGE, REVIEW_AND_UPDATE_STAGE)
        == CONFLICT_CLASS_COMPLEMENTARY
    )

    left = _chunk(
        "workflow-approve-reject", APPROVE_OR_REJECT_STAGE, filename="workflow_c.md"
    )
    right = _chunk(
        "workflow-review-update", REVIEW_AND_UPDATE_STAGE, filename="workflow_b.md"
    )
    assert detect_conflicts([left, right]) == []


def test_unrelated_statements_are_compatible_not_conflicts():
    assert (
        classify_statements(
            "The policy covers annual leave.", "The policy covers sick leave."
        )
        == CONFLICT_CLASS_COMPATIBLE
    )


# ── 2. Complementary workflow stages ────────────────────────────────────────


def test_distinct_workflow_stages_are_complementary():
    submit = "The employee submits the leave request through the portal."
    approve = "The reporting manager approves the leave request."
    notify = "The HR system notifies the employee when the balance changes."

    assert classify_statements(submit, approve) == CONFLICT_CLASS_COMPLEMENTARY
    assert classify_statements(approve, notify) == CONFLICT_CLASS_COMPLEMENTARY


# ── 3. Genuine numerical entitlement conflicts ──────────────────────────────


def test_genuine_numeric_entitlement_conflict_is_kept():
    current = _annual_days(
        24,
        filename="leave_policy.pdf",
        page=2,
        section="Annual Leave",
        chunk_id="policy-current-p2",
    )
    proposed = _annual_days(
        30,
        filename="leave_policy_2026.pdf",
        page=9,
        section="Entitlement",
        chunk_id="policy-proposed-p9",
    )

    conflicts = detect_conflicts([current, proposed])

    assert len(conflicts) == 1
    conflict = conflicts[0]
    assert conflict.conflict_class == CONFLICT_CLASS_GENUINE
    # The detector's raw topic is keyword-based; the exact claims are kept on
    # each participant so the value disagreement stays traceable.
    assert {"annual", "days", "leave"} <= set(conflict.disagreement_terms)
    statements = {statement["source_file"]: statement for statement in conflict.statements}
    assert set(statements) == {"leave_policy.pdf", "leave_policy_2026.pdf"}
    assert "24 days" in statements["leave_policy.pdf"]["evidence"]
    assert "30 days" in statements["leave_policy_2026.pdf"]["evidence"]


# ── 4. Duplicate conflict detection ─────────────────────────────────────────


def test_identical_conflicts_collapse_to_one_canonical_record():
    left = _annual_days(
        24,
        filename="leave_policy.pdf",
        page=2,
        section="Annual Leave",
        chunk_id="dup-left",
    )
    right = _annual_days(
        30,
        filename="leave_policy_2026.pdf",
        page=9,
        section="Entitlement",
        chunk_id="dup-right",
    )
    topic = "annual leave entitlement mismatch: 24 days vs 30 days"
    first = EvidenceConflict.from_chunks(topic, [left, right])
    duplicate = EvidenceConflict.from_chunks(topic, [left, right])

    topics = cis._conflict_topics_with_evidence([first, duplicate])

    assert len(topics) == 1
    record = topics[0]
    assert record["duplicate_count"] == 2
    assert record["canonical_conflict_id"]
    assert record["canonical_conflict_id"] == (
        record["conflict_id"] or record["topic_key"]
    )


def test_distinct_entitlement_conflicts_are_not_merged():
    annual = EvidenceConflict.from_chunks(
        "annual leave entitlement mismatch: 24 days vs 30 days",
        [
            _annual_days(
                24,
                filename="leave_policy.pdf",
                page=2,
                section="Annual Leave",
                chunk_id="annual-left",
            ),
            _annual_days(
                30,
                filename="leave_policy_2026.pdf",
                page=9,
                section="Entitlement",
                chunk_id="annual-right",
            ),
        ],
        concept="annual_leave",
        attribute="entitlement",
    )
    sick = EvidenceConflict.from_chunks(
        "sick leave entitlement mismatch: 10 days vs 12 days",
        [
            _sick_days(
                10,
                filename="sick_policy.pdf",
                page=3,
                section="Sick Leave",
                chunk_id="sick-left",
            ),
            _sick_days(
                12,
                filename="sick_policy_2026.pdf",
                page=4,
                section="Sick Leave",
                chunk_id="sick-right",
            ),
        ],
        concept="sick_leave",
        attribute="entitlement",
    )

    topics = cis._conflict_topics_with_evidence([annual, sick])

    assert len(topics) == 2
    assert {record["topic_key"] for record in topics} == {
        "annual_leave:entitlement",
        "sick_leave:entitlement",
    }
    assert all(record["duplicate_count"] == 1 for record in topics)


# ── 5. Evidence traceability and readable labels ────────────────────────────


def test_conflict_records_keep_documents_pages_sections_and_exact_claims():
    left = _annual_days(
        24,
        filename="leave_policy.pdf",
        page=2,
        section="Annual Leave",
        chunk_id="trace-left",
    )
    right = _annual_days(
        30,
        filename="leave_policy_2026.pdf",
        page=9,
        section="Entitlement",
        chunk_id="trace-right",
    )

    topics = cis._conflict_topics_with_evidence(detect_conflicts([left, right]))

    assert len(topics) == 1
    record = topics[0]

    # The human-facing label is generated from the actual claim words, never
    # from the detector's raw keyword topic.
    assert record["label"]
    assert record["label"] != record["topic"]
    assert "system" not in record["label"].lower()
    claim_words = set(
        re.findall(
            r"[a-z]+",
            " ".join(statement["excerpt"] for statement in record["statements"]).lower(),
        )
    )
    assert set(re.findall(r"[a-z]+", record["label"].lower())) <= claim_words

    statements = record["statements"]
    assert {statement["page_number"] for statement in statements} == {2, 9}
    assert {statement["source_file"] for statement in statements} == {
        "leave_policy.pdf",
        "leave_policy_2026.pdf",
    }
    assert {statement["section"] for statement in statements} == {
        "Annual Leave",
        "Entitlement",
    }
    for statement in statements:
        assert statement["excerpt"]
        assert statement["citation"]["documentName"] == statement["source_file"]
        assert statement["citation"]["pageNumber"] == statement["page_number"]

    assert "24 days" in record["description"]
    assert "30 days" in record["description"]
    assert "leave_policy.pdf" in record["description"]
    assert "Page 2" in record["description"]
    assert "leave_policy_2026.pdf" in record["description"]
    assert "Page 9" in record["description"]


# ── 6. Graph count consistency ──────────────────────────────────────────────


def _impact(item, impact_type="system", status="confirmed", **overrides):
    impact = {
        "id": f"IMP-{item.replace(' ', '-').upper()}",
        "affected_item": item,
        "impact_type": impact_type,
        "status": status,
        "confidence": "high",
        "relationship_supported": status != "unresolved",
        "related_to": None,
        "citation": {
            "id": "chunk-annual-leave",
            "documentName": "leave_policy.pdf",
            "pageNumber": 2,
        },
        "evidence": f"Evidence names {item}.",
        "reason": f"Evidence links {item} to the change.",
        "chunk_id": "chunk-annual-leave",
    }
    impact.update(overrides)
    return impact


def test_graph_counts_equal_the_rendered_nodes_and_edges():
    supported = _impact("Leave policy", impact_type="policy")
    dependent = _impact(
        "Leave balance calculator",
        status="inferred",
        related_to="Leave policy",
        confidence="medium",
    )
    unresolved = _impact(
        "Payroll leave export",
        status="unresolved",
        relationship_supported=False,
        citation=None,
        evidence=None,
    )

    graph, _tree = cis._impact_visuals(
        "Change annual leave entitlement", [supported, dependent, unresolved]
    )

    assert graph["node_count"] == len(graph["nodes"])
    assert graph["edge_count"] == len(graph["edges"])
    assert graph["node_count"] == 5  # change + 3 impacts + 1 evidence source
    assert graph["edge_count"] == 4  # 2 impact edges + 2 evidence-support edges

    actual_kinds: dict[str, int] = {}
    for node in graph["nodes"]:
        actual_kinds[node["kind"]] = actual_kinds.get(node["kind"], 0) + 1
    assert graph["node_counts_by_kind"] == actual_kinds
    assert sum(graph["node_counts_by_kind"].values()) == graph["node_count"]

    actual_relationships: dict[str, int] = {}
    for edge in graph["edges"]:
        relationship = edge["relationship"]
        actual_relationships[relationship] = actual_relationships.get(relationship, 0) + 1
    assert graph["edge_counts_by_relationship"] == actual_relationships
    assert sum(graph["edge_counts_by_relationship"].values()) == graph["edge_count"]

    assert graph["impact_edge_count"] + graph["evidence_edge_count"] == graph["edge_count"]
    assert graph["evidence_edge_count"] == 2
    assert graph["verified_edge_count"] == 1  # verified impact edges exclude support links
    assert graph["edge_status_counts"] == {"confirmed": 1, "inferred": 1}
    assert sum(graph["edge_status_counts"].values()) == graph["impact_edge_count"]
    assert graph["verified_edge_count"] == graph["edge_status_counts"].get("confirmed", 0)
    assert "Counts are derived from the nodes and edges below" in graph["count_note"]


# ── 7. Final decision consistency ───────────────────────────────────────────


def test_final_decision_defers_on_the_same_canonical_genuine_conflicts():
    left = _annual_days(
        24,
        filename="leave_policy.pdf",
        page=2,
        section="Annual Leave",
        chunk_id="decision-left",
    )
    right = _annual_days(
        30,
        filename="leave_policy_2026.pdf",
        page=9,
        section="Entitlement",
        chunk_id="decision-right",
    )
    topics = cis._conflict_topics_with_evidence(detect_conflicts([left, right]))
    assert topics
    assert all(record["conflict_class"] == CONFLICT_CLASS_GENUINE for record in topics)

    impacts = [_impact("Employee leave balances", impact_type="policy")]
    risk = {"evidence_confidence": "LOW", "risk_factors": [], "vendor_context": {}}
    decision = cis._decision_assessment(
        impacts,
        topics,
        [],
        "conflict",
        risk=risk,
        scenario_text="Change annual leave entitlement",
    )

    assert decision["recommendation_code"] == "DEFER PENDING VALIDATION"
    assert decision["outcome"] == "conflicting_evidence"
    assert decision["recommendation"].startswith(
        "DEFER PENDING VALIDATION. The retrieved sources conflict"
    )

    reasoning = decision["authority_reasoning"]
    assert reasoning["conflict_count"] == len(topics)
    assert reasoning["unresolved_conflict_count"] == len(topics)
    assert reasoning["human_verification_required"] is True
    assert [entry["canonical_conflict_id"] for entry in reasoning["unresolved_topics"]] == [
        record["canonical_conflict_id"] for record in topics
    ]
    # The decision references the same canonical records as the report; it
    # does not restate a duplicate copy of them.
    assert [entry["conflict_id"] for entry in reasoning["unresolved_topics"]] == [
        record["conflict_id"] for record in topics
    ]


def test_complementary_conflicts_do_not_defer_the_decision():
    complementary = [{
        "topic": "leave balance update",
        "label": "leave balance update",
        "description": (
            "The manager reviews the request and the HR system updates the "
            "balance; these are complementary workflow stages."
        ),
        "conflict_class": CONFLICT_CLASS_COMPLEMENTARY,
        "conflict_kind": "cross_source",
        "human_verification_required": False,
        "authority_assessment": {},
    }]
    impacts = [_impact("Leave policy", impact_type="policy")]
    risk = {"evidence_confidence": "HIGH", "risk_factors": [], "vendor_context": {}}

    decision = cis._decision_assessment(
        impacts,
        complementary,
        [],
        "compatible",
        risk=risk,
        scenario_text="Change annual leave entitlement",
    )

    assert decision["outcome"] != "conflicting_evidence"
    assert decision["recommendation_code"] == "PROCEED"
    assert "retrieved sources conflict" not in decision["recommendation"]
    reasoning = decision["authority_reasoning"]
    assert reasoning["status"] == "not_applicable"
    assert reasoning["conflict_count"] == 0
    assert reasoning["unresolved_conflict_count"] == 0
    assert reasoning["human_verification_required"] is False
