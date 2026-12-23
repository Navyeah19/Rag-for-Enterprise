"""Phase 2 CIA regression tests: same-document evidence and risk arithmetic.

The fixtures are synthetic so these tests never depend on the knowledge base or
network access. They pin the behaviour added in Phase 2: contradictions between
sections of one document are reported with exact values and locations, different
policy concepts or eligibility groups are never treated as contradictions, and
risk points come only from assessed, evidence-supported factors.
"""

import pytest

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk, detect_conflicts

POLICY = "leave__policy.pdf"


def _chunk(chunk_id, text, *, page, section=None, filename=POLICY, chunk_index=0):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata={
            "document_title": filename,
            "source_type": "document",
            "content_type": "document",
            "page": page,
            "section": section,
        },
        page=page,
        page_index=page - 1,
        chunk_id=chunk_index,
        chunk_index=chunk_index,
        section=section,
    )


def _annual_summary():
    return _chunk(
        "policy-page-2",
        "Employees receive 24 days of annual leave per calendar year. "
        "Employees may carry forward up to 12 unused annual leave days into the "
        "following calendar year.",
        page=2,
        section="Annual Leave",
    )


def _tenure_table():
    return _chunk(
        "policy-page-7",
        "\n".join(
            (
                "Annual Leave Entitlement",
                "Tenure | Entitlement | Accrual",
                "Tier 1: 0 - 3 Years | 20 Days (160 Hours) |",
                "Tier 2: 3 - 7 Years | 25 Days (200 Hours) |",
                "Tier 3: 7+ Years | 30 Days (240 Hours) |",
            )
        ),
        page=7,
        section="Leave Entitlement",
    )


def _carry_limit():
    return _chunk(
        "policy-page-8",
        "A maximum of 5 unused PTO days (40 hours) may be carried forward into "
        "the next calendar year.",
        page=8,
        section="PTO",
    )


def _annual_entitlement_conflict(conflicts):
    return next(
        conflict
        for conflict in conflicts
        if conflict.concept == "annual_leave" and conflict.attribute == "entitlement"
    )


# ── Same-document contradictions ────────────────────────────────────────────


def test_same_document_contradiction_reports_both_sections_and_exact_values():
    conflicts = detect_conflicts([_annual_summary(), _tenure_table()])
    conflict = _annual_entitlement_conflict(conflicts)

    assert conflict.conflict_kind == "same_document"
    assert conflict.resolution_status == "unresolved"
    assert "20 days" in conflict.topic
    assert "24 days" in conflict.topic
    assert "25 days" in conflict.topic
    assert "30 days" in conflict.topic

    values = {
        (entry["value"], entry["page_number"], entry["section"])
        for entry in conflict.conflicting_values
    }
    assert values == {
        (24, 2, "Annual Leave"),
        (20, 7, "Leave Entitlement"),
        (25, 7, "Leave Entitlement"),
        (30, 7, "Leave Entitlement"),
    }

    assert {statement["page_number"] for statement in conflict.statements} == {2, 7}
    for statement in conflict.statements:
        page = statement["page_number"]
        assert statement["source_file"] == POLICY
        assert statement["location"] == f"Page {page}"
        assert statement["citation"]["documentName"] == POLICY
        assert statement["citation"]["pageNumber"] == page
        assert statement["section"] == statement["citation"]["section"]
        assert statement["conflict_sentence"]
        assert statement["excerpts"] == [statement["conflict_sentence"]]

    summaries = {
        (statement["conflict_sentence"], statement["citation"]["section"])
        for statement in conflict.statements
    }
    assert summaries == {
        (
            "Employees receive 24 days of annual leave per calendar year.",
            "Annual Leave",
        ),
        ("Tier 1: 0 - 3 Years | 20 Days (160 Hours)", "Leave Entitlement"),
        ("Tier 2: 3 - 7 Years | 25 Days (200 Hours)", "Leave Entitlement"),
        ("Tier 3: 7+ Years | 30 Days (240 Hours)", "Leave Entitlement"),
    }


def test_same_document_conflicts_keep_attributes_separate():
    conflicts = detect_conflicts(
        [_annual_summary(), _tenure_table(), _carry_limit()]
    )
    by_attribute = {
        (conflict.concept, conflict.attribute): conflict for conflict in conflicts
    }
    assert set(by_attribute) == {
        ("annual_leave", "entitlement"),
        ("annual_leave", "carry"),
    }

    carry = by_attribute[("annual_leave", "carry")]
    assert carry.conflict_kind == "same_document"
    assert {
        (entry["value"], entry["page_number"])
        for entry in carry.conflicting_values
    } == {(12, 2), (5, 8)}
    assert "12 days" in carry.topic
    assert "5 days" in carry.topic


def test_identical_values_in_separate_sections_are_not_conflicts():
    duplicate = _chunk(
        "policy-page-4",
        "Employees receive 24 days of annual leave per calendar year.",
        page=4,
        section="Annual Leave",
    )
    assert detect_conflicts([_annual_summary(), duplicate]) == []


def test_different_leave_categories_are_not_conflicts():
    sick = _chunk(
        "policy-sick",
        "Employees receive 12 days of sick leave per calendar year.",
        page=3,
        section="Sick Leave",
    )
    personal = _chunk(
        "policy-personal",
        "Employees receive 3 days of personal leave per calendar year.",
        page=4,
        section="Personal Leave",
    )
    assert detect_conflicts([_annual_summary(), sick, personal]) == []


@pytest.mark.parametrize(
    ("first", "second"),
    (
        (
            "Full-time employees receive 24 days of annual leave per calendar year.",
            "Part-time employees receive 12 days of annual leave per calendar year.",
        ),
        (
            "Employees with less than 3 years of service receive 20 days of "
            "annual leave per calendar year.",
            "Employees with more than 7 years of service receive 30 days of "
            "annual leave per calendar year.",
        ),
    ),
)
def test_conflicting_values_with_different_eligibility_are_not_conflicts(first, second):
    chunks = [
        _chunk("eligible-a", first, page=2, section="Annual Leave"),
        _chunk("eligible-b", second, page=3, section="Annual Leave"),
    ]
    assert detect_conflicts(chunks) == []


def test_designated_leave_pool_allocation_is_not_a_category_entitlement():
    pool = _chunk(
        "policy-pool",
        "Employees may use 2 days of the annual sick leave pool that may be "
        "designated for family care.",
        page=2,
        section="Sick Leave",
    )
    entitlement = _chunk(
        "policy-sick-entitlement",
        "Employees receive 12 days of sick leave per calendar year.",
        page=3,
        section="Sick Leave",
    )
    assert detect_conflicts([pool, entitlement]) == []


def test_cross_source_conflict_detection_is_unchanged():
    old = _chunk(
        "old-policy",
        "Employees receive 24 days of annual leave per calendar year.",
        page=2,
        section="Annual Leave",
        filename="old_leave_policy.pdf",
    )
    revised = _chunk(
        "revised-policy",
        "Employees receive 26 days of annual leave per calendar year.",
        page=2,
        section="Annual Leave",
        filename="revised_leave_policy.pdf",
    )

    conflicts = detect_conflicts([old, revised])

    assert len(conflicts) == 1
    assert conflicts[0].conflict_kind == "cross_source"
    assert {statement["source_file"] for statement in conflicts[0].statements} == {
        "old_leave_policy.pdf",
        "revised_leave_policy.pdf",
    }
    assert not any(
        conflict.conflict_kind == "same_document" for conflict in conflicts
    )


# ── Risk arithmetic ─────────────────────────────────────────────────────────


def _impact(item, impact_type="system", status="confirmed", **overrides):
    entry = {
        "id": "IMP-001",
        "affected_item": item,
        "item_kind": "business_entity",
        "impact_type": impact_type,
        "status": status,
        "confidence": "high",
        "relationship_supported": True,
        "citation": {"documentName": "leave.pdf"},
        "evidence": f"Evidence names {item}.",
        "reason": "evidence links the item to the change",
    }
    entry.update(overrides)
    return entry


def _risk_with_an_unassessable_financial_factor():
    chunk = _chunk(
        "risk-system",
        "The approved change updates the HR system configuration.",
        page=1,
        section="Implementation",
        filename="leave.pdf",
    )
    return cis.score_risk(
        [_impact("HR system configuration")],
        [],
        [],
        scenario_text=(
            "Change the annual leave entitlement, within the existing budget."
        ),
        chunks=[chunk],
    )


def test_risk_score_sums_only_assessed_factor_contributions():
    risk = _risk_with_an_unassessable_financial_factor()
    applicable = [factor for factor in risk["risk_factors"] if factor["applicable"]]
    assessed = [
        factor for factor in applicable if factor["assessment_status"] == "assessed"
    ]
    unassessed = [
        factor for factor in applicable if factor["assessment_status"] == "NOT ASSESSED"
    ]

    assert {factor["factor_key"] for factor in unassessed} == {
        "financial_impact",
        "dependency_transition_risk",
    }
    assert risk["assessment_completeness"] == "partial"
    assert risk["partial_assessment"] is True
    assert risk["assessment_status"] == "assessed"

    assert abs(sum(factor["normalized_weight"] for factor in applicable) - 1.0) < 1e-6
    for factor in assessed:
        expected = (
            factor["normalized_weight"]
            * (factor["severity"] / 5.0)
            * (factor["likelihood"] / 5.0)
            * 100.0
        )
        assert factor["score_points"] == pytest.approx(expected)
        assert factor["contribution"] == pytest.approx(round(expected, 2))

    expected_score = round(
        sum(
            factor["normalized_weight"]
            * (factor["severity"] / 5.0)
            * (factor["likelihood"] / 5.0)
            * 100.0
            for factor in assessed
        )
    )
    assert risk["score"] == expected_score
    assert risk["display_score"] == expected_score
    assert risk["unrounded_score"] == pytest.approx(
        sum(factor["score_points"] for factor in assessed), abs=1e-4
    )
    assert risk["weight_coverage"] == pytest.approx(
        sum(factor["normalized_weight"] for factor in assessed), abs=1e-4
    )


def test_risk_factors_without_evidence_remain_not_assessed():
    risk = _risk_with_an_unassessable_financial_factor()

    for key in ("financial_impact", "dependency_transition_risk"):
        factor = next(
            factor for factor in risk["risk_factors"] if factor["factor_key"] == key
        )
        assert factor["applicable"] is True
        assert factor["assessment_status"] == "NOT ASSESSED"
        assert factor["severity"] is None
        assert factor["likelihood"] is None
        assert factor["contribution"] is None
        assert factor["contribution_unrounded"] is None
        assert factor["score_points"] == 0.0
        assert factor["citations"] == []
        assert factor["missing_information"]

    contribution_rows = {
        row["impact_id"]: row for row in risk["contributions"]
    }
    assert contribution_rows["financial_impact"]["contribution"] is None
    assert contribution_rows["dependency_transition_risk"]["contribution"] is None
    assert "Financial impact" in risk["unassessed_critical_factors"]


def test_advisory_transition_sentence_does_not_assess_dependency_risk():
    chunk = _chunk(
        "advisory-transition",
        "Compare the current and proposed annual leave entitlement before migration.",
        page=1,
        section="Guidance",
        filename="leave.pdf",
    )
    change_terms = cis._content_terms(["Change annual leave entitlement"])

    assert cis._change_linked_transition_evidence([chunk], change_terms) is None

    factors, _meta = cis.evaluate_risk_factors(
        [_impact("HR system configuration")],
        scenario_text="Change the annual leave entitlement.",
        chunks=[chunk],
    )
    dependency = next(
        factor
        for factor in factors
        if factor["factor_key"] == "dependency_transition_risk"
    )
    assert dependency["applicable"] is True
    assert dependency["assessment_status"] == "NOT ASSESSED"
    assert dependency["contribution"] is None
    assert dependency["score_points"] == 0.0


def test_inferred_project_impact_uses_a_lower_likelihood_than_a_confirmed_one():
    inferred_factors, _ = cis.evaluate_risk_factors(
        [_impact("Project Orion", impact_type="project", status="inferred")],
        scenario_text="Change the annual leave entitlement.",
        chunks=[],
    )
    confirmed_factors, _ = cis.evaluate_risk_factors(
        [_impact("Project Orion", impact_type="project", status="confirmed")],
        scenario_text="Change the annual leave entitlement.",
        chunks=[],
    )

    inferred = next(
        factor
        for factor in inferred_factors
        if factor["factor_key"] == "project_delivery_impact"
    )
    confirmed = next(
        factor
        for factor in confirmed_factors
        if factor["factor_key"] == "project_delivery_impact"
    )

    assert inferred["likelihood"] == 3
    assert inferred["evidence_support"] == "partial"
    assert confirmed["likelihood"] == 4
    assert confirmed["evidence_support"] == "verified"
    assert inferred["contribution"] < confirmed["contribution"]


# ── Complete-sentence evidence excerpts ─────────────────────────────────────


def test_downstream_evidence_keeps_complete_sentence_and_source_metadata():
    full_sentence = (
        "Before publishing a change to annual-leave policy, prepare employee and "
        "manager communications; the HR system configuration must be updated."
    )
    chunk = _chunk(
        "implementation-page-5",
        full_sentence,
        page=5,
        section="Implementation",
        filename="revised_leave_policy.pdf",
        chunk_index=9,
    )
    scenario = "Change the annual leave entitlement."

    records = cis._downstream_impact_records(
        [chunk], cis._content_terms([scenario])
    )
    assert records
    assert all(record["sentence"] == full_sentence for record in records)
    assert all(record["fragment"] is True for record in records)
    assert all(record["clause"] != full_sentence for record in records)

    impacts, _topics = cis.build_impact_map(
        cis.ChangeElements(changes=["Change annual leave entitlement"]),
        [chunk],
        conflicts=[],
        scenario=scenario,
    )
    downstream = [
        impact
        for impact in impacts
        if impact.get("link_basis") == "downstream_dependency"
    ]
    assert {impact["affected_item"] for impact in downstream} == {
        "Employee communication",
        "HR system configuration",
    }
    for impact in downstream:
        assert impact["evidence"] == full_sentence
        assert impact["evidence"].endswith("must be updated.")
        citation = impact["citation"]
        assert citation["documentName"] == "revised_leave_policy.pdf"
        assert citation["pageNumber"] == 5
        assert citation["section"] == "Implementation"
        assert citation["chunk_id"] == 9
        assert citation["source_type"] == "document"


def test_conflict_topics_add_readable_description_without_changing_raw_topic():
    conflicts = detect_conflicts([_annual_summary(), _tenure_table()])
    topics = cis._conflict_topics_with_evidence(conflicts)
    topic = next(
        entry
        for entry in topics
        if entry["concept"] == "annual_leave" and entry["attribute"] == "entitlement"
    )

    assert topic["label"] == "annual leave entitlement"
    assert topic["value_summary"] == "20, 24, 25 and 30 days"
    assert topic["description"] == (
        "This document states different values in separate sections for annual "
        "leave entitlement: 20 days (leave__policy.pdf, Page 7, section Leave "
        "Entitlement); 24 days (leave__policy.pdf, Page 2, section Annual Leave); "
        "25 days (leave__policy.pdf, Page 7, section Leave Entitlement); 30 days "
        "(leave__policy.pdf, Page 7, section Leave Entitlement)."
    )
    # The detector's raw topic is preserved for JSON export and existing
    # consumers; only the human-facing fields are rewritten.
    assert topic["topic"] == (
        "annual leave entitlement mismatch: 20 days vs 24 days vs 25 days vs 30 days"
    )
    assert {statement["page_number"] for statement in topic["statements"]} == {2, 7}
    assert topic["conflicting_values"]
