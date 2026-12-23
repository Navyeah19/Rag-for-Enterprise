"""Evidence-relevance regressions for the CIA risk model.

A retrieved document that merely contains a financial word, a date, or a
migration term is not evidence of a risk. Each risk factor must be tied to the
proposed change by a sentence that carries the change's own terms. These tests
pair irrelevant-evidence cases with positive controls so the gate cannot be
"fixed" by never assessing anything.
"""

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk


LEAVE_SCENARIO = (
    "Migrate the existing employee leave management process to a centralized "
    "digital system that records leave requests and updates balances automatically."
)
LEAVE_CHANGES = [
    "Migrate existing employee leave management process to a centralized digital system",
    "Implement automated recording of leave requests",
    "Implement automatic balance updates",
]


def _chunk(chunk_id, text, filename):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata={"document_title": filename, "source_type": "document"},
    )


def _factor(risk, key):
    return next(factor for factor in risk["risk_factors"] if factor["factor_key"] == key)


def _system_impact(chunk=None):
    return {
        "id": "IMP-001",
        "affected_item": "Leave management system",
        "impact_type": "system",
        "status": "inferred",
        "confidence": "medium",
        "relationship_supported": True,
        "citation": cis._citation_for(chunk) if chunk else {"documentName": "leave_policy.md"},
        "evidence": "The leave process runs on the current system.",
        "reason": "The change replaces the current system.",
    }


# ── Financial evidence must be tied to the change ───────────────────────────


def test_unrelated_compensation_clause_does_not_raise_financial_risk():
    chunks = [
        _chunk(
            "comp-policy",
            "Compensation Policy. Employee compensation is reviewed annually. "
            "Salary bands are set by the board and apply company-wide.",
            "compensation_policy.md",
        )
    ]
    risk = cis.score_risk([], [], [], scenario_text=LEAVE_SCENARIO, chunks=chunks)
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "NOT ASSESSED"
    assert financial["contribution"] is None
    assert financial["score_points"] == 0
    assert financial["citations"] == []
    assert "compensation terms are directly modified" not in financial["explanation"].lower()
    assert "NOT ASSESSED" in financial["explanation"]
    assert risk["score"] == round(
        sum(factor["score_points"] for factor in risk["risk_factors"]
            if factor["assessment_status"] == "assessed")
    )


def test_financial_sentence_that_names_the_change_is_assessed():
    chunk = _chunk(
        "leave-budget",
        "The leave management migration budget is 120,000 and vendor payments "
        "are due monthly.",
        "leave_migration_budget.md",
    )
    risk = cis.score_risk([], [], [], scenario_text=LEAVE_SCENARIO, chunks=[chunk])
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "assessed"
    assert financial["evidence_support"] == "verified"
    assert financial["severity"] == 3
    assert financial["contribution"] > 0
    assert financial["citations"]
    assert financial["citations"][0]["documentName"] == "leave_migration_budget.md"


# ── Dates are schedule context, not deadlines of the change ─────────────────


def test_unrelated_deadline_and_allocation_end_do_not_raise_deadline_risk():
    chunks = [
        _chunk(
            "audit-calendar",
            "Quarterly vendor audit calendar. The external audit deadline is 2026-04-15.",
            "audit_calendar.md",
        ),
        _chunk(
            "unrelated-allocation",
            "Employee ID: EMP742\nEmployee Name: Priya Nair\nProject: Project Atlas\n"
            "Allocation: 100%\nAllocation End: 2026-03-31\nStatus: Active",
            "resource_allocations.xlsx",
        ),
    ]
    risk = cis.score_risk([], [], [], scenario_text=LEAVE_SCENARIO, chunks=chunks)
    deadline = _factor(risk, "deadline_contractual_risk")

    assert deadline["assessment_status"] != "assessed"
    assert deadline["contribution"] is None
    assert deadline["score_points"] == 0
    assert deadline["citations"] == []


def test_general_schedule_mentions_are_reported_as_not_assessed():
    chunk = _chunk(
        "leave-milestones",
        "The leave management migration schedule includes quarterly project milestones.",
        "leave_programme_plan.md",
    )
    risk = cis.score_risk([], [], [], scenario_text=LEAVE_SCENARIO, chunks=[chunk])
    deadline = _factor(risk, "deadline_contractual_risk")

    assert deadline["applicable"] is True
    assert deadline["assessment_status"] == "NOT ASSESSED"
    assert deadline["contribution"] is None
    assert deadline["citations"] == []
    assert "not treated as change deadlines" in deadline["explanation"]


def test_committed_date_of_the_change_is_assessed():
    chunk = _chunk(
        "leave-go-live",
        "The leave management migration must be completed by 2026-03-31.",
        "leave_programme_plan.md",
    )
    risk = cis.score_risk([], [], [], scenario_text=LEAVE_SCENARIO, chunks=[chunk])
    deadline = _factor(risk, "deadline_contractual_risk")

    assert deadline["assessment_status"] == "assessed"
    assert deadline["evidence_support"] == "verified"
    assert deadline["contribution"] > 0
    assert deadline["citations"]
    assert deadline["citations"][0]["documentName"] == "leave_programme_plan.md"


def test_allocation_end_counts_only_for_the_employee_named_in_the_scenario():
    scenario = "Reassign employee Priya Nair to the People Operations team."
    chunk = _chunk(
        "named-allocation",
        "Employee ID: EMP742\nEmployee Name: Priya Nair\nProject: Project Atlas\n"
        "Allocation: 100%\nAllocation End: 2026-03-31\nStatus: Active",
        "resource_allocations.xlsx",
    )
    risk = cis.score_risk([], [], [], scenario_text=scenario, chunks=[chunk])
    deadline = _factor(risk, "deadline_contractual_risk")

    assert deadline["assessment_status"] == "assessed"
    assert "2026-03-31" in deadline["explanation"]
    assert deadline["citations"]
    assert deadline["citations"][0]["documentName"] == "resource_allocations.xlsx"


# ── Dependency/transition risk needs transition evidence ────────────────────


def test_missing_transition_evidence_is_not_assessed():
    chunk = _chunk(
        "leave-policy",
        "Leave Request and Balance Update Workflow. An employee submits a leave "
        "request. HR or the leave system updates the balance.",
        "leave_policy.md",
    )
    risk = cis.score_risk(
        [_system_impact(chunk)], [], [], scenario_text=LEAVE_SCENARIO, chunks=[chunk],
    )
    dependency = _factor(risk, "dependency_transition_risk")

    assert dependency["applicable"] is True
    assert dependency["assessment_status"] == "NOT ASSESSED"
    assert dependency["contribution"] is None
    assert dependency["score_points"] == 0
    assert dependency["citations"] == []
    assert "NOT FOUND IN RETRIEVED EVIDENCE" in dependency["explanation"]


def test_change_linked_cutover_evidence_is_assessed():
    chunk = _chunk(
        "leave-cutover",
        "The leave management migration requires a parallel-run cutover to the "
        "digital system during the same payroll cycle.",
        "leave_migration_plan.md",
    )
    risk = cis.score_risk(
        [_system_impact(chunk)], [], [], scenario_text=LEAVE_SCENARIO, chunks=[chunk],
    )
    dependency = _factor(risk, "dependency_transition_risk")

    assert dependency["assessment_status"] == "assessed"
    assert dependency["evidence_support"] == "partial"
    assert dependency["contribution"] > 0
    assert dependency["citations"]
    assert dependency["citations"][0]["documentName"] == "leave_migration_plan.md"


# ── The documented workflow is a first-class inferred impact ────────────────


def test_documented_workflow_is_surfaced_as_inferred_procedure_impact():
    chunk = _chunk(
        "leave-policy",
        "Leave Request and Balance Update Workflow. An employee submits a leave "
        "request. The manager reviews it and approves or rejects the request. "
        "HR or the leave system updates the balance.",
        "leave_policy.md",
    )
    elements = cis.ChangeElements(changes=LEAVE_CHANGES, entities=[])
    impacts, _ = cis.build_impact_map(
        elements, [chunk], conflicts=[], scenario=LEAVE_SCENARIO,
    )
    procedures = [impact for impact in impacts if impact["impact_type"] == "procedure"]

    assert len(procedures) == 1
    workflow = procedures[0]
    assert workflow["affected_item"] == "Leave Request and Balance Update Workflow"
    assert workflow["status"] == "inferred"
    assert workflow["link_basis"] == "documented_workflow"
    assert workflow["citation"]["documentName"] == "leave_policy.md"
    assert workflow["evidence"]
    assert workflow["relationship_supported"] is True


def test_workflow_detection_uses_the_full_scenario_not_only_extracted_changes():
    # Extraction detail varies between runs; the documented process must still
    # be linked when the change is described in full by the user.
    chunk = _chunk(
        "leave-policy",
        "Leave Request and Balance Update Workflow. An employee submits a leave "
        "request. The manager reviews it and approves or rejects the request. "
        "HR or the leave system updates the balance.",
        "leave_policy.md",
    )
    elements = cis.ChangeElements(
        changes=["Migrate the existing employee leave management process to a "
                 "centralised digital system"],
        entities=[],
    )
    impacts, _ = cis.build_impact_map(
        elements, [chunk], conflicts=[], scenario=LEAVE_SCENARIO,
    )
    procedures = [impact for impact in impacts if impact["impact_type"] == "procedure"]

    assert len(procedures) == 1
    assert procedures[0]["affected_item"] == "Leave Request and Balance Update Workflow"
    assert procedures[0]["status"] == "inferred"


def test_prose_guidance_is_not_mistaken_for_a_workflow_name():
    chunk = _chunk(
        "handbook",
        "HR Employee Handbook. Trace direct references in the HR Employee "
        "Handbook and any employee-facing process guides before migrating the "
        "employee leave process.",
        "hr_handbook.md",
    )
    elements = cis.ChangeElements(changes=LEAVE_CHANGES, entities=[])
    impacts, _ = cis.build_impact_map(
        elements, [chunk], conflicts=[], scenario=LEAVE_SCENARIO,
    )
    assert not [impact for impact in impacts if impact["impact_type"] == "procedure"]
