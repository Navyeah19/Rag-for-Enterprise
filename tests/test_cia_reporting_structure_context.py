"""Regression guards for a broad project reporting-structure question.

The scenario names Project Orion and asks about its reporting structure without
naming an employee or a proposed relationship. The allocation register's
existing employee-to-manager rows may be reported as context, but none of them
is a proposed change, no employee impact is confirmed, and the graph draws only
the recorded ``reports_to`` relationships. Financial and deadline evidence that
does not state the change stays NOT ASSESSED.
"""

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk

SCENARIO = "Analyze a proposed change to Project Orion's reporting structure."
CHANGES = ["Proposed change to Project Orion's reporting structure"]
EXTRACTED = [
    "Project Orion",
    "Project Orion reporting structure",
    "Project Orion team members",
    "Project Orion documentation",
]

PORTFOLIO_BUDGET = (
    "The 2025-2026 project portfolio showcases four active initiatives: Alpha, "
    "Orion, Phoenix, and Atlas, with a total revised portfolio budget of ₹20.70 million."
)
OVERVIEW = (
    "Project Orion Overview Secure Cloud Infrastructure Project Orion targets the "
    "development of a secure and scalable cloud infrastructure, enhancing IT "
    "operations and ensuring robust security measures across the enterprise. "
    "Executive Oversight Led by EMP021, with executive sponsorship from EMP001."
)


def _piped_row(employee: str, role: str, allocation: int, manager: str) -> str:
    return (
        "This record comes from the Project Allocation - Sheet1. | "
        f"Employee ID: {employee} | Project ID: PRJ002 | Project Name: Project Orion | "
        f"Project Role: {role} | Allocation (%): {allocation} | "
        f"Reporting Manager: {manager} | Start Date: 2025-01-01 00:00:00 | "
        "End Date: 2026-12-31 00:00:00 | Status: Active | Sheet: Sheet1"
    )


def _flattened_row(employee: str, role: str, allocation: int, manager: str) -> str:
    return (
        "This record comes from the Project Allocation - Sheet1. "
        f"Employee ID: {employee} Project ID: PRJ002 Project Name: Project Orion "
        f"Project Role: {role} Allocation (%): {allocation} "
        f"Reporting Manager: {manager} Start Date: 2025-01-01 00:00:00 "
        "End Date: 2026-12-31 00:00:00 Status: Active Sheet: Sheet1"
    )


EMP033_DIRECTORY = (
    "This record comes from the Employee Directory - Sheet. Employee ID: EMP033 "
    "Employee Name: Tanmay Kulshreshtha Official Email: tanmay.k@querya.ai "
    "Department: Cyber Security Designation: Security Manager Phone: +91 9876501033 "
    "Office Floor: Floor 3 Joining Date: 2018-06-10 00:00:00 Sheet: Sheet"
)

ROWS = [
    _flattened_row("EMP021", "Cloud Architect", 40, "EMP001"),
    _piped_row("EMP022", "DevOps Engineer", 100, "EMP021"),
    _piped_row("EMP023", "Site Reliability Engineer", 100, "EMP021"),
    _piped_row("EMP024", "Kubernetes Engineer", 100, "EMP021"),
    _piped_row("EMP025", "Infrastructure Engineer", 100, "EMP021"),
    _piped_row("EMP026", "Platform Engineer", 100, "EMP021"),
    _piped_row("EMP027", "Cloud Security Engineer", 100, "EMP021"),
    _flattened_row("EMP033", "Security Manager", 40, "EMP021"),
    _piped_row("EMP034", "SOC Analyst", 100, "EMP033"),
    _piped_row("EMP035", "Security Engineer", 100, "EMP033"),
    _piped_row("EMP036", "Penetration Tester", 100, "EMP033"),
    _piped_row("EMP037", "GRC Analyst", 100, "EMP033"),
    _piped_row("EMP047", "IT Support Lead", 50, "EMP021"),
]


def _chunk(chunk_id: str, filename: str, text: str) -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        filename=filename,
        path=filename,
        text=text,
        metadata={"document_title": filename, "source_type": "data"},
    )


def _chunks() -> list[RetrievedChunk]:
    chunks = [
        _chunk(f"row-{index}", "project_allocation.xlsx", text)
        for index, text in enumerate(ROWS)
    ]
    chunks.append(_chunk("emp033-directory", "Employee_Directory.xlsx", EMP033_DIRECTORY))
    chunks.append(_chunk("overview", "Project_Orion_Overview.docx", OVERVIEW))
    chunks.append(_chunk("portfolio", "Project Portfolio.pptx", PORTFOLIO_BUDGET))
    return chunks


def _analysis():
    chunks = _chunks()
    elements = cis.ChangeElements(
        changes=CHANGES,
        entities=cis._normalize_scenario_entities(EXTRACTED, SCENARIO),
    )
    conflicts = cis.detect_conflicts(chunks)
    impacts, topics = cis.build_impact_map(
        elements, chunks, conflicts=conflicts, scenario=SCENARIO
    )
    business = [imp for imp in impacts if imp.get("item_kind") != "evidence_source"]
    resources = cis._resource_conflict_analysis(SCENARIO, chunks)
    risk = cis.score_risk(
        impacts,
        topics,
        elements.assumptions,
        scenario_text=SCENARIO,
        chunks=chunks,
        resource_conflicts=resources,
        change_statements=elements.changes,
    )
    graph, tree = cis._impact_visuals(SCENARIO, business)
    return business, resources, risk, graph, tree, elements, topics, chunks


def _by_item(impacts: list[dict], item: str) -> dict:
    matches = [
        imp for imp in impacts
        if imp.get("affected_item", "").lower() == item.lower()
    ]
    assert matches, f"no impact entry for {item}"
    return matches[0]


def test_existing_reporting_lines_are_context_not_proposed_changes():
    impacts, *_ = _analysis()

    for code in ("emp021", "emp033", "emp047"):
        impact = _by_item(impacts, code.upper())
        assert impact["contextual"] is True
        assert impact["status"] != "confirmed"
        assert impact["relationship_supported"] is False
        assert impact["link_basis"] == "reporting_structure_context"
        assert "not a proposed change" in impact["reason"]

    emp033 = _by_item(impacts, "EMP033")
    assert emp033["related_to"] == "EMP021"
    assert "Tanmay Kulshreshtha" in emp033["reason"]
    assert "Security Manager" in emp033["reason"]
    assert "40% allocation" in emp033["reason"]

    # The manager named only by the register is still part of the hierarchy.
    emp001 = _by_item(impacts, "EMP001")
    assert emp001["contextual"] is True
    assert "reporting manager" in emp001["reason"]

    assert not any(
        impact.get("status") == "confirmed" for impact in impacts
    )


def test_graph_draws_recorded_reports_to_edges_not_change_edges():
    _, _, _, graph, tree, *_ = _analysis()

    reports = [
        edge for edge in graph["edges"]
        if edge["relationship_type"] == "reports_to"
    ]
    pairs = {
        (
            next(node["label"] for node in graph["nodes"] if node["id"] == edge["source"]),
            next(node["label"] for node in graph["nodes"] if node["id"] == edge["target"]),
        )
        for edge in reports
    }
    assert ("EMP033", "EMP021") in pairs
    assert ("EMP021", "EMP001") in pairs
    assert ("EMP034", "EMP033") in pairs
    assert all(edge["line_style"] == "dotted" for edge in reports)
    assert graph["verified_edge_count"] == 0
    assert graph["context_edge_count"] == len(reports)
    assert graph["empty_message"] is None
    assert len(tree["existing_reporting_context"]) == 14
    assert all(
        impact.get("contextual") for impact in tree["existing_reporting_context"]
    )
    # Context entries never appear as unresolved change relationships.
    assert not any(
        impact.get("contextual") for impact in tree["unresolved_relationships"]
    )


def test_resource_factor_is_assessed_from_roster_without_overallocation():
    _, resources, risk, *_ = _analysis()

    assert resources["status"] == "CONTEXT ONLY"
    assert len(resources["reporting_context_records"]) == 13
    assert resources["reporting_context_project"] == "Project Orion"
    assert resources["records"] == []
    assert "overallocation_detected" not in resources

    factor = next(
        item for item in risk["risk_factors"]
        if item["factor_key"] == "resource_personnel_impact"
    )
    assert factor["assessment_status"] == "assessed"
    assert factor["evidence_support"] == "partial"
    assert factor["contribution"] is not None
    assert "neither the employee nor the relationship" in factor["explanation"]
    assert risk["weight_coverage"] > 0


def test_financial_and_deadline_evidence_stays_not_assessed():
    _, _, risk, *_ = _analysis()

    factors = {factor["factor_key"]: factor for factor in risk["risk_factors"]}
    for key in ("financial_impact", "deadline_contractual_risk"):
        factor = factors[key]
        assert factor["contribution"] is None
        assert factor["citations"] == []
        assert factor["assessment_status"] in {"NOT ASSESSED", "not applicable"}


def test_owner_extraction_never_returns_a_date_containing_row_excerpt():
    flattened = _chunk("flat", "project_allocation.xlsx", ROWS[0])
    piped = _chunk("piped", "project_allocation.xlsx", ROWS[7])

    expected = {"flat": "EMP001", "piped": "EMP021"}
    for chunk in (flattened, piped):
        owner, evidence = cis._owner_from_evidence(chunk)
        assert owner == expected[chunk.id]
        assert "Start Date" not in owner
        assert "2025-01-01" not in owner
        assert "End Date" not in owner
        assert evidence == "Reporting Manager field in project_allocation.xlsx"

    impacts, *_ = _analysis()
    actions = cis.build_actions(
        impacts, [], [], {}, _chunks(), scenario_text=SCENARIO
    )
    for action in actions:
        owner = action.get("owner") or ""
        assert "Start Date" not in owner
        assert "End Date" not in owner
        assert "00:00:00" not in owner


def test_explicit_reporting_line_scenario_is_not_treated_as_broad_context():
    explicit = (
        "Move EMP033 from reporting to EMP021 to reporting directly to EMP001."
    )
    chunks = _chunks()
    roster, projects = cis._project_reporting_roster(explicit, chunks)
    assert roster == []
    assert projects == []


def test_context_entries_are_excluded_from_change_actions_and_risks():
    impacts, resources, risk, _, _, elements, topics, chunks = _analysis()

    actions = cis.build_actions(
        impacts, topics, elements.assumptions, {}, chunks, scenario_text=SCENARIO
    )
    assert any(
        action["kind"] == "reporting_change_identification" for action in actions
    )
    # No per-employee "verify whether EMPxxx is affected" action is generated
    # for the existing reporting lines.
    assert not any(
        "EMP033' is actually affected" in action["action"] for action in actions
    )

    decision = cis._decision_assessment(
        impacts,
        topics,
        elements.assumptions,
        "compatible",
        scenario_text=SCENARIO,
        risk=risk,
    )
    assert decision["feasibility_established"] is False
    assert not any(
        "EMP033" in (finding.get("item") or "")
        for finding in decision.get("verified_findings", [])
    )
