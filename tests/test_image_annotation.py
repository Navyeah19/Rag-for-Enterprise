"""Image annotation (RAG1 spec section 3): mark the real file, or say you cannot.

These tests hold the two promises that matter: the knowledge-base original is
never modified, and a region that cannot be grounded is reported as unresolved
instead of being drawn somewhere plausible.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.config import settings
from backend.services import kb_service, vision_service
from backend.services import image_annotation_service as ann
from backend.services.storage_service import ConversationStore

WIDTH, HEIGHT = 800, 600


class GroundingProvider:
    """Vision stand-in answering both locate and read-the-crop questions.

    A list lets one test script several attempts, which is what the
    re-grounding loop does when a box turns out to cover the wrong rooms.
    """

    name = "grounding-fake"

    def __init__(self, reply, transcript: str = ""):
        self.replies = reply if isinstance(reply, list) else [reply]
        self.transcripts = transcript if isinstance(transcript, list) else [transcript]
        self.prompts: list[str] = []

    def _next(self, queue: list[str]) -> str:
        return queue.pop(0) if len(queue) > 1 else queue[0]

    def analyze_image(self, image: bytes, prompt: str) -> str:
        self.prompts.append(prompt)
        if "Transcribe every piece of text" in prompt:
            return self._next(self.transcripts)
        return self._next(self.replies)


def locate(label: str, box, confidence: float = 0.8, found: bool = True) -> str:
    return json.dumps({"found": found, "label": label, "box": box, "confidence": confidence})


@pytest.fixture
def floor_plan(monkeypatch, tmp_path):
    """A knowledge base containing one generated floor-plan image."""
    Image = pytest.importorskip("PIL.Image")
    kb = tmp_path / "kb"
    kb.mkdir()
    source = kb / "floor_plan.png"
    Image.new("RGB", (WIDTH, HEIGHT), "white").save(source)

    store = ConversationStore(path=str(tmp_path / "assets.db"))
    monkeypatch.setattr("backend.services.storage_service.storage", store)
    monkeypatch.setattr(kb_service, "KNOWLEDGE_BASE", kb)

    patched = dataclasses_replace(
        annotated_image_dir=str(tmp_path / "annotated"),
        annotation_enabled=True,
        annotation_timeout_seconds=30,
        vision_max_retries=0,
    )
    monkeypatch.setattr(ann, "settings", patched)
    monkeypatch.setattr(vision_service, "_cache", {})
    monkeypatch.setattr(vision_service, "_cache_loaded", True)
    return SimpleNamespace(store=store, source=source, bytes=source.read_bytes(), tmp=tmp_path)


def dataclasses_replace(**overrides):
    import dataclasses

    return dataclasses.replace(settings, **overrides)


def use_reply(monkeypatch, reply: str, transcript: str = '["Engineering", "Room 201"]') -> GroundingProvider:
    provider = GroundingProvider(reply, transcript)
    monkeypatch.setattr(vision_service, "get_vision_provider", lambda: provider)
    monkeypatch.setattr(vision_service, "vision_available", lambda: True)
    return provider


def test_region_is_marked_on_a_copy_of_the_real_image(floor_plan, monkeypatch):
    use_reply(monkeypatch, locate("Engineering", [0.18, 0.22, 0.46, 0.58]))

    result = ann.annotate_source_image("floor_plan.png", "Engineering section", user_id="user-1")

    assert result["status"] == "annotated"
    assert result["source"]["filename"] == "floor_plan.png"
    assert result["url"] == f"/images/assets/{result['asset_id']}"
    assert result["evidence"]["confirmed"] is True

    annotated = Path(ann._asset_dir()) / result["filename"]
    assert annotated.is_file()
    assert annotated.read_bytes() != floor_plan.bytes
    # The knowledge-base original is untouched.
    assert floor_plan.source.read_bytes() == floor_plan.bytes

    asset = floor_plan.store.get_image_asset(result["asset_id"])
    assert asset["kind"] == "annotated"
    assert asset["source_filename"] == "floor_plan.png"
    assert asset["user_id"] == "user-1"


def test_pixel_coordinates_are_normalised_against_the_image_size(floor_plan, monkeypatch):
    use_reply(monkeypatch, locate("Engineering", [144, 132, 368, 348]))

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "annotated"
    assert result["box"] == [0.18, 0.22, 0.46, 0.58]


def test_grounding_prompt_asks_for_the_named_region(floor_plan, monkeypatch):
    provider = use_reply(monkeypatch, locate("Engineering", [0.18, 0.22, 0.46, 0.58]))

    ann.annotate_source_image("floor_plan.png", "Server Room")

    assert "Server Room" in provider.prompts[0]
    assert "Never estimate a position you cannot see" in provider.prompts[0]


def test_unlocatable_region_is_reported_without_drawing_anything(floor_plan, monkeypatch):
    use_reply(monkeypatch, json.dumps({"found": False}))

    result = ann.annotate_source_image("floor_plan.png", "Hydroponics bay", user_id="user-1")

    assert result["status"] == "unresolved"
    assert result["url"] is None
    assert "not drawn a guessed location" in result["answer"]
    assert result["source"]["filename"] == "floor_plan.png"
    assert floor_plan.store.list_image_assets() == []
    assert list(Path(ann._asset_dir()).glob("*.png")) == []


def test_unparsable_model_reply_is_treated_as_no_location(floor_plan, monkeypatch):
    use_reply(monkeypatch, "I can see several rooms but cannot tell which is which.")

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "unresolved"
    assert floor_plan.store.list_image_assets() == []


def test_weak_model_confidence_does_not_produce_an_annotation(floor_plan, monkeypatch):
    use_reply(monkeypatch, locate("Engineering", [0.18, 0.22, 0.46, 0.58], confidence=0.1))

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "unresolved"
    assert "not confident enough" in result["reason"]


def test_location_without_a_visible_label_is_not_marked(floor_plan, monkeypatch):
    # The model points somewhere, but nothing named 'Engineering' is visible.
    use_reply(monkeypatch, locate("Loading bay", [0.18, 0.22, 0.46, 0.58]))

    result = ann.annotate_source_image("floor_plan.png", "Hydroponics section")

    assert result["status"] == "unresolved"
    assert "no visible label" in result["reason"]
    assert floor_plan.store.list_image_assets() == []


def test_a_box_over_the_wrong_part_of_the_image_is_not_marked(floor_plan, monkeypatch):
    """The end-to-end failure this guards: the model points at Floor 1 (HR and
    Finance) while naming it 'Engineering'. Reading the crop is what catches it."""
    use_reply(
        monkeypatch,
        locate("Engineering section", [0.05, 0.1, 0.7, 0.4]),
        transcript='["HR DEPARTMENT", "Room 101", "FINANCE DIRECTOR", "Room 106"]',
    )

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "unresolved"
    assert "not the part you asked about" in result["reason"]
    assert "HR DEPARTMENT" in result["reason"]
    assert floor_plan.store.list_image_assets() == []
    assert list(Path(ann._asset_dir()).glob("*.png")) == []


def test_legible_region_text_confirms_the_location(floor_plan, monkeypatch):
    use_reply(
        monkeypatch,
        locate("Engineering", [0.18, 0.22, 0.46, 0.58]),
        transcript='["AI ENGINEERING", "Room 201", "SOFTWARE ENGINEERING"]',
    )

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "annotated"
    assert result["evidence"]["source"] == "region-text"
    assert "AI ENGINEERING" in result["evidence"]["visible"]


def test_a_wrong_first_box_is_retried_once_before_refusing(floor_plan, monkeypatch):
    """Telling the model what it landed on usually moves the box to Floor 2."""
    use_reply(
        monkeypatch,
        [
            locate("Engineering section", [0.05, 0.10, 0.70, 0.40]),
            locate("Engineering section", [0.05, 0.40, 0.80, 0.56]),
        ],
        transcript=['["HR DEPARTMENT", "Room 101"]', '["AI ENGINEERING", "SOFTWARE ENGINEERING"]'],
    )

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "annotated"
    assert result["box"] == [0.05, 0.40, 0.80, 0.56]


def test_box_covering_the_whole_image_is_rejected(floor_plan, monkeypatch):
    use_reply(monkeypatch, locate("Engineering", [0.0, 0.0, 1.0, 1.0]))

    assert ann.annotate_source_image("floor_plan.png", "Engineering section")["status"] == "unresolved"


def test_missing_source_image_is_reported_as_unavailable(floor_plan):
    result = ann.annotate_source_image("does_not_exist.png", "Engineering section")

    assert result["status"] == "source_unavailable"
    assert result["url"] is None
    assert "does_not_exist.png" in result["reason"]


def test_non_image_source_is_refused(floor_plan):
    (floor_plan.source.parent / "notes.pdf").write_bytes(b"%PDF-1.4 not really")

    result = ann.annotate_source_image("notes.pdf", "Engineering section")

    assert result["status"] == "source_unavailable"
    assert "not an image" in result["reason"]


def test_annotation_can_be_switched_off(floor_plan, monkeypatch):
    monkeypatch.setattr(ann, "settings", dataclasses_replace(annotation_enabled=False))

    result = ann.annotate_source_image("floor_plan.png", "Engineering section")

    assert result["status"] == "disabled"
    assert "IMAGE_ANNOTATION_ENABLED" in result["reason"]


def test_empty_target_asks_for_clarification(floor_plan):
    result = ann.annotate_source_image("floor_plan.png", "   ")

    assert result["status"] == "unresolved"
    assert "No region was named" in result["reason"]


@pytest.mark.parametrize(
    "values,expected",
    [
        ([0.1, 0.2, 0.3, 0.4], (0.1, 0.2, 0.3, 0.4)),
        ([0.3, 0.4, 0.1, 0.2], (0.1, 0.2, 0.3, 0.4)),
        ({"x1": 0.1, "y1": 0.2, "x2": 0.3, "y2": 0.4}, (0.1, 0.2, 0.3, 0.4)),
        ([80, 120, 240, 300], (0.1, 0.2, 0.3, 0.5)),
    ],
)
def test_box_coercion(values, expected):
    assert ann._normalize_box(values, WIDTH, HEIGHT) == expected


@pytest.mark.parametrize("values", [None, [], [0.1, 0.2], [0.1, 0.2, 0.3, 1.9], "not a box", [0.5, 0.5, 0.5, 0.5]])
def test_invalid_boxes_are_rejected(values):
    assert ann._normalize_box(values, WIDTH, HEIGHT) is None
