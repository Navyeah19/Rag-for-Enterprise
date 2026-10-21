"""Tests for structured response formatting for list, responsibility, and structured table queries."""

import pytest
from backend.services.chat_service import generate_answer, generate_workspace_answer, extract_authoritative_table, is_structured_data_query
from backend.services.evidence_filter import filter_by_grounding
from backend.services.retrieval_models import RetrievalResult, RetrievedChunk


def test_generate_answer_prompt_contains_responsibility_formatting(monkeypatch):
    captured = {}

    def _fake_generate(prompt):
        captured["prompt"] = prompt
        return "Key Responsibilities of the IT Department\n\n**IT Asset Management**: Manage IT assets."

    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake_generate)

    context = "The IT Department manages assets, security, and equipment."
    question = "What are the key responsibilities of the IT Department?"
    answer = generate_answer(question, context)

    assert "list and responsibility questions" in captured["prompt"]
    assert "Start with a clear, descriptive heading derived dynamically" in captured["prompt"]
    assert "bold category followed by a colon and exactly one concise explanatory sentence" in captured["prompt"]
    assert "strictly grounded in the retrieved evidence" in captured["prompt"]
    assert "Key Responsibilities" in answer


def test_generate_workspace_answer_prompt_contains_responsibility_formatting(monkeypatch):
    captured = {}

    def _fake_generate(prompt):
        captured["prompt"] = prompt
        return "Key Responsibilities of the HR Department\n\n**Recruitment**: Manage hiring processes."

    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake_generate)

    context = "The HR Department handles recruitment and onboarding."
    question = "What are the responsibilities of HR?"
    answer = generate_workspace_answer(question, context, workspace="enterprise")

    assert "list and responsibility questions" in captured["prompt"]
    assert "bold category followed by a colon and exactly one concise explanatory sentence" in captured["prompt"]
    assert "Key Responsibilities" in answer


def test_filter_by_grounding_preserves_citations_for_structured_responsibility_answer():
    chunk1 = RetrievedChunk(
        id="chunk_it_1",
        text="The IT Department is responsible for IT Asset Management, Security Management, Access Control, Equipment Management, and Incident & System Security.",
        filename="IT_Department_Policy.pdf",
        path="IT_Department_Policy.pdf",
    )
    chunk2 = RetrievedChunk(
        id="chunk_unrelated",
        text="Quarterly financial results for Q3 show revenue growth across international divisions.",
        filename="Financial_Report_Q3.pdf",
        path="Financial_Report_Q3.pdf",
    )

    result = RetrievalResult(
        chunks=[chunk1, chunk2],
        context=f"{chunk1.text}\n\n{chunk2.text}",
        citations=["IT_Department_Policy.pdf", "Financial_Report_Q3.pdf"],
        citation_details=[
            {"documentName": "IT_Department_Policy.pdf", "chunk_text": chunk1.text},
            {"documentName": "Financial_Report_Q3.pdf", "chunk_text": chunk2.text},
        ],
    )

    formatted_answer = (
        "Key Responsibilities of the IT Department\n\n"
        "**IT Asset Management**: Manage IT assets, including equipment procurement, maintenance, replacement, and asset register updates.\n"
        "**Security Management**: Protect company devices, credentials, systems, and confidential information while enforcing security policies.\n"
        "**Access Control**: Ensure employees receive appropriate system access based on their roles and responsibilities.\n"
        "**Equipment Management**: Coordinate equipment delivery, warranty support, hardware replacement, maintenance, and technical support.\n"
        "**Incident & System Security**: Report unauthorized access and security incidents while supporting required security investigations."
    )

    grounded_result = filter_by_grounding(result, formatted_answer)

    assert "IT_Department_Policy.pdf" in grounded_result.citations
    assert "Financial_Report_Q3.pdf" not in grounded_result.citations
    assert len(grounded_result.chunks) == 1
    assert grounded_result.chunks[0].filename == "IT_Department_Policy.pdf"


def test_dynamic_formatting_different_domains():
    chunk_hr = RetrievedChunk(
        id="chunk_hr_1",
        text="Human Resources oversees Talent Acquisition, Benefits Administration, and Employee Relations.",
        filename="HR_Overview.docx",
        path="HR_Overview.docx",
    )

    result = RetrievalResult(
        chunks=[chunk_hr],
        context=chunk_hr.text,
        citations=["HR_Overview.docx"],
        citation_details=[
            {"documentName": "HR_Overview.docx", "chunk_text": chunk_hr.text},
        ],
    )

    formatted_hr_answer = (
        "Core Functions of Human Resources\n\n"
        "**Talent Acquisition**: Lead recruiting, interviewing, and candidate placement across all departments.\n"
        "**Benefits Administration**: Manage employee healthcare, retirement programs, and wellness perks.\n"
        "**Employee Relations**: Facilitate workplace dispute resolution and maintain positive workplace culture."
    )

    grounded_result = filter_by_grounding(result, formatted_hr_answer)
    assert "HR_Overview.docx" in grounded_result.citations
    assert len(grounded_result.chunks) == 1


# ── Structured Query Consistency Tests ──────────────────────────────────────


def test_structured_query_returns_table_first_as_single_source_of_truth(monkeypatch):
    """Structured query uses complete structured retrieval as single source of truth without LLM modification."""
    # Even if generate_text would return something different, pipeline returns the authoritative table first
    def _fail_if_called(prompt):
        raise AssertionError("generate_text should not override authoritative structured table")

    monkeypatch.setattr("backend.services.chat_service.generate_text", _fail_if_called)

    context = (
        "[AUTHORITATIVE STRUCTURED EVIDENCE - treat this as ground truth]\n\n"
        "AUTHORITATIVE TABLE (render this markdown table with its concise heading for structured cross-table questions):\n"
        "### Project Orion Team\n\n"
        "| Employee ID | Employee Name | Project Role | Department | Location |\n"
        "|---|---|---|---|---|\n"
        "| EMP021 | Alice Smith | Cloud Architect | Cloud Engineering | Floor 2, Room 204 |\n"
        "| EMP022 | Bob Jones | DevOps Engineer | Cloud Engineering | Floor 2, Room 204 |\n"
        "| EMP023 | unknown | Security Analyst | Cybersecurity | unknown |\n"
    )

    question = "Who works on Project Orion?"
    answer = generate_answer(question, context)

    assert answer.startswith("### Project Orion Team")
    assert "| Employee ID | Employee Name | Project Role | Department | Location |" in answer
    assert "| EMP021 | Alice Smith | Cloud Architect | Cloud Engineering | Floor 2, Room 204 |" in answer
    assert "| EMP022 | Bob Jones | DevOps Engineer | Cloud Engineering | Floor 2, Room 204 |" in answer
    assert "| EMP023 | unknown | Security Analyst | Cybersecurity | unknown |" in answer


def test_structured_query_repeatability_across_runs():
    """Repeated identical queries always return the exact same records and values."""
    context = (
        "AUTHORITATIVE TABLE (render this markdown table with its concise heading for structured cross-table questions):\n"
        "### Allocations\n\n"
        "| Member ID | Primary Role | Unit Name |\n"
        "|---|---|---|\n"
        "| M101 | Lead | AlphaUnit |\n"
        "| M102 | Member | unknown |\n"
    )

    question = "List all allocations"
    runs = [generate_answer(question, context) for _ in range(10)]

    # Every single run produces identical output
    first_run = runs[0]
    for r in runs[1:]:
        assert r == first_run


def test_structured_query_preserves_unknown_and_exact_values():
    """Exact values including unknown are preserved and never guessed."""
    context = (
        "### Hardware Network Map\n\n"
        "| Device UUID | Firmware Rev | Zone Tag | IP Subnet | Cluster Node |\n"
        "|---|---|---|---|---|\n"
        "| DEV-001 | v2.1 | Zone-A | 10.0.0.0/24 | Node-9 |\n"
        "| DEV-002 | unknown | Zone-B | unknown | unknown |\n"
    )

    question = "Show the hardware table and device allocations"
    answer = generate_answer(question, context)

    assert "| DEV-001 | v2.1 | Zone-A | 10.0.0.0/24 | Node-9 |" in answer
    assert "| DEV-002 | unknown | Zone-B | unknown | unknown |" in answer


def test_normal_question_without_structured_table_works(monkeypatch):
    """Confirm normal questions (e.g. vendor security procedures) work without requiring authoritative_table."""
    expected_response = "All third-party vendors must complete an annual security assessment and review."
    monkeypatch.setattr("backend.services.chat_service.generate_text", lambda prompt: expected_response)

    context = "Vendor Security Policy: All third-party vendors must undergo security assessments and compliance checks."
    question = "What is the vendor security review procedure?"

    answer_std = generate_answer(question, context)
    assert answer_std == expected_response

    answer_ws = generate_workspace_answer(question, context, workspace="enterprise")
    assert answer_ws == expected_response


def test_answer_rules_state_completeness_without_supplying_factful_examples():
    """Benchmark records showed answers recited verbatim from the prompt's examples.

    A rule cannot illustrate a sentence shape with a value from the corpus: the
    model repeats the value instead of the shape.
    """
    from backend.services.chat_service import _build_answer_rules

    banned = (
        "Aarav", "Project Alpha", "Project Titan", "aarav.sharma@querya.ai",
        "500,000", "Floor 1", "[attribute", "[subject]", "[value from", "[what is counted]",
    )
    for question in (
        "What is the official email of EMP001?",
        "How should annual leave normally be requested?",
        "How many projects are active?",
        "Who led the Project Atlas meeting?",
    ):
        rules = _build_answer_rules(question)
        for phrase in banned:
            assert phrase not in rules, f"{question!r} prompt teaches the shape with {phrase!r}"
        flat = " ".join(rules.split())
        assert "complete, self-contained sentences" in flat
        assert "every value in your answer comes from a retrieved line" in flat


# ── Refusal recovery: a not-found reply gets one evidence-anchored retry ─────

_REFUSAL_CONTEXT = (
    "Vendor Security Policy: All third-party vendors must undergo security "
    "assessments and compliance checks."
)
_REFUSAL_QUESTION = "What is the vendor security review procedure?"
_NOT_FOUND_TEXT = "I couldn't find this information in the enterprise knowledge base."


def _staged_generate(replies):
    """Return a fake generate_text that plays back ``replies`` and records the prompts."""
    calls = []

    def _fake(prompt):
        calls.append(prompt)
        reply = replies[min(len(calls) - 1, len(replies) - 1)]
        if isinstance(reply, Exception):
            raise reply
        return reply

    return _fake, calls


def test_refusal_is_retried_once_and_a_grounded_quote_is_restated(monkeypatch):
    """A context line states the answer, so a first-pass refusal is overturned by quoting it."""
    _fake, calls = _staged_generate([
        _NOT_FOUND_TEXT,
        "Evidence: All third-party vendors must undergo security assessments and compliance checks.\n"
        "Answer: Vendors must undergo security assessments and compliance checks.",
    ])
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

    answer = generate_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT)

    assert answer == "Vendors must undergo security assessments and compliance checks."
    assert len(calls) == 2
    assert "Evidence:" in calls[1] and "Answer:" in calls[1]


def test_retry_quoting_a_line_absent_from_the_context_keeps_the_refusal(monkeypatch):
    """Recovery requires real evidence: an invented quote cannot overturn a refusal."""
    _fake, calls = _staged_generate([
        _NOT_FOUND_TEXT,
        "Evidence: Vendors are audited every six months by the compliance team.\n"
        "Answer: Vendors are audited every six months.",
    ])
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

    assert generate_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT) == _NOT_FOUND_TEXT
    assert len(calls) == 2


def test_retry_that_says_none_or_echoes_its_own_template_keeps_the_refusal(monkeypatch):
    """A genuine not-found and a template echo both stop at the refusal, retried once."""
    for retry_reply in (
        f"Evidence: none\nAnswer: {_NOT_FOUND_TEXT}",
        "Evidence: <the copied context line, or the single word none if no line states the answer>\n"
        "Answer: <the complete sentence>",
    ):
        _fake, calls = _staged_generate([_NOT_FOUND_TEXT, retry_reply])
        monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

        assert generate_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT) == _NOT_FOUND_TEXT
        assert len(calls) == 2


def test_retry_that_paraphrases_a_refusal_is_not_a_recovery(monkeypatch):
    """A retry that quotes a line but still declines has not found the answer."""
    _fake, calls = _staged_generate([
        _NOT_FOUND_TEXT,
        "Evidence: All third-party vendors must undergo security assessments and compliance checks.\n"
        "Answer: The vendor review interval is not specified in the provided context.",
    ])
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

    assert generate_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT) == _NOT_FOUND_TEXT
    assert len(calls) == 2


def test_retry_provider_failure_returns_the_refusal_not_an_error_message(monkeypatch):
    from backend.services.llm_service import LLMError

    _fake, calls = _staged_generate([_NOT_FOUND_TEXT, LLMError("provider unavailable")])
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

    assert generate_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT) == _NOT_FOUND_TEXT
    assert len(calls) == 2


def test_an_answered_question_is_never_retried(monkeypatch):
    """The retry is bounded to refusals; a grounded answer costs one call."""
    _fake, calls = _staged_generate([
        "Vendors must undergo security assessments and compliance checks."
    ])
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

    answer = generate_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT)

    assert answer == "Vendors must undergo security assessments and compliance checks."
    assert len(calls) == 1


def test_workspace_refusal_gets_the_same_evidence_anchored_retry(monkeypatch):
    _fake, calls = _staged_generate([
        _NOT_FOUND_TEXT,
        "Evidence: All third-party vendors must undergo security assessments and compliance checks.\n"
        "Answer: Vendors must undergo security assessments and compliance checks.",
    ])
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake)

    answer = generate_workspace_answer(_REFUSAL_QUESTION, _REFUSAL_CONTEXT, workspace="enterprise")

    assert answer == "Vendors must undergo security assessments and compliance checks."
    assert len(calls) == 2

