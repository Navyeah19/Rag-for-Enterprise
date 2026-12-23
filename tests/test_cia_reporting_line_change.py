"""Regression guards for the EMP033 reporting-line scenario.

The scenario proposes moving EMP033 from EMP021 to EMP001. The records can
confirm only the existing relationship (EMP033's allocation row names EMP021
as reporting manager) and the employees themselves. EMP001's proposed
relationship, the Project Orion allocation dependency, and the access review
are unverified. Financial, security and deadline risk must stay NOT ASSESSED.
"""

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk

SCENARIO = (
    "Hypothetical change: Move EMP033 (Security Manager) from reporting to EMP021 "
    "(Project Orion Cloud Architect) to reporting directly to EMP001. Analyze the "
    "proposed reporting-structure change using the employee directory and project "
    "allocation records. Identify the existing reporting relationship, affected "
    "employees, management responsibilities, project allocation dependencies, and "
    "potential access-control implications. Distinguish existing relationships from "
    "proposed relationships. Identify direct and indirect impacts using supporting "
    "evidence. Mark unsupported impacts and risks as unresolved or NOT ASSESSED. "
    "Generate evidence-linked dependencies and recommendations. Do not invent "
    "financial costs, deadlines, or organizational relationships."
)
CHANGES = ["Move EMP033 from reporting to EMP021 to reporting directly to EMP001"]
EXTRACTED = [
    "EMP033 (Security Manager) - reporting line change from EMP021 to EMP001",
    "EMP021 (Project Orion Cloud Architect) - loss of direct report EMP033",
    "EMP001 - addition of direct report EMP033",
    "Project allocation records - may need review",
]

EMP033_DIRECTORY = (
    "This record comes from the Employee Directory - Sheet. Employee ID: EMP033 "
    "Employee Name: Tanmay Kulshreshtha Official Email: tanmay.k@querya.ai "
    "Department: Cyber Security Designation: Security Manager Phone: +91 9876501033 "
    "Office Floor: Floor 3 Joining Date: 2018-06-10 00:00:00 Sheet: Sheet"
)
EMP033_ALLOCATION = (
    "This record comes from the Project Allocation - Sheet1. Employee ID: EMP033 "
    "Project ID: PRJ002 Project Name: Project Orion Project Role: Security Manager "
    "Allocation (%): 40 Reporting Manager: EMP021 Start Date: 2025-01-01 00:00:00 "
    "End Date: 2026-12-31 00:00:00 Status: Active Sheet: Sheet1"
)
EMP021_DIRECTORY = (
    "This record comes from the Employee Directory - Sheet. Employee ID: EMP021 "
    "Employee Name: Harsh Vardhan Official Email: harsh.vardhan@querya.ai "
    "Department: Cloud Engineering Designation: Cloud Architect Phone: +91 9876501021 "
    "Office Floor: Floor 2 Joining Date: 2018-03-30 00:00:00 Sheet: Sheet"
)
EMP001_DIRECTORY = (
    "This record comes from the Employee Directory - Sheet. Employee ID: EMP001 "
    "Employee Name: Aarav Sharma Official Email: aarav.sharma@querya.ai "
    "Department: AI Engineering Designation: VP - AI & Research Phone: +91 9876501001 "
    "Office Floor: Floor 2 Joining Date: 2018-01-15 00:00:00 Sheet: Sheet"
)
ACCESS_POLICY = (
    "data-access review. The IT Asset Register helps identify equipment assigned to "
    "the employee. Access should also be reviewed when an employee changes "
    "department, designation, project or responsibilities. The responsible owners "
    "and timing must come from approved offboarding and access-review procedures. "
    "Where those details are missing from the available source, the analyst should "
    "identify an unresolved control gap rather than invent a deadline."
)
ACCESS_CHECKLIST = (
    "Access Review and Offboarding Checklist 1. Review triggers Review access after "
    "role, team, project, or employment changes, and on a scheduled basis for "
    "sensitive systems."
)


def _chunk(chunk_id: str, filename: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        filename=filename,
        path=filename,
        text=text,
        metadata={"document_title": filename, "source_type": "data"},
    )


def _chunks() -> list[RetrievedChunk]:
    return [
        _chunk("emp033-directory", "Employee_Directory.xlsx", EMP033_DIRECTORY),
        _chunk("emp033-allocation", "project_allocation.xlsx", EMP033_ALLOCATION),
        _chunk("emp021-directory", "Employee_Directory.xlsx", EMP021_DIRECTORY),
        _chunk("emp001-directory", "Employee_Directory.xlsx", EMP001_DIRECTORY),
        _chunk(
            "security-policy",
            "03_IT_Information_Security_Policy_Revised.pdf",
            ACCESS_POLICY,
        ),
        _chunk(
            "access-checklist",
            "14_access_review_and_offboarding_checklist.pdf",
            ACCESS_CHECKLIST,
        ),
    ]


def _analysis():
    chunks = _chunks()
    elements = cis.ChangeElements(
        changes=CHANGES,
        entities=cis._normalize_scenario_entities(EXTRACTED, SCENARIO),
    )
    conflicts = cis.detect_conflicts(chunks)
    impacts, _ = cis.build_impact_map(
        elements, chunks, conflicts=conflicts, scenario=SCENARIO
    )
    resources = cis._resource_conflict_analysis(SCENARIO, chunks)
    risk = cis.score_risk(
        impacts,
        conflicts,
        elements.assumptions,
        scenario_text=SCENARIO,
        chunks=chunks,
        resource_conflicts=resources,
        change_statements=elements.changes,
    )
    return impacts, risk, conflicts, resources, elements


def _business(impacts: list[dict]) -> list[dict]:
    return [imp for imp in impacts if imp.get("item_kind") != "evidence_source"]


def _by_item(impacts: list[dict], item: str) -> dict:
    matches = [
        imp for imp in _business(impacts)
        if imp.get("affected_item", "").lower() == item.lower()
    ]
    assert matches, f"no impact entry for {item}"
    return matches[0]


def test_scenario_entities_are_concrete_not_role_descriptions():
    entities = cis._normalize_scenario_entities(EXTRACTED, SCENARIO)
    lowered = [entity.lower() for entity in entities]
    for expected in ("emp033", "emp021", "emp001", "project orion"):
        assert expected in lowered
    # A leading verb and role titles are descriptions of the employees, not
    # separate affected objects.
    assert "move emp033" not in lowered
    assert "security manager" not in lowered
    assert not any("cloud architect" in entity for entity in lowered)


def test_existing_relationship_is_confirmed_and_proposed_one_is_not():
    impacts, *_ = _analysis()

    subject = _by_item(impacts, "EMP033")
    assert subject["status"] == "confirmed"
    assert subject["relationship_supported"] is True
    assert subject["link_basis"] == "reporting_subject"

    current = _by_item(impacts, "EMP021")
    assert current["status"] == "confirmed"
    assert current["relationship_supported"] is True
    assert current["link_basis"] == "reporting_relationship"
    assert "Reporting Manager: EMP021" in current["evidence"]

    proposed = _by_item(impacts, "EMP001")
    assert proposed["status"] == "inferred"
    assert proposed["relationship_supported"] is False
    assert proposed["link_basis"] == "reporting_proposed"
    assert "unverified" in proposed["reason"].lower()
    assert "no retrieved record places them in a reporting relationship" in proposed["reason"]


def test_project_allocation_is_dependency_context_not_a_confirmed_impact():
    impacts, *_ = _analysis()
    projects = [
        imp for imp in _business(impacts)
        if imp.get("impact_type") == "project"
    ]
    assert len(projects) == 1
    project = projects[0]
    assert project["affected_item"] == "Project Orion"
    assert project["status"] == "inferred"
    assert project["relationship_supported"] is False
    assert project["link_basis"] == "allocation_dependency"
    assert "Project Name: Project Orion" in project["evidence"]
    assert "Altering" not in project["reason"]  # existing context, not a claimed change


def test_access_review_is_inferred_from_the_policy():
    impacts, *_ = _analysis()
    access = next(
        imp for imp in _business(impacts)
        if imp.get("item_category") == "access_control"
    )
    assert access["status"] == "inferred"
    assert access["relationship_supported"] is False
    assert access["related_to"] == "EMP033"
    assert "Access should also be reviewed" in access["evidence"]
    assert "03_IT_Information_Security_Policy_Revised.pdf" in access["citation"]["documentName"]


def test_manager_allocations_are_not_summed_into_the_moved_employee():
    # The live retrieval returned EMP033's allocation row twice and EMP021's
    # own 40% row alongside it; summing all three fabricated 120% for EMP033.
    chunks = [
        _chunk("emp033-directory", "Employee_Directory.xlsx", EMP033_DIRECTORY),
        _chunk("emp033-allocation-a", "project_allocation.xlsx", EMP033_ALLOCATION),
        _chunk("emp033-allocation-b", "project_allocation.xlsx", EMP033_ALLOCATION),
        _chunk(
            "emp021-allocation",
            "project_allocation.xlsx",
            "This record comes from the Project Allocation - Sheet1. Employee ID: EMP021 "
            "Project ID: PRJ002 Project Name: Project Orion Project Role: Cloud Architect "
            "Allocation (%): 40 Reporting Manager: EMP001 Start Date: 2025-01-01 00:00:00 "
            "End Date: 2026-12-31 00:00:00 Status: Active Sheet: Sheet1",
        ),
    ]
    resources = cis._resource_conflict_analysis(SCENARIO, chunks)
    assert resources["recorded_active_allocation_total_percent"] == 40.0
    assert resources["overallocation_detected"] is False
    assert all(
        record["employee_id"] == "EMP033" for record in resources["records"]
    )


def test_financial_and_deadline_factors_stay_not_assessed():
    _, risk, *_ = _analysis()
    factors = {factor["factor_key"]: factor for factor in risk["risk_factors"]}
    for key in ("financial_impact", "deadline_contractual_risk"):
        factor = factors[key]
        assert factor["assessment_status"] == "NOT ASSESSED"
        assert factor["contribution"] is None
        assert factor["citations"] == []


def test_security_factor_is_not_assessed_with_the_policy_citation():
    _, risk, *_ = _analysis()
    factors = {factor["factor_key"]: factor for factor in risk["risk_factors"]}
    security = factors["security_compliance_impact"]
    assert security["assessment_status"] == "NOT ASSESSED"
    assert security["contribution"] is None
    assert len(security["citations"]) == 1
    assert "03_IT_Information_Security_Policy_Revised.pdf" in security["citations"][0]["documentName"]


def test_decision_defers_and_keeps_the_proposed_manager_unverified():
    impacts, risk, conflicts, resources, elements = _analysis()
    decision = cis._decision_assessment(
        _business(impacts),
        conflicts,
        elements.assumptions,
        SCENARIO,
        scenario_text=SCENARIO,
        risk=risk,
    )
    assert decision["decision"] == "DEFER PENDING VALIDATION"
    assert risk["assessment_completeness"] == "partial"
    assert risk["weight_coverage"] < 1

    confirmed = {
        imp["affected_item"].lower()
        for imp in _business(impacts)
        if imp.get("status") == "confirmed" and imp.get("relationship_supported")
    }
    assert confirmed == {"emp033", "emp021"}
    assert not any(
        "emp001" in item["item"].lower() and item.get("status") == "confirmed"
        for item in decision.get("verified_findings", [])
    )
