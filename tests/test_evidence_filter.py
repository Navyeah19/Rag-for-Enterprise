from backend.config import settings
from backend.services import evidence_filter as ef
from backend.services.retrieval_models import RetrievedChunk, RetrievalResult


def _detail(filename, text, rerank_score):
    return {
        "documentName": filename,
        "filename": filename,
        "path": filename,
        "page": None,
        "location": None,
        "section": None,
        "preview": None,
        "bbox": None,
        "chunk_id": None,
        "chunk_text": text,
        "semantic_score": None,
        "keyword_score": None,
        "rerank_score": rerank_score,
        "similarity_score": None,
        "relevance": None,
    }


def _result():
    chunks = [
        RetrievedChunk(
            id="a",
            text="Casual leave must be formally recorded in the Workday portal.",
            filename="leave policy.pdf",
            path="leave policy.pdf",
            rerank_score=-0.4,
        ),
        RetrievedChunk(
            id="b",
            text="Paid time off accrual is 20 days per year.",
            filename="leave policy.pdf",
            path="leave policy.pdf",
            rerank_score=-1.7,
        ),
        RetrievedChunk(
            id="c",
            text="Finance quarterly revenue targets for Q3.",
            filename="finance.pdf",
            path="finance.pdf",
            rerank_score=-5.6,
        ),
    ]
    details = [_detail(c.filename, c.text, c.rerank_score) for c in chunks]
    return RetrievalResult(
        chunks=chunks,
        context="\n\n".join(c.text for c in chunks),
        citations=["leave policy.pdf", "finance.pdf"],
        citation_details=details,
    )


def test_normalized_similarity_squashes_rerank_logits():
    assert ef.normalized_similarity(rerank_score=0.0) == 0.5
    assert ef.normalized_similarity(rerank_score=-1.7) < 0.5
    assert ef.normalized_similarity(semantic_score=0.73) == 0.73
    assert ef.normalized_similarity(semantic_score=1.9) == 1.0
    assert ef.normalized_similarity() is None


def test_relevance_filter_drops_keyword_only_long_tail():
    result = ef.filter_by_relevance(_result())
    ids = [c.id for c in result.chunks]
    assert ids == ["a", "b"]
    assert result.citations == ["leave policy.pdf"]
    assert all("rerank_score" not in d for d in result.citation_details)
    assert all(d["similarity_score"] is not None for d in result.citation_details)


def test_relevance_filter_keeps_best_cluster_when_all_scores_low():
    result = ef.filter_by_relevance(_result())
    # No chunk is guaranteed here; instead verify the relative cutoff is used:
    pairs = [
        (
            RetrievedChunk(id="e", text="Offsite is March 14.", filename="events.pdf", path="events.pdf", rerank_score=-3.0),
            None,
        ),
        (
            RetrievedChunk(id="f", text="Catering menu for the offsite.", filename="events.pdf", path="events.pdf", rerank_score=-3.9),
            None,
        ),
        (
            RetrievedChunk(id="g", text="Onboarding checklist.", filename="hr.pdf", path="hr.pdf", rerank_score=-6.2),
            None,
        ),
    ]
    kept = ef.filter_by_relevance(RetrievalResult(chunks=[p[0] for p in pairs], context="x", citations=[], citation_details=[]))
    assert [c.id for c in kept.chunks] == ["e", "f"]
    assert all(d["similarity_score"] is not None for d in kept.citation_details)


def test_relevance_filter_keeps_strong_semantic_endorsement():
    # A dense table chunk the cross-encoder vetoed (rerank very low) but which
    # semantic retrieval strongly endorsed must be retained; keyword-only noise
    # with no semantic score must still be dropped.
    chunks = [
        RetrievedChunk(
            id="t",
            text="| 20 Days (160 Hours)| 5 Days (40 Hours) | | 3 to 7 Years | 25 Days (200 Hours)|",
            filename="HR handbook.pdf",
            path="HR handbook.pdf",
            rerank_score=-4.4,
            semantic_score=0.71,
        ),
        RetrievedChunk(
            id="n",
            text="Catering vendor invoice reconciliation.",
            filename="finance.pdf",
            path="finance.pdf",
            rerank_score=-5.0,
            semantic_score=None,
        ),
    ]
    kept = ef.filter_by_relevance(
        RetrievalResult(
            chunks=chunks,
            context="x",
            citations=["HR handbook.pdf", "finance.pdf"],
            citation_details=[],
        )
    )
    assert [c.id for c in kept.chunks] == ["t"]
    assert kept.citations == ["HR handbook.pdf"]
    assert kept.citation_details[0]["similarity_score"] == 0.71


def test_relevance_filter_relaxes_semantic_floor_when_reranker_uniformly_low():
    # When the cross-encoder endorses nothing in the whole set (best rerank
    # confidence below the floor), a moderately-semantic chunk is retained via
    # the relaxed floor instead of being dropped.
    chunks = [
        RetrievedChunk(
            id="s",
            text="Employee Directory - Sheet Columns Employee ID Name Department",
            filename="Employee_Directory.xlsx",
            path="Employee_Directory.xlsx",
            rerank_score=-6.2,
            semantic_score=0.55,
        ),
        RetrievedChunk(
            id="k",
            text="Enterprise handbook document version.",
            filename="HR handbook.pdf",
            path="HR handbook.pdf",
            rerank_score=-5.1,
            semantic_score=None,
        ),
    ]
    kept = ef.filter_by_relevance(
        RetrievalResult(
            chunks=chunks,
            context="x",
            citations=["Employee_Directory.xlsx", "HR handbook.pdf"],
            citation_details=[],
        )
    )
    assert [c.id for c in kept.chunks] == ["s"]
    assert kept.citations == ["Employee_Directory.xlsx"]


def test_grounding_filter_keeps_only_materially_cited_chunks():
    result = ef.filter_by_relevance(_result())
    grounded = ef.filter_by_grounding(
        result, "Casual leave is recorded in the Workday portal."
    )
    assert [c.id for c in grounded.chunks] == ["a"]
    assert grounded.citations == ["leave policy.pdf"]
    assert grounded.citation_details[0]["similarity_score"] is not None


def test_grounding_filter_empties_evidence_on_not_found_answer():
    result = ef.filter_by_relevance(_result())
    grounded = ef.filter_by_grounding(
        result,
        "I couldn't find this information in the enterprise knowledge base.",
    )
    assert grounded.chunks == []
    assert grounded.citations == []


def test_not_found_answer_never_grounds_generic_overlap():
    # The fallback phrase shares generic words with chunks ("knowledge base",
    # "information"); it must still empty the evidence.
    result = ef.filter_by_relevance(_result())
    grounded = ef.filter_by_grounding(
        result, "I couldn't find enough evidence in the knowledge base."
    )
    assert grounded.chunks == []
    assert grounded.citations == []
    assert ef.filter_details_by_grounding(result.citation_details, "I couldn't find this information.") == []


def test_filter_details_by_grounding_keeps_matching_detail():
    details = [
        _detail("leave policy.pdf", "Casual leave must be recorded in Workday.", -0.4),
        _detail("finance.pdf", "Q3 revenue targets.", -5.6),
    ]
    kept = ef.filter_details_by_grounding(
        details, "Casual leave is recorded in Workday."
    )
    assert [d["documentName"] for d in kept] == ["leave policy.pdf"]
    assert ef.citations_from_details(kept) == ["leave policy.pdf"]
    assert ef.filter_details_by_grounding(details, "") == []


def _structured_row(chunk_id, text, sid, semantic, rerank):
    return RetrievedChunk(
        id=chunk_id,
        text=text,
        filename="employees.xlsx",
        path="employees.xlsx",
        metadata={"doc_type": "table_row", "structured_id": sid},
        rerank_score=rerank,
        semantic_score=semantic,
    )


def test_relevance_filter_keeps_rows_of_corroborated_table():
    # One HR row clears the endorse floor; a second row scores just below it
    # but still clears the low floor. Because the table is corroborated by its
    # sibling row, both are retained instead of the second being dropped.
    chunks = [
        _structured_row("r1", "Name: Rahul\nDepartment: HR", "dir", 0.62, -2.5),
        _structured_row("r2", "Name: Priya\nDepartment: HR", "dir", 0.57, -3.3),
        RetrievedChunk(
            id="p",
            text="Enterprise handbook attendance policy.",
            filename="HR handbook.pdf",
            path="HR handbook.pdf",
            metadata={},
            rerank_score=-1.4,
        ),
    ]
    kept = ef.filter_by_relevance(
        RetrievalResult(chunks=chunks, context="x", citations=[], citation_details=[])
    )
    assert {c.id for c in kept.chunks} == {"r1", "r2", "p"}


def test_relevance_filter_drops_rows_below_low_floor():
    # Even inside a corroborated table, a row scoring under the low semantic
    # floor stays excluded so unrelated rows never reach the answer.
    chunks = [
        RetrievedChunk(
            id="s",
            text="Employee Directory\nColumns",
            filename="employees.xlsx",
            path="employees.xlsx",
            metadata={"doc_type": "table_schema", "structured_id": "dir"},
            rerank_score=-6.0,
            semantic_score=0.55,
        ),
        _structured_row("r", "Name: Bob\nDepartment: Legal", "dir", 0.44, -6.5),
    ]
    kept = ef.filter_by_relevance(
        RetrievalResult(chunks=chunks, context="x", citations=[], citation_details=[])
    )
    assert [c.id for c in kept.chunks] == ["s"]
