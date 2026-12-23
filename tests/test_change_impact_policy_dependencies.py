"""Downstream dependency extraction for the annual-leave entitlement change.

The live analyzer used to report only an inferred "HR system configuration"
entity because retrieval returned the paragraph that mentions the change and
dropped the sections that document its dependencies. These tests use excerpts
copied from the shipped leave policy and HR handbook, and drive the same
``build_impact_map`` / ``analyze_change_impact`` paths the API uses. The
expected impacts are assertions on source language, never a hardcoded entity
list in the service.
"""

import pytest

from backend.config import settings
from backend.services import change_impact_service as cis
from backend.services import entity_grounding
from backend.services import hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk, detect_conflicts


SCENARIO = (
    "Change annual leave entitlement from 24 to 26 days per calendar year, "
    "effective 1 January 2027."
)
CHANGE = "Annual leave entitlement increased from 24 to 26 days per calendar year"

POLICY_P1 = (
    "Global Leave & Time-Off Policy. Leave requests, approvals and balances "
    "should be recorded in the designated HR system. A change to annual "
    "entitlement or carry-forward can affect HR system rules, employee "
    "balances, manager approvals, staffing plans, project coverage and "
    "handbook references."
)
POLICY_P2 = (
    "Annual/earned leave. Employees receive 24 days of annual leave per "
    "calendar year. Up to 12 unused annual leave days may be carried into the "
    "following calendar year."
)
POLICY_P4 = (
    "Communication, testing and publication. Before publishing a leave-policy "
    "change, HR should approve the final wording and effective date; prepare "
    "employee and manager communications; and define treatment of "
    "already-approved future leave and existing balances."
)
HANDBOOK = (
    "Leave and Time-Off. Leave is governed by the dedicated Global Leave & "
    "Time-Off Policy. The handbook should refer to the leave policy rather "
    "than independently duplicating entitlement numbers."
)
CUE_LIST = (
    "Example A - annual leave changes from 24 to 26 days. The proposed value "
    "is hypothetical until approved. Potential impacts include leave-system "
    "configuration, balances, the HR handbook reference, manager guidance, "
    "staffing coverage and employee communication."
)


def _chunk(chunk_id, text, filename):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata={"document_title": filename, "source_type": "document"},
    )


def _elements(changes=None):
    return cis.ChangeElements(changes=changes or [CHANGE], entities=[])


def _by_category(impacts):
    return {
        impact["item_category"]: impact
        for impact in impacts
        if impact.get("item_category")
    }


def _factor(risk, key):
    return next(factor for factor in risk["risk_factors"] if factor["factor_key"] == key)


# ── Downstream dependencies derived from source language ────────────────────


def test_policy_excerpts_surface_every_documented_dependency():
    chunks = [
        _chunk("p1", POLICY_P1, "leave_policy_revised.pdf"),
        _chunk("p2", POLICY_P2, "leave_policy_revised.pdf"),
        _chunk("p4", POLICY_P4, "leave_policy_revised.pdf"),
        _chunk("hb", HANDBOOK, "hr_handbook_revised.pdf"),
    ]
    impacts, _ = cis.build_impact_map(
        _elements(), chunks, conflicts=[], scenario=SCENARIO,
    )
    by_category = _by_category(impacts)

    assert {
        "hr_system",
        "balances",
        "manager_guidance",
        "project_coverage",
        "communication",
        "handbook",
        "policy_text",
    } <= set(by_category)
    # "Leave requests ... should be recorded in the designated HR system" and
    # "The handbook should refer to the leave policy" describe the operating
    # process as it already exists. Only a sentence that references the change
    # itself can confirm that the change affects the item.
    assert by_category["hr_system"]["status"] == "inferred"
    assert by_category["hr_system"]["link_basis"] == "downstream_dependency"
    assert "recorded in the designated HR system" in by_category["hr_system"]["evidence"]
    # "can affect ... manager approvals" is a dependent relationship, not an
    # explicit confirmation that the guidance already changes.
    assert by_category["manager_guidance"]["status"] == "inferred"
    assert by_category["project_coverage"]["status"] == "inferred"
    assert by_category["handbook"]["status"] == "inferred"
    for impact in by_category.values():
        assert impact["relationship_supported"] is True
        assert impact["citation"]["documentName"] in {
            "leave_policy_revised.pdf", "hr_handbook_revised.pdf",
        }
        assert impact["chunk_id"]


def test_potential_impact_cue_list_stays_potential():
    impacts, _ = cis.build_impact_map(
        _elements(),
        [_chunk("cue", CUE_LIST, "leave_policy_revised.pdf")],
        conflicts=[],
        scenario=SCENARIO,
    )
    by_category = _by_category(impacts)

    assert {
        "hr_system",
        "balances",
        "handbook",
        "manager_guidance",
        "project_coverage",
        "communication",
    } <= set(by_category)
    assert all(impact["status"] == "potential" for impact in by_category.values())


def test_unclassified_list_fragment_requires_its_own_change_overlap():
    # "leave coordination" appeared when any shared noun in an unrelated
    # sentence was promoted to a business impact.
    chunk = _chunk(
        "hb-p1",
        "A change to an employee's department, designation, manager or project "
        "may affect access, reporting, leave coordination, equipment assignment, "
        "project responsibilities and communications.",
        "hr_handbook_revised.pdf",
    )
    records = cis._downstream_impact_records(
        [chunk], cis._content_terms([CHANGE]),
    )
    labels = {
        label for record in records for label, category in record["items"]
        if category == "other"
    }
    assert "leave coordination" not in labels


def test_unrelated_change_categories_do_not_confirm_downstream_items():
    # Retrieval returns other policy sections from the same handbook. A change
    # to working hours or to parental leave shares words such as "change",
    # "leave" and "employees", but it is not this annual-leave change.
    unrelated = _chunk(
        "hb-unrelated",
        "Annual leave entitlement increases from 24 to 26 days. A change to "
        "working hours or remote-work arrangements should be checked against "
        "team coverage, support windows, security obligations, project "
        "milestones and any local employment requirements. Changes to parental "
        "leave or probation rules require careful review of statutory "
        "obligations, employment agreements, HR workflows and employee "
        "communications.",
        "hr_handbook_revised.pdf",
    )

    records = cis._downstream_impact_records(
        [unrelated],
        cis._content_terms([CHANGE]),
        scenario_text=SCENARIO,
    )

    categories = {
        category for record in records for _label, category in record["items"]
    }
    assert "project_coverage" not in categories
    assert "communication" not in categories
    assert all(record["status"] != "confirmed" for record in records)


def test_same_subject_sentence_still_confirms_its_dependencies():
    # Guard against over-correction: a sentence about this change keeps its
    # confirmed dependencies.
    chunk = _chunk("policy-p4", POLICY_P4, "leave_policy_revised.pdf")
    records = cis._downstream_impact_records(
        [chunk, _chunk("policy-p2", POLICY_P2, "leave_policy_revised.pdf")],
        cis._content_terms([CHANGE]),
        scenario_text=SCENARIO,
    )

    confirmed = {
        category
        for record in records
        if record["status"] == "confirmed"
        for _label, category in record["items"]
    }
    assert {"communication", "balances", "policy_text"} <= confirmed


def test_quantified_workforce_phrase_is_not_a_business_entity():
    assert cis._is_generic_entity("All employees")
    assert cis._is_generic_entity("all staff members")
    assert not cis._is_generic_entity("Project Atlas")


# ── Conflicting policy documents ────────────────────────────────────────────


def test_conflicting_entitlement_versions_are_unresolved_and_disclosed():
    current = _chunk(
        "v1",
        "Annual/earned leave. Employees receive 24 days of annual leave per "
        "calendar year.",
        "leave_policy_approved.pdf",
    )
    revision = _chunk(
        "v2",
        "Annual/earned leave. Employees receive 26 days of annual leave per "
        "calendar year.",
        "leave_policy_revised.pdf",
    )
    conflicts = detect_conflicts([current, revision, _chunk("p1", POLICY_P1, "leave_policy_revised.pdf")])

    assert len(conflicts) == 1
    assert conflicts[0].resolution_status == "unresolved"
    excerpts = [statement["evidence"] for statement in conflicts[0].statements]
    assert any("24 days" in excerpt for excerpt in excerpts)
    assert any("26 days" in excerpt for excerpt in excerpts)

    impacts, topics = cis.build_impact_map(
        _elements(), [current, revision], conflicts=conflicts, scenario=SCENARIO,
    )
    unresolved = {
        impact["affected_item"]
        for impact in impacts
        if impact.get("item_kind") == "evidence_source"
        and impact["status"] == "unresolved"
    }
    assert {"leave_policy_approved.pdf", "leave_policy_revised.pdf"} <= unresolved
    assert topics and topics[0]["statements"]
    assert all(statement["excerpt"] for statement in topics[0]["statements"])
    assert "HR" in topics[0]["recommendation"]


# ── Risk safeguards ─────────────────────────────────────────────────────────


def test_policy_dependencies_do_not_invent_financial_or_deadline_risk():
    chunks = [
        _chunk("p1", POLICY_P1, "leave_policy_revised.pdf"),
        _chunk("p2", POLICY_P2, "leave_policy_revised.pdf"),
        _chunk("p4", POLICY_P4, "leave_policy_revised.pdf"),
        _chunk("hb", HANDBOOK, "hr_handbook_revised.pdf"),
    ]
    risk = cis.score_risk(
        [], [], [], scenario_text=SCENARIO, chunks=chunks,
    )
    for key in ("financial_impact", "deadline_contractual_risk"):
        factor = _factor(risk, key)
        # The factor is either not applicable to this change or applicable but
        # ungrounded; in neither case may it be assessed, contribute points, or
        # cite the leave policy as evidence of money or a contractual deadline.
        assert factor["assessment_status"] in {"NOT ASSESSED", "not applicable"}
        assert factor["contribution"] is None
        assert factor["score_points"] == 0
        assert factor["citations"] == []
    # With no assessed factor there is no numeric score and no risk band.
    assert risk["display_level"] == "NOT ASSESSED"
    assert risk["display_score"] is None


# ── End-to-end pipeline against a seeded corpus ─────────────────────────────


CORPUS = [
    {
        "id": "leave:p1", "text": POLICY_P1,
        "filename": "leave_policy_revised.pdf", "path": "leave_policy_revised.pdf",
        "metadata": {"document_title": "Leave Policy", "source_type": "document",
                     "filename": "leave_policy_revised.pdf"},
    },
    {
        "id": "leave:p2", "text": POLICY_P2,
        "filename": "leave_policy_revised.pdf", "path": "leave_policy_revised.pdf",
        "metadata": {"document_title": "Leave Policy", "source_type": "document",
                     "filename": "leave_policy_revised.pdf"},
    },
    {
        "id": "leave:p4", "text": POLICY_P4,
        "filename": "leave_policy_revised.pdf", "path": "leave_policy_revised.pdf",
        "metadata": {"document_title": "Leave Policy", "source_type": "document",
                     "filename": "leave_policy_revised.pdf"},
    },
    {
        "id": "handbook:leave", "text": HANDBOOK,
        "filename": "hr_handbook_revised.pdf", "path": "hr_handbook_revised.pdf",
        "metadata": {"document_title": "HR Handbook", "source_type": "document",
                     "filename": "hr_handbook_revised.pdf"},
    },
    {
        "id": "filler:1", "text": "Finance quarterly revenue targets and budget reviews.",
        "filename": "finance.md", "path": "finance.md",
        "metadata": {"document_title": "Finance", "source_type": "document",
                     "filename": "finance.md"},
    },
    {
        "id": "filler:2", "text": "Support escalation workflow for tier two tickets.",
        "filename": "support.md", "path": "support.md",
        "metadata": {"document_title": "Support", "source_type": "document",
                     "filename": "support.md"},
    },
]


@pytest.fixture()
def pipeline(tmp_path, monkeypatch):
    cache_path = str(tmp_path / "bm25_corpus.json")
    cache = BM25CorpusCache(cache_path)
    cache.replace_collection("enterprise", CORPUS)

    changed = {
        "bm25_cache_path": cache_path,
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)

    service = HybridSearchService(cache)
    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()
    try:
        yield
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def test_pipeline_retrieves_and_grounds_downstream_dependencies(pipeline):
    analysis = cis.analyze_change_impact(SCENARIO)
    business = [
        impact for impact in analysis["impact_map"]
        if impact.get("item_kind") != "evidence_source"
    ]
    by_category = _by_category(business)

    assert {"hr_system", "balances", "communication", "handbook"} <= set(by_category)
    for impact in by_category.values():
        assert impact["evidence"]
        assert impact["citation"]["documentName"] in {
            "leave_policy_revised.pdf", "hr_handbook_revised.pdf",
        }
        assert impact["relationship_supported"] is True
        assert impact["status"] in {"confirmed", "inferred", "potential"}

    actions = [action["action"] for action in analysis["action_checklist"]]
    joined = " ".join(actions).lower()
    assert "hr-system configuration" in joined
    assert "balances" in joined
    assert "communications" in joined

    risk = analysis["risk_assessment"]
    for key in ("financial_impact", "deadline_contractual_risk"):
        factor = _factor(risk, key)
        assert factor["assessment_status"] in {"NOT ASSESSED", "not applicable"}
        assert factor["contribution"] is None
        assert factor["citations"] == []
    if risk["score"] is not None:
        assessed = [
            factor for factor in risk["risk_factors"]
            if factor["assessment_status"] == "assessed"
        ]
        assert assessed


def test_pipeline_conflict_marks_sources_unresolved(tmp_path, monkeypatch):
    conflicting_corpus = CORPUS + [
        {
            "id": "handbook:entitlement",
            "text": (
                "Annual/earned leave. Employees receive 26 days of annual leave "
                "per calendar year."
            ),
            "filename": "hr_handbook_old.pdf", "path": "hr_handbook_old.pdf",
            "metadata": {"document_title": "HR Handbook Old",
                         "source_type": "document",
                         "filename": "hr_handbook_old.pdf"},
        },
    ]
    cache_path = str(tmp_path / "bm25_conflict.json")
    cache = BM25CorpusCache(cache_path)
    cache.replace_collection("enterprise", conflicting_corpus)

    changed = {
        "bm25_cache_path": cache_path,
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)
    service = HybridSearchService(cache)
    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()
    try:
        analysis = cis.analyze_change_impact(SCENARIO)
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()

    assert analysis["evidence"]["situation"] == "conflict"
    assert analysis["evidence"]["conflicts"]
    assert analysis["risk_assessment"]["conflicts_detected"] >= 1
    assert analysis["risk_assessment"]["evidence_confidence"] == "LOW"
    unresolved = {
        impact["affected_item"]
        for impact in analysis["impact_map"]
        if impact.get("item_kind") == "evidence_source"
        and impact["status"] == "unresolved"
    }
    assert "hr_handbook_old.pdf" in unresolved
    assert any(
        any(statement["excerpt"] for statement in conflict["statements"])
        for conflict in analysis["evidence"]["conflicts"]
    )
