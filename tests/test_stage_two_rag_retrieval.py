"""Regression coverage for the second-stage retrieval failures."""

import re

from backend.services.hybrid_search import hybrid_search_service
from backend.services.query_requirements import analyze_query
from backend.services.retrieval_models import RetrievalResult


SECURITY_QUERY = (
    "Suppose a new high-severity unauthorized-access incident occurs while another high-severity "
    "incident is still under investigation. Determine the recommended immediate response, "
    "escalation priorities, responsible team, and information that must be recorded. Use both "
    "the security policy and incident_log.csv. Cite the exact source records and distinguish "
    "documented procedures from recommendations."
)

ORION_QUERY = (
    "An employee working full-time on Project Orion becomes unavailable for two weeks. Analyze "
    "the potential impact on project milestones, identify possible backup employees from the "
    "available records, and recommend a mitigation plan. Clearly distinguish verified facts, "
    "assumptions, and missing information. Cite the project allocation records and relevant "
    "sprint meeting minutes."
)

MULTI_PROJECT_QUERY = (
    "List all employees assigned to Project Alpha and Project Orion. Include employee ID, role, "
    "allocation percentage, reporting manager and project status. Group by project and include "
    "exact source row references. Do not omit records from either project."
)


def _local_rerank(monkeypatch):
    """Keep focused tests offline; retrieval and final evidence assembly still run."""
    monkeypatch.setattr(
        hybrid_search_service,
        "_rerank",
        lambda query, chunks, top_k=None, **kwargs: chunks[:top_k] if top_k else chunks,
    )


def test_security_response_context_contains_incident_rows_and_policy_escalation(monkeypatch):
    _local_rerank(monkeypatch)
    result = hybrid_search_service.retrieve(
        SECURITY_QUERY,
        collection_id="enterprise",
        use_semantic=False,
        requirements=analyze_query(SECURITY_QUERY).requirements,
    )

    assert "incident_log.csv" in result.citations
    assert "03_IT_Information_Security_Policy_Revised.pdf" in result.citations
    assert "03_IT_Service_Desk_Operations_Runbook_Revised.pdf" in result.citations
    assert "05_Sprint_Meeting_Minutes_Revised.md" in result.citations
    for expected in (
        "INC001", "INC003", "INC005", "Unauthorized access attempt detected",
        "Multiple unsuccessful authentication attempts detected", "Source row",
        "general response sequence", "Escalate when a ticket", "Cyber Security for review",
    ):
        assert expected.casefold() in result.context.casefold()
    assert "data_quality_exceptions.csv" not in result.context

    from backend.services.chat_service import authoritative_security_scenario_answer, generate_workspace_answer
    answer = authoritative_security_scenario_answer(SECURITY_QUERY, result.context)
    assert answer is not None
    assert "INC003" in answer and "source row 4" in answer
    assert "p. 2, §8" in answer and "p. 3, §3" in answer
    assert "critical classification" in answer
    assert "numeric" in answer and "SLA" in answer
    assert generate_workspace_answer(SECURITY_QUERY, result.context) == answer
    from backend.services.evidence_filter import filter_by_grounding
    grounded = filter_by_grounding(result, answer, query=SECURITY_QUERY)
    assert {
        "incident_log.csv",
        "03_IT_Information_Security_Policy_Revised.pdf",
        "03_IT_Service_Desk_Operations_Runbook_Revised.pdf",
    }.issubset(set(grounded.citations))


def test_orion_context_has_complete_assignments_and_focused_milestone_evidence(monkeypatch):
    _local_rerank(monkeypatch)
    result = hybrid_search_service.retrieve(
        ORION_QUERY,
        collection_id="enterprise",
        use_semantic=False,
        requirements=analyze_query(ORION_QUERY).requirements,
    )

    assert "project_allocation.xlsx" in result.citations
    assert "Employee_Directory.xlsx" in result.citations
    assert "05_Sprint_Meeting_Minutes_Revised.md" in result.citations
    assert "| EMP050 |" in result.context
    assert "due 24-Feb-2026" in result.context
    assert "dependent" in result.context.casefold()
    assert "release approval authority" not in result.context.casefold()
    assert "expenditure increases" not in result.context.casefold()
    # The directory schema exposes designation but no skills/availability field.
    directory_context = result.context.split("SOURCE: Employee_Directory.xlsx", 1)[1].split("SOURCE:", 1)[0]
    assert "Designation" in directory_context
    assert "Skills" not in directory_context
    assert "Availability" not in directory_context

    from backend.services.chat_service import authoritative_orion_contingency_answer, generate_workspace_answer
    answer = authoritative_orion_contingency_answer(ORION_QUERY, result.context)
    assert answer is not None
    for expected in (
        "Verified facts", "Potential impact", "Missing information", "Mitigation",
        "EMP021", "EMP022", "EMP034", "EMP047", "source rows 22–28",
        "chunk 7", "no backup assignment or milestone slip is confirmed",
    ):
        assert expected.casefold() in answer.casefold()
    assert generate_workspace_answer(ORION_QUERY, result.context) == answer
    from backend.services.evidence_filter import filter_by_grounding
    grounded = filter_by_grounding(result, answer, query=ORION_QUERY)
    assert {
        "project_allocation.xlsx",
        "05_Sprint_Meeting_Minutes_Revised.md",
    }.issubset(set(grounded.citations))


def test_multi_project_roster_is_exhaustive_and_keeps_sheet_rows():
    empty = RetrievalResult(chunks=[], context="", citations=[], citation_details=[])
    structured_result = hybrid_search_service._complete_structured_retrieval(
        MULTI_PROJECT_QUERY, empty, "enterprise", None
    )
    result = hybrid_search_service._complete_membership_retrieval(
        MULTI_PROJECT_QUERY,
        structured_result,
        "enterprise",
    )

    from backend.services.chat_service import extract_authoritative_table
    table = extract_authoritative_table(result.context, MULTI_PROJECT_QUERY)
    assert table
    alpha_rows = re.findall(r"^\s*\|\s*Project Alpha\s*\|\s*EMP\d+\s*\|.*?\|\s*(\d+)\s*\|\s*$", table, re.M)
    orion_rows = re.findall(r"^\s*\|\s*Project Orion\s*\|\s*EMP\d+\s*\|.*?\|\s*(\d+)\s*\|\s*$", table, re.M)
    assert set(map(int, alpha_rows)) == {2, 3, 6, 8, 9, 10, 11, 12, 13, 14, 15, 17, 18, 29, 30, 33}
    assert set(map(int, orion_rows)) == {22, 23, 24, 25, 26, 27, 28, 34, 35, 36, 37, 38, 39, 48, 49, 50, 51}
    assert len(alpha_rows) == 16
    assert len(orion_rows) == 17
    assert len(re.findall(r"^\s*\|\s*(?:Project Alpha|Project Orion)\s*\|\s*EMP\d+\s*\|", table, re.M)) == 33
    assert "project_allocation.xlsx" in result.citations


def test_focused_scenario_evidence_survives_the_relevance_floor(monkeypatch):
    """A chat route filters after retrieving, so the builders' handoff is the contract.

    Focused scenario evidence is selected because the question names those
    sources, so its chunks carry no scores. Scored against the prose relevance
    floor the whole set fails and only one chunk is kept, which silently leaves
    the evidence gate unable to fire and the model free to answer from a single
    source.
    """
    from backend.services.chat_service import (
        authoritative_orion_contingency_answer,
        authoritative_security_scenario_answer,
    )
    from backend.services.evidence_filter import filter_by_relevance

    _local_rerank(monkeypatch)
    cases = (
        (SECURITY_QUERY, ("03_IT_Information_Security_Policy_Revised.pdf", "03_IT_Service_Desk_Operations_Runbook_Revised.pdf"), authoritative_security_scenario_answer),
        (ORION_QUERY, ("Employee_Directory.xlsx", "05_Sprint_Meeting_Minutes_Revised.md"), authoritative_orion_contingency_answer),
    )
    for query, required_sources, gate in cases:
        retrieved = hybrid_search_service.retrieve(
            query, collection_id="enterprise", use_semantic=False, requirements=analyze_query(query).requirements
        )
        kept = filter_by_relevance(retrieved)

        assert kept.exact_source_file_evidence is True
        assert set(retrieved.citations) == set(kept.citations)
        assert kept.context.strip() == retrieved.context.strip()
        for source in required_sources:
            assert source in kept.citations, (query[:40], source, kept.citations)
        # The gate reads the filtered context, exactly as the route hands it over.
        assert gate(query, kept.context) is not None

