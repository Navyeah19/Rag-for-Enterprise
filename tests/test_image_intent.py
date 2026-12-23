"""Intent classification for image requests (RAG1 spec section 1).

The point of these cases is the distinction the spec asks for: the word "image"
in a message does not mean "draw me one". Generation, retrieval, annotation,
explanation, visual QA and ordinary text RAG must not collapse into each other.
"""

import pytest

from backend.services.image_intent import (
    IMAGE_ANNOTATION,
    IMAGE_EXPLANATION,
    IMAGE_GENERATION,
    IMAGE_QA,
    IMAGE_RETRIEVAL,
    TEXT_RAG,
    artifact_keywords,
    classify_image_intent,
    extract_annotation_target,
    involves_image_work,
)

CASES = [
    # The six spec scenarios.
    ("Generate a new image of an enterprise RAG architecture.", IMAGE_GENERATION),
    ("Show me the existing office floor plan.", IMAGE_RETRIEVAL),
    ("Show the floor plan and highlight the Engineering section.", IMAGE_ANNOTATION),
    ("Explain the enterprise RAG architecture with the image.", IMAGE_EXPLANATION),
    (
        "Show the architecture diagram and explain which components handle retrieval, "
        "reranking, and response generation.",
        IMAGE_EXPLANATION,
    ),
    ("What is our company leave policy?", TEXT_RAG),
    ("Highlight the Finance section on a floor plan that is not available in the knowledge base.", IMAGE_ANNOTATION),
    # "New" versus "existing" is the line the spec draws under the word 'image'.
    ("Create an image of a cat sitting on a server rack.", IMAGE_GENERATION),
    ("Draw a new diagram showing our ingestion pipeline.", IMAGE_GENERATION),
    ("Make me a picture of the dashboard layout.", IMAGE_GENERATION),
    ("Find the image of the office floor plan.", IMAGE_RETRIEVAL),
    ("Do we have a diagram of the retrieval flow?", IMAGE_RETRIEVAL),
    ("Open the existing architecture image.", IMAGE_RETRIEVAL),
    # Reading values off a picture is visual QA, not generation.
    ("What does the chart show about Q3 revenue?", IMAGE_QA),
    ("Read the visible metrics from the dashboard image.", IMAGE_QA),
    ("Find the dashboard and read the visible metrics.", IMAGE_QA),
    # Annotation needs both a mark verb and a visual target.
    ("Annotate the floor plan with an arrow to the server room.", IMAGE_ANNOTATION),
    ("Mark the Incident Response room on the diagram.", IMAGE_ANNOTATION),
    ("Outline the Engineering section in the picture.", IMAGE_ANNOTATION),
    # Explanation wording without any visual artifact is a text question.
    ("Explain how the retrieval pipeline works.", TEXT_RAG),
    ("Where is the leave policy documented?", TEXT_RAG),
    ("Summarise the employee directory.", TEXT_RAG),
    # A bare mention of 'image' is not a request to make one — it is a question
    # about the stored file, which is retrieval.
    ("Is the image in the knowledge base up to date?", IMAGE_RETRIEVAL),
    ("Do we have a floor plan of the third floor?", IMAGE_RETRIEVAL),
    ("Are there any dashboards in the knowledge base?", IMAGE_RETRIEVAL),
]


@pytest.mark.parametrize("question,expected", CASES)
def test_intent_classification(question, expected):
    assert classify_image_intent(question) == expected


def test_only_text_rag_skips_image_work():
    assert involves_image_work(TEXT_RAG) is False
    for intent in (IMAGE_GENERATION, IMAGE_RETRIEVAL, IMAGE_ANNOTATION, IMAGE_EXPLANATION, IMAGE_QA):
        assert involves_image_work(intent) is True


@pytest.mark.parametrize(
    "question,target",
    [
        ("Show the floor plan and highlight the Engineering section.", "Engineering section"),
        ("Mark the Incident Response room on the diagram.", "Incident Response room"),
        ("Outline Project Room 2 (Orion) in the picture.", "Project Room 2 (Orion)"),
        ("Annotate the floor plan to show the Server Room", "Server Room"),
    ],
)
def test_annotation_target_is_extracted(question, target):
    assert extract_annotation_target(question) == target


def test_artifact_keywords_drive_retrieval():
    # Keywords are whole phrases, so a source search gets "floor plan" rather
    # than the bare word "floor".
    assert "floor plan" in artifact_keywords("Show the office floor plan")
    assert "architecture diagram" in artifact_keywords("Explain the architecture diagram")
    assert artifact_keywords("What is our leave policy?") == []
