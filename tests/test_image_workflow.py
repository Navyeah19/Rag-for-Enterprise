"""The chat-facing image workflow (RAG1 spec sections 1, 4, 5 and 7).

``run_image_intent`` is what the conversation route calls, so this is where the
promise of the whole feature is checked: the right kind of image for the right
kind of question, and no image at all when none can honestly be produced.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.services import image_annotation_service as ann
from backend.services import image_generation_service as gen
from backend.services import image_workflow as wf
from backend.services import kb_service, vision_service
from backend.services.image_intent import (
    IMAGE_ANNOTATION,
    IMAGE_EXPLANATION,
    IMAGE_GENERATION,
    IMAGE_QA,
    IMAGE_RETRIEVAL,
    TEXT_RAG,
    classify_image_intent,
)
from backend.services.storage_service import ConversationStore

WIDTH, HEIGHT = 800, 600

FLOOR_PLAN_DETAIL = {
    "documentName": "floor_plan.png",
    "filename": "knowledge_base/floor_plan.png",
    "sourceType": "image",
    "evidenceType": "visual",
    "location": "Visual Evidence",
    "metadata": {"source_type": "image", "visual_analysis": "Office floor map with labelled rooms."},
}

ARCHITECTURE_DETAIL = {
    "documentName": "01_architecture.png",
    "filename": "knowledge_base/01_architecture.png",
    "sourceType": "image",
    "evidenceType": "visual",
    "metadata": {"source_type": "image"},
}

TEXT_DETAIL = {
    "documentName": "leave_policy.pdf",
    "filename": "knowledge_base/leave_policy.pdf",
    "sourceType": "pdf",
    "evidenceType": "text",
    "metadata": {"source_type": "pdf"},
}


class FakeVision:
    name = "fake-vision"

    def __init__(self, reply, transcript: str = '["Engineering", "Room 201"]'):
        self.reply = reply
        self.transcript = transcript

    def analyze_image(self, image: bytes, prompt: str) -> str:
        # Annotation asks twice: where is the region, and what does it say.
        if "Transcribe every piece of text" in prompt:
            return self.transcript
        return self.reply


@pytest.fixture
def world(monkeypatch, tmp_path):
    Image = pytest.importorskip("PIL.Image")
    kb = tmp_path / "kb"
    kb.mkdir()
    Image.new("RGB", (WIDTH, HEIGHT), "white").save(kb / "floor_plan.png")

    store = ConversationStore(path=str(tmp_path / "assets.db"))
    monkeypatch.setattr("backend.services.storage_service.storage", store)
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE", kb)

    monkeypatch.setattr(
        gen,
        "settings",
        dataclass_replace(settings, image_generation_provider="none", generated_image_dir=str(tmp_path / "generated")),
    )
    monkeypatch.setattr(
        ann,
        "settings",
        dataclass_replace(
            settings,
            annotated_image_dir=str(tmp_path / "annotated"),
            annotation_enabled=True,
            annotation_timeout_seconds=30,
            vision_max_retries=0,
        ),
    )
    monkeypatch.setattr(vision_service, "_cache", {})
    monkeypatch.setattr(vision_service, "_cache_loaded", True)
    monkeypatch.setattr(vision_service, "vision_available", lambda: True)

    def vision(reply: str):
        provider = FakeVision(reply)
        monkeypatch.setattr(vision_service, "get_vision_provider", lambda: provider)
        return provider

    return SimpleNamespace(store=store, tmp=tmp_path, kb=kb, monkeypatch=monkeypatch, vision=vision)


def dataclass_replace(base, **overrides):
    import dataclasses

    return dataclasses.replace(base, **overrides)


def run(question, details, world, intent=None):
    return wf.run_image_intent(
        question,
        intent=intent or classify_image_intent(question),
        citation_details=details,
        user_id="user-1",
        workspace="enterprise",
        conversation_id="conv-1",
    )


def test_generation_without_a_provider_shows_no_image_and_says_why(world):
    result = run("Generate a new image of an enterprise RAG architecture.", [], world)

    assert result["intent"] == IMAGE_GENERATION
    # No image, and no text description passed off as one.
    assert result["images"] == []
    assert "IMAGE_GENERATION_PROVIDER" in result["note"]


def test_generation_returns_the_generated_asset(world):
    monkeypatch = world.monkeypatch
    monkeypatch.setattr(
        gen,
        "settings",
        dataclass_replace(
            gen.settings,
            image_generation_provider="pollinations",
            image_generation_model="flux",
        ),
    )
    monkeypatch.setattr(
        gen.PollinationsProvider,
        "generate",
        lambda self, prompt, width, height: Path(world.kb / "floor_plan.png").read_bytes(),
    )

    result = run("Generate a new image of an enterprise RAG architecture.", [], world)

    assert len(result["images"]) == 1
    image = result["images"][0]
    assert image["kind"] == "generated"
    assert image["url"].startswith("/images/assets/")
    assert image["prompt"] == "an enterprise RAG architecture."
    assert world.store.get_image_asset(image["id"])["user_id"] == "user-1"


def test_retrieval_shows_the_knowledge_base_image_itself(world):
    result = run("Show me the existing office floor plan.", [FLOOR_PLAN_DETAIL, TEXT_DETAIL], world)

    assert result["intent"] == IMAGE_RETRIEVAL
    assert [(image["kind"], image["filename"]) for image in result["images"]] == [
        ("knowledge_base", "floor_plan.png")
    ]
    assert result["images"][0]["url"] == "/knowledge/file/floor_plan.png"
    assert result["note"] == ""


def test_retrieval_finds_the_image_by_name_when_no_chunk_cites_it(world):
    """Spec test B: the floor plan is the subject of the question, so it must be
    shown even when the text retriever cites only documents."""
    result = run("Show me the existing office floor plan.", [TEXT_DETAIL], world)

    assert [image["filename"] for image in result["images"]] == ["floor_plan.png"]
    assert result["images"][0]["kind"] == "knowledge_base"
    assert result["images"][0]["url"] == "/knowledge/file/floor_plan.png"
    assert result["note"] == ""


def test_retrieval_says_so_when_no_image_was_found(world):
    result = run("Show me the quarterly sales funnel chart.", [TEXT_DETAIL], world)

    assert result["images"] == []
    assert "No image in the knowledge base matches" in result["note"]


def test_an_unmarkable_region_still_shows_the_real_image_unmodified(world):
    """The user asked to see the plan as well as to mark it: the honest half of
    that request is still honoured."""
    world.vision(json.dumps({"found": False}))

    result = run("Show the floor plan and highlight the Engineering section.", [FLOOR_PLAN_DETAIL], world)

    image = result["images"][0]
    assert image["kind"] == "knowledge_base"
    assert image["filename"] == "floor_plan.png"
    assert "unmodified" in image["caption"]
    assert "could not be confirmed" in image["note"]
    assert "could not mark" in result["note"]


def test_a_shared_stopword_does_not_pull_in_an_unrelated_image(world):
    """'the' is in both filenames; only the one that names the subject matches."""
    from PIL import Image

    Image.new("RGB", (40, 40), "white").save(world.kb / "the-generative-ai-value-chain-vw.png")

    result = run("Show me the existing office floor plan.", [TEXT_DETAIL], world)

    assert [image["filename"] for image in result["images"]] == ["floor_plan.png"]


def test_annotation_returns_the_annotated_copy_and_its_original(world):
    world.vision(json.dumps({"found": True, "label": "Engineering", "box": [0.18, 0.22, 0.46, 0.58], "confidence": 0.9}))

    result = run("Show the floor plan and highlight the Engineering section.", [FLOOR_PLAN_DETAIL], world)

    assert result["intent"] == IMAGE_ANNOTATION
    image = result["images"][0]
    assert image["kind"] == "annotated"
    assert image["original_filename"] == "floor_plan.png"
    assert image["original_url"] == "/knowledge/file/floor_plan.png"
    assert Path(image["filename"]).name.startswith("annotated-floor_plan")
    assert (Path(ann._asset_dir()) / image["filename"]).is_file()


def test_annotation_of_a_region_that_is_not_there_marks_nothing(world):
    world.vision(json.dumps({"found": True, "label": "Finance", "box": [0.1, 0.1, 0.3, 0.3], "confidence": 0.9}))

    result = run(
        "Show the floor plan and highlight the Hydroponics section.",
        [FLOOR_PLAN_DETAIL],
        world,
    )

    # No annotated copy exists; only the untouched original is shown.
    assert [image["kind"] for image in result["images"]] == ["knowledge_base"]
    assert "could not mark" in result["note"]
    assert "guessed" in result["note"]


def test_annotation_without_any_image_refuses_to_draw_a_replacement(world):
    result = run("Highlight the server room on the data centre rack diagram.", [], world)

    assert result["images"] == []
    assert "nothing was annotated" in result["note"]


def test_a_floor_plan_is_annotated_even_when_no_text_chunk_cited_it(world):
    """Spec test C: the request names the picture, so it is found and marked."""
    world.vision(json.dumps({"found": True, "label": "Engineering", "box": [0.18, 0.22, 0.46, 0.58], "confidence": 0.9}))

    result = run("Show the floor plan and highlight the Engineering section.", [], world)

    assert result["intent"] == IMAGE_ANNOTATION
    assert result["images"][0]["kind"] == "annotated"
    assert result["images"][0]["original_filename"] == "floor_plan.png"


def test_explanation_reads_the_diagram_and_labels_where_it_came_from(world):
    world.vision("User asks, the retriever searches, the reranker orders, the generator answers.")

    result = run("Explain the enterprise RAG architecture with the image.", [ARCHITECTURE_DETAIL], world)

    assert result["intent"] == IMAGE_EXPLANATION
    assert result["images"][0]["filename"] == "01_architecture.png"
    assert "What the diagram shows" in result["note"]
    assert "01_architecture.png" in result["note"]


def test_visual_qa_shows_the_image_it_asks_about(world):
    result = run("What does the chart show about Q3 revenue?", [ARCHITECTURE_DETAIL], world)

    assert result["intent"] == IMAGE_QA
    assert result["images"][0]["kind"] == "knowledge_base"


def test_text_questions_produce_no_images_and_no_note(world):
    result = run("What is our company leave policy?", [TEXT_DETAIL], world)

    assert result["intent"] == TEXT_RAG
    assert result["images"] == []
    assert result["note"] == ""


def test_only_a_few_images_are_attached(world):
    details = [
        {**ARCHITECTURE_DETAIL, "documentName": f"diagram_{index}.png", "filename": f"diagram_{index}.png"}
        for index in range(6)
    ]

    result = run("Show me the architecture diagrams.", details, world, intent=IMAGE_RETRIEVAL)

    assert len(result["images"]) == wf.MAX_IMAGES


def test_the_image_named_in_the_question_is_the_one_annotated(world):
    world.vision(json.dumps({"found": True, "label": "Engineering", "box": [0.18, 0.22, 0.46, 0.58], "confidence": 0.9}))

    result = run(
        "Show the floor plan and highlight the Engineering section.",
        [ARCHITECTURE_DETAIL, FLOOR_PLAN_DETAIL],
        world,
        intent=IMAGE_ANNOTATION,
    )

    assert result["images"][0]["original_filename"] == "floor_plan.png"
