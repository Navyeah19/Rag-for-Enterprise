"""Adaptive retrieval (Workstream A): decomposition and coverage repair.

These tests pin the behaviour that matters for context recall without making
retrieval unbounded:

1. Only genuinely multi-demand questions decompose.
2. Decomposed components merge into requirements without duplicating a named
   source or exceeding the requirement cap.
3. Coverage is judged on a requirement's distinctive tokens, so one source
   cannot cover another through shared vocabulary.
4. Secondary retrieval is bounded, deduplicated, and overlap-filtered.
5. Simple questions keep their single-pass behaviour.
6. Repaired evidence survives context assembly and keeps its citation.
"""

import dataclasses

from backend.services import hybrid_search as hybrid_search_module
from backend.services import query_requirements as query_requirements_module
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.query_intent import decompose_query
from backend.services.query_requirements import (
    RetrievalRequirement,
    analyze_query,
)
from backend.services.retrieval_models import RetrievedChunk


def _patch_settings(monkeypatch, module, **changes):
    # Settings is frozen; each service module holds its own reference, so the
    # replacement is installed on the module that reads it.
    monkeypatch.setattr(module, "settings", dataclasses.replace(module.settings, **changes))


def _chunk(chunk_id: str, text: str, filename: str = "doc.md") -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        rerank_score=1.0,
    )


def _service(tmp_path) -> HybridSearchService:
    return HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))


# ── Query decomposition ──────────────────────────────────────────────────


def test_simple_and_compound_questions_are_not_decomposed():
    assert decompose_query("What is the leave policy?") == []
    assert decompose_query("How do I apply for annual leave?") == []
    assert decompose_query("Summarize the employee handbook.") == []
    # "and" joins one compound object, not two information demands.
    assert decompose_query("What is the purpose and scope of the employee handbook?") == []
    assert decompose_query("What are the roles, responsibilities, and qualifications for EMP001?") == []


def test_comparison_questions_split_into_subjects():
    assert decompose_query(
        "Compare the leave policy with the security policy."
    ) == ["the leave policy", "the security policy"]
    assert decompose_query(
        "What are the differences between the total budget of Project Alpha and Project Orion?"
    ) == ["the total budget of Project Alpha", "Project Orion"]


def test_multi_ask_questions_split_on_a_second_question():
    assert decompose_query(
        "What is the leave policy and who approves it?"
    ) == ["What is the leave policy", "who approves it"]
    assert decompose_query(
        "Which employees work on Project Alpha, and what departments are they in?"
    ) == ["Which employees work on Project Alpha", "what departments are they in"]


def test_decomposition_respects_the_part_cap():
    assert decompose_query(
        "Compare Project Alpha and Project Orion", max_parts=1
    ) == []


def test_analyze_query_leads_with_decomposed_comparison_components():
    requirements = analyze_query(
        "Compare the total budget of Project Alpha and Project Orion."
    ).requirements
    assert [req.key for req in requirements][:2] == ["component_1", "component_2"]
    assert requirements[0].text == "the total budget of Project Alpha"
    assert requirements[1].text == "Project Orion"


def test_analyze_query_does_not_duplicate_named_source_components():
    requirements = analyze_query(
        "What is the leave policy and who approves it?"
    ).requirements
    keys = [req.key for req in requirements]
    # The leave subquery is already covered by the named leave requirement.
    assert "component_1" not in keys
    assert "component_2" in keys
    assert "leave" in keys


def test_analyze_query_caps_decomposed_requirements(monkeypatch):
    _patch_settings(monkeypatch, query_requirements_module, requirement_max=2)
    requirements = analyze_query(
        "Compare the total budget of Project Alpha and Project Orion."
    ).requirements
    assert len(requirements) == 2
    assert [req.key for req in requirements] == ["component_1", "component_2"]


def test_incident_response_requirements_are_not_displaced_by_decomposition():
    question = (
        "A possible data breach is under investigation. Using the security policies, "
        "incident logs, escalation procedures and employee responsibilities, who "
        "should be notified and what steps are necessary?"
    )

    keys = [req.key for req in analyze_query(question).requirements]

    # The hand-authored multi-source rule already names each evidence class;
    # decomposition must not replace it with generic components.
    assert {"security_policy", "incident_records", "employee_responsibilities"} <= set(keys)
    assert not any(key.startswith("component_") for key in keys)


# ── Coverage assessment ──────────────────────────────────────────────────


def test_coverage_uses_distinctive_tokens_not_shared_vocabulary(tmp_path):
    service = _service(tmp_path)
    chunks = [_chunk("leave", "Leave policy grants annual leave and sick leave.")]
    requirements = [
        RetrievalRequirement("leave", "leave policy"),
        RetrievalRequirement("security", "security policy"),
    ]

    uncovered = service._assess_requirement_coverage(
        requirements, chunks, threshold=0.5
    )

    # "policy" is shared, so the leave chunk cannot cover the security
    # requirement's distinctive token.
    assert [req.key for req in uncovered] == ["security"]


def test_coverage_reports_nothing_when_every_requirement_is_present(tmp_path):
    service = _service(tmp_path)
    chunks = [
        _chunk("leave", "Leave policy grants annual leave."),
        _chunk("security", "Security policy requires MFA."),
    ]
    requirements = [
        RetrievalRequirement("leave", "leave policy"),
        RetrievalRequirement("security", "security policy"),
    ]

    assert service._assess_requirement_coverage(requirements, chunks, 0.5) == []


# ── Bounded secondary retrieval ──────────────────────────────────────────


def test_secondary_retrieval_is_bounded_deduplicated_and_filtered(tmp_path, monkeypatch):
    _patch_settings(
        monkeypatch,
        hybrid_search_module,
        adaptive_secondary_max_requirements=2,
        adaptive_secondary_top_k=6,
        adaptive_secondary_min_overlap=0.5,
    )
    service = _service(tmp_path)
    existing = _chunk("existing", "Security guidelines already retrieved.")
    calls: list[str] = []

    def fake_retrieve(query, *args, **kwargs):
        calls.append(query)
        if query == "security guidelines":
            return [
                existing,
                _chunk("sec-good", "Security guidelines require MFA and quarterly reviews."),
                _chunk("noise", "Cafeteria lunch menu rotation."),
            ]
        if query == "finance budget":
            return [
                existing,
                _chunk("fin-good", "Finance budget approval requires director sign-off."),
            ]
        return [_chunk("unbounded", "This requirement must never be retrieved.")]

    service._retrieve_ranked = fake_retrieve
    requirements = [
        RetrievalRequirement("security", "security guidelines"),
        RetrievalRequirement("finance", "finance budget"),
        RetrievalRequirement("vendor", "vendor contract renewal"),
        RetrievalRequirement("incident", "incident escalation"),
    ]

    recovered = service._targeted_secondary_retrieval(
        requirements,
        collection_id="enterprise",
        metadata_filter=None,
        use_semantic=False,
        semantic_namespace=None,
        visual_floor=None,
        existing_ids={"existing"},
    )

    # At most two requirements are retried, even though four are uncovered.
    assert calls == ["security guidelines", "finance budget"]
    assert [chunk.id for chunk in recovered] == ["sec-good", "fin-good"]
    assert all(chunk.metadata.get("coverage_retry") is True for chunk in recovered)
    assert all(
        chunk.metadata.get("requirement") in {"security", "finance"}
        for chunk in recovered
    )


def test_secondary_retrieval_survives_a_retrieval_failure(tmp_path, monkeypatch):
    service = _service(tmp_path)

    def failing_retrieve(*args, **kwargs):
        raise RuntimeError("provider down")

    service._retrieve_ranked = failing_retrieve

    recovered = service._targeted_secondary_retrieval(
        [RetrievalRequirement("security", "security guidelines")],
        collection_id="enterprise",
        metadata_filter=None,
        use_semantic=False,
        semantic_namespace=None,
        visual_floor=None,
        existing_ids=set(),
    )

    assert recovered == []


# ── End-to-end retrieval behaviour ───────────────────────────────────────


def test_retrieve_repairs_a_missing_requirement_and_keeps_its_citation(tmp_path, monkeypatch):
    _patch_settings(
        monkeypatch,
        hybrid_search_module,
        adaptive_secondary_top_k=6,
        adaptive_secondary_min_overlap=0.5,
    )
    secondary_top_k = hybrid_search_module.settings.adaptive_secondary_top_k
    service = _service(tmp_path)
    calls: list[tuple[str, int | None]] = []

    def fake_retrieve(query, *args, **kwargs):
        calls.append((query, kwargs.get("rerank_top_k")))
        if query == "Compare leave policy and security policy":
            return [
                _chunk(
                    "base-leave",
                    "Annual leave policy grants 24 days of earned leave per year.",
                    "leave.md",
                )
            ]
        if query == "leave policy":
            return [
                _chunk(
                    "leave-approval",
                    "Leave policy approvals require the reporting manager.",
                    "leave.md",
                ),
                _chunk(
                    "leave-carryover",
                    "Earned leave may be carried over up to ten days.",
                    "leave.md",
                ),
            ]
        if query == "security policy":
            if kwargs.get("rerank_top_k") == secondary_top_k:
                return [
                    _chunk(
                        "security-mfa",
                        "Security policy requires multi-factor authentication for remote access.",
                        "security.md",
                    )
                ]
            return []
        return []

    service._retrieve_ranked = fake_retrieve
    result = service.retrieve(
        "Compare leave policy and security policy",
        use_semantic=False,
        requirements=[
            RetrievalRequirement("leave", "leave policy"),
            RetrievalRequirement("security_policy", "security policy"),
        ],
    )

    ids = [chunk.id for chunk in result.chunks]
    assert "security-mfa" in ids
    security = next(chunk for chunk in result.chunks if chunk.id == "security-mfa")
    assert security.metadata["coverage_retry"] is True
    assert security.metadata["requirement"] == "security_policy"
    assert "security.md" in result.citations
    assert [query for query, _ in calls].count("security policy") == 2


def test_simple_question_skips_coverage_retrieval(tmp_path):
    service = _service(tmp_path)
    calls: list[str] = []

    def fake_retrieve(query, *args, **kwargs):
        calls.append(query)
        return [_chunk("directory", "The employee directory lists Aarav Mehta as team lead.")]

    service._retrieve_ranked = fake_retrieve
    result = service.retrieve(
        "Who leads the finance team?",
        use_semantic=False,
        requirements=[RetrievalRequirement("employees", "finance team lead")],
    )

    # One base pass and one requirement pass, and no coverage repair: the
    # question is simple, so adaptive retrieval must not touch it.
    assert calls == ["Who leads the finance team", "finance team lead"]
    assert [chunk.id for chunk in result.chunks] == ["directory"]


def test_coverage_disabled_skips_secondary_retrieval(tmp_path, monkeypatch):
    _patch_settings(monkeypatch, hybrid_search_module, adaptive_coverage_enabled=False)
    service = _service(tmp_path)
    calls: list[str] = []

    def fake_retrieve(query, *args, **kwargs):
        calls.append(query)
        if query == "leave policy":
            return [_chunk("leave", "Leave policy grants annual leave.", "leave.md")]
        return []

    service._retrieve_ranked = fake_retrieve
    service.retrieve(
        "Compare leave policy and security policy",
        use_semantic=False,
        requirements=[
            RetrievalRequirement("leave", "leave policy"),
            RetrievalRequirement("security_policy", "security policy"),
        ],
    )

    # Base pass plus one pass per requirement; no coverage repair pass.
    assert calls == [
        "Compare leave policy and security policy",
        "leave policy",
        "security policy",
    ]
