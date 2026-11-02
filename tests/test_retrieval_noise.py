import pytest

from backend.config import settings
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.retrieval_models import RetrievedChunk


@pytest.fixture
def cutoff():
    previous = settings.rerank_score_cutoff
    object.__setattr__(settings, "rerank_score_cutoff", -5.0)
    yield -5.0
    object.__setattr__(settings, "rerank_score_cutoff", previous)


def _chunk(
    chunk_id: str,
    text: str,
    *,
    filename: str = "doc.pdf",
    path: str | None = None,
    metadata: dict | None = None,
) -> RetrievedChunk:
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=path or filename,
        metadata=metadata or {},
    )


def test_legacy_copy_is_dropped_when_the_revised_document_is_retrieved():
    legacy = _chunk(
        "legacy",
        "Employees receive 20 days of leave.",
        filename="leave__policy.pdf",
        path="knowledge_base/old/leave__policy.pdf",
    )
    revised = _chunk(
        "revised",
        "Employees receive 24 days of annual leave.",
        filename="02_Global_Leave_Time_Off_Policy_Revised.pdf",
        path="knowledge_base/new/02_Global_Leave_Time_Off_Policy_Revised.pdf",
    )
    unrelated = _chunk(
        "unrelated",
        "Project Orion delivery schedule.",
        filename="project_portfolio.pptx",
        path="knowledge_base/new/Project Portfolio.pptx",
    )

    kept = HybridSearchService._prefer_revised_documents([legacy, revised, unrelated])

    assert [chunk.id for chunk in kept] == ["revised", "unrelated"]


def test_legacy_copy_survives_when_no_revised_counterpart_was_retrieved():
    legacy = _chunk(
        "legacy",
        "The IT asset lifecycle standard covers procurement.",
        filename="01_it_asset_lifecycle_standard.pdf",
        path="knowledge_base/old/01_it_asset_lifecycle_standard.pdf",
    )
    unrelated = _chunk(
        "unrelated",
        "Employees receive 24 days of annual leave.",
        filename="02_Global_Leave_Time_Off_Policy_Revised.pdf",
        path="knowledge_base/new/02_Global_Leave_Time_Off_Policy_Revised.pdf",
    )

    kept = HybridSearchService._prefer_revised_documents([legacy, unrelated])

    assert [chunk.id for chunk in kept] == ["legacy", "unrelated"]


def test_preview_image_is_dropped_for_a_text_question():
    preview = _chunk(
        "preview",
        "[Visual Evidence]\n**Document Preview (PDF)**\nEmployee Leave Policy",
        filename="07_pdf_preview.png",
        path="knowledge_base/new/additional_dataset/images/07_pdf_preview.png",
        metadata={"source_type": "image"},
    )

    kept = HybridSearchService._drop_retrieval_noise([preview], "What is the leave policy?")

    assert kept == []


def test_preview_image_is_kept_when_the_question_asks_for_it():
    preview = _chunk(
        "preview",
        "[Visual Evidence]\n**Document Preview (PDF)**\nEmployee Leave Policy",
        filename="07_pdf_preview.png",
        path="knowledge_base/new/additional_dataset/images/07_pdf_preview.png",
        metadata={"source_type": "image"},
    )

    kept = HybridSearchService._drop_retrieval_noise([preview], "Show me the preview image.")

    assert [chunk.id for chunk in kept] == ["preview"]


def test_running_header_boilerplate_is_stripped_from_kept_text():
    chunk = _chunk(
        "policy",
        "WORKING REVISION \u2014 owner approval required before official use Page 2 "
        "HR Employee Handbook \u2014 continued 5. Working hours, attendance and flexible work "
        "Working hours depend on the employee's assigned schedule.",
        filename="01_HR_Employee_Handbook_Revised.pdf",
        path="knowledge_base/new/01_HR_Employee_Handbook_Revised.pdf",
    )

    kept = HybridSearchService._drop_retrieval_noise([chunk], "What are the working hours?")

    assert len(kept) == 1
    assert "WORKING REVISION" not in kept[0].text
    assert "continued" not in kept[0].text
    assert "5. Working hours, attendance and flexible work" in kept[0].text


def test_slide_boilerplate_is_stripped():
    chunk = _chunk("portfolio", "Project Portfolio & Financial Overview\n\nMade with SlideMaker.app")

    kept = HybridSearchService._drop_retrieval_noise([chunk], "What is in the portfolio?")

    assert "SlideMaker" not in kept[0].text
    assert "Project Portfolio & Financial Overview" in kept[0].text


def test_anonymous_chunk_is_dropped():
    anonymous = _chunk("anon", "Ungrounded text with no source.", filename="Unknown", path="Unknown")

    kept = HybridSearchService._drop_retrieval_noise([anonymous], "anything")

    assert kept == []


def test_rerank_cutoff_drops_only_low_cross_encoder_scores(cutoff):
    low = _chunk("low", "unrelated prose")
    low.rerank_score = -9.0
    low._cross_encoder_scored = True
    high = _chunk("high", "relevant prose")
    high.rerank_score = -1.0
    high._cross_encoder_scored = True

    kept = HybridSearchService._drop_below_rerank_cutoff([low, high])

    assert [chunk.id for chunk in kept] == ["high"]


def test_rerank_cutoff_ignores_unscored_semantic_scores(cutoff):
    semantic_only = _chunk("semantic-only", "prose ranked by search")
    semantic_only.rerank_score = -9.0

    kept = HybridSearchService._drop_below_rerank_cutoff([semantic_only])

    assert [chunk.id for chunk in kept] == ["semantic-only"]


def test_rerank_cutoff_exempts_visual_and_structured_chunks(cutoff):
    image = _chunk("image", "floor plan", filename="floor_plan.png", metadata={"source_type": "image"})
    image.rerank_score = -9.0
    image._cross_encoder_scored = True
    row = _chunk("row", "Employee: Ada", metadata={"doc_type": "table_row"})
    row.rerank_score = -9.0
    row._cross_encoder_scored = True

    kept = HybridSearchService._drop_below_rerank_cutoff([image, row])

    assert [chunk.id for chunk in kept] == ["image", "row"]


def test_rerank_cutoff_never_empties_the_result(cutoff):
    only = _chunk("only", "weak but only candidate")
    only.rerank_score = -9.0
    only._cross_encoder_scored = True

    kept = HybridSearchService._drop_below_rerank_cutoff([only])

    assert [chunk.id for chunk in kept] == ["only"]


def test_dedup_keeps_distinct_table_rows_and_distinct_policy_sections(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    chunks = [
        _chunk(
            "row-ada",
            "Employee Name: Ada Lovelace\nDepartment: AI Engineering\nAllocation: 100%",
            filename="project_allocation.xlsx",
            metadata={"doc_type": "table_row", "structured_id": "sid-1", "row": 2},
        ),
        _chunk(
            "row-grace",
            "Employee Name: Grace Hopper\nDepartment: AI Engineering\nAllocation: 80%",
            filename="project_allocation.xlsx",
            metadata={"doc_type": "table_row", "structured_id": "sid-1", "row": 3},
        ),
        _chunk(
            "hours",
            "5. Working hours Employees work 40 hours per week. "
            "Core collaboration hours are 10:00 to 16:00.",
            filename="01_HR_Employee_Handbook_Revised.pdf",
            metadata={"section": "5. Working hours"},
        ),
        _chunk(
            "remote",
            "6. Remote work Employees may work remotely two days per week "
            "with manager approval.",
            filename="01_HR_Employee_Handbook_Revised.pdf",
            metadata={"section": "6. Remote work"},
        ),
    ]

    result = service._build_context(
        chunks,
        query="What are the working hours and remote work rules?",
        max_chunks_override=10,
        character_limit_override=100000,
    )

    assert {"row-ada", "row-grace", "hours", "remote"} <= {chunk.id for chunk in result.chunks}
