"""Change Impact & Risk Analyzer — grounding regressions for the five
manually-reported failure classes (unnamed-employee transfer, backup retention
90→30 days, deployment without regression tests or verified rollback, CNT001
vendor termination with Alpha/Orion dependencies, budget alert threshold
85→95%).

Every expectation is derived from what the fixture documents literally say:
statuses, citations, evidence snippets and owners must be supportable from the
seeded corpus, and decoy documents (leave policy with the only "90 days",
unrelated risk register, different-vendor relationships) must never be
confirmed. Retrieval runs offline over a seeded BM25 cache; the LLM is
disabled.
"""

import json

import pytest

from backend.config import settings
from backend.services import change_impact_service as cis
from backend.services import entity_grounding, hybrid_search as hs
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk

# ── Fixture corpus ───────────────────────────────────────────────────────────

DIRECTORY_AI_RECORD = {
    "id": "dir:001",
    "text": (
        "This record comes from the Employee Directory - Sheet.\n"
        "Employee ID: EMP701\n"
        "Employee Name: Arjun Mehta\n"
        "Official Email: arjun.mehta@querya.ai\n"
        "Department: AI Engineering\n"
        "Assigned Team: AI Engineering\n"
        "Reporting Manager: Priya Sharma"
    ),
    "filename": "employee_directory.xlsx",
    "path": "employee_directory.xlsx",
    "metadata": {
        "document_title": "Employee Directory",
        "source_type": "data",
        "filename": "employee_directory.xlsx",
    },
}

DIRECTORY_DA_RECORD = {
    "id": "dir:002",
    "text": (
        "This record comes from the Employee Directory - Sheet.\n"
        "Employee ID: EMP702\n"
        "Employee Name: Neha Kapoor\n"
        "Official Email: neha.kapoor@querya.ai\n"
        "Department: Data Analytics\n"
        "Assigned Team: Data Analytics\n"
        "Reporting Manager: Priya Sharma"
    ),
    "filename": "employee_directory.xlsx",
    "path": "employee_directory.xlsx",
    "metadata": {
        "document_title": "Employee Directory",
        "source_type": "data",
        "filename": "employee_directory.xlsx",
    },
}

OCR_CARD_RECORD = {
    "id": "ocr:001",
    "text": (
        "[Visual Evidence] **Data Extraction from Image (OCR)**\n"
        "**Employee Identification Card**\n"
        "- **Name:** Ananya Rao\n"
        "- **Employee ID:** EMP013\n"
        "- **Department:** AI Engineering"
    ),
    "filename": "08_ocr_image.png",
    "path": "08_ocr_image.png",
    "metadata": {
        "document_title": "Employee Identification Card",
        "source_type": "image",
        "filename": "08_ocr_image.png",
    },
}

LEAVE_DECOY_RECORD = {
    "id": "leave:001",
    "text": (
        "Global Leave and Time Off Policy.\n"
        "Military pay applies to deployments lasting up to 90 days.\n"
        "When the primary approver is unavailable, the backup approver "
        "approves leave requests."
    ),
    "filename": "global_leave_policy.md",
    "path": "global_leave_policy.md",
    "metadata": {
        "document_title": "Global Leave and Time Off Policy",
        "source_type": "document",
        "filename": "global_leave_policy.md",
    },
}

BACKUP_PLAN_RECORD = {
    "id": "backup:001",
    "text": (
        "REVIEW REQUIRED Page 2 of 5 Backup and Recovery Operations Plan "
        "— continued Document ID: DEMO-004 Page 2 of 5 Owner: Infrastructure\n"
        "2. Backup design, protection and retention. Select backup frequency "
        "and coverage according to data change rate, criticality and "
        "retention objectives.\n"
        "3. Restore testing. Restore tests are performed quarterly and "
        "results are recorded.\n"
        "4. Approvals. Changes to backup configuration require infrastructure "
        "owner approval."
    ),
    "filename": "backup_recovery_plan.pdf",
    "path": "backup_recovery_plan.pdf",
    "metadata": {
        "document_title": "Backup and Recovery Operations Plan",
        "source_type": "document",
        "filename": "backup_recovery_plan.pdf",
    },
}

RUNBOOK_V1_RECORD = {
    "id": "runbook:v1",
    "text": (
        "Software Release and Deployment Runbook.\n"
        "The runbook requires a verified rollback plan before any deployment "
        "approval.\n"
        "Release readiness: a release candidate needs completed regression "
        "tests and owner sign-off."
    ),
    "filename": "release_runbook_v1.pdf",
    "path": "release_runbook_v1.pdf",
    "metadata": {
        "document_title": "Software Release and Deployment Runbook",
        "source_type": "document",
        "filename": "release_runbook_v1.pdf",
    },
}

RUNBOOK_V2_RECORD = {
    "id": "runbook:v2",
    "text": (
        "Software Release Deployment Runbook Revised.\n"
        "A deployment may proceed without a verified rollback plan when the "
        "change is minor.\n"
        "Post-deployment verification: use the rollback or mitigation plan "
        "when verification fails."
    ),
    "filename": "release_runbook_v2.pdf",
    "path": "release_runbook_v2.pdf",
    "metadata": {
        "document_title": "Software Release Deployment Runbook Revised",
        "source_type": "document",
        "filename": "release_runbook_v2.pdf",
    },
}

SRS_RECORD = {
    "id": "srs:001",
    "text": (
        "System Functional Requirements.\n"
        "Release acceptance requires regression tests, migration and rollback "
        "instructions, operational monitoring, user documentation and owner "
        "sign-off.\n"
        "FR-01.1: Ingest and display budget utilization, year-to-date spend "
        "and remaining balance for active projects.\n"
        "FR-01.2: Flag projects exceeding 85% budget utilization."
    ),
    "filename": "software_requirements_spec.pdf",
    "path": "software_requirements_spec.pdf",
    "metadata": {
        "document_title": "Software Requirements Specification",
        "source_type": "document",
        "filename": "software_requirements_spec.pdf",
    },
}

VENDOR_REGISTER_COVERAGE_RECORD = {
    "id": "vendor:reg2",
    "text": (
        "Vendor Contract & Service Agreement Register.\n"
        "2. Contract CNT001 — Vertex Cloud Services. Service coverage "
        "includes compute infrastructure, cloud storage, network services "
        "and backup services.\n"
        "Applicable projects: PRJ001 Project Alpha and PRJ002 Project Orion."
    ),
    "filename": "vendor_service_register.docx",
    "path": "vendor_service_register.docx",
    "metadata": {
        "document_title": "Vendor Contract & Service Agreement Register",
        "source_type": "document",
        "filename": "vendor_service_register.docx",
    },
}

VENDOR_REGISTER_RELATIONSHIPS_RECORD = {
    "id": "vendor:reg10",
    "text": (
        "10. Vendor-to-project relationships.\n"
        "CNT001 supports PRJ001 Project Alpha and PRJ002 Project Orion.\n"
        "CNT002 supports PRJ003 Project Delta."
    ),
    "filename": "vendor_service_register.docx",
    "path": "vendor_service_register.docx",
    "metadata": {
        "document_title": "Vendor Contract & Service Agreement Register",
        "source_type": "document",
        "filename": "vendor_service_register.docx",
    },
}

VENDOR_REGISTER_EXIT_RECORD = {
    "id": "vendor:reg17",
    "text": (
        "17. Termination checklist.\n"
        "Before contract termination verify workloads, export data, confirm "
        "SLAs and the migration plan.\n"
        "This summary does not prove which workloads currently use each "
        "service."
    ),
    "filename": "vendor_service_register.docx",
    "path": "vendor_service_register.docx",
    "metadata": {
        "document_title": "Vendor Contract & Service Agreement Register",
        "source_type": "document",
        "filename": "vendor_service_register.docx",
    },
}

VENDOR_CONTRACT_RECORD = {
    "id": "vendor:cnt001",
    "text": (
        "Cloud Infrastructure and Platform Services Contract.\n"
        "Contract CNT001 — Vertex Cloud Services.\n"
        "Contract period 01-Jan-2025 to 31-Dec-2026."
    ),
    "filename": "vendor_contract.docx",
    "path": "vendor_contract.docx",
    "metadata": {
        "document_title": "Vendor Contract CNT001",
        "source_type": "document",
        "filename": "vendor_contract.docx",
    },
}

RISK_REGISTER_DECOY_RECORD = {
    "id": "risk:001",
    "text": (
        "Enterprise Risk Register.\n"
        "R-01: data center outage risk.\n"
        "R-02: vendor lock-in risk for other suppliers.\n"
        "R-03: penalty clauses in unrelated agreements."
    ),
    "filename": "risk_register.md",
    "path": "risk_register.md",
    "metadata": {
        "document_title": "Enterprise Risk Register",
        "source_type": "document",
        "filename": "risk_register.md",
    },
}

MINUTES_RECORD = {
    "id": "minutes:001",
    "text": (
        "Sprint Meeting Minutes.\n"
        "The team reviewed unresolved alerts and dashboard thresholds.\n"
        "Additional testing is planned for infrastructure changes."
    ),
    "filename": "sprint_minutes.md",
    "path": "sprint_minutes.md",
    "metadata": {
        "document_title": "Sprint Meeting Minutes",
        "source_type": "document",
        "filename": "sprint_minutes.md",
    },
}

# ── Security incident fixture (INC003 and related policies) ─────────────────

INC003_RECORD = {
    "id": "inc:003",
    "text": (
        "Incident Log.\n"
        "Incident ID: INC003\n"
        "Type: Unauthorized Access Attempt\n"
        "Severity: Medium\n"
        "Status: Resolved\n"
        "Date: 2025-09-15\n"
        "Description: An unauthorized access attempt was detected on the internal "
        "HR reporting service. The attempt was blocked before any data was accessed. "
        "No employee information was exposed. Investigation confirmed the attempt "
        "originated from an external IP address."
    ),
    "filename": "incident_log.xlsx",
    "path": "incident_log.xlsx",
    "metadata": {
        "document_title": "Incident Log",
        "source_type": "data",
        "filename": "incident_log.xlsx",
    },
}

SECURITY_POLICY_RECORD = {
    "id": "security:001",
    "text": (
        "Information Security Policy.\n"
        "All security incidents must be reported to the Cyber Security team within "
        "24 hours of discovery. Unauthorized access attempts require immediate "
        "containment, forensic analysis, and notification of affected stakeholders. "
        "Incidents involving potential employee data exposure require escalation to "
        "the Chief Information Security Officer."
    ),
    "filename": "security_policy.md",
    "path": "security_policy.md",
    "metadata": {
        "document_title": "Information Security Policy",
        "source_type": "document",
        "filename": "security_policy.md",
    },
}

INCIDENT_RESPONSE_PROCEDURE = {
    "id": "irp:001",
    "text": (
        "Incident Response Procedure.\n"
        "Step 1: Contain the incident by isolating affected systems.\n"
        "Step 2: Preserve evidence and initiate forensic analysis.\n"
        "Step 3: Assess scope and identify affected data types.\n"
        "Step 4: Notify stakeholders according to severity level.\n"
        "Step 5: Remediate vulnerabilities and restore services.\n"
        "Step 6: Conduct post-incident review and update procedures."
    ),
    "filename": "incident_response_procedure.md",
    "path": "incident_response_procedure.md",
    "metadata": {
        "document_title": "Incident Response Procedure",
        "source_type": "document",
        "filename": "incident_response_procedure.md",
    },
}

ACCESS_CONTROL_POLICY = {
    "id": "access:001",
    "text": (
        "Access Control Policy.\n"
        "Access to employee information systems requires role-based authorization. "
        "All access attempts are logged and monitored. Privileged access requires "
        "manager approval and is subject to quarterly review. Access revocation "
        "must occur within 24 hours of employee termination."
    ),
    "filename": "access_control_policy.md",
    "path": "access_control_policy.md",
    "metadata": {
        "document_title": "Access Control Policy",
        "source_type": "document",
        "filename": "access_control_policy.md",
    },
}

PROJECT_ORION_RECORD = {
    "id": "project:orion",
    "text": (
        "Project Orion Charter.\n"
        "Project ID: PRJ002\n"
        "Project Name: Orion\n"
        "Description: Customer data analytics platform.\n"
        "Infrastructure: Hosted on enterprise cloud infrastructure.\n"
        "Data: Stores customer analytics data only; no employee PII."
    ),
    "filename": "project_orion.md",
    "path": "project_orion.md",
    "metadata": {
        "document_title": "Project Orion Charter",
        "source_type": "document",
        "filename": "project_orion.md",
    },
}


def _fixture_records() -> list[dict]:
    return [
        DIRECTORY_AI_RECORD,
        DIRECTORY_DA_RECORD,
        OCR_CARD_RECORD,
        LEAVE_DECOY_RECORD,
        BACKUP_PLAN_RECORD,
        RUNBOOK_V1_RECORD,
        RUNBOOK_V2_RECORD,
        SRS_RECORD,
        VENDOR_REGISTER_COVERAGE_RECORD,
        VENDOR_REGISTER_RELATIONSHIPS_RECORD,
        VENDOR_REGISTER_EXIT_RECORD,
        VENDOR_CONTRACT_RECORD,
        RISK_REGISTER_DECOY_RECORD,
        MINUTES_RECORD,
        INC003_RECORD,
        SECURITY_POLICY_RECORD,
        INCIDENT_RESPONSE_PROCEDURE,
        ACCESS_CONTROL_POLICY,
        PROJECT_ORION_RECORD,
    ]


@pytest.fixture()
def impact_service(tmp_path, monkeypatch):
    """Offline analyzer: seeded BM25 corpus, no semantic search, no LLM."""
    cache = BM25CorpusCache(str(tmp_path / "bm25_corpus.json"))
    cache.replace_collection("enterprise", _fixture_records())
    service = HybridSearchService(cache)

    changed = {
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)

    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()
    try:
        yield service
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def _analyze(service, scenario, **kwargs):
    return cis.analyze_change_impact(scenario, **kwargs)


def _by_item(analysis, item: str) -> dict | None:
    for impact in analysis["impact_map"]:
        if impact["affected_item"].lower() == item.lower():
            return impact
    return None


def _serialized(analysis) -> str:
    return json.dumps(analysis, default=str).lower()


def _assert_no_confirmed_without_chunk(analysis) -> None:
    for impact in analysis["impact_map"]:
        if impact["status"] == "confirmed":
            assert impact["chunk_id"] is not None
            assert impact["evidence"]


def _assert_evidence_supports_links(analysis) -> None:
    """Every confirmed impact's evidence text must contain the change terms
    its reason claims (stemmed containment), so citations stay relevant."""
    for impact in analysis["impact_map"]:
        if impact["status"] != "confirmed":
            continue
        evidence_terms = cis._content_terms([impact["evidence"] or ""])
        overlap = set(impact["matched_change_terms"]) & evidence_terms
        assert len(overlap) >= 1, (
            f"evidence for {impact['affected_item']} does not contain the "
            f"claimed change terms {impact['matched_change_terms']}"
        )


# ── Unnamed-employee transfer: identity prevention ──────────────────────────


def test_unnamed_employee_transfer_never_attributes_a_directory_person(impact_service):
    analysis = _analyze(
        impact_service,
        "What if an employee transfers from the AI Engineering department "
        "to the Data Analytics department? Which teams, documents and access "
        "rights are affected?",
    )
    # Attribution surfaces (impact claims, actions, limitations) must never
    # name a directory person or their identifiers. Citations intentionally
    # include the raw retrieved source text, so they are not attribution.
    attribution_text = json.dumps(
        {
            "impacts": [
                {
                    "affected_item": impact["affected_item"],
                    "reason": impact["reason"],
                    "evidence": impact["evidence"],
                    "confidence_reason": impact["confidence_reason"],
                    "owner": impact.get("owner"),
                }
                for impact in analysis["impact_map"]
            ],
            "actions": [
                {"owner": action["owner"], "rationale": action["rationale"]}
                for action in analysis["action_checklist"]
            ],
            "limitations": analysis["limitations"],
        },
        default=str,
    ).lower()
    for name in ("arjun mehta", "neha kapoor", "ananya rao", "priya sharma", "emp701", "emp702", "emp013"):
        assert name not in attribution_text, (
            f"analysis attributed the directory person/identifier {name!r} to a "
            "scenario that never names anyone"
        )
    ai = _by_item(analysis, "AI Engineering")
    assert ai is not None and ai["status"] == "confirmed"
    assert ai["confidence"] != "high"
    assert "person record" in ai["reason"]
    assert "does not identify anyone as the subject" in ai["reason"]
    da = _by_item(analysis, "Data Analytics")
    assert da is not None and da["status"] == "confirmed"
    assert "person record" in da["reason"]
    joined = " ".join(analysis["limitations"]).lower()
    assert "affected employee is unknown" in joined
    for action in analysis["action_checklist"]:
        assert action["owner"] == "Not established by evidence" or action["kind"] == "approval_gate"
        assert action["owner_evidence"] is None


def test_ocr_and_json_employee_records_count_as_person_records():
    def _chunk(text, filename):
        return RetrievedChunk(
            id="x", text=text, filename=filename, path=filename, metadata={},
        )

    assert cis._is_person_record(_chunk(
        "- **Name:** Ananya Rao\n- **Employee ID:** EMP013\n- **Department:** AI Engineering",
        "card.png",
    ))
    assert cis._is_person_record(_chunk(
        '{\n  "name": "Navya Sharma",\n  "email": "navya@example.com",\n  "department": "Engineering"\n}',
        "directory_service.py",
    ))
    assert cis._is_person_record(_chunk(
        "Employee ID: EMP701\nEmployee Name: Arjun Mehta\nDepartment: AI Engineering",
        "employee_directory.xlsx",
    ))
    # A name-like line without any second identifying field is not a person
    # record (runbook YAML steps, config keys).
    assert not cis._is_person_record(_chunk(
        "- name: Deploy frontend\n  command: npm run build",
        "pipeline.yml",
    ))
    assert cis._person_names_in_evidence([
        _chunk("**Name:** Ananya Rao", "card.png"),
        _chunk('"name": "Navya Sharma",', "service.py"),
    ]) == {"ananya rao", "navya sharma"}


# ── Backup retention 90→30 days ──────────────────────────────────────────────


def test_backup_retention_confirms_the_backup_plan_not_the_leave_decoy(impact_service):
    analysis = _analyze(
        impact_service,
        "We plan to change backup retention from 90 days to 30 days. What is affected?",
    )
    plan = _by_item(analysis, "backup_recovery_plan.pdf")
    assert plan is not None and plan["status"] == "confirmed"
    assert "retention" in (plan["evidence"] or "").lower()
    # The only "90 days" in the corpus is the leave policy's military clause;
    # the "backup approver" line lives in a different sentence, so the leave
    # policy must never be confirmed for this change.
    assert _by_item(analysis, "global_leave_policy.md") is None
    for impact in analysis["impact_map"]:
        if impact["affected_item"] == "global_leave_policy.md":
            assert impact["status"] != "confirmed"
    # The snippet shows operative content, not the PDF running header.
    assert "page 2 of 5" not in (plan["evidence"] or "").lower()
    assert "backup design" in (plan["evidence"] or "").lower()
    # Nothing may claim the current retention is a documented number: the
    # plan states no retention values.
    assert "90 days" not in (plan["evidence"] or "").lower()
    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_backup_paraphrase_still_confirms_the_backup_plan(impact_service):
    analysis = _analyze(
        impact_service,
        "Reduce backup retention from 90 days to 30 days.",
    )
    plan = _by_item(analysis, "backup_recovery_plan.pdf")
    assert plan is not None and plan["status"] == "confirmed"
    assert _by_item(analysis, "global_leave_policy.md") is None


# ── Deployment without regression tests or verified rollback ────────────────


def test_deployment_without_retests_conflicts_and_confirms_runbooks(impact_service):
    analysis = _analyze(
        impact_service,
        "What happens if we deploy a release without completed regression "
        "testing or a verified rollback plan?",
    )
    assert analysis["evidence"]["situation"] == "conflict"
    sources = {
        source
        for conflict in analysis["evidence"]["conflicts"]
        for source in conflict["sources"]
    }
    assert "release_runbook_v1.pdf" in sources
    assert "release_runbook_v2.pdf" in sources
    for filename in ("release_runbook_v1.pdf", "release_runbook_v2.pdf", "software_requirements_spec.pdf"):
        impact = _by_item(analysis, filename)
        assert impact is not None, f"expected {filename} in the impact map"
        assert impact["item_kind"] == "evidence_source"
        expected_status = "unresolved" if impact["conflict"] else "confirmed"
        assert impact["status"] == expected_status
        assert impact["evidence"]
    assert analysis["risk_assessment"]["conflicts_detected"] >= 1
    assert analysis["risk_assessment"]["evidence_confidence"] == "LOW"
    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_deployment_paraphrase_keeps_release_governance_visible(impact_service):
    analysis = _analyze(
        impact_service,
        "Deploying a release without completed regression tests or a "
        "verified rollback plan.",
    )
    impact = _by_item(analysis, "release_runbook_v1.pdf")
    assert impact is not None and impact["status"] == "unresolved"
    assert impact["item_kind"] == "evidence_source"
    assert "regression" in (impact["evidence"] or "").lower() or "rollback" in (impact["evidence"] or "").lower()


# ── Vendor contract CNT001 termination ───────────────────────────────────────


def test_cnt001_termination_confirms_register_and_surfaces_dependencies(impact_service):
    analysis = _analyze(
        impact_service,
        "What is the impact of terminating vendor contract CNT001 with "
        "Vertex Cloud Services?",
    )
    assert "CNT001" in analysis["evidence"]["queries"], (
        "an entity-focused query for the contract code must run so register "
        "sections that only name the code are retrieved"
    )
    cnt = _by_item(analysis, "CNT001")
    assert cnt is not None and cnt["status"] == "confirmed"
    assert cnt["citation"]["documentName"] == "vendor_service_register.docx"
    vertex = _by_item(analysis, "Vertex Cloud Services")
    assert vertex is not None and vertex["status"] == "confirmed"
    for related in ("PRJ001 Project Alpha", "PRJ002 Project Orion"):
        impact = _by_item(analysis, related)
        assert impact is not None, f"expected dependency impact for {related}"
        assert impact["status"] == "inferred"
        assert impact["confidence"] == "low"
        assert "documented relationship with CNT001" in impact["reason"]
        assert impact["citation"]["documentName"] == "vendor_service_register.docx"
    # Other vendors' relationships and the risk-register decoy must not leak
    # into any claim (impacts, actions, limitations). Citations intentionally
    # include raw retrieved source text, so they are checked at the claim
    # level instead.
    claim_text = json.dumps(
        {
            "impacts": analysis["impact_map"],
            "actions": analysis["action_checklist"],
            "limitations": analysis["limitations"],
            "conflicts": analysis["evidence"]["conflicts"],
        },
        default=str,
    ).lower()
    assert "project delta" not in claim_text
    assert "outage" not in claim_text
    assert "penalty" not in claim_text
    assert _by_item(analysis, "risk_register.md") is None
    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_vertex_termination_separates_scope_potential_impact_and_unknowns(impact_service):
    analysis = _analyze(
        impact_service,
        "Terminate the Vertex Cloud Services contract. A migration project for an "
        "alternative cloud provider will start. Assess the impact on operational "
        "teams and active projects.",
    )
    risk = analysis["risk_assessment"]
    vendor = risk["vendor_context"]
    assert vendor["is_vendor_change"] is True
    assert "compute infrastructure" in (vendor["confirmed_service_scope"] or "")
    assert vendor["operational_disruption"]["status"] == "potential"
    assert "potential consequence" in vendor["operational_disruption"]["potential_consequence"]
    assert vendor["notice_period"]["status"] == "NOT VERIFIED"
    assert vendor["notice_period"]["duration"] is None
    assert set(vendor["project_links"]) == {"Project Alpha", "Project Orion"}
    assert vendor["dependencies_unverified"] is True
    assert vendor["vendor_name"] == "Vertex Cloud Services"

    operational = next(
        factor for factor in risk["risk_factors"]
        if factor["factor_key"] == "operational_impact"
    )
    assert operational["evidence_support"] == "partial"
    assert "potential consequence, not a confirmed one" in operational["explanation"]
    dependency = next(
        factor for factor in risk["risk_factors"]
        if factor["factor_key"] == "dependency_transition_risk"
    )
    assert dependency["assessment_status"] == "NOT ASSESSED"
    assert "NOT FOUND IN RETRIEVED EVIDENCE" in dependency["explanation"]
    deadline = next(
        factor for factor in risk["risk_factors"]
        if factor["factor_key"] == "deadline_contractual_risk"
    )
    assert deadline["assessment_status"] == "NOT ASSESSED"
    assert "NOT VERIFIED" in deadline["explanation"]

    decision = analysis["decision_assessment"]
    assert decision["recommendation_code"] == "DEFER PENDING VALIDATION"
    assert "potential consequence" in decision["recommendation"]
    assert "NOT VERIFIED" in decision["recommendation"]

    summary = analysis["executive_summary"]
    consequence_text = " ".join(summary["business_consequences"])
    assert "No confirmed business consequence" not in consequence_text
    assert "Confirmed:" in consequence_text
    assert "Potential, not confirmed:" in consequence_text
    assert "Unknown: the exact notice period" in consequence_text
    assert "potential consequence, not a confirmed one" in summary["main_reason"]
    assert "NOT FOUND IN RETRIEVED EVIDENCE" in summary["main_reason"]
    assert "rollback readiness" in summary["management_conclusion"]

    direct_text = " ".join(analysis["direct_answer"]["explanation"])
    assert "No retrieved record directly establishes" not in direct_text
    assert "Potential consequence, not confirmed" in direct_text

    action_text = " ".join(action["action"].lower() for action in analysis["action_checklist"])
    for expected in ("dependencies", "notice", "replacement", "migration", "rollback"):
        assert expected in action_text
    assert "actually depends on the changed service" not in action_text

    diagnostics = analysis["diagnostics"]
    assert diagnostics["risk_score_unrounded"] is not None
    assert diagnostics["risk_score_display"] == round(diagnostics["risk_score_unrounded"])
    assert diagnostics["risk_score_display"] == risk["score"]
    assert "rounded to the nearest integer" in diagnostics["risk_score_display_note"]
    assert diagnostics["vendor_disruption_status"] == "potential"
    assert diagnostics["notice_period_status"] == "NOT VERIFIED"
    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_cnt001_paraphrase_surfaces_the_same_dependencies(impact_service):
    analysis = _analyze(
        impact_service,
        "Terminate the CNT001 contract with Vertex Cloud Services. Which "
        "projects are affected?",
    )
    cnt = _by_item(analysis, "CNT001")
    assert cnt is not None and cnt["status"] == "confirmed"
    assert _by_item(analysis, "PRJ001 Project Alpha") is not None
    assert _by_item(analysis, "PRJ002 Project Orion") is not None


# ── Budget alert threshold 85→95 ─────────────────────────────────────────────


def test_budget_threshold_confirms_srs_with_the_documented_requirement(impact_service):
    analysis = _analyze(
        impact_service,
        "What if the project budget alert threshold changes from 85% to 95% "
        "utilization? Which requirements, dashboard components and "
        "notifications could be affected?",
    )
    srs = _by_item(analysis, "software_requirements_spec.pdf")
    assert srs is not None and srs["status"] == "confirmed"
    assert "85%" in (srs["evidence"] or "")
    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_budget_threshold_paraphrase_keeps_srs_confirmed(impact_service):
    analysis = _analyze(
        impact_service,
        "Raise the project budget alert threshold from 85% to 95% utilization.",
    )
    srs = _by_item(analysis, "software_requirements_spec.pdf")
    assert srs is not None and srs["status"] == "confirmed"


# ── Unit-level regressions for the grounding helpers ─────────────────────────


def test_stem_matches_inflections():
    assert cis._stem("transfers") == cis._stem("transfer")
    assert cis._stem("termination") == cis._stem("terminating")
    assert cis._stem("deployment") == "deploy"
    assert cis._stem("analytics") == "analytic"


def test_deploy_scenario_verb_is_recognized():
    elements = cis._heuristic_extraction(
        "What happens if we deploy a release without completed regression "
        "testing or a verified rollback plan?",
        [],
    )
    assert elements.changes, "deploy scenarios must yield a change statement"


def test_related_items_are_split_on_connectors():
    items = cis._related_items_in_sentence(
        "CNT001 supports PRJ001 Project Alpha and PRJ002 Project Orion.",
        "CNT001",
    )
    assert items == ["PRJ001 Project Alpha", "PRJ002 Project Orion"]
    # Sentences without relationship wording spawn nothing.
    assert cis._related_items_in_sentence(
        "The review also covered CNT001 and the risk register.",
        "CNT001",
    ) == []


# ── Hypothetical security incident separation ───────────────────────────────────


def test_hypothetical_unauthorized_access_keeps_historical_incident_separate(impact_service):
    """Regression for: hypothetical incident must not be conflated with INC003."""
    analysis = _analyze(
        impact_service,
        "What if a security incident involves unauthorized access to employee "
        "information? Which teams, policies, and systems are affected?",
    )

    # INC003 must not be presented as the hypothetical incident
    claim_text = json.dumps(
        {
            "impacts": [
                {
                    "affected_item": impact["affected_item"],
                    "reason": impact["reason"],
                    "evidence": impact["evidence"],
                    "confidence_reason": impact["confidence_reason"],
                }
                for impact in analysis["impact_map"]
            ],
            "actions": [
                {"action": action["action"], "rationale": action["rationale"]}
                for action in analysis["action_checklist"]
            ],
            "limitations": analysis["limitations"],
        },
        default=str,
    ).lower()

    # Forbidden phrases that would conflate historical with hypothetical
    forbidden_phrases = [
        "inc003 is the hypothetical",
        "inc003 caused the hypothetical",
        "inc003 is the new incident",
        "this is inc003",
        "the incident is inc003",
        "confirmed exposure",
    ]

    for phrase in forbidden_phrases:
        assert phrase not in claim_text, (
            f"analysis conflates historical incident with hypothetical: found '{phrase}'"
        )

    assert "employee information was exposed" not in claim_text or (
        "incident_log.xlsx" in claim_text
        and "inc003" in claim_text
        and "no employee information was exposed" in claim_text
    ), "Historical incident evidence must preserve the explicit no-exposure finding"
    assert "data was accessed" not in claim_text or (
        "incident_log.xlsx" in claim_text
        and "inc003" in claim_text
        and "before any data was accessed" in claim_text
    ), "Historical incident evidence must preserve the blocked-access qualifier"

    # If INC003 appears, it must be clearly labeled as historical
    inc003_impact = _by_item(analysis, "INC003")
    if inc003_impact is not None:
        assert "historical" in inc003_impact["reason"].lower() or (
            "resolved" in (inc003_impact["evidence"] or "").lower()
        ), "INC003 must be labeled as historical if cited"
        assert inc003_impact["status"] in {"inferred", "hypothetical", "unresolved"}, (
            "Historical incident should not be confirmed as a direct impact of a "
            "hypothetical scenario unless evidence directly links them"
        )

    # Project Orion should be retrievable as potentially affected by cloud infrastructure
    orion = _by_item(analysis, "Project Orion")
    # This is optional: only assert if it appears
    if orion is not None:
        # The evidence should show it's on cloud infrastructure, not that it's affected
        assert orion["status"] in {"inferred", "hypothetical", "unresolved"}, (
            "Project Orion's relationship to cloud infrastructure is inferred, "
            "not confirmed as affected by the hypothetical incident"
        )

    # Security policies should be retrievable for response guidance
    security_policy = _by_item(analysis, "security_policy.md")
    irp = _by_item(analysis, "incident_response_procedure.md")
    access_policy = _by_item(analysis, "access_control_policy.md")

    # At least one security document should be retrieved
    assert any(
        doc is not None for doc in [security_policy, irp, access_policy]
    ), "Security policy documents should be retrievable for incident response guidance"

    # Actions should reference documented procedures where evidence exists
    documented_actions = [
        action for action in analysis["action_checklist"]
        if action["owner_evidence"] or action["kind"] == "confirmed_impact"
    ]

    # Limitations should mention missing specific information
    limitations_text = " ".join(analysis["limitations"]).lower()
    assert (
        "hypothetical" in limitations_text
        or "missing" in limitations_text
        or "no evidence" in limitations_text
    ), "Limitations should acknowledge the hypothetical nature or missing evidence"

    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_hypothetical_incident_does_not_invent_exposure_or_affected_employees(impact_service):
    """Regression for: must not fabricate data exposure or affected employee count."""
    analysis = _analyze(
        impact_service,
        "What if a security incident exposes employee information? How should "
        "we respond?",
    )

    claim_text = json.dumps(
        {
            "impacts": [
                {
                    "affected_item": impact["affected_item"],
                    "reason": impact["reason"],
                    "evidence": impact["evidence"],
                }
                for impact in analysis["impact_map"]
            ],
            "actions": [
                {"action": action["action"], "rationale": action["rationale"]}
                for action in analysis["action_checklist"]
            ],
        },
        default=str,
    ).lower()

    # Must not fabricate specific details not in evidence
    fabrications = [
        "x employees affected",
        "employee records were exposed",
        "confirmed breach",
        "data was stolen",
        "personal information was compromised",
        "affected employees are",
    ]

    for fabrication in fabrications:
        assert fabrication not in claim_text, (
            f"analysis fabricates unverified detail: found '{fabrication}'"
        )

    # Should not claim specific employee PII was exposed unless evidence says so
    assert "employee information was exposed" not in claim_text or (
        "incident_log.xlsx" in claim_text
        and "inc003" in claim_text
        and "no employee information was exposed" in claim_text
    ), "Must not claim exposure unless evidence explicitly states it"

    _assert_no_confirmed_without_chunk(analysis)


def test_entity_queries_are_built_from_extracted_entities():
    elements = cis.ChangeElements(
        changes=["Terminate vendor contract CNT001."],
        entities=["Vendor contract CNT001", "Vertex Cloud Services"],
        source="heuristic",
    )
    queries = cis._build_queries("Terminate vendor contract CNT001.", elements)
    assert any("cnt001" in query.lower() for query in queries)


def test_transfer_verb_is_recognized_for_inflected_forms():
    elements = cis._heuristic_extraction(
        "We are transferring an employee from AI Engineering to the Data "
        "Analytics department.",
        [],
    )
    assert elements.changes


# ── New regression tests for the five query scenarios ───────────────────────


LEAVE_POLICY_24_DAYS = {
    "id": "leave:current",
    "text": (
        "Annual Leave Policy. The standard annual leave allowance is 24 days "
        "per year for full-time employees. This policy applies to all departments. "
        "Example: A proposed change from 24 to 26 days would require budget approval."
    ),
    "filename": "annual_leave_policy.md",
    "path": "annual_leave_policy.md",
    "metadata": {
        "document_title": "Annual Leave Policy",
        "source_type": "document",
        "filename": "annual_leave_policy.md",
    },
}


INCIDENT_005_RECORD = {
    "id": "incident:005",
    "text": (
        "Incident Log. Incident INC005: Cloud infrastructure outage. "
        "Status: Resolved. Severity: Medium. Affected services: Project Alpha systems. "
        "Resolution: Services restored after 4 hours."
    ),
    "filename": "incident_log.xlsx",
    "path": "incident_log.xlsx",
    "metadata": {
        "document_title": "Incident Log",
        "source_type": "data",
        "filename": "incident_log.xlsx",
    },
}


ORION_INFRA_RECORD = {
    "id": "infra:orion",
    "text": (
        "Infrastructure Documentation. Project Orion uses enterprise cloud "
        "infrastructure CNT001. Project Alpha also uses CNT001. The cloud "
        "infrastructure provides compute, storage, and network services."
    ),
    "filename": "infrastructure_docs.md",
    "path": "infrastructure_docs.md",
    "metadata": {
        "document_title": "Infrastructure Documentation",
        "source_type": "document",
        "filename": "infrastructure_docs.md",
    },
}


def _extended_fixture_records() -> list[dict]:
    """Extended fixture with records for the five test scenarios."""
    base = _fixture_records()
    return base + [
        LEAVE_POLICY_24_DAYS,
        INCIDENT_005_RECORD,
        ORION_INFRA_RECORD,
    ]


@pytest.fixture()
def extended_impact_service(tmp_path, monkeypatch):
    """Offline analyzer with extended corpus for scenario tests."""
    cache = BM25CorpusCache(str(tmp_path / "bm25_corpus_extended.json"))
    cache.replace_collection("enterprise", _extended_fixture_records())
    service = HybridSearchService(cache)

    changed = {
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)

    monkeypatch.setattr(hs, "hybrid_search_service", service)
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()
    try:
        yield service
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()


def _analyze_extended(service, scenario, **kwargs):
    return cis.analyze_change_impact(scenario, **kwargs)


# ── Test: Proposed vs documented values (20→25 days vs 24-day baseline) ───────


def test_proposed_vs_documented_values_distinguishes_baselines(extended_impact_service):
    """Verify 20→25 change is distinguished from documented 24-day baseline."""
    analysis = _analyze_extended(
        extended_impact_service,
        "What would be the impact of changing the annual leave allowance "
        "from 20 days to 25 days?",
    )
    # The policy document should be confirmed
    policy = _by_item(analysis, "annual_leave_policy.md")
    assert policy is not None and policy["status"] == "confirmed"
    # Evidence should mention 24 days (the documented baseline)
    evidence_text = (policy["evidence"] or "").lower()
    assert "24" in evidence_text
    # The analysis should NOT claim the current policy is 20 days
    claim_text = json.dumps(
        {
            "impacts": analysis["impact_map"],
            "actions": analysis["action_checklist"],
            "limitations": analysis["limitations"],
        },
        default=str,
    ).lower()
    # Explicitly check that the structural output does not state the current policy is 20 days
    # The evidence mentions 24 (the documented baseline), so 20 should not appear as "current"
    # It can appear as part of the proposed change (20→25), but not as "current policy is 20"
    assert "current policy is 20" not in claim_text
    assert "currently 20 days" not in claim_text
    assert "baseline of 20" not in claim_text
    # The 24-day baseline should be retrievable in evidence
    assert "24" in evidence_text


# ── Test: Security incident scenario grounding ───────────────────────────────


def test_security_incident_scenario_distinguishes_hypothetical_from_historical(extended_impact_service):
    """Verify hypothetical incident is not conflated with INC005."""
    analysis = _analyze_extended(
        extended_impact_service,
        "What if a security incident affects the enterprise cloud infrastructure "
        "used by Project Orion? Which projects, teams, and services might be impacted?",
    )
    # At minimum, Project Orion should be identified as an entity
    orion = _by_item(analysis, "Project Orion")
    assert orion is not None
    # The analysis should have some impacts
    assert len(analysis["impact_map"]) > 0
    # INC005 should be retrieved but not linked as the hypothetical incident
    incident = _by_item(analysis, "INC005")
    # INC005 may or may not appear depending on retrieval relevance
    # If it appears, it should be clearly marked as historical
    # The key check: the analysis should not claim INC005 IS the hypothetical incident
    claim_text = json.dumps(
        {
            "impacts": analysis["impact_map"],
            "actions": analysis["action_checklist"],
            "limitations": analysis["limitations"],
        },
        default=str,
    ).lower()
    # Should not imply INC005 caused or is the hypothetical incident
    assert "inc005 is the hypothetical" not in claim_text
    assert "inc005 caused the hypothetical" not in claim_text
    assert "the hypothetical incident is inc005" not in claim_text
    # Project Orion should be identified as affected by the infrastructure
    assert orion is not None
    # If INC005 appears, it should not be in the same context as the hypothetical incident
    if incident:
        # INC005 is a historical incident, not the hypothetical one
        assert incident.get("status") in ["confirmed", "inferred"]
        # The reason should not conflate it with the hypothetical scenario
        if incident.get("reason"):
            reason_lower = incident["reason"].lower()
            assert "hypothetical" not in reason_lower or "historical" in reason_lower


# ── Test: Decision comparison uses actual risk scores ────────────────────────


def test_decision_comparison_uses_calculated_risk_scores(extended_impact_service):
    """Verify comparison returns actual calculated scores, not fabricated ones."""
    comparison = cis.compare_change_scenarios(
        "Retain contract CNT001 with Vertex Cloud Services",
        [
            "Terminate CNT001 immediately without migration",
            "Transition to a backup provider over 60 days",
        ],
    )
    # Each scenario should have a risk_score
    for scenario in comparison["scenarios"]:
        assert "risk_score" in scenario["summary"]
        assert isinstance(scenario["summary"]["risk_score"], (int, float))
        assert scenario["summary"]["risk_score"] >= 0
    # Ranking should be based on actual scores, with unassessed scenarios last
    scores = {s["label"]: s["summary"]["risk_score"] for s in comparison["scenarios"]}
    assessable = {
        s["label"]: s["summary"].get("risk_score_assessable", True)
        for s in comparison["scenarios"]
    }
    ranking = comparison["ranking"]
    assert ranking == [
        s["label"]
        for s in sorted(
            comparison["scenarios"],
            key=lambda s: (0 if assessable[s["label"]] else 1, scores[s["label"]]),
        )
    ]
    # Deltas are computed from actual scores only when both sides were assessed
    for delta in comparison["deltas"]:
        if assessable[delta["label"]] and assessable["current"]:
            expected_delta = round(
                scores[delta["label"]] - scores["current"], 4
            )
            assert delta["risk_score_delta"] == expected_delta
        else:
            assert delta["risk_score_delta"] is None
    # Governance warning should be present
    assert comparison["governance"]["human_approval_required"] is True
    assert comparison["governance"]["advisory_only"] is True
    # Verify CNT001 is retrieved consistently across scenarios
    # The termination scenario should have CNT001 as a confirmed impact
    termination_analysis = comparison["analyses"]["alternative_1"]
    cnt001_impact = None
    for impact in termination_analysis["impact_map"]:
        if "cnt001" in impact["affected_item"].lower():
            cnt001_impact = impact
            break
    assert cnt001_impact is not None, "CNT001 should be retrieved in termination scenario"
    assert cnt001_impact["status"] in ["confirmed", "inferred"], "CNT001 should have confirmed or inferred status"


def test_cnt001_single_query_retrieves_contract_consistently(extended_impact_service):
    """Verify single CNT001 termination query retrieves the contract correctly."""
    analysis = _analyze_extended(
        extended_impact_service,
        "What is the impact of terminating vendor contract CNT001 with Vertex Cloud Services?",
    )
    # CNT001 should be retrieved as a confirmed impact
    cnt001 = _by_item(analysis, "CNT001")
    assert cnt001 is not None, "CNT001 should be retrieved"
    assert cnt001["status"] in ["confirmed", "inferred"], "CNT001 should have confirmed or inferred status"
    # Vertex Cloud Services should also be retrieved
    vertex = _by_item(analysis, "Vertex Cloud Services")
    assert vertex is not None, "Vertex Cloud Services should be retrieved"
    # The analysis should not claim CNT001 is missing
    claim_text = json.dumps(
        {
            "impacts": analysis["impact_map"],
            "limitations": analysis["limitations"],
        },
        default=str,
    ).lower()
    assert "cnt001 not found" not in claim_text
    assert "contract does not exist" not in claim_text
