"""Regressions for per-line code explanations in the normal chat.

A question such as "Explain each line of this code with syntax." must produce a
walkthrough of the actual source: each line's own text, its syntax, what it
means, and how it fits. These tests pin the chain that makes that happen — the
intent that recognises the request, the directive that asks for the per-line
format, the rules that no longer forbid walking the evidence, and the streaming
prompt that switches away from the "smallest complete answer" rules. The
generation tests use a fake model, so no network provider is involved.
"""

from __future__ import annotations

import json

import pytest

from backend.services.chat_service import _build_answer_rules, generate_answer, line_by_line_rules
from backend.services.query_intent import (
    answer_shape_directive,
    classify_query_intent,
    requests_line_by_line_explanation,
)


LINE_BY_LINE_PHRASINGS = (
    "Explain each line of this code.",
    "Explain this code line by line with syntax.",
    "Explain every line like ChatGPT explains to a beginner.",
    "Explain the meaning of each line and every syntax used.",
    "Explain the code in home.py line-by-line.",
)


# A module that carries every construct the walkthrough must cover, in the shape
# a real FastAPI entry point takes: import, app setup, decorator, route
# function, condition, loop, class, constructor, exception handler and return.
SOURCE = """from fastapi import FastAPI

app = FastAPI()


class Counter:
    def __init__(self, start: int = 0):
        self.value = start

    def add(self, step: int) -> int:
        self.value += step
        return self.value


@app.get("/")
def home():
    counter = Counter()
    total = 0
    for item in range(3):
        if item > 0:
            total = counter.add(item)
        else:
            total = 0
    try:
        return {"total": total}
    except ValueError as error:
        raise RuntimeError(str(error))
"""

SOURCE_LINES = SOURCE.splitlines()


def _evidence_context(*blocks) -> str:
    """Render source blocks the way the retrieval builder hands them over."""
    rendered = ["SOURCE: app.py", "  source_file: app.py", "  source_type: code"]
    for index, (start, end) in enumerate(blocks, start=1):
        lines = SOURCE_LINES[start - 1:end]
        rendered.append(f"  EVIDENCE {index}")
        rendered.append(f"    location: Lines {start}-{end}")
        rendered.append(f"    chunk_id: {index}")
        rendered.append("    evidence:")
        rendered.extend(f"      {line}" for line in lines)
    return "\n".join(rendered)


# ── The request is recognised as a per-line walkthrough ──────────────────────

@pytest.mark.parametrize("question", LINE_BY_LINE_PHRASINGS)
def test_line_by_line_requests_are_classified_as_a_per_line_walkthrough(question):
    assert requests_line_by_line_explanation(question) is True
    intent = classify_query_intent(question)
    assert intent.kind == "code_line_by_line_explanation"
    assert intent.broad is False


@pytest.mark.parametrize(
    "question",
    (
        "Explain the code in message_router.py step by step. Describe the purpose of each "
        "function and endpoint and include relevant line numbers.",
        "What does /draft do in message_router.py?",
        "Summarize the employee handbook",
    ),
)
def test_other_requests_keep_their_existing_intent(question):
    assert requests_line_by_line_explanation(question) is False
    assert classify_query_intent(question).kind != "code_line_by_line_explanation"


def test_named_file_survives_line_by_line_classification():
    """A named file stays the retrieval target, so the file's own chunks are read."""
    intent = classify_query_intent("Explain each line of the code in app.py with syntax.")
    assert intent.kind == "code_line_by_line_explanation"
    assert intent.target == "app.py"


def test_a_stray_word_is_not_taken_as_a_retrieval_target():
    """"Explain each line of this code." leaves the word "each" behind, which is
    not a symbol or file the retrieval layer may scope itself to."""
    assert classify_query_intent("Explain each line of this code.").target is None


# ── The directive asks for the required per-line structure ───────────────────

def test_directive_asks_for_the_per_line_structure():
    directive = answer_shape_directive("Explain each line of this code with syntax.")
    assert "line-by-line code explanation request" in directive
    assert "**Line N: `the exact source line`**" in directive
    assert "**Syntax explanation:**" in directive
    assert "**Meaning of this line:**" in directive
    assert "**How it fits:**" in directive
    assert "invent a line number" in directive
    assert "numbered sections" in directive


@pytest.mark.parametrize(
    "subject",
    (
        "the home() function",
        "the @app.get route",
        "the if/else condition",
        "the for loop",
        "the Counter class",
        "app.py",
    ),
)
def test_every_code_construct_receives_the_walkthrough_directive(subject):
    """Functions, routes, conditions, loops, classes and whole files are all
    per-line requests, so the directive must not narrow to one construct."""
    directive = answer_shape_directive(f"Explain each line of {subject}.")
    assert "**Line N: `the exact source line`**" in directive
    assert "never replace the walkthrough with a summary" in directive


def test_directive_requires_coverage_of_each_line_and_of_long_files():
    directive = answer_shape_directive("Explain every line of this code.")
    assert "do not skip a line merely because several lines belong to the same function" in directive
    assert "divide the walkthrough into numbered sections" in directive
    assert "state plainly where you stopped" in directive


# ── The suppressing rules are replaced, and only for this shape ──────────────

def test_line_by_line_rules_do_not_forbid_walking_the_evidence():
    rules = _build_answer_rules("Explain each line of this code with syntax.")
    assert "**Meaning of this line:**" in rules
    assert "Do not restate large portions of the retrieved text" not in rules
    assert "Do not add extra items, commentary, or detail the user did not ask for" not in rules
    # Grounding and citation discipline are unchanged by the swap.
    assert "Use only the supplied evidence" in rules
    assert "The context is grouped by source" in rules


def test_line_by_line_rules_helper_is_the_same_block_the_prompt_uses():
    question = "Explain this code line by line."
    assert line_by_line_rules(question) == _build_answer_rules(question)


def test_ordinary_questions_keep_the_ordinary_answer_rules():
    """The swap is scoped to per-line requests; normal Q&A prompt shape is intact."""
    rules = _build_answer_rules("What is the vendor security review procedure?")
    assert "Do not restate large portions of the retrieved text" in rules
    assert "Answer completeness" in rules
    assert "**Meaning of this line:**" not in rules


# ── Generation walks the real code and does not replace the answer ───────────

def _capture_prompt():
    captured: dict[str, str] = {}

    def _fake_generate(prompt: str) -> str:
        captured["prompt"] = prompt
        return (
            "**Line 1: `from fastapi import FastAPI`**\n"
            "**Syntax explanation:**\n"
            "- `from ... import ...` brings a name from another module into this file.\n"
            "**Meaning of this line:** It imports FastAPI so the app can be created.\n"
            "**How it fits:** The app object below is built from this import.\n"
        )

    return _fake_generate, captured


def test_generation_receives_the_source_lines_and_the_per_line_instruction(monkeypatch):
    _fake_generate, captured = _capture_prompt()
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake_generate)

    context = _evidence_context((1, len(SOURCE_LINES)))
    answer = generate_answer("Explain each line of this code with syntax.", context)

    prompt = captured["prompt"]
    assert "from fastapi import FastAPI" in prompt, "the model must see the actual code"
    assert "@app.get(\"/\")" in prompt, "route decorators must reach the model"
    assert "class Counter:" in prompt, "class definitions must reach the model"
    assert "for item in range(3):" in prompt, "loop bodies must reach the model"
    assert "**Line N: `the exact source line`**" in prompt
    assert "**Syntax explanation:**" in prompt
    assert answer.startswith("**Line 1: `from fastapi import FastAPI`**"), (
        "a line-by-line answer must not be replaced by a summary or a table"
    )


def test_a_longer_source_file_is_handed_over_in_order_with_a_continuation_rule(monkeypatch):
    _fake_generate, captured = _capture_prompt()
    monkeypatch.setattr("backend.services.chat_service.generate_text", _fake_generate)

    total = len(SOURCE_LINES)
    split = total // 2
    context = _evidence_context((1, split), (split + 1, total))
    generate_answer("Explain every line of this code like a beginner.", context)

    prompt = captured["prompt"]
    assert prompt.index("EVIDENCE 1") < prompt.index("EVIDENCE 2"), (
        "evidence blocks keep their source order"
    )
    assert prompt.index("class Counter:") < prompt.index("except ValueError as error:"), (
        "the file's constructs must reach the model in their original order"
    )
    assert f"Lines 1-{split}" in prompt and f"Lines {split + 1}-{total}" in prompt
    assert "divide the walkthrough into numbered sections" in prompt


# ── The streaming endpoint ("normal chat") builds the same walkthrough prompt ─

def _stream_answer(question: str, retrieval) -> tuple[str, str]:
    """POST the streaming chat endpoint and return (prompt sent, answer streamed)."""
    from unittest.mock import patch

    from fastapi.testclient import TestClient

    from backend.app import app
    from backend.services.security_service import get_current_user

    captured: dict[str, str] = {}

    def _fake_stream(prompt: str):
        captured["prompt"] = prompt
        yield "**Line 1: `from fastapi import FastAPI`**\n"
        yield "**Meaning of this line:** It imports the web framework.\n"

    client = TestClient(app)
    app.dependency_overrides[get_current_user] = lambda: {"id": "tester", "role": "employee"}
    try:
        with patch(
            "backend.services.agent_service.AgentOrchestrator.execute_plan", return_value=retrieval
        ), patch(
            "backend.services.llm_service.generate_text_stream", side_effect=_fake_stream
        ), patch(
            "backend.services.semantic_cache.is_cacheable", return_value=False
        ), patch(
            "backend.routers.knowledge_chat.capture_live_evaluation_artifacts"
        ), patch(
            "backend.routers.knowledge_chat.schedule_live_evaluation", return_value=None
        ):
            body = client.post(
                "/knowledge/chat/stream",
                json={"question": question},
            ).text
    finally:
        app.dependency_overrides.clear()

    events = [json.loads(line) for line in body.splitlines() if line.strip()]
    answer = "".join(event.get("content", "") for event in events if event["type"] == "chunk")
    return captured.get("prompt", ""), answer


def _code_retrieval():
    from backend.services.retrieval_models import RetrievalResult, RetrievedChunk

    last = len(SOURCE_LINES)
    chunk = RetrievedChunk(
        id=f"app-py-lines-1-{last}",
        text=SOURCE,
        filename="app.py",
        path="app.py",
        metadata={
            "code_file": True,
            "source_type": "code",
            "line_start": 1,
            "line_end": last,
            "location": f"Lines 1-{last}",
        },
    )
    result = RetrievalResult(
        chunks=[chunk],
        context=_evidence_context((1, last)),
        citations=[chunk.filename],
        citation_details=[
            {"documentName": chunk.filename, "location": f"Lines 1-{last}", "chunk_text": chunk.text}
        ],
    )
    result.exact_source_file_evidence = True
    return result


def test_streaming_chat_switches_to_the_per_line_rules():
    prompt, answer = _stream_answer("Explain each line of this code with syntax.", _code_retrieval())

    assert "from fastapi import FastAPI" in prompt
    assert "**Line N: `the exact source line`**" in prompt
    assert "**Syntax explanation:**" in prompt
    # The rules that ask for the smallest answer and forbid walking the evidence
    # must be gone, or the model would summarise the file instead.
    assert "smallest answer that fully satisfies" not in prompt
    assert "Do not restate large portions of the retrieved text" not in prompt
    assert "Do not narrate or walk through the evidence" not in prompt
    assert answer.startswith("**Line 1: `from fastapi import FastAPI`**")


def test_streaming_chat_keeps_the_ordinary_rules_for_ordinary_questions():
    prompt, _ = _stream_answer("What is the vendor security review procedure?", _code_retrieval())

    assert "smallest answer that fully satisfies" in prompt
    assert "Do not restate large portions of the retrieved text" in prompt
    assert "**Line N: `the exact source line`**" not in prompt
