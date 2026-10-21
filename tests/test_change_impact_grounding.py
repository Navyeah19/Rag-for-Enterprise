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
        assert action["owner"] == "Unassigned"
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
        assert impact["status"] == "confirmed"
        assert impact["evidence"]
    assert analysis["risk_assessment"]["conflict_penalty_total"] > 0
    _assert_no_confirmed_without_chunk(analysis)
    _assert_evidence_supports_links(analysis)


def test_deployment_paraphrase_keeps_release_governance_visible(impact_service):
    analysis = _analyze(
        impact_service,
        "Deploying a release without completed regression tests or a "
        "verified rollback plan.",
    )
    impact = _by_item(analysis, "release_runbook_v1.pdf")
    assert impact is not None and impact["status"] == "confirmed"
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
