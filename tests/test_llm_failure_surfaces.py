"""Provider-failure surfaces: live chat, SSE streaming, and benchmarking.

These tests prove a provider failure is never stored, cited, streamed as a
successful answer, or scored as one.
"""

from __future__ import annotations

import json
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from backend.models.evaluation import BenchmarkQuestion
from backend.routers import admin_router, knowledge_chat, workspace_router
from backend.services import llm_service
from backend.services.providers.base import ProviderErrorCode
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk


_QUOTA_FAILURE = {
    "code": ProviderErrorCode.QUOTA_EXHAUSTED,
    "message": "The AI response service has reached its usage limit for now.",
    "retryable": False,
    "provider": "ollama",
    "fallback_used": False,
    "detail": "monthly usage limit",
}


def _patch_workspace_storage(monkeypatch):
    added = []
    citations = []
    events = []

    monkeypatch.setattr(workspace_router, "_can_access", lambda *args: True)
    monkeypatch.setattr(
        workspace_router.storage,
        "get_conversation",
        lambda *_: {"id": "conv-1", "workspace": "enterprise"},
    )
    monkeypatch.setattr(workspace_router.storage, "get_messages", lambda *_: [])

    def add_message(conversation_id, role, content, is_error=False, metadata=None):
        added.append({"role": role, "content": content, "is_error": is_error, "metadata": metadata})
        return {"id": f"message-{len(added)}"}

    monkeypatch.setattr(workspace_router.storage, "add_message", add_message)
    monkeypatch.setattr(workspace_router.storage, "add_citations", lambda *args: citations.append(args))
    monkeypatch.setattr(workspace_router.storage, "record_agent_event", lambda event: events.append(event))
    monkeypatch.setattr(workspace_router.storage, "apply_auto_title", lambda *_: None)
    monkeypatch.setattr(workspace_router, "record_memory", lambda *_: None)
    monkeypatch.setattr(
        workspace_router,
        "build_memory_context",
        lambda *_a, **_k: {"memory_context": "", "memory_intent": None, "memory_matches": []},
    )
    monkeypatch.setattr(
        workspace_router.defense_service,
        "assess",
        lambda *_: {"blocked": False, "level": "low", "reason": "", "confidence": 1.0},
    )
    return added, citations, events


# ── Live chat route ───────────────────────────────────────────────────────


def test_live_route_persists_provider_failure_as_error(monkeypatch):
    added, citations, events = _patch_workspace_storage(monkeypatch)
    monkeypatch.setattr(
        workspace_router,
        "run_agentic_rag",
        lambda **_: {
            "answer": _QUOTA_FAILURE["message"],
            "citations": ["HR_Handbook.pdf"],
            "citation_details": [{"documentName": "HR_Handbook.pdf", "chunk_text": "leave"}],
            "workspace": "enterprise",
            "incomplete": None,
            "llm_failure": dict(_QUOTA_FAILURE),
        },
    )

    scheduled = []
    monkeypatch.setattr(
        workspace_router,
        "schedule_live_evaluation",
        lambda **kwargs: scheduled.append(kwargs),
    )

    with pytest.raises(HTTPException) as exc:
        workspace_router.send_message(
            "conv-1",
            workspace_router.ChatMessageRequest(question="What is the leave policy?", workspace="enterprise"),
            user={"id": "user-1"},
        )

    assert exc.value.status_code == 503
    assert exc.value.detail == _QUOTA_FAILURE["message"]
    assert exc.value.headers is None  # not retryable, so no Retry-After

    assistant = added[-1]
    assert assistant["role"] == "assistant"
    assert assistant["is_error"] is True
    assert assistant["content"] == _QUOTA_FAILURE["message"]
    assert assistant["metadata"]["llm_failure"]["code"] == ProviderErrorCode.QUOTA_EXHAUSTED

    # A failed generation is neither cited nor scored.
    assert citations == []
    assert scheduled == []
    assert events[-1]["agent_action"] == "llm_failure"


def test_live_route_marks_retryable_failure_with_retry_after(monkeypatch):
    added, _citations, _events = _patch_workspace_storage(monkeypatch)
    failure = {
        "code": ProviderErrorCode.RATE_LIMITED,
        "message": "The AI response service is temporarily rate-limited.",
        "retryable": True,
        "provider": "ollama",
        "fallback_used": False,
        "detail": "429",
    }
    monkeypatch.setattr(
        workspace_router,
        "run_agentic_rag",
        lambda **_: {
            "answer": failure["message"],
            "citations": [],
            "citation_details": [],
            "workspace": "enterprise",
            "llm_failure": failure,
        },
    )
    monkeypatch.setattr(workspace_router, "schedule_live_evaluation", lambda **_: None)

    with pytest.raises(HTTPException) as exc:
        workspace_router.send_message(
            "conv-1",
            workspace_router.ChatMessageRequest(question="What is the leave policy?", workspace="enterprise"),
            user={"id": "user-1"},
        )

    assert exc.value.status_code == 503
    assert exc.value.headers == {"Retry-After": "30"}
    assert added[-1]["is_error"] is True


def test_live_route_success_has_no_failure_flag(monkeypatch):
    added, citations, _events = _patch_workspace_storage(monkeypatch)
    monkeypatch.setattr(
        workspace_router,
        "run_agentic_rag",
        lambda **_: {
            "answer": "Employees receive 20 days of annual leave.",
            "citations": ["HR_Handbook.pdf"],
            "citation_details": [{"documentName": "HR_Handbook.pdf", "chunk_text": "leave"}],
            "workspace": "enterprise",
            "llm_failure": None,
        },
    )
    monkeypatch.setattr(workspace_router, "schedule_live_evaluation", lambda **_: None)
    monkeypatch.setattr(workspace_router.storage, "get_message", lambda *_: {"id": "assistant"})

    response = workspace_router.send_message(
        "conv-1",
        workspace_router.ChatMessageRequest(question="What is the leave policy?", workspace="enterprise"),
        user={"id": "user-1"},
    )

    assert response["answer"].startswith("Employees receive")
    assert added[-1]["is_error"] is False
    assert len(citations) == 1


# ── SSE stream route ──────────────────────────────────────────────────────


def _retrieval():
    chunk = RetrievedChunk(
        id="chunk-1",
        text="Employees receive 20 days of paid annual leave per year.",
        filename="HR_Handbook.pdf",
        path="HR_Handbook.pdf",
        metadata={"content_type": "document"},
    )
    return RetrievalResult(
        chunks=[chunk],
        context=chunk.text,
        citations=[chunk.filename],
        citation_details=[{"documentName": chunk.filename, "chunk_text": chunk.text}],
    )


def test_stream_route_emits_structured_provider_error(monkeypatch):
    from fastapi.testclient import TestClient
    from backend.app import app
    from backend.services.security_service import get_current_user

    def failing_stream(prompt):
        llm_service._LLM_FAILURE.set(
            {
                "code": ProviderErrorCode.RATE_LIMITED,
                "message": "The AI response service is temporarily rate-limited. Please try again in a moment.",
                "retryable": True,
                "provider": "ollama",
                "fallback_used": False,
                "detail": "429",
            }
        )

        def _generate():
            raise llm_service.LLMError(
                "rate limited",
                code=ProviderErrorCode.RATE_LIMITED,
                retryable=True,
            )
            yield  # pragma: no cover

        return _generate()

    client = TestClient(app)
    app.dependency_overrides[get_current_user] = lambda: {"id": "tester", "role": "employee"}
    try:
        with patch("backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=_retrieval()), patch(
            "backend.services.evidence_filter.filter_by_relevance", lambda value, **kw: value
        ), patch(
            "backend.services.evidence_filter.filter_by_grounding", lambda value, answer, query=None: value
        ), patch(
            "backend.config.settings", SimpleNamespace(semantic_cache_enabled=False)
        ), patch(
            "backend.services.planner_service.create_retrieval_plan", lambda *a, **k: {}
        ), patch(
            "backend.services.query_routing.classify_query", lambda *a, **k: "text_only"
        ), patch(
            "backend.services.llm_service.generate_text_stream", side_effect=failing_stream
        ), patch(
            "backend.routers.knowledge_chat.capture_live_evaluation_artifacts"
        ) as capture, patch(
            "backend.routers.knowledge_chat.schedule_live_evaluation"
        ) as schedule:
            body = client.post(
                "/knowledge/chat/stream",
                json={"question": "How much annual leave do employees receive?"},
            ).text
    finally:
        app.dependency_overrides.clear()

    events = [json.loads(line) for line in body.splitlines() if line.strip()]
    assert not any(event["type"] == "done" for event in events)
    error = next(event for event in events if event["type"] == "error")
    assert error["code"] == ProviderErrorCode.RATE_LIMITED
    assert error["retryable"] is True
    assert error["fallback_used"] is False
    assert error["error"]
    # No success completion and no evaluation are produced for a failed stream.
    capture.assert_not_called()
    schedule.assert_not_called()


# ── Benchmark accounting ──────────────────────────────────────────────────


def test_benchmark_llm_failure_is_not_scored(monkeypatch):
    persisted = []
    scored = {"calls": 0}

    monkeypatch.setattr(
        admin_router,
        "run_agentic_rag",
        lambda **_: {
            "answer": _QUOTA_FAILURE["message"],
            "citations": [],
            "citation_details": [],
            "retrieved_contexts": [],
            "llm_failure": dict(_QUOTA_FAILURE),
        },
    )
    monkeypatch.setattr(
        admin_router.evaluation_service,
        "_persist_benchmark",
        lambda record: persisted.append(record),
    )

    def _metrics(**kwargs):
        scored["calls"] += 1
        return []

    monkeypatch.setattr(admin_router, "build_metric_results", _metrics)

    question = BenchmarkQuestion(
        id="Q001",
        category="hr_handbook.pdf",
        question="How much annual leave do employees receive?",
        ground_truth="20 days",
        expected_sources=["HR_Handbook.pdf"],
    )

    result = admin_router._evaluate_single_question(question, "run-1")

    assert result["success"] is False
    assert result["failure_code"] == ProviderErrorCode.QUOTA_EXHAUSTED
    assert result["rate_limited"] is True
    assert scored["calls"] == 0
    assert persisted and persisted[-1].status == "failed"
    assert persisted[-1].metrics == []
    assert "QUOTA_EXHAUSTED" in persisted[-1].error


def test_benchmark_concurrency_is_bounded_by_provider_limit(monkeypatch, tmp_path):
    import threading
    import time

    from backend.services.evaluation_service import EvaluationService

    service = EvaluationService(dataset_path=tmp_path / "dataset.json", results_dir=tmp_path / "results")
    (tmp_path / "dataset.json").write_text(json.dumps({"questions": []}), encoding="utf-8")
    monkeypatch.setattr(admin_router, "evaluation_service", service)
    monkeypatch.setattr(
        admin_router,
        "settings",
        SimpleNamespace(eval_max_concurrency=8, llm_benchmark_max_concurrency=2, eval_slow_generation_ms=100000),
    )
    with admin_router._benchmark_lock:
        admin_router._benchmark_runs.pop("provider-cap-test", None)
        admin_router._benchmark_runs["provider-cap-test"] = {"run_id": "provider-cap-test", "status": "running"}

    lock = threading.Lock()
    active = 0
    peak = 0

    def fake_evaluate(question, run_id):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
        time.sleep(0.03)
        with lock:
            active -= 1
        return {"success": True, "question_id": question.id, "record_id": f"{run_id}-{question.id}", "timings": {}}

    monkeypatch.setattr(admin_router, "_evaluate_single_question", fake_evaluate)
    questions = [
        BenchmarkQuestion(id=f"Q{i:03}", category="test", question=f"Question {i}", ground_truth="answer")
        for i in range(8)
    ]
    try:
        admin_router.run_benchmark_evaluation("provider-cap-test", questions)
        manifest = next(m for m in service.list_run_manifests() if m["run_id"] == "provider-cap-test")
    finally:
        service.shutdown()

    # eval_max_concurrency asks for 8 workers, but the provider-aware benchmark
    # cap must hold the pool at 2 so live chat keeps generation slots.
    assert peak == 2
    assert manifest["effective_concurrency"] == 2
    assert all(item["status"] == "completed" for item in manifest["questions"].values())

