"""Regression tests for the FINAL CIA risk model, decisions, and graph grounding.

These tests exercise the deterministic contract directly: the seven weighted
factors, band boundaries, unassessed factors, evidence-driven decisions, typed
graph edges, and comparison deltas that must never treat missing data as equal.
"""

import re

import pytest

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
        "relationship_supported": overrides.pop("relationship_supported", True),
        "citation": overrides.pop("citation", {"documentName": "evidence.md"}),
        "evidence": overrides.pop("evidence", f"Evidence names {item}."),
        "reason": overrides.pop("reason", f"Evidence links {item} to the change."),
    }
    impact.update(overrides)
    return impact


def _factor_value(risk, key):
    return next(factor for factor in risk["risk_factors"] if factor["factor_key"] == key)


def _vendor_chunk(extra=""):
    return _chunk(
        "contract-cnt001",
        (
            "Contract CNT001 — Vertex Cloud Services. Service coverage includes "
            "compute infrastructure and managed networking. The contract includes "
            f"a 60-day notice period. {extra}"
        ).strip(),
        filename="vendor_contract.md",
    )


def _vendor_risk(extra=""):
    chunks = [_vendor_chunk(extra)]
    impacts = [_impact("Vertex Cloud Services", citation={"documentName": "vendor_contract.md"})]
    return cis.score_risk(
        impacts, [], [],
        scenario_text="Terminate contract CNT001 with Vertex Cloud Services.",
        chunks=chunks,
    ), chunks, impacts


def _vendor_risk_without_notice():
    chunk = _chunk(
        "contract-no-notice-duration",
        (
            "Contract CNT001 — Vertex Cloud Services. Service coverage includes "
            "compute infrastructure and managed networking. The exact notice period "
            "must be confirmed from the executed contract."
        ),
        filename="vendor_contract.md",
    )
    impacts = [_impact("Vertex Cloud Services", citation={"documentName": "vendor_contract.md"})]
    return cis.score_risk(
        impacts, [], [],
        scenario_text="Terminate contract CNT001 with Vertex Cloud Services.",
        chunks=[chunk],
    ), [chunk], impacts


# ── Formula, weights, bands ─────────────────────────────────────────────────


def test_factor_weights_match_the_specified_model():
    weights = {
        key: factor["default_weight"] for key, factor in cis.RISK_FACTOR_DEFAULTS.items()
    }
    assert weights == {
        "operational_impact": 0.20,
        "project_delivery_impact": 0.20,
        "resource_personnel_impact": 0.15,
        "financial_impact": 0.10,
        "security_compliance_impact": 0.15,
        "dependency_transition_risk": 0.10,
        "deadline_contractual_risk": 0.10,
    }
    assert abs(sum(weights.values()) - 1.0) < 1e-9


@pytest.mark.parametrize(
    ("score", "expected"),
    [
        (0, "LOW"), (19.99, "LOW"),
        (20, "MODERATE"), (39.99, "MODERATE"),
        (40, "HIGH"), (59.99, "HIGH"),
        (60, "VERY HIGH"), (79.99, "VERY HIGH"),
        (80, "CRITICAL"), (100, "CRITICAL"),
    ],
)
def test_risk_bands_match_the_specification(score, expected):
    assert cis.risk_level_for_score(score) == expected


def test_contribution_formula_and_normalization_are_auditable():
    risk, _, _ = _vendor_risk()
    applicable = [factor for factor in risk["risk_factors"] if factor["applicable"]]
    assert abs(sum(factor["normalized_weight"] for factor in applicable) - 1.0) < 1e-6
    for factor in applicable:
        if factor["assessment_status"] == "assessed":
            expected = round(
                factor["normalized_weight"] * (factor["severity"] / 5.0)
                * (factor["likelihood"] / 5.0) * 100.0,
                2,
            )
            assert factor["contribution"] == expected
        else:
            assert factor["contribution"] is None
            assert factor["score_points"] == 0.0
    assert risk["score"] == round(sum(factor["score_points"] for factor in applicable))
    assert 0 <= risk["score"] <= 100


def test_unassessed_factors_are_not_converted_to_zero_risk():
    risk, _, _ = _vendor_risk()
    project = _factor_value(risk, "project_delivery_impact")
    financial = _factor_value(risk, "financial_impact")
    assert project["assessment_status"] == "NOT ASSESSED"
    assert financial["assessment_status"] == "NOT ASSESSED"
    assert project["contribution"] is None
    assert financial["contribution"] is None
    assert risk["not_assessable"] is True
    assert "Project delivery impact" in risk["unassessed_critical_factors"]
    assert risk["weight_coverage"] < 1.0
    assessed_weight = sum(
        factor["normalized_weight"] for factor in risk["risk_factors"]
        if factor["applicable"] and factor["assessment_status"] == "assessed"
    )
    assert risk["weight_coverage"] == pytest.approx(assessed_weight, abs=1e-4)


def test_duplicate_relationships_do_not_inflate_the_score():
    impact = _impact("Atlas API")
    single = cis.score_risk(
        [impact], [], [], scenario_text="Replace the Atlas API integration.",
        chunks=[_chunk("atlas", "The Atlas API integration syncs daily.")],
    )
    duplicate = cis.score_risk(
        [impact, dict(impact, id="IMP-DUPLICATE")], [], [],
        scenario_text="Replace the Atlas API integration.",
        chunks=[_chunk("atlas", "The Atlas API integration syncs daily.")],
    )
    assert duplicate["score"] == single["score"]
    assert duplicate["status_counts"]["confirmed"] == 1


def test_financial_exposure_requires_an_amount_and_basis():
    risk, _, _ = _vendor_risk(
        extra="A termination fee applies under the agreement but the schedule is not stated."
    )
    financial = _factor_value(risk, "financial_impact")
    assert financial["assessment_status"] == "assessed"
    assert financial["evidence_support"] == "partial"
    assert financial["severity"] == 2
    assert financial["likelihood"] == 2
    assert any("amount" in item.lower() for item in financial["missing_information"])
    assert not re.search(r"[$£€]\s?\d", financial["explanation"])


# ── Evidence confidence is separate and unassessed risk never inflates ──────


def test_evidence_confidence_is_reported_separately_from_risk_level():
    supported = cis.score_risk(
        [_impact("Atlas API")], [], [],
        scenario_text="Replace the Atlas API integration.",
        chunks=[_chunk("atlas", "The Atlas API integration syncs daily.")],
    )
    unsupported = cis.score_risk([], [], [])
    assert supported["score"] > 0
    assert supported["evidence_confidence"] in cis.EVIDENCE_CONFIDENCE_LEVELS
    assert unsupported["score"] == 0
    assert unsupported["evidence_confidence"] == "NOT ASSESSED"
    # Evidence confidence is not a second score and never changes the band of a
    # fully assessed risk.
    fully_assessed = cis._evidence_confidence_assessment(
        [{"id": "IMP-001", "status": "confirmed", "relationship_supported": True, "chunk_id": "a"}],
        [], [], [_chunk("a", "Direct evidence.", metadata={
            "source_reliability": "authoritative",
            "source_modified_at": "2026-10-01",
        })],
        "Replace the Atlas API integration.", {},
    )
    assert fully_assessed["label"] == "HIGH"


def test_low_score_with_unassessed_identity_still_defers():
    scenario = "Reassign an employee from Project Phoenix to Project Orion."
    chunks = [_chunk(
        "alloc-emp003",
        "Employee ID: EMP003\nProject: Project Phoenix\nAllocation: 100%\n"
        "Status: Active\nAllocation End: 2026-11-30",
        filename="project_allocation.xlsx",
        metadata={"source_type": "data"},
    )]
    risk = cis.score_risk([], [], [], scenario_text=scenario, chunks=chunks)
    assert risk["score"] < 20
    assert risk["level"] == "LOW"
    resource = _factor_value(risk, "resource_personnel_impact")
    assert resource["assessment_status"] == "NOT ASSESSED"
    assert resource["contribution"] is None
    decision = cis._decision_assessment(
        [], [], [], "compatible", essential_identity_missing=True, risk=risk,
    )
    assert decision["recommendation_code"] == "DEFER PENDING VALIDATION"
    assert decision["evidence_sufficiency"] == "LOW"
    assert decision["feasibility_established"] is False


# ── Decision rules are evidence-driven, never score-band mapped ─────────────


def _synthetic_risk(severity, likelihood, support="verified", confidence="LOW", score=90):
    contribution = round(0.20 * (severity / 5.0) * (likelihood / 5.0) * 100.0, 2)
    return {
        "score": score,
        "level": cis.risk_level_for_score(score),
        "evidence_confidence": confidence,
        "risk_factors": [{
            "factor_key": "operational_impact",
            "name": "Operational impact",
            "applicable": True,
            "assessment_status": "assessed",
            "evidence_support": support,
            "severity": severity,
            "likelihood": likelihood,
            "explanation": "Synthetic factor used to exercise the decision rules.",
            "contribution": contribution,
            "score_points": contribution,
            "missing_information": [],
            "citations": [],
        }],
    }


def test_high_score_alone_does_not_trigger_do_not_proceed():
    risk = _synthetic_risk(severity=4, likelihood=3, confidence="LOW", score=90)
    assessment = cis._decision_assessment(
        [_impact("Atlas API")], [], [], "compatible", risk=risk,
    )
    assert assessment["risk_level"] == "CRITICAL"
    assert assessment["recommendation_code"] != "DO NOT PROCEED"
    assert assessment["recommendation_code"] == "PROCEED WITH MITIGATION"


def test_verified_critical_factor_is_the_only_route_to_do_not_proceed():
    risk = _synthetic_risk(severity=5, likelihood=5, confidence="HIGH", score=80)
    assessment = cis._decision_assessment(
        [_impact("Atlas API")], [], [], "compatible", risk=risk,
    )
    assert assessment["recommendation_code"] == "DO NOT PROCEED"


def test_proceed_requires_all_applicable_factors_to_be_assessed():
    risk = _synthetic_risk(severity=3, likelihood=3, confidence="HIGH", score=30)
    assessment = cis._decision_assessment(
        [_impact("Atlas API")], [], [], "compatible", risk=risk,
    )
    assert assessment["recommendation_code"] == "PROCEED"
    assert assessment["human_review_required"] is True


def test_insufficient_evidence_is_not_a_zero_score_decision():
    assessment = cis._decision_assessment([], [], [], "missing")
    assert assessment["recommendation_code"] == "INSUFFICIENT EVIDENCE"
    assert assessment["outcome"] == "insufficient_evidence"
    assert assessment["evidence_sufficiency"] == "NOT ASSESSED"


def test_unverified_vendor_dependencies_defer_termination():
    risk, chunks, impacts = _vendor_risk()
    assert risk["vendor_context"]["dependencies_unverified"] is True
    assessment = cis._decision_assessment(
        impacts, [], [], "compatible", risk=risk,
        scenario_text="Terminate contract CNT001 with Vertex Cloud Services.",
        vendor_name=risk["vendor_context"]["vendor_name"],
        vendor_service_scope=risk["vendor_context"]["service_scope"],
        vendor_dependencies_unverified=True,
    )
    assert assessment["recommendation_code"] == "DEFER PENDING VALIDATION"
    assert "Vertex Cloud Services" in assessment["recommendation"]
    assert "potential consequence" in assessment["recommendation"]
    assert assessment["evidence_gaps"]


# ── Vendor termination accuracy and report consistency ─────────────────────


def test_operational_disruption_is_potential_until_service_dependencies_exist():
    risk, _, _ = _vendor_risk()
    operational = _factor_value(risk, "operational_impact")
    assert operational["assessment_status"] == "assessed"
    assert operational["evidence_support"] == "partial"
    assert operational["confirmed_service_scope"]
    assert operational["potential_consequence"]
    assert "potential consequence, not a confirmed one" in operational["explanation"]
    assert "interrupt" not in operational["explanation"].lower()
    context = risk["vendor_context"]["operational_disruption"]
    assert context["status"] == "potential"
    assert "if dependent workflows are not transitioned" in context["potential_consequence"]


def test_verified_notice_period_reports_exact_duration_clause_and_location():
    chunk = _chunk(
        "contract-notice",
        (
            "Cloud Services Contract.\n"
            "9. Termination. Either party may terminate this agreement with "
            "90 days prior written notice."
        ),
        filename="executed_contract.md",
    )
    notice = cis._notice_period_evidence([chunk])
    assert notice["status"] == "VERIFIED"
    assert notice["duration"] == "90 days"
    assert notice["clause"] == "Clause 9 — Termination"
    assert notice["source"] == "executed_contract.md"
    assert notice["location"]
    assert "90 days" in (notice["evidence_excerpt"] or "")
    assert notice["citation"]["documentName"] == "executed_contract.md"


def test_notice_requirement_without_a_duration_is_not_verified():
    chunk = _chunk(
        "contract-no-duration",
        (
            "Contract CNT001 — Vertex Cloud Services. The exact notice period "
            "must be confirmed from the executed contract."
        ),
        filename="vendor_contract.md",
    )
    notice = cis._notice_period_evidence([chunk])
    assert notice["status"] == "NOT VERIFIED"
    assert notice["duration"] is None
    assert "no duration is inferred" in notice["note"]

    risk, _, _ = _vendor_risk_without_notice()
    deadline = _factor_value(risk, "deadline_contractual_risk")
    assert deadline["assessment_status"] == "NOT ASSESSED"
    assert deadline["contribution"] is None
    assert "NOT VERIFIED" in deadline["explanation"]
    assert risk["vendor_context"]["notice_period"]["status"] == "NOT VERIFIED"


def test_vendor_entities_are_typed_from_their_own_nouns():
    chunk = _chunk(
        "contract-cnt001",
        "Contract CNT001 — Vertex Cloud Services. Service coverage includes compute infrastructure.",
        filename="vendor_contract.md",
    )
    scenario = (
        "Terminate the Vertex Cloud Services contract. A migration project for an "
        "alternative cloud provider will start. Assess the impact on operational "
        "teams and active projects."
    )
    assert cis._entity_type_for("Vertex Cloud Services contract", chunk, scenario) == "contractual_obligation"
    assert cis._entity_type_for("Migration project for alternative cloud provider", chunk, scenario) == "project"
    assert cis._entity_type_for("Operational teams supporting Vertex Cloud Services", chunk, scenario) == "team"
    assert cis._entity_type_for("Active projects utilizing Vertex Cloud Services", chunk, scenario) == "project"


def test_missing_plan_is_not_reported_as_confirmed_absence():
    risk, _, _ = _vendor_risk()
    dependency = _factor_value(risk, "dependency_transition_risk")
    assert dependency["assessment_status"] == "NOT ASSESSED"
    assert dependency["contribution"] is None
    assert dependency["citations"] == []
    assert "NOT FOUND IN RETRIEVED EVIDENCE" in dependency["explanation"]
    assert "not confirmation that no plan exists" in dependency["explanation"]

    confirmed_risk, _, _ = _vendor_risk(
        "There is no migration or rollback plan for this service."
    )
    confirmed_absence = _factor_value(confirmed_risk, "dependency_transition_risk")
    assert confirmed_absence["assessment_status"] == "assessed"
    assert confirmed_absence["evidence_support"] == "verified"
    assert "CONFIRMED NOT AVAILABLE" in confirmed_absence["explanation"]
    assert confirmed_absence["citations"]


def test_vendor_name_is_the_counterparty_not_the_register_row():
    register = _chunk(
        "register-row",
        (
            "Contract summary — source baseline CNT001 — Vertex Cloud Services: "
            "cloud infrastructure, 01-Jan-2025 to 31-Dec-2026, value I2,400,000, "
            "Active; applicable projects PRJ001 Project Alpha and PRJ002 Project Orion. "
            "CNT002 — SecureNet Solutions: cyber security services."
        ),
        filename="06_Vendor_Contract_Service_Register_Revised.docx",
    )
    assert cis._vendor_name_from_evidence([register]) == "Vertex Cloud Services"


def test_vendor_project_links_are_scoped_to_its_own_contract():
    register = _chunk(
        "register-relationships",
        (
            "CNT001 — Vertex Cloud Services: cloud infrastructure. "
            "CNT001 supports PRJ001 Project Alpha and PRJ002 Project Orion. "
            "CNT002 supports PRJ002 Project Orion. "
            "CNT003 supports PRJ001 Project Alpha and PRJ003 Project Phoenix."
        ),
        filename="06_Vendor_Contract_Service_Register_Revised.docx",
    )
    links = cis._vendor_project_links([register], "Vertex Cloud Services")
    assert links == ["Project Alpha", "Project Orion"]
    assert "Project Phoenix" not in links


def test_risk_score_sums_unrounded_contributions_and_rounds_only_for_display():
    risk, _, _ = _vendor_risk()
    applicable = [factor for factor in risk["risk_factors"] if factor["applicable"]]
    assert risk["unrounded_score"] == pytest.approx(
        sum(factor["contribution_unrounded"] or 0.0 for factor in applicable),
        abs=1e-4,
    )
    assert risk["score"] == round(risk["unrounded_score"])
    assert "rounded to the nearest integer" in risk["score_display_note"]
    for contribution in risk["contributions"]:
        if contribution["contribution_unrounded"] is not None:
            assert contribution["contribution"] == round(
                contribution["contribution_unrounded"], 2
            )


def test_vendor_summary_separates_confirmed_facts_potential_and_unknowns():
    risk, chunks, impacts = _vendor_risk_without_notice()
    scenario = "Terminate contract CNT001 with Vertex Cloud Services."
    decision = cis._decision_assessment(
        impacts, [], [], "compatible", risk=risk,
        scenario_text=scenario,
        vendor_name=risk["vendor_context"]["vendor_name"],
        vendor_service_scope=risk["vendor_context"]["service_scope"],
    )
    actions = cis.build_actions(impacts, [], [], {}, chunks, scenario_text=scenario)
    summary = cis._executive_summary(scenario, decision, risk, impacts, actions, chunks)
    paragraphs = cis._direct_answer_explanation(
        scenario, decision, risk, impacts, actions, chunks
    )
    direct_text = " ".join(paragraphs)
    consequence_text = " ".join(summary["business_consequences"])
    assert "No retrieved record directly establishes" not in direct_text
    assert "No confirmed business consequence" not in consequence_text
    assert "Confirmed:" in consequence_text
    assert "Potential, not confirmed:" in consequence_text
    assert "NOT VERIFIED" in consequence_text
    assert "NOT FOUND IN RETRIEVED EVIDENCE" in consequence_text
    assert "potential consequence, not confirmed" in direct_text.lower()
    assert "potential consequence" in summary["main_reason"]
    assert "projects and workflows" in summary["management_conclusion"]
    assert "rollback readiness" in summary["management_conclusion"]


def test_vendor_actions_are_specific_and_not_circular():
    risk, chunks, impacts = _vendor_risk()
    scenario = "Terminate contract CNT001 with Vertex Cloud Services."
    actions = cis.build_actions(impacts, [], [], {}, chunks, scenario_text=scenario)
    text = " ".join(action["action"].lower() for action in actions)
    assert "dependencies" in text
    assert "notice" in text
    assert "replacement" in text
    assert "migration" in text
    assert "rollback" in text
    assert "actually depends on the changed service" not in text
    assert len({action["action"] for action in actions}) == len(actions)



# ── Classifications and vocabulary ──────────────────────────────────────────


def test_classifications_use_the_four_supported_states():
    risk, _, _ = _vendor_risk()
    assert set(risk["status_counts"]) == set(cis.IMPACT_CLASSIFICATIONS)
    assert "hypothetical" not in risk["status_counts"]
    for impact in [_impact("Atlas API", status="potential"), _impact("Beacon", status="unresolved")]:
        assert impact["status"] in cis.IMPACT_CLASSIFICATIONS


# ── Graph grounding ─────────────────────────────────────────────────────────


def test_graph_draws_only_supported_typed_edges_and_evidence_nodes():
    team = _impact("Platform Engineering", impact_type="team", citation={"id": "d1", "documentName": "roster.md"})
    project = _impact(
        "Project Alpha", impact_type="project", related_to="Platform Engineering",
        evidence="Project Alpha is allocated to Platform Engineering.",
        citation={"id": "d2", "documentName": "allocation.xlsx"},
    )
    unsupported = _impact(
        "Unverified Vendor", impact_type="system", status="unresolved",
        relationship_supported=False, citation=None, evidence=None,
    )
    graph, _ = cis._impact_visuals("Reassign Project Alpha", [team, project, unsupported])

    project_edge = next(edge for edge in graph["edges"] if edge["target"] == project["id"])
    assert project_edge["relationship_type"] == "allocated_to"
    assert project_edge["line_style"] == "solid"
    assert any(
        edge["relationship_type"] == "supported_by" and edge["target"].startswith("evidence:")
        for edge in graph["edges"]
    )
    assert any(node["kind"] == "evidence" for node in graph["nodes"])
    assert not any(edge["target"] == unsupported["id"] for edge in graph["edges"])
    assert any(node["id"] == unsupported["id"] for node in graph["nodes"])
    assert graph["empty_message"] is None


def test_graph_without_verified_relationships_uses_the_exact_empty_message():
    unresolved = _impact(
        "Unknown project", impact_type="project", status="unresolved",
        relationship_supported=False, citation=None,
    )
    graph, _ = cis._impact_visuals("Reassign an employee", [unresolved])
    assert graph["edges"] == []
    assert graph["empty_message"] == (
        "No verified dependency relationships found in the available evidence."
    )


# ── Comparison: missing data is not equal data ──────────────────────────────


def test_comparison_factor_deltas_do_not_treat_missing_assessment_as_equal():
    current = {
        "recommendation_code": "PROCEED WITH MITIGATION",
        "evidence_confidence": "MEDIUM",
        "risk_factors": {
            "operational_impact": {
                "name": "Operational impact", "assessment_status": "assessed",
                "contribution": 5.0, "severity": 3, "likelihood": 3,
            },
            "financial_impact": {
                "name": "Financial impact", "assessment_status": "assessed",
                "contribution": 4.0, "severity": 2, "likelihood": 3,
            },
        },
    }
    alternative = {
        "recommendation_code": "DEFER PENDING VALIDATION",
        "evidence_confidence": "LOW",
        "risk_factors": {
            "operational_impact": {
                "name": "Operational impact", "assessment_status": "assessed",
                "contribution": 8.0, "severity": 4, "likelihood": 3,
            },
            "financial_impact": {
                "name": "Financial impact", "assessment_status": "NOT ASSESSED",
                "contribution": None, "severity": None, "likelihood": None,
            },
        },
    }
    deltas = cis._comparison_factor_deltas(current, alternative)
    operational = next(item for item in deltas if item["factor_key"] == "operational_impact")
    financial = next(item for item in deltas if item["factor_key"] == "financial_impact")
    assert operational["change"] == "increased"
    assert operational["delta"] == 3.0
    assert financial["change"] == "not_assessable"
    assert financial["delta"] is None
    reason = cis._recommendation_change_reason(
        current, alternative, deltas, ["team b"], [],
    )
    assert "cannot be compared" in reason
    assert "PROCEED WITH MITIGATION" in reason
    assert "DEFER PENDING VALIDATION" in reason
