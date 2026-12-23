"""Regression guards for the Project Orion reporting-structure analysis.

The live report said the change "directly establishes an impact" on HR system
configuration, employee leave balances and manager approval guidance, and
priced the change from a portfolio budget line and an allocation row's end
date. Those sources share only the project name, a role noun, or change-
management vocabulary with the scenario. The guards keep them out of the
impact map and the risk score while leaving genuinely change-linked evidence
effective.
"""

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk

SCENARIO = "Analyze a proposed change to Project Orion's reporting structure."
CHANGES = ["Proposed change to Project Orion's reporting structure"]
HANDBOOK = "01_HR_Employee_Handbook_Revised.pdf"
LEAVE_POLICY = "leave__policy.pdf"
SECURITY_POLICY = "security policy.pdf"
ALLOCATION = "project_allocation.xlsx"
PORTFOLIO = "Project Portfolio.pptx"

LEAVE_WORKFLOW = (
    "Leave request and approval workflow The documented workflow is: employee "
    "submits request; reporting manager reviews it; manager approves or rejects; "
    "HR or the leave system updates the balance."
)
LEAVE_BALANCE_GUIDANCE = (
    "Do not calculate individual balances or carry forward unused leave without "
    "approval from the leave administrator."
)
GENERIC_CHANGE_GUIDANCE = (
    "A proposed change should be documented and reviewed before implementation, "
    "and the change record must identify the affected process and its owner."
)
CHANGE_IMPACT_REGISTER = (
    "This revision adds a structured change-impact register so proposed requirement, "
    "staffing, infrastructure, security or budget changes can be traced to the "
    "relevant owner."
)
ORG_STRUCTURE_GUIDANCE = (
    "Reporting relationships may depend on department, designation, project "
    "assignment and organizational structure."
)
HANDBOOK_REPORTING_DEFINITION = (
    "Reporting Structure Employees generally report to a designated manager or "
    "team lead."
)
ACCESS_REVIEW = (
    "Employees must complete annual access reviews for the HR system."
)
LEAVE_MANAGER_GUIDANCE = (
    "Managers should follow the updated guidance when approving leave requests."
)
CASUAL_LEAVE_NOTIFICATION = (
    "Casual leave is up to eight days per year; employees should notify their "
    "manager on the same day."
)
SECURITY_MANAGER_GUIDANCE = (
    "Managers must review access approvals every quarter under the security policy."
)
HANDBOOK_PROJECT_COVERAGE = (
    "Project staffing and coverage plans must be reviewed by the department head "
    "each quarter."
)
CHECKLIST_HANDBOOK_REFERENCE = (
    "The change-impact checklist records handbook references and an owner for each "
    "affected process."
)
PORTFOLIO_BUDGET = (
    "The 2025-2026 project portfolio showcases four active initiatives: Alpha, "
    "Orion, Phoenix, and Atlas, with a total revised portfolio budget of ₹20.70 million."
)
ALLOCATION_ROW = (
    "Employee ID: EMP025 Project ID: PRJ002 Project Name: Project Orion "
    "Project Role: SOC Analyst Allocation (%): 100 Reporting Manager: EMP033 "
    "Start Date: 2025-01-15 End Date: 2026-12-31 Status: Active"
)
REPORTING_CHANGE = (
    "The proposed change to Project Orion's reporting structure updates manager "
    "guidance and team responsibilities."
)
COST_STATEMENT = (
    "The Project Orion reporting structure change adds 120,000 to management costs."
)
EFFECTIVE_STATEMENT = (
    "The Project Orion reporting structure change is effective on 1 March 2027."
)


def _chunk(chunk_id, text, filename):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata={
            "document_title": filename,
            "source_type": "document",
            "content_type": "document",
        },
    )


def _elements():
    return cis.ChangeElements(changes=list(CHANGES), entities=[])


def _impacts(chunks):
    impacts, _ = cis.build_impact_map(
        _elements(), chunks, conflicts=[], scenario=SCENARIO,
    )
    return [
        impact for impact in impacts
        if impact.get("item_kind") != "evidence_source"
    ]


def _factor(risk, key):
    return next(
        factor for factor in risk["risk_factors"] if factor["factor_key"] == key
    )


def test_unrelated_leave_and_handbook_guidance_cannot_establish_reporting_impacts():
    chunks = [
        _chunk("leave-workflow", LEAVE_WORKFLOW, LEAVE_POLICY),
        _chunk("leave-balances", LEAVE_BALANCE_GUIDANCE, LEAVE_POLICY),
        _chunk("change-guidance", GENERIC_CHANGE_GUIDANCE, HANDBOOK),
        _chunk("change-register", CHANGE_IMPACT_REGISTER, HANDBOOK),
        _chunk("org-guidance", ORG_STRUCTURE_GUIDANCE, HANDBOOK),
        _chunk("reporting-definition", HANDBOOK_REPORTING_DEFINITION, HANDBOOK),
        _chunk("access-review", ACCESS_REVIEW, HANDBOOK),
        _chunk("leave-manager-guidance", LEAVE_MANAGER_GUIDANCE, LEAVE_POLICY),
    ]
    impacts = _impacts(chunks)

    categories = {
        impact.get("item_category") for impact in impacts if impact.get("item_category")
    }
    assert categories.isdisjoint(
        {
            "hr_system",
            "balances",
            "handbook",
            "manager_guidance",
            "communication",
            "policy_text",
        }
    )
    text = " ".join(impact["affected_item"].lower() for impact in impacts)
    for unrelated in ("leave", "balance", "handbook", "hr system", "access review"):
        assert unrelated not in text


def test_exact_live_query_cannot_reproduce_reported_false_positives():
    """The six CONFIRMED claims from live result CIA-cdd14cd9d9 must stay out."""
    false_positive_evidence = [
        (
            "HR system configuration",
            LEAVE_WORKFLOW,
            LEAVE_POLICY,
        ),
        (
            "Employee leave balances",
            LEAVE_BALANCE_GUIDANCE,
            LEAVE_POLICY,
        ),
        (
            "Manager approval guidance",
            SECURITY_MANAGER_GUIDANCE,
            SECURITY_POLICY,
        ),
        (
            "Project staffing and coverage",
            HANDBOOK_PROJECT_COVERAGE,
            HANDBOOK,
        ),
        (
            "HR handbook references",
            CHECKLIST_HANDBOOK_REFERENCE,
            HANDBOOK,
        ),
        (
            "Employee communication",
            CASUAL_LEAVE_NOTIFICATION,
            LEAVE_POLICY,
        ),
    ]

    for index, (label, text, filename) in enumerate(false_positive_evidence):
        impacts = _impacts([_chunk(f"false-positive-{index}", text, filename)])
        for impact in impacts:
            assert impact["affected_item"].lower() != label.lower(), label
            assert impact["status"] != "confirmed", (label, impact)

    combined = [
        _chunk(
            f"false-positive-{index}", text, filename
        )
        for index, (_label, text, filename) in enumerate(false_positive_evidence)
    ]
    impacts = _impacts(combined)
    categories = {
        impact.get("item_category") for impact in impacts if impact.get("item_category")
    }
    assert categories.isdisjoint(
        {"hr_system", "balances", "handbook", "manager_guidance", "communication"}
    )
    assert not [impact for impact in impacts if impact["status"] == "confirmed"]
    joined = " ".join(impact["affected_item"] for impact in impacts)
    for label, _text, _filename in false_positive_evidence:
        assert label not in joined


def test_reporting_structure_sentence_establishes_manager_guidance_impact():
    impacts = _impacts([_chunk("reporting-change", REPORTING_CHANGE, HANDBOOK)])
    manager_guidance = next(
        impact for impact in impacts
        if impact.get("item_category") == "manager_guidance"
    )

    assert manager_guidance["status"] == "confirmed"
    assert manager_guidance["evidence"] == REPORTING_CHANGE
    assert "reporting structure" in manager_guidance["evidence"]
    assert manager_guidance["citation"]["documentName"] == HANDBOOK


def test_portfolio_budget_and_allocation_dates_do_not_assess_risk():
    change_terms = cis._content_terms(CHANGES)
    portfolio = _chunk("portfolio", PORTFOLIO_BUDGET, PORTFOLIO)
    allocation = _chunk("allocation", ALLOCATION_ROW, ALLOCATION)

    assert cis._change_linked_finance_evidence(
        [portfolio],
        change_terms,
        SCENARIO,
        subject_terms=change_terms,
        named_terms=cis._named_entity_terms(SCENARIO),
    ) is None
    assert cis._deadline_commitment_evidence(
        [allocation],
        change_terms,
        SCENARIO,
        False,
        subject_terms=change_terms,
        named_terms=cis._named_entity_terms(SCENARIO),
    ) is None

    risk = cis.score_risk(
        [],
        [],
        [],
        scenario_text=SCENARIO,
        chunks=[portfolio, allocation],
        change_statements=CHANGES,
    )
    financial = _factor(risk, "financial_impact")
    deadline = _factor(risk, "deadline_contractual_risk")

    assert financial["assessment_status"] == "NOT ASSESSED"
    assert financial["contribution"] is None
    assert financial["citations"] == []
    assert deadline["assessment_status"] == "NOT ASSESSED"
    assert deadline["contribution"] is None
    assert deadline["citations"] == []


def test_change_linked_cost_and_effective_date_are_still_assessed():
    risk = cis.score_risk(
        [],
        [],
        [],
        scenario_text=SCENARIO,
        chunks=[
            _chunk("cost", COST_STATEMENT, HANDBOOK),
            _chunk("effective", EFFECTIVE_STATEMENT, HANDBOOK),
        ],
        change_statements=CHANGES,
    )
    financial = _factor(risk, "financial_impact")
    deadline = _factor(risk, "deadline_contractual_risk")

    assert financial["assessment_status"] == "assessed"
    assert financial["evidence_support"] == "verified"
    assert financial["contribution"] > 0
    assert deadline["assessment_status"] == "assessed"
    assert deadline["contribution"] > 0


def test_generic_promotion_compensation_clause_does_not_assess_financial_risk():
    promotion = _chunk(
        "promotion",
        "A promotion may result in changes to designation, compensation, "
        "responsibilities, or reporting structure.",
        HANDBOOK,
    )
    risk = cis.score_risk(
        [], [], [],
        scenario_text=SCENARIO,
        chunks=[promotion],
        change_statements=CHANGES,
    )
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "NOT ASSESSED"
    assert financial["contribution"] is None
    assert financial["citations"] == []


def test_generic_effective_date_clause_does_not_assess_deadline_risk():
    promotion = _chunk(
        "promotion-effective-date",
        "Promotion effective dates are 1 January 2027 and may change designation, "
        "responsibilities, or reporting structure.",
        HANDBOOK,
    )
    risk = cis.score_risk(
        [], [], [],
        scenario_text=SCENARIO,
        chunks=[promotion],
        change_statements=CHANGES,
    )
    deadline = _factor(risk, "deadline_contractual_risk")

    assert deadline["assessment_status"] == "NOT ASSESSED"
    assert deadline["contribution"] is None
    assert deadline["citations"] == []


def test_change_referencing_sentence_without_entity_name_still_assesses_financial_risk():
    cost = _chunk(
        "change-referencing-cost",
        "The reporting-structure change adds 120,000 to management costs.",
        HANDBOOK,
    )
    risk = cis.score_risk(
        [], [], [],
        scenario_text=SCENARIO,
        chunks=[cost],
        change_statements=CHANGES,
    )
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "assessed"
    assert financial["evidence_support"] == "verified"
    assert financial["contribution"] > 0


def test_allocation_row_does_not_confirm_the_project_impact():
    elements = cis.ChangeElements(changes=list(CHANGES), entities=["Project Orion"])
    impacts, _ = cis.build_impact_map(
        elements,
        [_chunk("allocation", ALLOCATION_ROW, ALLOCATION)],
        conflicts=[],
        scenario=SCENARIO,
    )
    orion = next(
        impact for impact in impacts if impact["affected_item"] == "Project Orion"
    )

    assert orion["status"] == "inferred"
    assert orion["relationship_supported"] is False
    assert "does not connect it to the change content" in orion["reason"]


def test_inferred_dependency_action_uses_neutral_scenario_wording():
    impact = {
        "id": "IMP-001",
        "affected_item": "Reporting manager for Project Orion",
        "impact_type": "project",
        "status": "inferred",
        "reason": "The allocation record names a reporting manager.",
        "citation": {"documentName": ALLOCATION},
    }
    actions = cis.build_actions([impact], [], [], {}, [])

    verify = next(
        action for action in actions
        if action["kind"] == "inferred_dependency"
    )
    assert "actually affected by the proposed change" in verify["action"]
    assert "Reporting manager for Project Orion" in verify["action"]
    text = f"{verify['action']} {verify['rationale']}".lower()
    for vendor_word in ("service", "vendor", "contract"):
        assert vendor_word not in text
