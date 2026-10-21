"""Source metadata must survive retrieval → rerank → filter → context → citation.

Every citation detail is expected to carry the same structured source identity
(page, sheet, row, slide, chunk id, text origin, and the full metadata dict)
regardless of which stage produced it. These tests use synthetic chunks so they
never depend on real documents or network access.
"""

from backend.services import chat_service, evidence_filter as ef
from backend.services import entity_grounding
from backend.services.cache_service import BM25CorpusCache
from backend.services.hybrid_search import HybridSearchService
from backend.services.query_requirements import RetrievalRequirement
from backend.services.retrieval_models import (
    EvidenceConflict,
    RetrievedChunk,
    RetrievalResult,
    build_source_aware_context,
    citation_location,
    citation_page_number,
    conflict_participant,
    detail_from_chunk,
    detect_conflicts,
    evidence_situation,
    make_conflict_id,
)
from backend.services.storage_service import ConversationStore


def _pdf_chunk():
    return RetrievedChunk(
        id="pdf1",
        text="The leave policy grants annual leave.",
        filename="hr/policies/leave.pdf",
        path="hr/policies/leave.pdf",
        metadata={
            "content_type": "document",
            "source_type": "document",
            "page": 2,
            "page_index": 1,
            "chunk_id": 41,
            "chunk_index": 3,
            "section": "Annual Leave",
            "preview": "Annual leave accrual details.",
            "bbox": [72.0, 80.0, 540.0, 120.0],
            "document_title": "HR Handbook",
        },
        page=2,
        page_index=1,
        chunk_id=41,
        chunk_index=3,
        section="Annual Leave",
        preview="Annual leave accrual details.",
        bbox=[72.0, 80.0, 540.0, 120.0],
        document_title="HR Handbook",
    )


def _sheet_chunk():
    return RetrievedChunk(
        id="row1",
        text="Employee ID: E101\nName: Ada\nDepartment: HR",
        filename="spreadsheets/employees.xlsx",
        path="spreadsheets/employees.xlsx",
        metadata={
            "doc_type": "table_row",
            "structured_id": "structured:abc",
            "sheet": "Employee Directory",
            "row": 14,
            "source_type": "xlsx",
            "content_type": "data",
        },
    )


def _slide_chunk():
    return RetrievedChunk(
        id="slide1",
        text="Q3 revenue trend chart.",
        filename="decks/portfolio.pptx",
        path="decks/portfolio.pptx",
        metadata={"content_type": "presentation", "slide": 5},
    )


def _visual_chunk():
    return RetrievedChunk(
        id="img1",
        text="A floor plan diagram showing rooms.",
        filename="maps/floor_plan.png",
        path="maps/floor_plan.png",
        metadata={
            "source_type": "image",
            "content_type": "image",
            "text_origin": "vision",
        },
    )


def _text_chunk():
    return RetrievedChunk(
        id="txt1",
        text="Onboarding checklist for new hires.",
        filename="notes/onboarding.md",
        path="notes/onboarding.md",
        metadata={"content_type": "markdown"},
    )


# ── Shared builders ─────────────────────────────────────────────────────────


def test_detail_from_chunk_preserves_pdf_evidence():
    detail = detail_from_chunk(_pdf_chunk())
    assert detail["documentName"] == "leave.pdf"
    assert detail["source_file"] == "hr/policies/leave.pdf"
    assert detail["pageNumber"] == 2
    assert detail["location"] == "Page 2"
    assert detail["section"] == "Annual Leave"
    assert detail["preview"] == "Annual leave accrual details."
    assert detail["bbox"] == [72.0, 80.0, 540.0, 120.0]
    assert detail["chunk_id"] == 41
    assert detail["chunk_index"] == 3
    assert detail["document_title"] == "HR Handbook"
    assert detail["chunk_text"] == "The leave policy grants annual leave."
    assert detail["textOrigin"] is None
    assert detail["evidenceType"] == "text"
    assert detail["metadata"]["page"] == 2


def test_detail_from_chunk_preserves_sheet_row_and_slide():
    sheet = detail_from_chunk(_sheet_chunk())
    assert sheet["sheet_name"] == "Employee Directory"
    assert sheet["row_number"] == 14
    assert sheet["location"] == "Sheet Employee Directory, row 14"

    slide = detail_from_chunk(_slide_chunk())
    assert slide["slide_number"] == 5
    assert slide["location"] == "Slide 5"


def test_detail_from_chunk_marks_visual_evidence():
    detail = detail_from_chunk(_visual_chunk())
    assert detail["evidenceType"] == "visual"
    assert detail["location"] == "Visual Evidence"
    assert detail["source_type"] == "image"
    assert detail["text_origin"] == "vision"


def test_detail_from_chunk_plain_text_has_no_location():
    detail = detail_from_chunk(_text_chunk())
    assert detail["location"] is None
    assert detail["pageNumber"] is None
    assert detail["evidenceType"] == "text"


def test_citation_helpers_cover_all_source_kinds():
    assert citation_page_number(_pdf_chunk()) == 2
    assert citation_location(_pdf_chunk()) == "Page 2"
    assert citation_location(_sheet_chunk()) == "Sheet Employee Directory, row 14"
    assert citation_location(_slide_chunk()) == "Slide 5"
    assert citation_location(_visual_chunk()) == "Visual Evidence"
    assert citation_location(_text_chunk()) is None


# ── Context construction (hybrid search) ────────────────────────────────────


def test_build_context_details_preserve_metadata(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    sheet = _sheet_chunk()
    sheet.rerank_score = 0.8
    other = RetrievedChunk(
        id="other",
        text="Finance quarterly revenue targets.",
        filename="finance.pdf",
        path="finance.pdf",
        metadata={"content_type": "document"},
        rerank_score=0.2,
    )

    result = service._build_context([sheet, other])

    assert result.citation_details
    detail = next(
        d for d in result.citation_details if d["documentName"] == "employees.xlsx"
    )
    assert detail["sheet_name"] == "Employee Directory"
    assert detail["row_number"] == 14
    assert detail["location"] == "Sheet Employee Directory, row 14"
    assert detail["metadata"]["doc_type"] == "table_row"
    assert detail["metadata"]["structured_id"] == "structured:abc"


# ── Evidence filtering stages ───────────────────────────────────────────────


def test_synthesize_detail_never_strips_chunk_metadata():
    detail = ef._synthesize_detail(_pdf_chunk(), None)
    assert detail["pageNumber"] == 2
    assert detail["location"] == "Page 2"
    assert detail["section"] == "Annual Leave"
    assert detail["bbox"] == [72.0, 80.0, 540.0, 120.0]
    assert detail["chunk_id"] == 41
    assert detail["chunk_index"] == 3
    assert detail["document_title"] == "HR Handbook"
    assert detail["metadata"]["page"] == 2


def _result_with_pdf():
    chunks = [_pdf_chunk()]
    chunks[0].rerank_score = -0.4
    details = [detail_from_chunk(chunks[0])]
    return RetrievalResult(
        chunks=chunks,
        context=chunks[0].text,
        citations=["leave.pdf"],
        citation_details=details,
    )


def test_relevance_filter_preserves_source_metadata():
    kept = ef.filter_by_relevance(_result_with_pdf())
    assert kept.chunks
    detail = kept.citation_details[0]
    assert detail["pageNumber"] == 2
    assert detail["location"] == "Page 2"
    assert detail["chunk_id"] == 41
    assert detail["metadata"]["section"] == "Annual Leave"


def test_grounding_filter_preserves_source_metadata():
    kept = ef.filter_by_grounding(
        _result_with_pdf(),
        "The leave policy grants annual leave for employees.",
    )
    assert kept.chunks
    detail = kept.citation_details[0]
    assert detail["pageNumber"] == 2
    assert detail["location"] == "Page 2"
    assert detail["chunk_id"] == 41
    assert detail["metadata"]["section"] == "Annual Leave"


# ── Entity grounding composition ────────────────────────────────────────────


def test_entity_compose_result_preserves_source_metadata():
    chunk = _sheet_chunk()
    chunk.rerank_score = 0.8
    result = entity_grounding._compose_result([chunk])
    assert result.citation_details
    detail = result.citation_details[0]
    assert detail["sheet_name"] == "Employee Directory"
    assert detail["row_number"] == 14
    assert detail["location"] == "Sheet Employee Directory, row 14"
    assert detail["metadata"]["structured_id"] == "structured:abc"


def test_entity_compose_result_keeps_visual_evidence_location():
    chunk = _visual_chunk()
    chunk.rerank_score = 0.9
    result = entity_grounding._compose_result([chunk])
    detail = result.citation_details[0]
    assert detail["evidenceType"] == "visual"
    assert detail["location"] == "Visual Evidence"
    assert detail["text_origin"] == "vision"


# ── Persistence round-trip ──────────────────────────────────────────────────


def test_citation_storage_round_trips_source_metadata(tmp_path):
    store = ConversationStore(str(tmp_path / "store.db"))
    conversation = store.create_conversation("enterprise", "Metadata round trip")
    store.add_message(conversation["id"], "user", "What does the leave policy say?")
    message = store.get_messages(conversation["id"])[-1]
    detail = detail_from_chunk(_pdf_chunk())

    count = store.add_citations(message["id"], ["leave.pdf"], [detail])
    assert count == 1

    restored = store.get_message_citations(message["id"])
    assert restored[0]["pageNumber"] == 2
    assert restored[0]["location"] == "Page 2"
    assert restored[0]["chunk_id"] == 41
    assert restored[0]["metadata"]["section"] == "Annual Leave"


# ── Source-aware context builder ────────────────────────────────────────────


def _second_pdf_chunk():
    return RetrievedChunk(
        id="pdf2",
        text="Accrual is twenty days per year.",
        filename="hr/policies/leave.pdf",
        path="hr/policies/leave.pdf",
        metadata={"content_type": "document", "source_type": "document", "page": 3},
        page=3,
    )


def _ocr_chunk():
    return RetrievedChunk(
        id="ocr1",
        text="Extracted text from a scanned memo.",
        filename="scan/memo.pdf",
        path="scan/memo.pdf",
        metadata={"source_type": "document", "text_origin": "ocr"},
    )


def test_context_single_source():
    context = build_source_aware_context([_pdf_chunk()])
    assert context.startswith("SOURCE: leave.pdf")
    assert "source_file: hr/policies/leave.pdf" in context
    assert "source_type: document" in context
    assert "EVIDENCE 1" in context
    assert "The leave policy grants annual leave." in context
    assert context.count("SOURCE:") == 1


def test_context_multiple_sources_distinguishable():
    context = build_source_aware_context([_pdf_chunk(), _sheet_chunk()])
    assert "SOURCE: leave.pdf" in context
    assert "SOURCE: employees.xlsx" in context
    assert context.index("SOURCE: leave.pdf") < context.index("SOURCE: employees.xlsx")
    assert "The leave policy grants annual leave." in context
    assert "Name: Ada" in context


def test_context_chunks_from_one_source_grouped():
    context = build_source_aware_context([_pdf_chunk(), _second_pdf_chunk()])
    assert context.count("SOURCE: leave.pdf") == 1
    assert "EVIDENCE 1" in context
    assert "EVIDENCE 2" in context
    assert "The leave policy grants annual leave." in context
    assert "Accrual is twenty days per year." in context


def test_context_pdf_page_metadata():
    context = build_source_aware_context([_pdf_chunk()])
    assert "location: Page 2" in context
    assert "page_number: 2" in context


def test_context_xlsx_sheet_row_metadata():
    context = build_source_aware_context([_sheet_chunk()])
    assert "location: Sheet Employee Directory, row 14" in context
    assert "sheet_name: Employee Directory" in context
    assert "row_number: 14" in context


def test_context_pptx_slide_metadata():
    context = build_source_aware_context([_slide_chunk()])
    assert "location: Slide 5" in context
    assert "slide_number: 5" in context


def test_context_image_metadata():
    context = build_source_aware_context([_visual_chunk()])
    assert "source_type: image" in context
    assert "text_origin: vision" in context
    assert "[Visual Evidence from floor_plan.png]" in context


def test_context_ocr_and_vision_text_origin():
    context = build_source_aware_context([_ocr_chunk(), _visual_chunk()])
    assert "text_origin: ocr" in context
    assert "text_origin: vision" in context
    assert "[Visual Evidence from memo.pdf]" in context
    assert "[Visual Evidence from floor_plan.png]" in context


def test_context_chunk_ids():
    context = build_source_aware_context([_pdf_chunk()])
    assert "chunk_id: 41" in context


def test_context_requirement_keys():
    chunk = _pdf_chunk()
    chunk.metadata["requirement"] = "leave"
    context = build_source_aware_context([chunk])
    assert "requirement: leave" in context


def test_context_missing_metadata_not_fabricated():
    context = build_source_aware_context([_text_chunk()])
    assert "location: " not in context
    assert "page_number: " not in context
    assert "sheet_name: " not in context
    assert "slide_number: " not in context
    assert "chunk_id: " not in context
    assert "text_origin: " not in context
    assert "requirement: " not in context
    assert "Page None" not in context
    assert "Sheet None" not in context


def test_context_citation_metadata_available():
    chunk = _pdf_chunk()
    context = build_source_aware_context([chunk])
    detail = detail_from_chunk(chunk)
    assert "SOURCE: leave.pdf" in context
    assert "page_number: 2" in context
    assert detail["documentName"] == "leave.pdf"
    assert detail["pageNumber"] == 2
    assert detail["location"] == "Page 2"
    assert detail["chunk_id"] == 41


def test_context_budget_preserves_metadata_of_admitted_evidence(tmp_path):
    from backend.config import settings

    original = settings.context_character_limit
    object.__setattr__(settings, "context_character_limit", 60)
    try:
        big = RetrievedChunk(
            id="big",
            text="Quarterly budget approved for the next fiscal year." * 4,
            filename="budget.pdf",
            path="budget.pdf",
            metadata={"content_type": "document", "page": 9},
        )
        service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
        result = service._build_context([big, _pdf_chunk()])
    finally:
        object.__setattr__(settings, "context_character_limit", original)

    assert "page_number: 2" in result.context
    assert "chunk_id: 41" in result.context
    assert "Quarterly budget approved" not in result.context


def test_context_rebuilt_after_filter_is_source_aware():
    chunk = _pdf_chunk()
    chunk.rerank_score = -0.4
    result = RetrievalResult(
        chunks=[chunk],
        context=build_source_aware_context([chunk]),
        citations=["leave.pdf"],
        citation_details=[detail_from_chunk(chunk)],
    )
    kept = ef.filter_by_relevance(result)
    assert "SOURCE: leave.pdf" in kept.context
    assert "page_number: 2" in kept.context


def test_context_rebuilt_after_grounding_is_source_aware():
    chunk = _pdf_chunk()
    chunk.rerank_score = -0.4
    result = RetrievalResult(
        chunks=[chunk],
        context=build_source_aware_context([chunk]),
        citations=["leave.pdf"],
        citation_details=[detail_from_chunk(chunk)],
    )
    kept = ef.filter_by_grounding(
        result, "The leave policy grants annual leave for employees."
    )
    assert kept.chunks
    assert "SOURCE: leave.pdf" in kept.context
    assert "page_number: 2" in kept.context


def test_context_compose_result_is_source_aware():
    chunk = _sheet_chunk()
    chunk.rerank_score = 0.8
    result = entity_grounding._compose_result([chunk])
    assert "SOURCE: employees.xlsx" in result.context
    assert "row_number: 14" in result.context


def test_retrieve_stamps_requirement_on_requirement_pass(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: type(
        "R", (), {"predict": lambda self, pairs: [len(doc) for _, doc in pairs]}
    )()
    service.index_chunks(
        "enterprise",
        [
            {"id": "leave_doc", "text": "Annual leave accrues to twenty days per year.", "filename": "a.pdf", "path": "a.pdf", "metadata": {"content_type": "document"}},
            {"id": "laptop_doc", "text": "The laptop policy covers hardware issued to staff.", "filename": "b.pdf", "path": "b.pdf", "metadata": {"content_type": "document"}},
            {"id": "c", "text": "Finance quarterly revenue targets.", "filename": "c.pdf", "path": "c.pdf", "metadata": {"content_type": "document"}},
            {"id": "d", "text": "Sales onboarding checklist.", "filename": "d.pdf", "path": "d.pdf", "metadata": {"content_type": "document"}},
            {"id": "e", "text": "Support escalation workflow.", "filename": "e.pdf", "path": "e.pdf", "metadata": {"content_type": "document"}},
            {"id": "f", "text": "Procurement vendor evaluation.", "filename": "f.pdf", "path": "f.pdf", "metadata": {"content_type": "document"}},
            {"id": "g", "text": "Warehouse shelving layout.", "filename": "g.pdf", "path": "g.pdf", "metadata": {"content_type": "document"}},
            {"id": "h", "text": "Catering menu for the offsite.", "filename": "h.pdf", "path": "h.pdf", "metadata": {"content_type": "document"}},
        ],
    )

    result = service.retrieve(
        "annual leave",
        use_semantic=False,
        requirements=[RetrievalRequirement(key="laptop", text="laptop policy")],
    )

    assert "requirement: laptop" in result.context
    assert "The laptop policy covers hardware issued to staff." in result.context


def test_generation_prompt_includes_source_aware_rules(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        chat_service, "generate_text", lambda prompt: captured.update(prompt=prompt) or "ok"
    )
    context = build_source_aware_context([_pdf_chunk()])
    answer = chat_service.generate_answer("How much leave?", context)
    assert answer == "ok"
    prompt = captured["prompt"]
    assert context in prompt
    assert "grouped by source" in prompt
    assert "text_origin" in prompt
    assert "Do not combine unrelated evidence" in prompt
    assert "Do not invent missing information" in prompt


# ── Visual evidence (Sprint 6.3-C) ──────────────────────────────────────────


def _spatial_visual_chunk():
    return RetrievedChunk(
        id="img2",
        text="The north stairwell connects to the server room on the west side.",
        filename="maps/office_layout.png",
        path="maps/office_layout.png",
        metadata={
            "source_type": "image",
            "content_type": "image",
            "text_origin": "vision",
            "vision_status": "ok",
            "chunk_id": 77,
            "bbox": [0.1, 0.2, 0.3, 0.4],
            "spatial": {
                "entities": [
                    {"name": "stairwell", "direction": "north"},
                    {"name": "server room", "direction": "west"},
                ]
            },
        },
        chunk_id=77,
        bbox=[0.1, 0.2, 0.3, 0.4],
    )


def _minimal_image_chunk():
    return RetrievedChunk(
        id="img3",
        text="A simple diagram with no recorded origin or geometry.",
        filename="drawings/sketch.png",
        path="drawings/sketch.png",
        metadata={"source_type": "image", "content_type": "image"},
    )


def test_visual_context_preserves_all_metadata():
    context = build_source_aware_context([_spatial_visual_chunk()])
    assert "SOURCE: office_layout.png" in context
    assert "source_file: maps/office_layout.png" in context
    assert "source_type: image" in context
    assert "text_origin: vision" in context
    assert "chunk_id: 77" in context
    assert "bbox: [0.1, 0.2, 0.3, 0.4]" in context
    assert "[Visual Evidence from office_layout.png]" in context


def test_visual_metadata_survives_retrieval_filtering_context(tmp_path):
    chunk = _spatial_visual_chunk()
    chunk.rerank_score = 0.9
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    result = service._build_context([chunk], guarantee_visual=True)

    detail = result.citation_details[0]
    assert "source_file: maps/office_layout.png" in result.context
    assert "text_origin: vision" in result.context
    assert detail["source_file"] == "maps/office_layout.png"
    assert detail["text_origin"] == "vision"
    assert detail["chunk_id"] == 77
    assert detail["metadata"]["spatial"]["entities"][0]["direction"] == "north"

    filtered = ef.filter_by_relevance(result)
    assert "source_file: maps/office_layout.png" in filtered.context
    assert "text_origin: vision" in filtered.context
    assert filtered.citation_details[0]["metadata"]["spatial"] is not None

    grounded = ef.filter_by_grounding(
        filtered, "The north stairwell connects to the server room."
    )
    assert grounded.chunks
    assert "SOURCE: office_layout.png" in grounded.context
    assert "text_origin: vision" in grounded.context
    assert grounded.citation_details[0]["chunk_id"] == 77


def test_vision_ocr_and_plain_text_distinguishable():
    context = build_source_aware_context(
        [_spatial_visual_chunk(), _ocr_chunk(), _text_chunk()]
    )
    assert "text_origin: vision" in context
    assert "text_origin: ocr" in context
    assert "[Visual Evidence from office_layout.png]" in context
    assert "[Visual Evidence from memo.pdf]" in context
    plain_block = context.split("SOURCE: onboarding.md")[1]
    assert "[Visual Evidence" not in plain_block
    assert "text_origin: " not in plain_block


def test_missing_visual_metadata_not_fabricated():
    context = build_source_aware_context([_minimal_image_chunk()])
    assert "SOURCE: sketch.png" in context
    assert "source_type: image" in context
    assert "text_origin: " not in context
    assert "bbox: " not in context
    assert "chunk_id: " not in context


def test_existing_visual_label_stays_correct():
    chunk = _visual_chunk()
    chunk.text = "[Visual Evidence]\n" + chunk.text
    context = build_source_aware_context([chunk])
    assert "[Visual Evidence from floor_plan.png]" in context
    assert "A floor plan diagram showing rooms." in context


def test_visual_context_citation_compatible():
    chunk = _spatial_visual_chunk()
    chunk.rerank_score = 0.9
    result = entity_grounding._compose_result([chunk])
    detail = result.citation_details[0]
    assert detail["documentName"] == "office_layout.png"
    assert detail["source_file"] == "maps/office_layout.png"
    assert detail["location"] == "Visual Evidence"
    assert detail["text_origin"] == "vision"
    assert detail["chunk_id"] == 77
    assert detail["metadata"]["bbox"] == [0.1, 0.2, 0.3, 0.4]


# ── Requirement association (Sprint 6.3-C) ──────────────────────────────────


def _req_chunk(chunk_id, text, requirement, filename="docs/rules.md"):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename=filename,
        path=filename,
        metadata={"content_type": "markdown", "requirement": requirement},
    )


def test_requirement_keys_preserved_in_context():
    context = build_source_aware_context(
        [
            _req_chunk("r1", "Screening begins with a background check.", "alpha"),
            _req_chunk("r2", "Rehearsal rooms are booked in advance.", "beta"),
        ]
    )
    assert "requirement: alpha" in context
    assert "requirement: beta" in context


def test_evidence_associated_with_its_requirement():
    alpha = _req_chunk("r1", "Screening begins with a background check.", "alpha", filename="docs/a.md")
    beta = _req_chunk("r2", "Rehearsal rooms are booked in advance.", "beta", filename="docs/b.md")
    context = build_source_aware_context([alpha, beta])

    block_a = context.split("SOURCE: a.md")[1].split("SOURCE: b.md")[0]
    block_b = context.split("SOURCE: b.md")[1]
    assert "requirement: alpha" in block_a
    assert "Screening begins with a background check." in block_a
    assert "requirement: beta" in block_b
    assert "Rehearsal rooms are booked in advance." in block_b


def test_requirements_from_same_source_not_merged():
    context = build_source_aware_context(
        [
            _req_chunk("r1", "Screening begins with a background check.", "alpha"),
            _req_chunk("r2", "Rehearsal rooms are booked in advance.", "beta"),
        ]
    )
    _, ev1, ev2 = context.split("SOURCE: rules.md")[1].split("EVIDENCE")
    assert "requirement: alpha" in ev1
    assert "Screening begins with a background check." in ev1
    assert "requirement: beta" in ev2
    assert "Rehearsal rooms are booked in advance." in ev2


def test_missing_requirement_not_fabricated():
    context = build_source_aware_context([_text_chunk()])
    assert "requirement: " not in context


def test_requirement_metadata_never_dropped_by_filter(tmp_path):
    chunk = _req_chunk("r1", "Screening begins with a background check.", "alpha")
    chunk.rerank_score = 0.7
    result = entity_grounding._compose_result([chunk])
    kept = ef.filter_by_relevance(result)
    assert "requirement: alpha" in kept.context
    assert kept.citation_details[0]["metadata"]["requirement"] == "alpha"


# ── Context budget + citation compatibility (Sprint 6.3-C) ──────────────────


def test_budget_admits_visual_with_metadata(tmp_path):
    from backend.config import settings

    original = settings.context_character_limit
    object.__setattr__(settings, "context_character_limit", 10)
    try:
        service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
        result = service._build_context(
            [_spatial_visual_chunk()], guarantee_visual=True
        )
    finally:
        object.__setattr__(settings, "context_character_limit", original)

    assert result.chunks
    assert "SOURCE: office_layout.png" in result.context
    assert "source_file: maps/office_layout.png" in result.context
    assert "source_type: image" in result.context
    assert "text_origin: vision" in result.context
    assert "chunk_id: 77" in result.context


def test_budget_preserves_requirement_and_source_identity(tmp_path):
    from backend.config import settings

    original = settings.context_character_limit
    object.__setattr__(settings, "context_character_limit", 250)
    try:
        filler = RetrievedChunk(
            id="filler",
            text="Unrelated quarterly budget numbers for the next fiscal year. " * 10,
            filename="budget.pdf",
            path="budget.pdf",
            metadata={"content_type": "document"},
        )
        service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
        result = service._build_context(
            [filler, _req_chunk("r1", "Screening begins with a background check.", "alpha")]
        )
    finally:
        object.__setattr__(settings, "context_character_limit", original)

    assert "SOURCE: rules.md" in result.context
    assert "source_file: docs/rules.md" in result.context
    assert "requirement: alpha" in result.context
    assert "Unrelated quarterly budget numbers" not in result.context


# ── Citation, budget + generation compatibility (Sprint 6.3-D) ──────────────


def _citation_flow(tmp_path, chunk, answer):
    chunk.rerank_score = 0.8
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    result = service._build_context([chunk])
    relevant = ef.filter_by_relevance(result)
    return ef.filter_by_grounding(relevant, answer)


def test_pdf_citation_compatibility(tmp_path):
    kept = _citation_flow(tmp_path, _pdf_chunk(), "The leave policy grants annual leave.")
    assert kept.chunks
    detail = kept.citation_details[0]
    assert detail["documentName"] == "leave.pdf"
    assert detail["source_file"] == "hr/policies/leave.pdf"
    assert detail["source_type"] == "document"
    assert detail["pageNumber"] == 2
    assert detail["location"] == "Page 2"
    assert detail["chunk_id"] == 41
    assert detail["metadata"]["section"] == "Annual Leave"


def test_xlsx_citation_compatibility(tmp_path):
    kept = _citation_flow(tmp_path, _sheet_chunk(), "Ada is in the Employee Directory.")
    assert kept.chunks
    detail = kept.citation_details[0]
    assert detail["documentName"] == "employees.xlsx"
    assert detail["source_file"] == "spreadsheets/employees.xlsx"
    assert detail["sheet_name"] == "Employee Directory"
    assert detail["row_number"] == 14
    assert detail["location"] == "Sheet Employee Directory, row 14"


def test_pptx_citation_compatibility(tmp_path):
    kept = _citation_flow(tmp_path, _slide_chunk(), "The chart shows the revenue trend.")
    assert kept.chunks
    detail = kept.citation_details[0]
    assert detail["documentName"] == "portfolio.pptx"
    assert detail["slide_number"] == 5
    assert detail["location"] == "Slide 5"


def test_image_citation_compatibility(tmp_path):
    kept = _citation_flow(tmp_path, _spatial_visual_chunk(), "The stairwell is on the north side.")
    assert kept.chunks
    detail = kept.citation_details[0]
    assert detail["documentName"] == "office_layout.png"
    assert detail["source_type"] == "image"
    assert detail["evidenceType"] == "visual"
    assert detail["text_origin"] == "vision"
    assert detail["location"] == "Visual Evidence"
    assert detail["chunk_id"] == 77
    assert detail["metadata"]["spatial"] is not None


def test_missing_location_citation_detail():
    detail = detail_from_chunk(_text_chunk())
    assert detail["documentName"] == "onboarding.md"
    assert detail["location"] is None
    assert detail["pageNumber"] is None
    assert detail["sheet_name"] is None
    assert detail["slide_number"] is None
    assert detail["text_origin"] is None
    assert detail["metadata"] == {"content_type": "markdown"}


def test_code_citation_location_uses_only_explicit_source_line_metadata():
    chunk = RetrievedChunk(
        id="code-1", text="def actual_function(): pass", filename="src/module.py",
        path="src/module.py", metadata={
            "code_file": True, "source_type": "code", "line_start": 8, "line_end": 12,
        },
    )
    detail = detail_from_chunk(chunk)
    assert detail["location"] == "Lines 8-12"
    assert detail["source_file"] == "src/module.py"
    assert detail["metadata"]["line_start"] == 8
    assert detail["metadata"]["line_end"] == 12


def test_grounding_prunes_redundant_policy_chunk_but_keeps_distinct_claim_support():
    answer = "Use approved secure remote access and avoid unknown networks."
    precise = RetrievedChunk(
        id="policy-page-5",
        text="Use approved secure remote access and avoid unknown networks.",
        filename="security policy.pdf", path="security policy.pdf",
        metadata={"source_type": "document", "page": 5},
    )
    broad = RetrievedChunk(
        id="policy-page-10",
        text="Secure remote work guidance discusses access. Avoid unknown networks.",
        filename="security policy.pdf", path="security policy.pdf",
        metadata={"source_type": "document", "page": 10},
    )
    other_source = RetrievedChunk(
        id="handbook-page-2",
        text="Employees should use approved secure remote access.",
        filename="hr handbook.pdf", path="hr handbook.pdf",
        metadata={"source_type": "document", "page": 2},
    )
    result = RetrievalResult(
        chunks=[precise, broad, other_source],
        context="", citations=[],
        citation_details=[detail_from_chunk(c) for c in (precise, broad, other_source)],
    )

    grounded = ef.filter_by_grounding(result, answer, query="What are the security guidelines?")
    assert [chunk.id for chunk in grounded.chunks] == ["policy-page-5", "handbook-page-2"]
    assert {detail["source_file"] for detail in grounded.citation_details} == {
        "security policy.pdf", "hr handbook.pdf"
    }

    unscoped = ef.filter_by_grounding(result, answer, query="Explain these documents.")
    assert {chunk.id for chunk in unscoped.chunks} == {
        "policy-page-5", "policy-page-10", "handbook-page-2"
    }


def test_trimming_keeps_source_requirement_visual_metadata(tmp_path):
    from backend.config import settings

    original = settings.context_character_limit
    object.__setattr__(settings, "context_character_limit", 120)
    try:
        visual = _spatial_visual_chunk()
        visual.rerank_score = 0.8
        requirement = _req_chunk("r1", "Screening begins with a background check.", "alpha")
        requirement.rerank_score = 0.7
        filler = RetrievedChunk(
            id="filler",
            text="Unrelated quarterly budget numbers repeated many times. " * 12,
            filename="budget.pdf",
            path="budget.pdf",
            metadata={"content_type": "document"},
        )
        service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
        result = service._build_context([filler, visual, requirement])
    finally:
        object.__setattr__(settings, "context_character_limit", original)

    assert "SOURCE: office_layout.png" in result.context
    assert "source_type: image" in result.context
    assert "text_origin: vision" in result.context
    assert "chunk_id: 77" in result.context
    assert "source_file: docs/rules.md" in result.context
    assert "requirement: alpha" in result.context
    assert "Unrelated quarterly budget numbers" not in result.context


def test_generation_receives_source_aware_context(monkeypatch):
    captured = {}
    monkeypatch.setattr(
        chat_service, "generate_text", lambda prompt: captured.update(prompt=prompt) or "ok"
    )
    context = build_source_aware_context(
        [_req_chunk("r1", "Screening begins with a background check.", "alpha")]
    )
    answer = chat_service.generate_workspace_answer(
        "How is screening handled?", context, workspace="enterprise"
    )
    assert answer == "ok"
    prompt = captured["prompt"]
    assert context in prompt
    assert "grouped by source" in prompt
    assert "text_origin" in prompt
    assert "SOURCE: rules.md" in prompt
    assert "requirement: alpha" in prompt


# ── Conflict data model (Sprint 6.4-B1) ─────────────────────────────────────


def _conflicting_pdf_pair():
    a = _pdf_chunk()
    b = RetrievedChunk(
        id="pdfB",
        text="The leave policy does not grant annual leave.",
        filename="hr/policies/leave_amend.pdf",
        path="hr/policies/leave_amend.pdf",
        metadata={"content_type": "document", "source_type": "document", "page": 7},
        page=7,
    )
    return a, b


def test_conflict_created_from_two_chunks():
    a, b = _conflicting_pdf_pair()
    conflict = EvidenceConflict.from_chunks("leave policy", [a, b], conflict_id="c1")
    assert conflict.conflict_id == "c1"
    assert conflict.topic == "leave policy"
    assert len(conflict.statements) == 2


def test_conflict_participant_preserves_source_metadata():
    participant = conflict_participant(_pdf_chunk())
    assert participant["source"] == "leave.pdf"
    assert participant["source_file"] == "hr/policies/leave.pdf"
    assert participant["source_type"] == "document"
    assert participant["page_number"] == 2
    assert participant["location"] == "Page 2"
    assert participant["chunk_id"] == 41
    assert participant["evidence"] == "The leave policy grants annual leave."
    assert participant["metadata"]["section"] == "Annual Leave"


def test_conflict_participant_preserves_sheet_metadata():
    participant = conflict_participant(_sheet_chunk())
    assert participant["sheet_name"] == "Employee Directory"
    assert participant["row_number"] == 14
    assert participant["location"] == "Sheet Employee Directory, row 14"


def test_conflict_participant_preserves_visual_metadata():
    participant = conflict_participant(_visual_chunk())
    assert participant["source_type"] == "image"
    assert participant["text_origin"] == "vision"
    assert participant["citation"]["evidenceType"] == "visual"


def test_conflict_participant_citation_belongs_to_its_own_source():
    a, b = _conflicting_pdf_pair()
    participants = [conflict_participant(a), conflict_participant(b)]
    for participant in participants:
        assert participant["citation"]["documentName"] == participant["source"]
        assert participant["citation"]["source_file"] == participant["source_file"]


def test_conflict_missing_metadata_not_fabricated():
    participant = conflict_participant(_text_chunk())
    assert participant["location"] is None
    assert participant["page_number"] is None
    assert participant["sheet_name"] is None
    assert participant["text_origin"] is None


def test_conflict_resolution_defaults_to_unresolved():
    a, b = _conflicting_pdf_pair()
    conflict = EvidenceConflict.from_chunks("leave policy", [a, b])
    assert conflict.resolution_status == "unresolved"
    assert conflict.preferred_source is None
    assert conflict.reason is None


def test_conflict_resolution_can_be_marked_resolved():
    conflict = EvidenceConflict.from_chunks("leave policy", [_pdf_chunk(), _second_pdf_chunk()])
    conflict.resolution_status = "resolved"
    conflict.preferred_source = "leave.pdf"
    conflict.reason = "metadata establishes preference"
    assert conflict.resolution_status == "resolved"
    assert conflict.preferred_source == "leave.pdf"
    assert conflict.reason == "metadata establishes preference"


def test_conflict_id_is_deterministic_and_generic():
    assert make_conflict_id("a", "b") == make_conflict_id("a", "b")
    assert make_conflict_id("a", "b") != make_conflict_id("b", "a")
    assert len(make_conflict_id("a", "b")) > 0


# ── Conflict vs missing detection (Sprint 6.4-B2) ───────────────────────────


def _leave_chunk(ident, filename, text):
    return RetrievedChunk(
        id=ident,
        text=text,
        filename=filename,
        path=filename,
        metadata={"content_type": "document", "source_type": "document"},
    )


def test_one_source_never_conflicts():
    chunks = [_pdf_chunk()]
    assert detect_conflicts(chunks) == []
    assert evidence_situation(chunks) == "compatible"


def test_two_compatible_sources_no_conflict():
    a = _leave_chunk("a1", "docs/a.pdf", "The leave policy grants 20 days of annual leave.")
    b = _leave_chunk("b1", "docs/b.pdf", "The leave policy allows 20 days of annual leave.")
    assert detect_conflicts([a, b]) == []
    assert evidence_situation([a, b]) == "compatible"


def test_two_conflicting_sources_detected():
    a, b = _conflicting_pdf_pair()
    conflicts = detect_conflicts([a, b])
    assert len(conflicts) == 1
    assert conflicts[0].resolution_status == "unresolved"
    assert evidence_situation([a, b]) == "conflict"


def test_three_sources_two_agree_one_conflicts():
    agree_a = _leave_chunk("a1", "docs/a.pdf", "The leave policy grants 20 days of annual leave.")
    agree_b = _leave_chunk("b1", "docs/b.pdf", "The leave policy grants 20 days of annual leave.")
    conflict_c = _leave_chunk("c1", "docs/c.pdf", "The leave policy grants 15 days of annual leave.")
    conflicts = detect_conflicts([agree_a, agree_b, conflict_c])
    pairs = {tuple(sorted(st["source"] for st in conflict.statements)) for conflict in conflicts}
    assert pairs == {("a.pdf", "c.pdf"), ("b.pdf", "c.pdf")}
    assert evidence_situation([agree_a, agree_b, conflict_c]) == "conflict"


def test_same_topic_complementary_no_conflict():
    a = _leave_chunk("a1", "docs/a.pdf", "The leave policy grants annual leave.")
    b = _leave_chunk("b1", "docs/b.pdf", "Annual leave accrual begins after probation.")
    assert detect_conflicts([a, b]) == []
    assert evidence_situation([a, b]) == "compatible"


def test_equivalent_wording_no_conflict():
    a = _leave_chunk("a1", "docs/a.pdf", "The leave policy grants 20 days of annual leave.")
    b = _leave_chunk("b1", "docs/b.pdf", "The annual leave policy allows twenty days.")
    assert detect_conflicts([a, b]) == []
    assert evidence_situation([a, b]) == "compatible"


def test_missing_evidence_is_not_conflict():
    assert detect_conflicts([]) == []
    assert evidence_situation([]) == "missing"
    assert evidence_situation([_pdf_chunk()]) == "compatible"


def test_conflict_preserves_source_a_metadata():
    a, b = _conflicting_pdf_pair()
    conflict = detect_conflicts([a, b])[0]
    first = conflict.statements[0]
    assert first["source"] == "leave.pdf"
    assert first["source_file"] == "hr/policies/leave.pdf"
    assert first["source_type"] == "document"
    assert first["page_number"] == 2
    assert first["location"] == "Page 2"
    assert first["chunk_id"] == 41
    assert first["evidence"] == "The leave policy grants annual leave."


def test_conflict_preserves_source_b_metadata():
    a, b = _conflicting_pdf_pair()
    conflict = detect_conflicts([a, b])[0]
    second = conflict.statements[1]
    assert second["source"] == "leave_amend.pdf"
    assert second["source_file"] == "hr/policies/leave_amend.pdf"
    assert second["page_number"] == 7
    assert second["evidence"] == "The leave policy does not grant annual leave."


def test_conflict_remains_unresolved_without_authority():
    a, b = _conflicting_pdf_pair()
    a.rerank_score = 0.9
    b.rerank_score = 0.1
    conflict = detect_conflicts([a, b])[0]
    assert conflict.resolution_status == "unresolved"
    assert conflict.preferred_source is None
    assert conflict.reason is None


def test_no_authority_preference_selected():
    a = _leave_chunk("a1", "zz.pdf", "The leave policy grants annual leave.")
    b = RetrievedChunk(
        id="b1",
        text="The leave policy does not grant annual leave.",
        filename="aa.docx",
        path="aa.docx",
        metadata={"content_type": "document", "source_type": "document"},
    )
    a.rerank_score = 0.9
    b.rerank_score = 0.2
    conflict = detect_conflicts([a, b])[0]
    assert conflict.resolution_status == "unresolved"
    assert conflict.preferred_source is None
    assert conflict.reason is None


def test_detection_leaves_original_evidence_intact():
    a, b = _conflicting_pdf_pair()
    snapshot_a = (a.id, a.text, a.filename, dict(a.metadata))
    snapshot_b = (b.id, b.text, b.filename, dict(b.metadata))
    detect_conflicts([a, b])
    assert (a.id, a.text, a.filename, dict(a.metadata)) == snapshot_a
    assert (b.id, b.text, b.filename, dict(b.metadata)) == snapshot_b


# ── Conflict evidence preservation (Sprint 6.4-B3) ──────────────────────────


def test_participant_preserves_source_file():
    participant = conflict_participant(_pdf_chunk())
    assert participant["source_file"] == "hr/policies/leave.pdf"
    assert participant["source"] == "leave.pdf"


def test_participant_preserves_source_type():
    participant = conflict_participant(_pdf_chunk())
    assert participant["source_type"] == "document"


def test_participant_preserves_page_metadata():
    participant = conflict_participant(_pdf_chunk())
    assert participant["page_number"] == 2
    assert participant["location"] == "Page 2"


def test_participant_preserves_spreadsheet_metadata():
    participant = conflict_participant(_sheet_chunk())
    assert participant["sheet_name"] == "Employee Directory"
    assert participant["row_number"] == 14
    assert participant["location"] == "Sheet Employee Directory, row 14"


def test_participant_preserves_slide_metadata():
    participant = conflict_participant(_slide_chunk())
    assert participant["slide_number"] == 5
    assert participant["location"] == "Slide 5"


def test_participant_preserves_image_metadata():
    participant = conflict_participant(_spatial_visual_chunk())
    assert participant["source_type"] == "image"
    assert participant["bbox"] == [0.1, 0.2, 0.3, 0.4]
    assert participant["citation"]["bbox"] == [0.1, 0.2, 0.3, 0.4]
    assert participant["metadata"]["spatial"]["entities"][0]["name"] == "stairwell"
    assert participant["source_file"] == "maps/office_layout.png"
    assert participant["citation"]["source_file"] == "maps/office_layout.png"


def test_participant_preserves_text_origin():
    participant = conflict_participant(_visual_chunk())
    assert participant["text_origin"] == "vision"
    assert participant["citation"]["evidenceType"] == "visual"


def test_participant_preserves_chunk_id():
    participant = conflict_participant(_pdf_chunk())
    assert participant["chunk_id"] == 41


def test_participant_preserves_retrieved_text():
    participant = conflict_participant(_pdf_chunk())
    assert participant["evidence"] == "The leave policy grants annual leave."


def test_participant_preserves_complete_metadata():
    original = _pdf_chunk().metadata
    participant = conflict_participant(_pdf_chunk())
    assert participant["metadata"] == original
    assert participant["metadata"]["page"] == 2
    assert participant["metadata"]["chunk_id"] == 41


def test_participant_citation_is_its_own():
    participant = conflict_participant(_sheet_chunk())
    assert participant["citation"]["documentName"] == participant["source"]
    assert participant["citation"]["sheet_name"] == "Employee Directory"
    assert participant["citation"]["row_number"] == 14


def test_participant_missing_metadata_not_fabricated():
    participant = conflict_participant(_text_chunk())
    assert participant["page_number"] is None
    assert participant["sheet_name"] is None
    assert participant["slide_number"] is None
    assert participant["row_number"] is None
    assert participant["location"] is None
    assert participant["bbox"] is None
    assert participant["text_origin"] is None


def test_original_chunk_unchanged_after_preservation():
    chunk = _pdf_chunk()
    snapshot = (
        chunk.id, chunk.text, chunk.filename, chunk.path, dict(chunk.metadata),
        chunk.page, chunk.chunk_id, chunk.rerank_score, chunk.bbox,
    )
    conflict_participant(chunk)
    detect_conflicts([chunk])
    assert (
        chunk.id, chunk.text, chunk.filename, chunk.path, dict(chunk.metadata),
        chunk.page, chunk.chunk_id, chunk.rerank_score, chunk.bbox,
    ) == snapshot


def test_conflict_participants_remain_independent():
    a, b = _conflicting_pdf_pair()
    conflict = detect_conflicts([a, b])[0]
    assert len(conflict.statements) == 2
    first, second = conflict.statements
    assert first["source_file"] != second["source_file"]
    assert first["evidence"] != second["evidence"]
    assert first["citation"]["documentName"] != second["citation"]["documentName"]
    assert first["page_number"] == 2 and second["page_number"] == 7


# ── Complete project-membership retrieval (Sprint 6.4 follow-up) ────────────


def _allocation_record(ident, sid, row, employee_id, employee_name, project_id, project_name, role):
    """One persisted project-allocation row (generic synthetic spreadsheet)."""
    return {
        "id": ident,
        "text": "\n".join(
            [
                f"Employee ID: {employee_id}",
                f"Employee Name: {employee_name}",
                f"Project ID: {project_id}",
                f"Project Name: {project_name}",
                f"Project Role: {role}",
            ]
        ),
        "filename": "spreadsheets/alloc.xlsx",
        "path": "spreadsheets/alloc.xlsx",
        "metadata": {
            "doc_type": "table_row",
            "structured_id": sid,
            "sheet": "Project Allocation",
            "row": row,
            "headers": ["Employee ID", "Employee Name", "Project ID", "Project Name", "Project Role"],
            "source_type": "xlsx",
            "content_type": "data",
        },
    }


def _directory_record(ident, sid, row, employee_id, employee_name, department, office_floor=None):
    """One persisted employee-directory row (generic synthetic spreadsheet)."""
    headers = ["Employee ID", "Employee Name", "Department"]
    lines = [
        f"Employee ID: {employee_id}",
        f"Employee Name: {employee_name}",
        f"Department: {department}",
    ]
    if office_floor is not None:
        headers.append("Office Floor")
        lines.append(f"Office Floor: {office_floor}")
    return {
        "id": ident,
        "text": "\n".join(lines),
        "filename": "spreadsheets/directory.xlsx",
        "path": "spreadsheets/directory.xlsx",
        "metadata": {
            "doc_type": "table_row",
            "structured_id": sid,
            "sheet": "Employee Directory",
            "row": row,
            "headers": headers,
            "source_type": "xlsx",
            "content_type": "data",
        },
    }


def _floor_plan_record(text):
    """Generic synthetic floor-plan visual evidence."""
    return {
        "id": "floorplan",
        "text": text,
        "filename": "maps/building_floor_plan.png",
        "path": "maps/building_floor_plan.png",
        "metadata": {
            "source_type": "image",
            "content_type": "image",
            "text_origin": "vision",
        },
    }


def _member_service(tmp_path, alloc_records, dir_records, visual_record=None):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    records = list(alloc_records) + list(dir_records)
    if visual_record is not None:
        records.append(visual_record)
    service.index_chunks("enterprise", records)
    return service


def _partial_result(records):
    """A retrieval result that only carries a subset of the persisted records."""
    chunks = [RetrievedChunk.from_cache_record(record) for record in records]
    return RetrievalResult(
        chunks=chunks,
        context=build_source_aware_context(chunks),
        citations=[record["filename"].rsplit("/", 1)[-1] for record in records],
        citation_details=[detail_from_chunk(chunk) for chunk in chunks],
    )


def test_membership_query_returns_complete_structured_set(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
        _allocation_record("a3", "sid:alloc", 3, "E2103", "Edsger Dijkstra", "PRJ2001", "Nova", "QA"),
        _allocation_record("a4", "sid:alloc", 4, "E2201", "Alan Turing", "PRJ2002", "Crescent", "Developer"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
        _directory_record("d3", "sid:dir", 3, "E2103", "Edsger Dijkstra", "Engineering"),
    ]
    service = _member_service(tmp_path, alloc, directory)
    # A semantic top-k sample would surface only a couple of rows; the complete
    # set must replace it with every matching structured record.
    partial = _partial_result([alloc[0], alloc[3]])
    result = service._complete_membership_retrieval(
        "Who works on Project Nova?", partial, "enterprise"
    )
    ids = {chunk.id for chunk in result.chunks}
    assert {"a1", "a2", "a3"}.issubset(ids)
    assert "a4" not in ids
    assert "MEMBER_COUNT: 3" in result.context
    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" in result.context


def test_membership_set_is_complete_and_unique(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a1b", "sid:alloc", 2, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 3, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
    ]
    service = _member_service(tmp_path, alloc, directory)
    result = service._complete_membership_retrieval(
        "Who works on Project Nova?", _partial_result([]), "enterprise"
    )
    members = result.context.split("MEMBERS ")[1].split("EMPLOYEE DEPARTMENTS")[0]
    assert members.count("E2101") == 1
    assert members.count("E2102") == 1
    assert "MEMBER_COUNT: 2" in result.context


def test_project_role_stays_separate_from_department(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
    ]
    service = _member_service(tmp_path, alloc, directory)
    result = service._complete_membership_retrieval(
        "Who works on Project Nova?", _partial_result([]), "enterprise"
    )
    members = result.context.split("MEMBERS ")[1].split("EMPLOYEE DEPARTMENTS")[0]
    departments = result.context.split("EMPLOYEE DEPARTMENTS")[1].split("DEPARTMENT LOCATIONS")[0]
    assert "| Developer" in members
    assert "| Lead" in members
    assert "- E2101: Engineering" in departments
    assert "- E2102: Operations" in departments
    assert "Engineering" not in members
    assert "Developer" not in departments


def test_employee_department_resolved_from_directory(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
        _allocation_record("a3", "sid:alloc", 3, "E2103", "Edsger Dijkstra", "PRJ2001", "Nova", "QA"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
        # E2103 intentionally has no employee-directory record.
    ]
    service = _member_service(tmp_path, alloc, directory)
    result = service._complete_membership_retrieval(
        "Who works on Project Nova?", _partial_result([]), "enterprise"
    )
    departments = result.context.split("EMPLOYEE DEPARTMENTS")[1].split("DEPARTMENT LOCATIONS")[0]
    assert "- E2101: Engineering" in departments
    assert "- E2102: Operations" in departments
    assert "- E2103: (no employee-directory record, so no department is known)" in departments


def test_department_location_resolved_only_from_visual_evidence(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
    ]
    floor_plan = _floor_plan_record("FLOOR 2 (Main)\n- Engineering: Room 201\n")
    service = _member_service(tmp_path, alloc, directory, visual_record=floor_plan)
    result = service._complete_membership_retrieval(
        "Where are the members of Project Nova located?", _partial_result([]), "enterprise"
    )
    locations = result.context.split("DEPARTMENT LOCATIONS")[1].split("SOURCE:")[0]
    assert "- Engineering: Floor 2, Room 201 (Engineering)" in locations
    assert (
        "- Operations: (the department location was not found in the available "
        "visual evidence)" in locations
    )


def test_different_departments_have_different_locations(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
    ]
    floor_plan = _floor_plan_record(
        "FLOOR 2 (Main)\n- Engineering: Room 201\nFLOOR 1 (Annex)\n- Operations: Room 105\n"
    )
    service = _member_service(tmp_path, alloc, directory, visual_record=floor_plan)
    result = service._complete_membership_retrieval(
        "Where are the members of Project Nova located?", _partial_result([]), "enterprise"
    )
    locations = result.context.split("DEPARTMENT LOCATIONS")[1].split("SOURCE:")[0]
    assert "- Engineering: Floor 2, Room 201 (Engineering)" in locations
    assert "- Operations: Floor 1, Room 105 (Operations)" in locations


def test_missing_department_or_location_reported_not_guessed(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        # E2101 has a department; E2102 does not appear in the directory at all.
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
    ]
    floor_plan = _floor_plan_record("FLOOR 2 (Main)\n")
    service = _member_service(tmp_path, alloc, directory, visual_record=floor_plan)
    result = service._complete_membership_retrieval(
        "Where are the members of Project Nova located?", _partial_result([]), "enterprise"
    )
    departments = result.context.split("EMPLOYEE DEPARTMENTS")[1].split("DEPARTMENT LOCATIONS")[0]
    locations = result.context.split("DEPARTMENT LOCATIONS")[1].split("SOURCE:")[0]
    assert "- E2102: (no employee-directory record, so no department is known)" in departments
    assert (
        "- Engineering: (the department location was not found in the available "
        "visual evidence)" in locations
    )
    assert "Room" not in locations


def test_complete_set_preserves_source_metadata_and_citations(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
    ]
    floor_plan = _floor_plan_record("FLOOR 2 (Main)\n- Engineering: Room 201\n")
    service = _member_service(tmp_path, alloc, directory, visual_record=floor_plan)
    result = service._complete_membership_retrieval(
        "Where are the members of Project Nova located?", _partial_result([]), "enterprise"
    )
    assert "alloc.xlsx" in result.citations
    assert "directory.xlsx" in result.citations
    assert "building_floor_plan.png" in result.citations
    sources = {detail["source_file"] for detail in result.citation_details}
    assert "spreadsheets/alloc.xlsx" in sources
    assert "spreadsheets/directory.xlsx" in sources
    assert "maps/building_floor_plan.png" in sources
    rows = {
        detail["row_number"]
        for detail in result.citation_details
        if detail["source_file"] == "spreadsheets/alloc.xlsx"
    }
    assert rows == {1, 2}
    for detail in result.citation_details:
        if detail["source_file"].endswith(".xlsx"):
            assert detail["source_type"] == "xlsx"
    visual = [d for d in result.citation_details if d["source_file"].endswith(".png")]
    assert visual and visual[0]["evidenceType"] == "visual"
    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" in result.context


def test_normal_query_ranking_unchanged_by_complete_set(tmp_path):
    service = HybridSearchService(BM25CorpusCache(str(tmp_path / "bm25.json")))
    service._reranker = lambda: type(
        "R", (), {"predict": lambda self, pairs: [len(doc) for _, doc in pairs]}
    )()
    docs = [
        {"id": "leave", "text": "Annual leave accrues to twenty days per year for full-time employees.", "filename": "policies/leave.md", "path": "policies/leave.md", "metadata": {"content_type": "markdown"}},
        {"id": "laptop", "text": "Laptops are issued to staff on their first working day.", "filename": "policies/laptop.md", "path": "policies/laptop.md", "metadata": {"content_type": "markdown"}},
    ]
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
        _directory_record("d2", "sid:dir", 2, "E2102", "Grace Hopper", "Operations"),
    ]
    service.index_chunks("enterprise", docs + alloc + directory)

    query = "What is the annual leave policy?"
    ranked = service._retrieve_ranked(query, "enterprise", None, False, None)
    baseline = service._build_context(
        service._count_notes_for(ranked, "enterprise") + ranked, guarantee_visual=False
    )
    result = service.retrieve(query, use_semantic=False)

    assert [chunk.id for chunk in result.chunks] == [chunk.id for chunk in baseline.chunks]
    assert result.context == baseline.context
    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" not in result.context


def test_complete_retrieval_passthrough_for_non_membership_query(tmp_path):
    alloc = [
        _allocation_record("a1", "sid:alloc", 1, "E2101", "Ada Lovelace", "PRJ2001", "Nova", "Developer"),
        _allocation_record("a2", "sid:alloc", 2, "E2102", "Grace Hopper", "PRJ2001", "Nova", "Lead"),
    ]
    directory = [
        _directory_record("d1", "sid:dir", 1, "E2101", "Ada Lovelace", "Engineering"),
    ]
    service = _member_service(tmp_path, alloc, directory)
    partial = _partial_result([alloc[0]])
    result = service._complete_membership_retrieval(
        "What is the annual leave policy?", partial, "enterprise"
    )
    assert result is partial
    assert "[AUTHORITATIVE STRUCTURED EVIDENCE" not in result.context


def test_complete_set_derived_from_corpus_not_hardcoded(tmp_path):
    members = [
        ("E3101", "Alicia Kwan", "Engineering", "Developer"),
        ("E3102", "Ravi Patel", "Operations", "Lead"),
        ("E3103", "Sofia Reyes", "Design", "QA"),
    ]
    alloc = [
        _allocation_record(f"a{i}", "sid:alloc", i + 1, emp, name, "PRJ3001", "Orion", role)
        for i, (emp, name, _, role) in enumerate(members)
    ]
    directory = [
        _directory_record(f"d{i}", "sid:dir", i + 1, emp, name, dept)
        for i, (emp, name, dept, _) in enumerate(members)
    ]
    service = _member_service(tmp_path, alloc, directory)
    result = service._complete_membership_retrieval(
        "Who works on Project Orion?", _partial_result([alloc[1]]), "enterprise"
    )
    expected_ids = {emp for emp, _, _, _ in members}
    members_section = result.context.split("MEMBERS ")[1].split("EMPLOYEE DEPARTMENTS")[0]
    listed = {
        line.split("|")[0].strip()[2:]
        for line in members_section.splitlines()
        if line.startswith("- ") and "|" in line
    }
    assert listed == expected_ids
    assert "MEMBER_COUNT: 3" in result.context
    for emp, _, dept, _ in members:
        assert f"- {emp}: {dept}" in result.context
