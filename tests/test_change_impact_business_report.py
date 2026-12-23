"""Acceptance tests for the business-readable CIA report.

Each test targets one of the refinement criteria: explanations are generated
from retrieved evidence, documents stay supporting sources, keyword overlap
cannot confirm an impact, employee identity is never inferred, risk values are
consistent, actions are concrete, and the executive summary/evidence fields are
present for the UI and exports.
"""

import json
import re

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk


def _chunk(chunk_id, text, filename="evidence.md", metadata=None):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata=metadata or {"document_title": filename, "source_type": "document"},
    )


def _impact(item, impact_type="system", status="confirmed", **overrides):
    impact = {
        "id": overrides.pop("id", f"IMP-{abs(hash(item)) % 10000:04d}"),
        "affected_item": item,
        "impact_type": impact_type,
        "status": status,
        "confidence": overrides.pop("confidence", "high"),
        "relationship_supported": overrides.pop("relationship_supported", status == "confirmed"),
        "citation": overrides.pop("citation", {"documentName": "evidence.md"}),
        "evidence": overrides.pop("evidence", f"Evidence names {item}."),
        "reason": overrides.pop("reason", f"Evidence links {item} to the change."),
        "conflict": overrides.pop("conflict", False),
        "unresolved_assumptions": [],
        "missing_information": [],
    }
    impact.update(overrides)
    return impact


ALLOCATION_CHUNK = _chunk(
    "alloc-emp003",
    (
        "Project Allocation\n"
        "Employee ID: EMP003 Employee Name: Sam Lee Project: Project Phoenix\n"
        "Role: ML Engineer Allocation: 100% Status: Active "
        "Allocation End: 2026-11-30\n"
        "Employee ID: EMP004 Employee Name: Neha Kapoor Project: Project Phoenix\n"
        "Role: Data Engineer Allocation: 100% Status: Active "
        "Allocation End: 2026-12-15"
    ),
    filename="project_allocation.xlsx",
    metadata={"source_type": "data", "sheet": "Sheet1", "row": 4},
)

PHOENIX_CHUNK = _chunk(
    "phoenix-charter",
    (
        "Project Phoenix Charter. Project ID: PRJ001 Project Name: Phoenix "
        "Description: customer reporting portal. Project Phoenix delivers the "
        "quarterly reporting platform for the finance team."
    ),
    filename="project_phoenix.md",
)


# ── 1. No raw Markdown or whole documents in explanations ───────────────────


def test_explanations_are_plain_text_and_never_dump_a_whole_document():
    spreadsheet = "\n".join(
        [
            "Employee ID | Employee Name | Project | Allocation | Status",
            "| --- | --- | --- | --- | --- |",
            *[
                f"| EMP{index:03d} | Person {index} | Project Phoenix | 100% | Active |"
                for index in range(1, 41)
            ],
        ]
    )
    chunk = _chunk(
        "alloc-markdown",
        spreadsheet,
        filename="project_allocation.xlsx",
        metadata={"source_type": "data"},
    )
    impact = _impact(
        "Project Phoenix",
        impact_type="project",
        status="unresolved",
        citation=cis._citation_for(chunk),
        evidence=spreadsheet,
        chunk_id=chunk.id,
    )
    cis._enrich_impact_explanation(impact, "Reassign an employee", [chunk], {chunk.id: chunk}, True)

    fields = [
        impact["what_is_known"],
        impact["what_this_means"],
        impact["business_consequence"],
        impact["display_reason"],
        impact["evidence_excerpt"],
        *impact["missing_information"],
    ]
    for field in fields:
        assert "##" not in field
        assert "| ---" not in field
        assert "**" not in field
        assert not field.startswith("|")
    assert len(impact["evidence_excerpt"]) <= 221
    assert len(impact["what_is_known"]) < len(spreadsheet)
    assert "EMP040" not in impact["evidence_excerpt"]


# ── 2. Documents stay supporting evidence, never affected entities ──────────


def test_documents_remain_supporting_evidence_not_business_entities():
    document = _chunk(
        "guide-1",
        (
            "Migration Guide. The migration of Project Phoenix reporting systems "
            "requires a freeze window. Project Phoenix users must be notified "
            "before the migration starts."
        ),
        filename="migration_guide.md",
    )
    elements = cis.ChangeElements(
        changes=["Migrate the Project Phoenix reporting systems"],
        entities=["Project Phoenix"],
    )
    impacts, _ = cis.build_impact_map(
        elements,
        [document],
        conflicts=[],
        scenario="Migrate the Project Phoenix reporting systems",
    )
    business = [item for item in impacts if item.get("item_kind") != "evidence_source"]
    sources = [item for item in impacts if item.get("item_kind") == "evidence_source"]
    assert business and any(item["affected_item"] == "Project Phoenix" for item in business)
    assert sources, "the retrieved document should be represented as an evidence source"
    assert all(item["affected_item"].lower().endswith(".md") or item["affected_item"] == "Unknown" for item in sources)
    source_names = {item["affected_item"] for item in sources}
    assert all(item["affected_item"] not in source_names for item in business)


# ── 3. Keyword overlap alone cannot confirm a relationship ──────────────────


def test_keyword_overlap_alone_cannot_confirm_an_impact():
    chunk = _chunk(
        "phoenix-overlap",
        (
            "Project Phoenix is a long-running initiative. "
            "The cloud migration budget was approved last year."
        ),
        filename="phoenix.md",
    )
    elements = cis.ChangeElements(
        changes=["Migrate Project Phoenix to the cloud"],
        entities=["Project Phoenix"],
    )
    impacts, _ = cis.build_impact_map(
        elements,
        [chunk],
        conflicts=[],
        scenario="Migrate Project Phoenix to the cloud",
    )
    phoenix = next(item for item in impacts if item["affected_item"] == "Project Phoenix")
    assert phoenix["status"] == "inferred"
    assert phoenix["relationship_supported"] is False
    assert phoenix["matched_change_terms"], "overlap may still support discovery"


# ── 4. Employee identity and generic entities are never inferred ────────────


def test_reassignment_never_infers_the_employee_or_confirms_projects():
    assert cis._is_generic_entity("Employee")
    assert cis._is_generic_entity("employees")
    assert not cis._is_generic_entity("Project Phoenix")

    scenario = "Reassign an employee from Project Phoenix to Project Orion."
    elements = cis.ChangeElements(
        changes=[scenario],
        entities=["Employee", "Project Phoenix", "Project Orion"],
    )
    impacts, _ = cis.build_impact_map(
        elements,
        [ALLOCATION_CHUNK, PHOENIX_CHUNK],
        conflicts=[],
        scenario=scenario,
    )
    items = [item["affected_item"].lower() for item in impacts]
    assert "employee" not in items and "employees" not in items

    attribution = json.dumps(
        [
            {
                "affected_item": item["affected_item"],
                "reason": item["reason"],
                "confidence_reason": item["confidence_reason"],
                "status": item["status"],
            }
            for item in impacts
            if item.get("item_kind") != "evidence_source"
        ],
        default=str,
    ).lower()
    for identity in ("emp003", "emp004", "sam lee", "neha kapoor"):
        assert identity not in attribution

    projects = [
        item for item in impacts
        if item.get("item_kind") != "evidence_source"
        and item["affected_item"] in {"Project Phoenix", "Project Orion"}
    ]
    assert projects
    assert all(item["status"] == "unresolved" for item in projects)
    assert all(item["relationship_supported"] is False for item in projects)


# ── 5. Explanations are generated from the retrieved evidence ───────────────


def test_impact_and_direct_answer_explanations_come_from_retrieved_evidence():
    chunk = _chunk(
        "policy-1",
        (
            "Remote Work Policy. Employees may work remotely up to 3 days per week. "
            "The People Operations team owns this policy."
        ),
        filename="remote_work_policy.md",
    )
    scenario = "Reduce remote work from 3 days to 2 days per week."
    impact = _impact(
        "Remote Work Policy",
        impact_type="policy",
        citation=cis._citation_for(chunk),
        evidence="Employees may work remotely up to 3 days per week.",
        chunk_id=chunk.id,
    )
    cis._enrich_impact_explanation(impact, scenario, [chunk], {chunk.id: chunk}, False)
    assert "3 days" in impact["what_is_known"]
    assert impact["what_is_known"] != impact["what_this_means"]
    assert "Remote Work Policy" in impact["what_this_means"]
    assert impact["business_consequence"] != impact["what_this_means"]

    risk = cis.score_risk([impact], [], [], scenario_text=scenario, chunks=[chunk])
    decision = cis._decision_assessment(
        [impact], [], [], "compatible", risk=risk, scenario_text=scenario,
    )
    paragraphs = cis._direct_answer_explanation(
        scenario, decision, risk, [impact], [], [chunk]
    )
    joined = " ".join(paragraphs)
    assert len(paragraphs) >= 3
    assert "Remote Work Policy" in joined
    assert "3 days" in joined


# ── 6. Missing evidence is explained in business language ───────────────────


def test_missing_evidence_is_described_in_business_language():
    impact = _impact(
        "Project Zeta",
        impact_type="project",
        status="unresolved",
        confidence="low",
        relationship_supported=False,
        citation=None,
        evidence=None,
        reason="mentioned in the scenario, but no retrieved evidence verifies it",
    )
    cis._enrich_impact_explanation(impact, "Migrate Project Zeta", [], {}, False)
    assert "No retrieved record establishes" in impact["what_is_known"]
    assert "cannot be confirmed" in impact["what_this_means"]
    assert impact["missing_information"]
    for item in impact["missing_information"]:
        assert not re.search(r"\b(chunk|citation|json|schema|field)\b", item, re.IGNORECASE)

    reassignment = _impact(
        "Project Phoenix",
        impact_type="project",
        status="unresolved",
        confidence="low",
        relationship_supported=False,
        citation=None,
        evidence=None,
    )
    cis._enrich_impact_explanation(
        reassignment, "Reassign an employee from Project Phoenix", [], {}, True
    )
    joined = " ".join(reassignment["missing_information"]).lower()
    assert "identity of the employee" in joined
    assert "depends on the target employee" in joined


# ── 7 & 8. Risk values are consistent and diagnostics are populated ─────────


def test_risk_values_are_consistent_and_diagnostics_are_complete():
    expected = {
        **{score: "LOW" for score in range(0, 20)},
        **{score: "MODERATE" for score in range(20, 40)},
        **{score: "HIGH" for score in range(40, 60)},
        **{score: "VERY HIGH" for score in range(60, 80)},
        **{score: "CRITICAL" for score in range(80, 101)},
    }
    for score, level in expected.items():
        assert cis.risk_level_for_score(score) == level
    assert cis.risk_level_for_score(21) == "MODERATE"

    impact = _impact(
        "Project Phoenix",
        impact_type="project",
        status="confirmed",
        confidence="high",
        relationship_supported=True,
        citation={"documentName": "project_allocation.xlsx"},
        evidence="Project Phoenix is the employee's active allocation.",
    )
    identity_record = _chunk(
        "alloc-emp501",
        "Employee ID: EMP501\nEmployee Name: Priya Nair\nProject: Project Phoenix\n"
        "Allocation: 100%\nStatus: Active",
        filename="project_allocation.xlsx",
        metadata={"source_type": "data", "sheet": "Sheet1", "row": 4},
    )
    risk = cis.score_risk(
        [impact], [], [],
        scenario_text="Reassign employee Priya Nair from Project Phoenix to Project Orion.",
        chunks=[identity_record],
    )
    applicable = [factor for factor in risk["risk_factors"] if factor["applicable"]]
    assessed = [factor for factor in applicable if factor["assessment_status"] == "assessed"]
    unassessed = [factor for factor in applicable if factor["assessment_status"] != "assessed"]
    assert applicable and unassessed, "this scenario must leave some factors unassessed"
    assert risk["factor_counts"]["applicable"] == len(applicable)
    assert risk["factor_counts"]["assessed"] == len(assessed)
    assert risk["score"] == round(sum(factor["score_points"] for factor in applicable))
    assert risk["level"] == cis.risk_level_for_score(risk["score"])
    assert risk["display_score"] == risk["score"]
    assert risk["display_level"] == risk["level"]
    assert risk["score_assessable"] is True
    for factor in unassessed:
        assert factor["contribution"] is None
        assert factor["assessment_status"] != "assessed"
        assert factor["missing_information"], f"{factor['name']} has no missing-information explanation"
        assert factor["explanation"]

    empty = cis.score_risk([], [], [])
    assert empty["score_assessable"] is False
    assert empty["display_score"] is None
    assert empty["display_level"] == "NOT ASSESSED"


# ── 9. Actions are specific and never invent an owner ───────────────────────


def _reassignment_objects():
    scenario = "Reassign an employee from Project Phoenix to Project Orion."
    impacts = [
        _impact(
            "Project Phoenix",
            impact_type="project",
            status="unresolved",
            confidence="low",
            relationship_supported=False,
            citation=cis._citation_for(ALLOCATION_CHUNK),
            evidence="EMP003 is allocated 100% to Project Phoenix.",
            chunk_id=ALLOCATION_CHUNK.id,
        ),
        _impact(
            "Project Orion",
            impact_type="project",
            status="unresolved",
            confidence="low",
            relationship_supported=False,
            citation=None,
            evidence=None,
        ),
    ]
    for impact in impacts:
        cis._enrich_impact_explanation(
            impact, scenario, [ALLOCATION_CHUNK], {ALLOCATION_CHUNK.id: ALLOCATION_CHUNK}, True
        )
    actions = cis.build_actions(
        impacts, [], [], {}, [ALLOCATION_CHUNK], scenario_text=scenario,
    )
    return scenario, impacts, actions


def test_reassignment_actions_are_specific_and_owners_are_not_invented():
    _, impacts, actions = _reassignment_objects()
    text = " ".join(action["action"].lower() for action in actions)
    for expected in ("identify the employee", "current allocation", "required role", "replacement capacity"):
        assert expected in text
    assert "review and align" not in text
    for action in actions:
        assert action["owner"] == "Not established by evidence" or action["kind"] == "approval_gate"
        if action["kind"] != "approval_gate":
            assert action["owner_evidence"] is None
    assert actions[-1]["kind"] == "approval_gate"


def test_vendor_actions_cover_dependencies_terms_and_replacement():
    scenario = "Terminate contract CNT001 with Vertex Cloud Services."
    contract = _chunk(
        "contract-cnt001",
        (
            "Contract CNT001 — Vertex Cloud Services. Service coverage includes "
            "compute infrastructure. The contract includes a 60-day notice period."
        ),
        filename="vendor_contract.md",
    )
    impact = _impact(
        "Vertex Cloud Services",
        impact_type="vendor",
        citation=cis._citation_for(contract),
        evidence="Contract CNT001 — Vertex Cloud Services.",
        chunk_id=contract.id,
    )
    actions = cis.build_actions(
        [impact], [], [], {}, [contract], scenario_text=scenario,
    )
    text = " ".join(action["action"].lower() for action in actions)
    for expected in ("dependencies", "notice", "replacement"):
        assert expected in text
    assert actions[-1]["kind"] == "approval_gate"


# ── 10. Executive summary is complete and distinct from the Direct Answer ────


def test_executive_summary_has_every_required_field():
    scenario, impacts, actions = _reassignment_objects()
    risk = cis.score_risk(
        impacts, [], [],
        scenario_text=scenario, chunks=[ALLOCATION_CHUNK],
    )
    decision = cis._decision_assessment(
        impacts, [], [], "compatible", essential_identity_missing=True,
        risk=risk, scenario_text=scenario,
    )
    summary = cis._executive_summary(
        scenario, decision, risk, impacts, actions, [ALLOCATION_CHUNK],
    )
    for key in (
        "overall_assessment", "final_decision", "main_reason",
        "business_consequences", "risk_assessment",
        "conditions_before_approval", "management_conclusion",
    ):
        assert summary.get(key), f"{key} is missing from the executive summary"
    word_count = len(summary["overall_assessment"].split())
    assert 100 <= word_count <= 180
    assert summary["overall_assessment"].rstrip().endswith(".")
    assert summary["final_decision"] == decision["recommendation_code"]
    assert len(summary["business_consequences"]) >= 1
    assert len(summary["conditions_before_approval"]) >= 3
    assert summary["management_conclusion"].startswith("Management should")
    assert "not evidence that residual risk is low" in summary["risk_assessment"]
    direct = " ".join(
        cis._direct_answer_explanation(scenario, decision, risk, impacts, actions, [ALLOCATION_CHUNK])
    )
    assert summary["overall_assessment"] != direct


# ── 12. Citations carry the exact source location ───────────────────────────


def test_citations_preserve_file_and_exact_location():
    citation = cis._citation_for(ALLOCATION_CHUNK)
    assert citation["documentName"] == "project_allocation.xlsx"
    assert citation["sheetName"] == "Sheet1"
    assert citation["rowNumber"] == 4
    location = cis._citation_location_label(citation)
    assert "sheet1" in location.lower() and "row 4" in location
    sources = cis._supporting_sources(citation, "EMP003 is allocated 100% to Project Phoenix.")
    assert len(sources) == 1
    assert sources[0]["documentName"] == "project_allocation.xlsx"
    assert "sheet1" in sources[0]["location"].lower()
    assert sources[0]["excerpt"]


# ── 13. Visual evidence never draws an unsupported relationship ─────────────


def test_graph_draws_only_supported_relationships():
    supported = _impact(
        "Project Phoenix",
        impact_type="project",
        citation=cis._citation_for(PHOENIX_CHUNK),
        evidence="Project Phoenix delivers the quarterly reporting platform.",
        chunk_id=PHOENIX_CHUNK.id,
    )
    unresolved = _impact(
        "Project Orion",
        impact_type="project",
        status="unresolved",
        confidence="low",
        relationship_supported=False,
        citation=None,
        evidence=None,
    )
    graph, tree = cis._impact_visuals("Migrate Project Phoenix", [supported, unresolved])
    unsupported_ids = {unresolved["id"]}
    assert all(edge["target"] not in unsupported_ids for edge in graph["edges"])
    assert all(edge["source"] not in unsupported_ids for edge in graph["edges"])
    for edge in graph["edges"]:
        if edge["relationship_type"] != "supported_by":
            assert edge["citation"] is not None
    assert tree["unresolved_relationships"] == [unresolved]
