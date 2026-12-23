"""Guard rails for CIA live-analysis false positives.

Three defects reported from a live annual-leave analysis are pinned here:
military deployment pay was priced as a cost of changing annual leave, the
casual-leave manager-notification sentence was treated as policy-change
communication, and prose describing the existing approval workflow was
promoted to a confirmed impact. Fixtures are synthetic and quote the shipped
documents; nothing is keyed to a particular analysis ID or risk score.
"""

from backend.services import change_impact_service as cis
from backend.services.retrieval_models import RetrievedChunk

SCENARIO = (
    "Change annual leave entitlement from 24 to 26 days per calendar year, "
    "effective 1 January 2027."
)
CHANGES = [
    "Annual leave entitlement increases from 24 to 26 days per calendar year",
    "Change takes effect on 1 January 2027",
]
REVISED = "02_Global_Leave_Time_Off_Policy_Revised.pdf"
OLD = "leave__policy.pdf"

MILITARY_PAY = (
    "Annual Training Leave: Reservists receive up to 10 days of paid leave per "
    "calendar year to attend mandatory annual military training or drills "
    "Enterprise Corp will make up any salary gap (differential pay) between the "
    "employee's military pay and base corporate salary for active deployments "
    "lasting up to 90 days."
)

CASUAL_NOTIFICATION = (
    "Casual leave is up to eight days per year for short-term personal needs, "
    "including appointments, family responsibilities and urgent matters; "
    "employees should notify their manager as early as reasonably possible."
)

SECTION_13 = (
    "Communication, testing and publication Before publishing a leave-policy "
    "change, HR should approve the final wording and effective date; identify "
    "employees and managers who need notification; update referenced handbook "
    "text and system configuration; prepare examples for common requests; and "
    "define treatment of already-approved future leave and existing balances."
)

WORKFLOW = (
    "Leave request and approval workflow The documented workflow is: employee "
    "submits request; reporting manager reviews it; manager approves or "
    "rejects; HR or the leave system updates the balance."
)


def _chunk(chunk_id, text, filename, page):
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
        },
        page=page,
        page_index=page - 1,
    )


def _elements():
    return cis.ChangeElements(changes=list(CHANGES), entities=[])


def _impact_map(chunks):
    impacts, _ = cis.build_impact_map(
        _elements(), chunks, conflicts=[], scenario=SCENARIO,
    )
    return [
        impact for impact in impacts
        if impact.get("item_kind") != "evidence_source"
    ]


def _by_category(impacts):
    return {
        impact["item_category"]: impact
        for impact in impacts
        if impact.get("item_category")
    }


def _factor(risk, key):
    return next(
        factor for factor in risk["risk_factors"] if factor["factor_key"] == key
    )


def test_military_pay_cannot_establish_financial_risk_for_annual_leave():
    chunk = _chunk("military-pay", MILITARY_PAY, OLD, 11)
    change_terms = cis._content_terms(CHANGES)

    assert cis._change_linked_finance_evidence(
        [chunk], change_terms, SCENARIO,
    ) is None

    risk = cis.score_risk(
        [], [], [], scenario_text=SCENARIO, chunks=[chunk],
    )
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "NOT ASSESSED"
    assert financial["contribution"] is None
    assert financial["score_points"] == 0
    assert financial["citations"] == []
    assert "military pay" not in (financial["explanation"] or "").lower()


def test_change_linked_compensation_evidence_is_still_assessed():
    chunk = _chunk(
        "leave-budget",
        "The annual leave entitlement increase adds 40,000 to payroll costs.",
        REVISED,
        4,
    )
    risk = cis.score_risk(
        [], [], [], scenario_text=SCENARIO, chunks=[chunk],
    )
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "assessed"
    assert financial["evidence_support"] == "verified"
    assert financial["contribution"] > 0
    assert financial["citations"][0]["documentName"] == REVISED


def test_military_pay_counts_only_when_the_sentence_states_the_change_effect():
    chunk = _chunk(
        "linked-differential",
        "The annual leave entitlement change increases the salary gap for "
        "active duty staff.",
        REVISED,
        11,
    )
    risk = cis.score_risk(
        [], [], [], scenario_text=SCENARIO, chunks=[chunk],
    )
    financial = _factor(risk, "financial_impact")

    assert financial["assessment_status"] == "assessed"
    assert financial["evidence_support"] == "partial"
    assert financial["contribution"] > 0


def test_casual_leave_notification_cannot_establish_communication_impact():
    impacts = _impact_map([
        _chunk("casual", CASUAL_NOTIFICATION, REVISED, 2),
    ])

    assert not [
        impact for impact in impacts
        if impact.get("item_category") == "communication"
    ]


def test_section_13_publication_requirements_supply_communication_evidence():
    impacts = _impact_map([
        _chunk("casual", CASUAL_NOTIFICATION, REVISED, 2),
        _chunk("section-13", SECTION_13, REVISED, 4),
    ])
    communication = _by_category(impacts)["communication"]

    assert communication["status"] == "confirmed"
    assert communication["evidence"] == SECTION_13
    assert "publishing a leave-policy change" in communication["evidence"]
    assert "who need notification" in communication["evidence"]
    assert communication["evidence"].endswith("existing balances.")
    assert communication["citation"]["documentName"] == REVISED
    assert communication["citation"]["pageNumber"] == 4


def test_existing_workflow_is_not_confirmed_by_entity_mention():
    impacts = _impact_map([
        _chunk("workflow", WORKFLOW, REVISED, 3),
        _chunk("section-13", SECTION_13, REVISED, 4),
    ])
    by_category = _by_category(impacts)

    assert by_category["manager_guidance"]["status"] == "inferred"
    assert by_category["hr_system"]["status"] == "confirmed"
    assert "system configuration" in by_category["hr_system"]["evidence"]
    assert "documented workflow" in by_category["manager_guidance"]["evidence"]


def test_summary_and_graph_use_the_impact_classifications():
    chunks = [
        _chunk("workflow", WORKFLOW, REVISED, 3),
        _chunk("section-13", SECTION_13, REVISED, 4),
    ]
    impacts = _impact_map(chunks)

    graph, _tree = cis._impact_visuals(SCENARIO, impacts)
    nodes = {node["id"]: node for node in graph["nodes"]}
    edges = {
        edge["target"]: edge
        for edge in graph["edges"]
        if edge.get("relationship_type") != "supported_by"
    }
    for impact in impacts:
        assert nodes[impact["id"]]["status"] == impact["status"]
        assert nodes[impact["id"]]["classification"] == impact["status"]
        if impact["id"] in edges:
            assert edges[impact["id"]]["status"] == impact["status"]

    risk = cis.score_risk(
        impacts, [], [], scenario_text=SCENARIO, chunks=chunks,
    )
    summary = cis._executive_summary(
        SCENARIO,
        {"recommendation_code": "DEFER PENDING VALIDATION"},
        risk,
        impacts,
        [],
        chunks,
    )
    text = summary["overall_assessment"]
    assert "directly establish an effect on" in text
    established = text.split("directly establish an effect on", 1)[1].split(".", 1)[0]
    confirmed = [
        impact["affected_item"] for impact in impacts
        if impact["status"] == "confirmed"
    ]
    unconfirmed = [
        impact["affected_item"] for impact in impacts
        if impact["status"] != "confirmed"
    ]
    assert confirmed and any(item in established for item in confirmed)
    for item in unconfirmed:
        assert item not in established
