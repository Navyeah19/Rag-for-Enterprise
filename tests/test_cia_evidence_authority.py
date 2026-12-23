"""Evidence conflict resolution and source authority ranking.

Authority is read only from metadata the source actually declares. Filenames,
retrieval rank, and recency never confer authority; unknown authority preserves
the conflict and forces human verification, and ranking a source never approves
a policy change. The fixtures are synthetic so these tests never touch the
knowledge base or network.
"""

from datetime import date
from pathlib import Path

from backend.services import change_impact_service as cis
from backend.services import evidence_authority as ea
from backend.services.retrieval_models import EvidenceConflict, RetrievedChunk, detect_conflicts

TODAY = date(2026, 11, 4)


def _chunk(cid, text, filename, metadata=None, *, page=1, section=None):
    merged = {
        "document_title": filename,
        "source_type": "document",
        "content_type": "document",
        **(metadata or {}),
    }
    if section:
        merged.setdefault("section", section)
    return RetrievedChunk(
        id=cid,
        text=text,
        filename=filename,
        path=filename,
        metadata=merged,
        page=page,
        page_index=page - 1,
        chunk_id=hash(cid) % 10000,
        chunk_index=page - 1,
        section=section,
    )


def _approved_policy():
    return _chunk(
        "approved",
        "Employees receive 24 days of annual leave per calendar year. "
        "Employees may carry forward up to 12 unused annual leave days.",
        "leave_policy_approved.pdf",
        {
            "document_status": "Approved",
            "version": "2.0",
            "effective_date": "2024-01-01",
            "revision_date": "2024-06-01",
            "owner": "HR Policy Office",
            "approved_by": "Chief People Officer",
        },
        page=2,
        section="Annual Leave",
    )


def _draft_policy():
    return _chunk(
        "draft",
        "Employees receive 30 days of annual leave per calendar year. "
        "Employees may carry forward up to 5 unused annual leave days.",
        "leave_policy_draft.pdf",
        {
            "document_status": "Draft",
            "version": "3.0",
            "revision_date": "2026-05-01",
        },
        page=5,
        section="Entitlement",
    )


def _unknown_policy(filename="policy_unlabelled.pdf", days=24, carry=12):
    return _chunk(
        "unknown:" + filename,
        f"Employees receive {days} days of annual leave per calendar year. "
        f"Employees may carry forward up to {carry} unused annual leave days.",
        filename,
        page=7,
        section="Annual Leave",
    )


def _elements():
    return cis.ChangeElements(
        changes=["Change annual leave entitlement"],
        entities=[],
    )


# ── Metadata extraction ─────────────────────────────────────────────────────


def test_authority_reads_explicit_metadata_fields_only():
    record = ea.authority_for_chunks([_approved_policy()], today=TODAY)

    assert record["classification"] == ea.APPROVED
    assert record["authority_rank"] == ea.AUTHORITY_WEIGHT[ea.APPROVED]
    assert record["document_status"] == "Approved"
    assert record["approved_by"] == "Chief People Officer"
    assert record["version"] == "2.0"
    assert record["effective_date"] == "2024-01-01"
    assert record["effective_state"] == "effective"
    assert record["revision_date"] == "2024-06-01"
    assert record["owner"] == "HR Policy Office"
    assert record["fields"]["document_status"]["origin"] == "metadata"
    assert record["fields"]["owner"]["origin"] == "metadata"


def test_authority_reads_status_statements_from_document_text():
    chunk = _chunk(
        "text-status",
        "Global Leave Policy\nDocument status: Approved\nVersion: 3.2\n"
        "Effective date: 1 March 2025\nDocument owner: HR Policy Office\n"
        "Approved by: Chief People Officer",
        "text_status_policy.pdf",
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["classification"] == ea.APPROVED
    assert record["version"] == "3.2"
    assert record["effective_date"] == "2025-03-01"
    assert record["owner"] == "HR Policy Office"
    assert record["fields"]["document_status"]["origin"] == "text"


def test_owner_capture_stops_at_the_next_field_label_in_collapsed_text():
    # PDF extraction collapses newlines, so the owner value must not absorb the
    # following "Review Cycle" and heading text from the same line.
    chunk = _chunk(
        "collapsed-owner",
        "Global Leave & Time-Off Policy Policy ID: HR-POL-2026-LV "
        "Version: 2.1 Effective Date: 01 January 2026 "
        "Policy Owner: Human Resources Review Cycle: Annual "
        "1. Purpose This policy defines the leave and time-off rules.",
        "leave__policy.pdf",
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["owner"] == "Human Resources"
    assert record["fields"]["owner"]["value"] == "Human Resources"
    assert "1. Purpose" not in str(record["owner"])


def test_prose_that_mentions_approval_does_not_confer_authority():
    chunk = _chunk(
        "prose",
        "All leave changes must be approved by the board before publication. "
        "Employees receive 24 days of annual leave per calendar year.",
        "prose_policy.pdf",
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["classification"] == ea.UNKNOWN
    assert record["approved_by"] is None
    assert "No explicit document status" in record["reasons"][0]


def test_conflicting_status_metadata_leaves_authority_unknown():
    chunk = _chunk(
        "ambiguous",
        "Employees receive 24 days of annual leave per calendar year.",
        "ambiguous_policy.pdf",
        {"document_status": "Approved", "approved": False},
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["classification"] == ea.UNKNOWN
    assert any("Conflicting status statements" in reason for reason in record["reasons"])


def test_pdf_properties_supply_dates_and_author_but_never_owner():
    chunk = _chunk(
        "pdf",
        "Employees receive 24 days of annual leave per calendar year.",
        "pdf_policy.pdf",
        {
            "pdf_metadata": {
                "author": "HR Team",
                "creationDate": "D:20240101120000Z",
                "modDate": "D:20250602090000Z",
            }
        },
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["classification"] == ea.UNKNOWN
    assert record["author"] == "HR Team"
    assert record["created_date"] == "2024-01-01"
    assert record["revision_date"] == "2025-06-02"
    assert record["owner"] is None


def test_effective_date_alone_does_not_establish_authority():
    chunk = _chunk(
        "effective-only",
        "Employees receive 24 days of annual leave per calendar year.",
        "effective_only.pdf",
        {"effective_date": "2026-01-01"},
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["classification"] == ea.UNKNOWN
    assert record["effective_state"] == "effective"
    assert any("effective date alone" in reason for reason in record["reasons"])


def test_obsolete_status_is_classified_and_ranked_last():
    chunk = _chunk(
        "obsolete",
        "Employees receive 24 days of annual leave per calendar year.",
        "obsolete_policy.pdf",
        {"document_status": "Superseded", "version": "1.0"},
    )
    record = ea.authority_for_chunks([chunk], today=TODAY)

    assert record["classification"] == ea.OBSOLETE
    assert record["authority_rank"] == 0
    assert record["effective_state"] == "obsolete"


# ── Ranking ─────────────────────────────────────────────────────────────────


def test_approved_older_source_outranks_newer_draft_and_unknown():
    approved = _approved_policy()
    draft = _draft_policy()
    unknown = _unknown_policy()
    ranked = ea.rank_evidence([draft, unknown, approved], today=TODAY)

    assert [record["source"] for record in ranked] == [
        "leave_policy_approved.pdf",
        "policy_unlabelled.pdf",
        "leave_policy_draft.pdf",
    ]
    assert ranked[0]["authority_rank_position"] == 1


def test_recency_never_establishes_authority_between_unknown_sources():
    older = _chunk("older", "Policy text.", "older.pdf", {"revision_date": "2020-01-01"})
    newer = _chunk("newer", "Policy text.", "newer.pdf", {"revision_date": "2026-10-01"})
    ranked = ea.rank_evidence([older, newer], today=TODAY)

    assert [record["classification"] for record in ranked] == [ea.UNKNOWN, ea.UNKNOWN]
    # Unknown sources keep retrieval order; the newer file is never promoted.
    assert [record["source"] for record in ranked] == ["older.pdf", "newer.pdf"]


def test_unknown_authority_is_never_preferred_over_approved():
    approved = _approved_policy()
    unknown = _chunk(
        "unknown-newer",
        "Employees receive 24 days of annual leave per calendar year.",
        "unknown_newest.pdf",
        {"revision_date": "2026-10-31"},
    )
    ranked = ea.rank_evidence([unknown, approved], today=TODAY)
    assert ranked[0]["source"] == "leave_policy_approved.pdf"


def test_approved_sources_without_versions_keep_retrieval_order():
    older = _chunk("older-approved", "Employees receive 24 days.", "older_approved.pdf",
                   {"document_status": "Approved", "effective_date": "2020-01-01"})
    newer = _chunk("newer-approved", "Employees receive 30 days.", "newer_approved.pdf",
                   {"document_status": "Approved", "effective_date": "2026-01-01"})
    ranked = ea.rank_evidence([older, newer], today=TODAY)

    assert [record["source"] for record in ranked] == [
        "older_approved.pdf",
        "newer_approved.pdf",
    ]


def test_approved_sources_are_separated_only_by_explicit_version():
    v2 = _chunk("v2", "Employees receive 24 days.", "approved_v2.pdf",
                {"document_status": "Approved", "version": "2.0"})
    v10 = _chunk("v10", "Employees receive 26 days.", "approved_v10.pdf",
                 {"document_status": "Approved", "version": "10.0"})
    conflict = EvidenceConflict.from_chunks("annual leave days", [v2, v10])
    assessment = ea.assess_conflict(
        conflict, ea.authority_by_source([v2, v10], today=TODAY), today=TODAY
    )

    assert assessment["resolution_status"] == "resolved_by_authority"
    assert assessment["preferred_source"] == "approved_v10.pdf"
    assert assessment["preferred_version"] == "10.0"


def test_multiple_approved_sources_without_versions_stay_unresolved():
    plain = _chunk("plain", "Employees receive 24 days.", "approved_plain.pdf",
                   {"document_status": "Approved"})
    versioned = _chunk("versioned", "Employees receive 26 days.", "approved_v3.pdf",
                       {"document_status": "Approved", "version": "3.0"})
    conflict = EvidenceConflict.from_chunks("annual leave days", [plain, versioned])
    assessment = ea.assess_conflict(
        conflict, ea.authority_by_source([plain, versioned], today=TODAY), today=TODAY
    )

    assert assessment["resolution_status"] == "unresolved"
    assert assessment["human_verification_required"] is True
    assert assessment["preferred_source"] is None


# ── Conflict assessment ─────────────────────────────────────────────────────


def test_cross_source_conflict_is_resolved_only_by_approval_metadata():
    approved = _approved_policy()
    draft = _draft_policy()
    conflicts = detect_conflicts([approved, draft])
    assert len(conflicts) == 1
    assessment = ea.assess_conflicts(conflicts, [approved, draft], today=TODAY)[
        conflicts[0].conflict_id
    ]

    assert assessment["resolution_status"] == "resolved_by_authority"
    assert assessment["human_verification_required"] is False
    assert assessment["preferred_source"] == "leave_policy_approved.pdf"
    assert assessment["authority_classes"] == ["approved", "draft"]
    assert {location["source"] for location in assessment["supporting_locations"]} == {
        "leave_policy_approved.pdf",
        "leave_policy_draft.pdf",
    }
    assert "explicitly approved" in assessment["reason"]


def test_unknown_authority_preserves_cross_source_conflict():
    left = _unknown_policy("policy_left.pdf")
    right = _unknown_policy("policy_right.pdf", days=30, carry=5)
    conflicts = detect_conflicts([left, right])
    assessment = ea.assess_conflicts(conflicts, [left, right], today=TODAY)[
        conflicts[0].conflict_id
    ]

    assert assessment["resolution_status"] == "unresolved"
    assert assessment["human_verification_required"] is True
    assert assessment["preferred_source"] is None
    assert assessment["authority_classes"] == ["unknown"]
    assert "cannot be established" in assessment["reason"]
    assert len(assessment["supporting_locations"]) == 2


def test_same_document_contradiction_stays_unresolved_even_when_approved():
    filename = "leave_policy_approved.pdf"
    summary = _chunk(
        "summary",
        "Employees receive 24 days of annual leave per calendar year. "
        "Employees may carry forward up to 12 unused annual leave days into the "
        "following calendar year.",
        filename,
        {"document_status": "Approved", "version": "4.0"},
        page=2,
        section="Annual Leave",
    )
    table = _chunk(
        "table",
        "\n".join(
            (
                "Annual Leave Entitlement",
                "Tenure | Entitlement | Accrual",
                "Tier 1: 0 - 3 Years | 20 Days (160 Hours) |",
                "Tier 2: 3 - 7 Years | 25 Days (200 Hours) |",
                "Tier 3: 7+ Years | 30 Days (240 Hours) |",
            )
        ),
        filename,
        {"document_status": "Approved", "version": "4.0"},
        page=7,
        section="Leave Entitlement",
    )
    conflicts = detect_conflicts([summary, table])
    assert conflicts and conflicts[0].conflict_kind == "same_document"
    assessment = ea.assess_conflicts(conflicts, [summary, table], today=TODAY)[
        conflicts[0].conflict_id
    ]

    assert assessment["resolution_status"] == "unresolved"
    assert assessment["human_verification_required"] is True
    assert assessment["preferred_source"] is None
    assert assessment["authority_classes"] == ["approved"]
    assert "same document" in assessment["reason"]


def test_conflicts_group_by_policy_topic_with_every_supporting_location():
    entitlement_a = _chunk(
        "ent-a", "Employees receive 24 days of annual leave per calendar year.",
        "policy_a.pdf", page=2, section="Annual Leave",
    )
    entitlement_b = _chunk(
        "ent-b", "Employees receive 30 days of annual leave per calendar year.",
        "policy_b.pdf", page=5, section="Entitlement",
    )
    carry_a = _chunk(
        "carry-a", "Employees may carry forward up to 12 unused annual leave days.",
        "policy_a.pdf", page=3, section="Carry Forward",
    )
    carry_b = _chunk(
        "carry-b", "Employees may carry forward up to 5 unused annual leave days.",
        "policy_c.pdf", page=8, section="Carry Forward",
    )
    conflicts = [
        EvidenceConflict.from_chunks(
            "annual leave entitlement", [entitlement_a, entitlement_b],
            concept="annual_leave", attribute="entitlement",
        ),
        EvidenceConflict.from_chunks(
            "annual leave carry forward", [carry_a, carry_b],
            concept="annual_leave", attribute="carry_forward",
        ),
    ]
    assessments = ea.assess_conflicts(
        conflicts, [entitlement_a, entitlement_b, carry_a, carry_b], today=TODAY
    )
    groups = ea.group_conflicts(conflicts, assessments)

    assert {group["topic_key"] for group in groups} == {
        "annual_leave:entitlement",
        "annual_leave:carry_forward",
    }
    entitlement = next(
        group for group in groups if group["topic_key"] == "annual_leave:entitlement"
    )
    assert entitlement["sources"] == ["policy_a.pdf", "policy_b.pdf"]
    assert {
        (location["source"], location["page_number"], location["section"])
        for location in entitlement["supporting_locations"]
    } == {
        ("policy_a.pdf", 2, "Annual Leave"),
        ("policy_b.pdf", 5, "Entitlement"),
    }
    for location in entitlement["supporting_locations"]:
        assert location["citation"]["documentName"] == location["source"]
        assert location["citation"]["pageNumber"] == location["page_number"]


def test_conflict_owner_requires_an_unambiguous_document_owner():
    first = _chunk("o1", "Employees receive 24 days.", "policy_a.pdf",
                   {"document_status": "Approved", "owner": "HR Policy Office"})
    second = _chunk("o2", "Employees receive 30 days.", "policy_b.pdf",
                    {"document_status": "Draft", "owner": "HR Policy Office"})
    conflict = EvidenceConflict.from_chunks("annual leave days", [first, second])
    assessment = ea.assess_conflicts([conflict], [first, second], today=TODAY)
    owner, evidence = ea.conflict_owner([
        {"authority_assessment": assessment[conflict.conflict_id]}
    ])
    assert owner == "HR Policy Office"
    assert "policy_a.pdf" in evidence


def test_conflict_owner_evidence_points_at_the_owner_field_location():
    owner_chunk = _chunk(
        "a0", "Employees receive 24 days.", "policy_a.pdf",
        {"document_owner": "HR Policy Office"}, page=1,
    )
    first = _chunk("a1", "Employees receive 24 days.", "policy_a.pdf", page=2)
    second = _chunk(
        "b1", "Employees receive 30 days.", "policy_b.pdf",
        {"document_status": "Draft", "document_owner": "HR Policy Office"}, page=5,
    )
    conflict = EvidenceConflict.from_chunks("annual leave days", [first, second])
    assessment = ea.assess_conflicts(
        [conflict], [owner_chunk, first, second], today=TODAY
    )
    owner, evidence = ea.conflict_owner([
        {"authority_assessment": assessment[conflict.conflict_id]}
    ])

    assert owner == "HR Policy Office"
    assert "Page 1" in evidence
    assert "Page 2" not in evidence

    third = _chunk("o3", "Employees receive 20 days.", "policy_c.pdf",
                   {"document_status": "Draft", "owner": "Finance Office"})
    other = EvidenceConflict.from_chunks("annual leave days", [second, third])
    other_assessment = ea.assess_conflicts([other], [second, third], today=TODAY)
    assert ea.conflict_owner([
        {"authority_assessment": other_assessment[other.conflict_id]}
    ]) == (None, None)


# ── CIA integration ─────────────────────────────────────────────────────────


def test_build_impact_map_marks_only_the_non_preferred_source_unresolved():
    approved = _approved_policy()
    draft = _draft_policy()
    conflicts = detect_conflicts([approved, draft])
    impacts, topics = cis.build_impact_map(
        _elements(), [approved, draft], conflicts=conflicts,
        scenario="Change annual leave entitlement from 24 to 26 days",
    )

    topic = topics[0]
    assert topic["resolution_status"] == "resolved_by_authority"
    assert topic["human_verification_required"] is False
    assert topic["preferred_source"] == "leave_policy_approved.pdf"
    assert topic["topic_key"]
    assert topic["authority_assessment"]["supporting_locations"]
    authorities = {
        statement["source"]: statement["authority"]["classification"]
        for statement in topic["statements"]
    }
    assert authorities == {
        "leave_policy_approved.pdf": ea.APPROVED,
        "leave_policy_draft.pdf": ea.DRAFT,
    }

    sources = {
        impact["affected_item"]: impact
        for impact in impacts
        if impact.get("item_kind") == "evidence_source"
    }
    assert sources["leave_policy_approved.pdf"]["status"] == "confirmed"
    assert sources["leave_policy_draft.pdf"]["status"] == "unresolved"
    assert sources["leave_policy_draft.pdf"]["conflict"] is True


def test_build_impact_map_keeps_both_sources_unresolved_without_authority():
    left = _unknown_policy("policy_left.pdf")
    right = _unknown_policy("policy_right.pdf", days=30, carry=5)
    conflicts = detect_conflicts([left, right])
    impacts, topics = cis.build_impact_map(
        _elements(), [left, right], conflicts=conflicts,
        scenario="Change annual leave entitlement",
    )

    assert topics[0]["resolution_status"] == "unresolved"
    assert topics[0]["human_verification_required"] is True
    assert topics[0]["preferred_source"] is None
    sources = {
        impact["affected_item"]: impact
        for impact in impacts
        if impact.get("item_kind") == "evidence_source"
    }
    assert sources["policy_left.pdf"]["status"] == "unresolved"
    assert sources["policy_right.pdf"]["status"] == "unresolved"


def _decision_impacts():
    return [
        {
            "affected_item": "Employee leave balances",
            "status": "confirmed",
            "reason": "The policy sets an entitlement.",
            "evidence": "Employees receive 24 days of annual leave per calendar year.",
            "citation": {"documentName": "leave_policy_approved.pdf", "pageNumber": 2},
        }
    ]


def test_decision_defers_and_requires_verification_when_authority_is_unknown():
    left = _unknown_policy("policy_left.pdf")
    right = _unknown_policy("policy_right.pdf", days=30, carry=5)
    conflicts = detect_conflicts([left, right])
    _, topics = cis.build_impact_map(
        _elements(), [left, right], conflicts=conflicts,
        scenario="Change annual leave entitlement",
    )
    risk = {"evidence_confidence": "LOW", "risk_factors": [], "vendor_context": {}}

    decision = cis._decision_assessment(
        _decision_impacts(), topics, [], "conflict", risk=risk,
        scenario_text="Change annual leave entitlement",
    )

    assert decision["outcome"] == "conflicting_evidence"
    assert decision["recommendation_code"] == "DEFER PENDING VALIDATION"
    assert decision["human_review_required"] is True
    assert decision["feasibility_established"] is False
    reasoning = decision["authority_reasoning"]
    assert reasoning["status"] == "unresolved"
    assert reasoning["human_verification_required"] is True
    assert reasoning["unknown_authority_topics"]


def test_decision_records_authority_ranking_without_approving_the_change():
    approved = _approved_policy()
    draft = _draft_policy()
    conflicts = detect_conflicts([approved, draft])
    _, topics = cis.build_impact_map(
        _elements(), [approved, draft], conflicts=conflicts,
        scenario="Change annual leave entitlement",
    )
    risk = {"evidence_confidence": "HIGH", "risk_factors": [], "vendor_context": {}}

    decision = cis._decision_assessment(
        _decision_impacts(), topics, [], "compatible", risk=risk,
        scenario_text="Change annual leave entitlement",
    )

    assert decision["outcome"] != "conflicting_evidence"
    assert decision["recommendation_code"] != "PROCEED"
    assert decision["human_review_required"] is True
    assert decision["feasibility_established"] is False
    assert "approval" in decision["recommendation"].lower()
    reasoning = decision["authority_reasoning"]
    assert reasoning["status"] == "ranked_by_explicit_authority"
    assert reasoning["resolved_conflict_count"] == 1
    assert reasoning["unresolved_conflict_count"] == 0
    assert reasoning["human_verification_required"] is False
    assert "does not approve" in reasoning["note"]


def test_risk_contract_reports_authority_without_changing_factor_scores():
    approved = _approved_policy()
    draft = _draft_policy()
    conflicts = detect_conflicts([approved, draft])
    impacts, topics = cis.build_impact_map(
        _elements(), [approved, draft], conflicts=conflicts,
        scenario="Change annual leave entitlement",
    )
    risk = cis.score_risk(
        impacts, topics, [], scenario_text="Change annual leave entitlement",
        chunks=[approved, draft],
    )

    authority = risk["evidence_authority"]
    assert authority["status"] == "ranked_by_explicit_authority"
    assert authority["conflict_count"] == 1
    assert authority["preferred_sources"] == ["leave_policy_approved.pdf"]
    assert authority["authority_classes"] == ["approved", "draft"]
    assert authority["human_approval_required"] is True
    dimension = risk["evidence_confidence_dimensions"]["source_authority"]
    assert dimension["status"] == "explicit_metadata_found"
    assert dimension["authority_established"] is True
    assert dimension["authority_class_counts"] == {"approved": 1, "draft": 1}
    # Authority context is reported next to the score, never folded into it.
    assert all(
        factor["contribution"] is None or factor["contribution"] >= 0
        for factor in risk["risk_factors"]
    )


def test_authority_summary_reports_counts_and_preserves_conflicting_sources():
    left = _unknown_policy("policy_left.pdf")
    right = _unknown_policy("policy_right.pdf", days=30, carry=5)
    conflicts = detect_conflicts([left, right])
    summary = ea.build_authority_summary([left, right], conflicts, today=TODAY)

    assert summary["source_count"] == 2
    assert summary["authority_class_counts"]["unknown"] == 2
    assert summary["unresolved_conflict_count"] == 1
    assert summary["resolved_conflict_count"] == 0
    assert summary["human_verification_required"] is True
    assert summary["authority_established"] is False
    assert summary["conflicting_sources"] == [
        "policy_left.pdf",
        "policy_right.pdf",
    ]
    assert summary["topic_groups"][0]["human_verification_required"] is True
    assert "never treated as authority" in summary["note"]


def test_citation_authority_lookup_uses_the_source_basename():
    record = ea.authority_by_source([_approved_policy()], today=TODAY)
    detail = {
        "filename": "leave_policy_approved.pdf",
        "documentName": "leave_policy_approved.pdf",
        "pageNumber": 2,
        "section": "Annual Leave",
    }
    authority = ea.source_authority_for_citation(detail, record)
    assert authority["classification"] == ea.APPROVED

    nested = {"documentName": "folder/leave_policy_approved.pdf"}
    assert ea.source_authority_for_citation(nested, record)["version"] == "2.0"


def test_the_authority_module_contains_no_scenario_specific_values_or_rules():
    source = Path(ea.__file__).read_text(encoding="utf-8").lower()
    for literal in (
        "annual_leave",
        "carry-forward",
        "carry forward",
        "entitlement",
        "26 days",
        "24 days",
        "20 days",
        "30 days",
        "25 days",
    ):
        assert literal not in source
