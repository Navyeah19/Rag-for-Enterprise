"""Regression tests for the live CIA failure (CIA-9eb0b90c9f).

The live report showed source filenames as affected entities, keyword-overlap
"confirmations", an unassessable risk score reported as CRITICAL, an empty
factor table beside a numeric score, and no key risks or executive summary.

These tests run the same API route and service pipeline the frontend calls,
against a seeded reassignment corpus (Phoenix/Orion, portfolio deck, SRS,
meeting minutes, allocation spreadsheet). Retrieval is BM25-only and the LLM
is disabled, so results are deterministic.
"""

import re

import pytest
from fastapi.testclient import TestClient

from backend.app import app
from backend.config import settings
from backend.services import change_impact_service as cis
from backend.services import entity_grounding, hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk
from backend.services.security_service import get_current_user

LIVE_SCENARIO = (
    "Should the company reassign an employee from Project Phoenix to Project "
    "Orion, considering resource conflicts, deadlines, skills, and operational risks?"
)

SOURCE_FILENAME_RE = re.compile(
    r"(?i)\.(?:pdf|docx|doc|xlsx|xls|pptx|ppt|md|csv|txt|json|rtf|odt|ods|odp|png|jpe?g|gif|svg)$"
)


def _record(record_id, text, filename, title, source_type="document"):
    return {
        "id": record_id,
        "text": text,
        "filename": filename,
        "path": filename,
        "metadata": {
            "document_title": title,
            "source_type": source_type,
            "filename": filename,
        },
    }


LIVE_CORPUS = [
    _record(
        "phoenix:doc",
        (
            "Project Phoenix Delivery Charter. Project Phoenix is an active "
            "delivery project in the enterprise portfolio. The charter lists "
            "the project scope, governance forum and delivery office but does "
            "not record individual staff allocations."
        ),
        "project_phoenix.md",
        "Project Phoenix Delivery Charter",
    ),
    _record(
        "orion:doc",
        (
            "Project Orion Delivery Outline. Project Orion is a planned delivery "
            "project. Orion requires data platform and cloud migration skills; "
            "the approved staffing plan and role requirements are not yet finalised."
        ),
        "project_orion.md",
        "Project Orion Delivery Outline",
    ),
    _record(
        "portfolio:deck",
        (
            "Project Portfolio Overview. Four active projects are tracked in the "
            "portfolio: Project Phoenix, Project Orion, Project Atlas and Project "
            "Delta. This portfolio summary describes projects, not individual "
            "employees or their allocations."
        ),
        "Project Portfolio.pptx",
        "Project Portfolio Overview",
        "presentation",
    ),
    _record(
        "srs:req",
        (
            "Software Requirements Specification. The system shall display project "
            "allocation percentages and resource conflict alerts. Requirements do "
            "not identify employees by name or define staffing decisions."
        ),
        "Software Requirements Specification.docx",
        "Software Requirements Specification",
    ),
    _record(
        "minutes:0501",
        (
            "Sprint Meeting Minutes. The team discussed Project Phoenix delivery "
            "progress and the planned onboarding of Project Orion. No employee "
            "transfer was agreed and no named individual was assigned."
        ),
        "Sprint_Meeting_Minutes.md",
        "Sprint Meeting Minutes",
    ),
    _record(
        "minutes:0502",
        (
            "Revised Sprint Meeting Minutes. Project Phoenix and Project Orion "
            "status were reviewed. Action items were assigned to project leads, "
            "not to a named transferring employee."
        ),
        "05_Sprint_Meeting_Minutes_Revised.md",
        "Revised Sprint Meeting Minutes",
    ),
    _record(
        "alloc:emp003",
        (
            "Employee ID: EMP003 Employee Name: Sam Lee Department: Delivery "
            "Assigned Team: Phoenix Team Project: Project Phoenix Allocation: 60% "
            "Assignment Status: Active"
        ),
        "project_allocation.xlsx",
        "Project Allocation",
        "data",
    ),
    _record(
        "alloc:emp004",
        (
            "Employee ID: EMP004 Employee Name: Neha Kapoor Department: Delivery "
            "Assigned Team: Orion Team Project: Project Orion Allocation: 50% "
            "Assignment Status: Active"
        ),
        "project_allocation.xlsx",
        "Project Allocation",
        "data",
    ),
    _record(
        "directory:rows",
        (
            "Employee Directory. Employee ID: EMP003 Employee Name: Sam Lee "
            "Department: Delivery Assigned Team: Phoenix Team. Employee ID: EMP004 "
            "Employee Name: Neha Kapoor Department: Delivery Assigned Team: Orion Team."
        ),
        "employee_directory.xlsx",
        "Employee Directory",
        "data",
    ),
]


@pytest.fixture()
def live_client(tmp_path, monkeypatch):
    cache_path = str(tmp_path / "bm25_corpus.json")
    cache = BM25CorpusCache(cache_path)
    cache.replace_collection("enterprise", LIVE_CORPUS)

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

    app.dependency_overrides[get_current_user] = lambda: {
        "id": "cia-live-tester", "username": "cia-live-tester", "role": "user"}
    try:
        with TestClient(app) as client:
            yield client
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        app.dependency_overrides.clear()
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


@pytest.fixture()
def live_analysis(live_client):
    response = live_client.post("/impact/analyze", json={"scenario": LIVE_SCENARIO})
    assert response.status_code == 200, response.text
    return response.json()


def _business_items(analysis):
    return [
        item for item in analysis["impact_map"]
        if item.get("item_kind") != "evidence_source"
    ]


def _by_item(analysis, name):
    for item in analysis["impact_map"]:
        if item["affected_item"].lower() == name.lower():
            return item
    return None


# 1. A source filename can never become a business entity --------------------


def test_filename_never_becomes_a_business_entity(live_analysis):
    business = _business_items(live_analysis)
    assert business, "the corpus names business entities (projects) in the scenario"
    for item in business:
        assert not SOURCE_FILENAME_RE.search(item["affected_item"]), item["affected_item"]
    for row in live_analysis["impact_table"]:
        assert row["item_kind"] == "business_entity"
        assert not SOURCE_FILENAME_RE.search(row["affected_item"])
    for entity in live_analysis["extracted"]["affected_entities"]:
        assert not SOURCE_FILENAME_RE.search(entity)
    assert all(
        SOURCE_FILENAME_RE.search(source["affected_item"]) or source["item_kind"] == "evidence_source"
        for source in live_analysis["evidence_sources"]
    )


# 2. Employee is never typed as a Project -----------------------------------


def test_employee_cannot_be_classified_as_a_project():
    chunk = RetrievedChunk(
        id="person:1",
        text=(
            "Employee ID: EMP003 Employee Name: Sam Lee Department: Delivery "
            "Assigned Team: Phoenix Team Project: Project Phoenix Allocation: 60%"
        ),
        filename="project_allocation.xlsx",
        path="project_allocation.xlsx",
        metadata={"document_title": "Project Allocation"},
    )
    assert cis._business_impact_type("Sam Lee", chunk) == "employee"
    assert cis._business_impact_type("EMP003", chunk) == "employee"
    # A team stays a team even though the row also names a project.
    assert cis._business_impact_type(
        "Phoenix Team", chunk, "reassign an employee from the Phoenix Team to Orion",
    ) == "team"


# 3. Keyword overlap cannot confirm an impact -------------------------------


def test_keyword_overlap_cannot_create_a_confirmed_impact():
    chunk = RetrievedChunk(
        id="kw:1",
        text=(
            "Project Phoenix programme notes mention employee, Orion, Phoenix and "
            "project. The cloud migration budget was approved."
        ),
        filename="notes.md",
        path="notes.md",
        metadata={},
    )
    elements = cis.ChangeElements(
        changes=["Reassign an employee from Project Phoenix to Project Orion"],
        entities=["Project Phoenix", "Project Orion"],
    )
    impacts, _ = cis.build_impact_map(
        elements, [chunk], conflicts=[], scenario=LIVE_SCENARIO,
    )
    for name in ("Project Phoenix", "Project Orion"):
        impact = next(item for item in impacts if item["affected_item"] == name)
        assert impact["status"] != "confirmed"
        assert impact["relationship_supported"] is False
        assert "via:" not in impact["reason"].lower()


# 4. Allocation rows cannot identify an unnamed target employee --------------


def test_allocation_rows_cannot_identify_an_unnamed_employee(live_analysis):
    conflicts = live_analysis["resource_conflicts"]
    assert conflicts["status"] != "NOT APPLICABLE"
    assert conflicts["records"] == [], "no allocation row matches the unnamed employee"
    assert conflicts["potentially_relevant_records"], "EMP003/EMP004 must stay contextual"
    assert all(
        record.get("identity_matched") is not True
        for record in conflicts["potentially_relevant_records"]
    )
    decision = live_analysis["decision_assessment"]
    assert decision["recommendation_code"] != "PROCEED"
    assert decision["feasibility_established"] is False


# 5. Phoenix and Orion cannot be confirmed by mention alone ------------------


def test_projects_named_in_the_scenario_are_not_confirmed_by_mention(live_analysis):
    for name in ("Project Phoenix", "Project Orion"):
        item = _by_item(live_analysis, name)
        assert item is not None, f"{name} should be recorded"
        assert item["status"] != "confirmed", item["reason"]
    for row in live_analysis["impact_table"]:
        if row["status"] == "confirmed":
            assert row["source_citation"] and row["evidence"]


# 6. Impact explanations cannot echo keyword-intersection text ---------------


def test_impact_explanations_are_not_keyword_echoes(live_analysis):
    forbidden = ("via:", "matched keywords", "shared keywords", "keyword overlap")
    for item in _business_items(live_analysis):
        reason = (item["reason"] or "").lower()
        for phrase in forbidden:
            assert phrase not in reason, item["reason"]
        known = (item.get("what_is_known") or "").strip().lower()
        means = (item.get("what_this_means") or "").strip().lower()
        if known and means:
            assert known != means, "What is known and What this means must differ"


# 7. Applicable factors cannot disappear because information is missing ------


def test_applicable_factors_survive_missing_employee_identity(live_analysis):
    risk = live_analysis["risk_assessment"]
    applicable = [factor for factor in risk["risk_factors"] if factor["applicable"]]
    assert len(applicable) >= 4
    keys = {factor["factor_key"] for factor in applicable}
    assert {"operational_impact", "project_delivery_impact", "resource_personnel_impact"} <= keys
    counts = risk["factor_counts"]
    assert counts["applicable"] == len(applicable)
    unassessed = [f for f in applicable if f["assessment_status"] != "assessed"]
    assert unassessed, "an unidentified employee must leave some factors NOT ASSESSED"
    for factor in unassessed:
        assert factor["assessment_status"] in {"unassessed", "not_assessed", "NOT ASSESSED"}
        assert factor["contribution"] is None


# 8. 22.0625 maps to MODERATE ------------------------------------------------


def test_score_22_0625_maps_to_moderate(live_analysis):
    assert cis.risk_level_for_score(22.0625) == "MODERATE"
    assert cis.risk_level_for_score(22) == "MODERATE"
    risk = live_analysis["risk_assessment"]
    assert isinstance(risk["score"], int), "the authoritative score must be the model's integer score"
    assert risk["display_level"] == cis.risk_level_for_score(risk["display_score"])
    assert risk["level"] == risk["display_level"]


# 9. Partial assessments are visibly labelled PARTIAL -----------------------


def test_partial_assessment_is_labelled(live_analysis):
    risk = live_analysis["risk_assessment"]
    if risk["assessment_completeness"] == "partial":
        assert risk["partial_assessment"] is True
        assert "partial" in risk["score_label"].lower()
    decision = live_analysis["decision_assessment"]
    assert decision["risk_assessment_completeness"] == risk["assessment_completeness"]
    assert decision["weight_coverage"] == risk["weight_coverage"]


# 10. Empty diagnostics cannot coexist with an assessed score ---------------


def test_diagnostics_match_the_actual_risk_path(live_analysis):
    diagnostics = live_analysis["diagnostics"]
    assert diagnostics["service"] == "backend.services.change_impact_service"
    assert diagnostics["risk_engine"] == "score_risk.evaluate_risk_factors"
    assert diagnostics["contract_version"]
    assert diagnostics["risk_model_version"]
    if diagnostics["risk_score_display"] is not None:
        assert diagnostics["assessed_factor_count"] > 0
        assert diagnostics["applicable_factor_count"] > 0
        assert diagnostics["risk_assessment_status"] == "assessed"
    else:
        assert diagnostics["risk_assessment_status"] == "not_assessed"
        assert live_analysis["risk_assessment"]["display_score"] is None
        assert live_analysis["risk_assessment"]["display_level"] == "NOT ASSESSED"


# 11. Missing information generates corresponding key risks -----------------


def test_missing_information_generates_key_risks(live_analysis):
    key_risks = live_analysis["key_risks"]
    assert key_risks, "a reassignment with unknown identity must report key risks"
    assert {entry["category"] for entry in key_risks} & {"missing", "potential", "conflicting"}
    items = " ".join(entry["item"].lower() for entry in key_risks)
    assert "identity" in items
    assert "unverified" in items or "unknown" in items or "cannot" in items
    for entry in key_risks:
        assert entry["reason"], entry
        assert entry["category"] in {"confirmed", "potential", "missing", "conflicting"}


# 12. Actions come from decision requirements, not source filenames ---------


def test_actions_come_from_decision_requirements(live_analysis):
    actions = live_analysis["action_checklist"]
    assert actions
    for action in actions:
        assert not re.search(r"(?i)review and align .*\.(?:md|docx?|xlsx?|pptx?|pdf)", action["action"])
        assert not SOURCE_FILENAME_RE.search(action["action"])
        assert action["evidence_required"], action
    kinds = {action["kind"] for action in actions}
    assert {"identity_verification", "allocation_verification", "destination_requirements"} <= kinds


# 13. Final Executive Summary is part of the live contract ------------------


def test_executive_summary_is_present_and_substantive(live_analysis):
    executive = live_analysis["executive_summary"]
    assert executive
    for field in (
        "overall_assessment", "final_decision", "main_reason", "business_consequences",
        "risk_assessment", "conditions_before_approval", "management_conclusion",
    ):
        assert executive.get(field), f"executive summary is missing {field}"
    assert live_analysis["diagnostics"]["executive_summary_present"] is True
    direct = " ".join(live_analysis["direct_answer"].get("explanation", [])).strip()
    assert executive["overall_assessment"].strip() != direct


# 14. API, UI and exports share one contract --------------------------------


def test_response_contract_carries_every_field_the_ui_renders(live_analysis):
    for row in live_analysis["impact_table"]:
        for field in (
            "item_kind", "source_type", "impact_type", "status", "confidence",
            "what_is_known", "what_this_means", "business_consequence",
            "missing_information", "supporting_sources", "source_citation",
        ):
            assert field in row, field
    risk = live_analysis["risk_assessment"]
    for field in (
        "risk_factors", "factor_counts", "weight_coverage", "evidence_confidence",
        "display_score", "display_level", "score_assessable", "score_label",
        "assessment_completeness", "partial_assessment",
    ):
        assert field in risk, field
    for factor in risk["risk_factors"]:
        for field in (
            "factor_key", "name", "applicable", "assessment_status", "evidence_support",
            "severity", "likelihood", "contribution", "missing_information", "citations",
        ):
            assert field in factor, field
    decision = live_analysis["decision_assessment"]
    assert decision["risk_level"] == risk["display_level"]
    assert decision["heuristic_risk_score"] == risk["display_score"]


# 15. Graph relationships require evidence ----------------------------------


def test_graph_edges_require_evidence_relationships(live_analysis):
    graph = live_analysis["dependency_graph"]
    nodes = {node["id"]: node for node in graph["nodes"]}
    for edge in graph["edges"]:
        assert edge["citation"] or edge["evidence"], edge
        assert nodes[edge["source"]]["status"] in {"scenario", "confirmed", "inferred", "potential"}
        target = nodes[edge["target"]]
        if target["status"] == "confirmed":
            assert target["relationship_supported"] is True
            assert edge["relationship"] != "affects" or target.get("relationship_supported")


# 16. The scenario's rationale clause is not part of the destination name ---


def test_scenario_rationale_is_not_parsed_as_destination_name():
    source, destination = cis._reassignment_route(LIVE_SCENARIO, [])
    assert source == "Project Phoenix"
    assert destination == "Project Orion"
    assert "considering" not in (destination or "").lower()


def test_live_actions_and_key_risks_use_the_clean_destination_name(live_analysis):
    destination_texts = [
        action["action"] for action in live_analysis["action_checklist"]
    ] + [entry["item"] for entry in live_analysis["key_risks"]]
    joined = " ".join(destination_texts).lower()
    assert "considering resource conflicts" not in joined
    assert "project orion, considering" not in joined


# 17. Flattened Markdown never reaches business explanations -----------------


def test_flattened_markdown_is_stripped_from_business_explanations():
    flattened = (
        "## Verified allocation records ### Project Phoenix | Employee ID | Role | "
        "|---|---:|---| | EMP003 | ML Engineer |"
    )
    plain = cis._plain_evidence_text(flattened)
    assert "##" not in plain
    assert "|" not in plain
    assert "---" not in plain


def test_live_impact_explanations_contain_no_raw_markdown(live_analysis):
    for row in live_analysis["impact_table"]:
        for field in ("what_is_known", "what_this_means", "business_consequence"):
            text = row.get(field) or ""
            assert "##" not in text, (row["affected_item"], field, text)
            assert "|---" not in text, (row["affected_item"], field, text)
            assert "\n" not in text.strip(), (row["affected_item"], field, text)


# 18. Key risks are de-duplicated and use gap language ----------------------


def test_key_risks_are_deduplicated_and_state_gaps_not_actions(live_analysis):
    entries = live_analysis["key_risks"]
    normalized = [
        re.sub(r"[^a-z0-9]+", " ", entry["item"].lower()).strip()
        for entry in entries
    ]
    assert len(normalized) == len(set(normalized))
    assert len(entries) <= 16, [entry["item"] for entry in entries]
    for item in live_analysis["missing_information"]:
        assert not re.match(r"(?i)^(?:verify|confirm)\b", item), item


# 19. Evidence sources declare their source format --------------------------


def test_evidence_sources_report_source_format_not_content_topic(live_analysis):
    valid = {"spreadsheet", "presentation", "document", "meeting_minutes", "data"}
    assert live_analysis["evidence_sources"]
    for entry in live_analysis["evidence_sources"]:
        assert entry["item_kind"] == "evidence_source"
        assert entry["source_type"] in valid, entry
        assert entry["source_type"] not in {
            "project", "procedure", "policy", "team", "system", "employee",
        }


# 20. Abstract change phrases never become business impact entities ---------


@pytest.mark.parametrize(
    "value",
    [
        "Employee reassignment",
        "Resource allocation",
        "Staff transfer process",
        "Project timelines and deadlines",
        "Team composition and workload distribution",
    ],
)
def test_abstract_change_phrases_are_not_business_entities(value):
    assert cis._is_named_business_entity(value, LIVE_SCENARIO) is False


@pytest.mark.parametrize(
    "value",
    ["Project Phoenix", "Project Orion", "CNT001", "Alpha", "Finance department"],
)
def test_named_business_objects_are_kept(value):
    assert cis._is_named_business_entity(value, LIVE_SCENARIO) is True


def test_evidence_snippet_focuses_on_the_named_entity():
    chunk = RetrievedChunk(
        id="combined-alloc",
        text=(
            "## Verified project allocation records ### Project Phoenix | EMP003 | "
            "ML Engineer | 100% | ### Project Orion | EMP025 | "
            "Infrastructure Engineer | 100% |"
        ),
        filename="project_allocation.xlsx",
        path="project_allocation.xlsx",
        metadata={"source_type": "data"},
    )
    snippet = cis._evidence_snippet(
        chunk, {"reassign", "employee"}, focus="Project Orion"
    )
    assert "Project Orion" in snippet
    assert "EMP025" in snippet

