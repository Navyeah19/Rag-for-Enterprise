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


def test_visual_target_scoping_keeps_the_uniquely_matching_image_and_drops_unrelated_sources():
    chunks = [
        RetrievedChunk("sales-1", "[Visual Evidence] Sales Performance Dashboard. Product Sold: 99067.",
                       "sales.png", "sales.png", {"source_type": "image", "text_origin": "vision"}),
        RetrievedChunk("portfolio-1", "[Visual Evidence] LiveRamp in US Orders, 2016 to 2021.",
                       "Project Portfolio.pptx", "Project Portfolio.pptx", {"source_type": "presentation", "text_origin": "vision"}),
        RetrievedChunk("report-1", "A project overview with general sales context.",
                       "overview.pdf", "overview.pdf", {"source_type": "pdf"}),
    ]
    result = RetrievalResult(
        chunks=chunks,
        context="all evidence",
        citations=[chunk.filename for chunk in chunks],
        citation_details=[_detail(chunk.filename, chunk.text, None) for chunk in chunks],
    )

    focused = ef.focus_visual_retrieval(result, "Describe the sales performance dashboard metrics.")

    assert [chunk.filename for chunk in focused.chunks] == ["sales.png"]
    assert focused.citations == ["sales.png"]
    assert "Sales Performance Dashboard" in focused.context
    assert "LiveRamp" not in focused.context


def test_visual_target_scoping_preserves_explicit_comparison_sources():
    chunks = [
        RetrievedChunk("sales-1", "[Visual Evidence] Sales Performance Dashboard.",
                       "sales.png", "sales.png", {"source_type": "image", "text_origin": "vision"}),
        RetrievedChunk("portfolio-1", "[Visual Evidence] LiveRamp US Orders.",
                       "Project Portfolio.pptx", "Project Portfolio.pptx", {"source_type": "presentation", "text_origin": "vision"}),
    ]
    result = RetrievalResult(
        chunks=chunks, context="all evidence", citations=[chunk.filename for chunk in chunks],
        citation_details=[_detail(chunk.filename, chunk.text, None) for chunk in chunks],
    )

    focused = ef.focus_visual_retrieval(result, "Compare the dashboard with the presentation chart.")

    assert focused is result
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


def test_relevance_filter_relative_cluster_preserves_sibling_and_drops_noise():
    # When top candidate has moderate confidence (clearing floor), relative cutoff
    # retains valid sibling candidates while dropping irrelevant noise.
    chunks = [
        RetrievedChunk(id="c1", text="Primary policy statement.", filename="policy.pdf", path="policy.pdf", rerank_score=-0.5),
        RetrievedChunk(id="c2", text="Secondary policy details.", filename="policy.pdf", path="policy.pdf", rerank_score=-1.8),
        RetrievedChunk(id="c3", text="Unrelated invoice noise.", filename="invoice.pdf", path="invoice.pdf", rerank_score=-6.0),
    ]
    kept = ef.filter_by_relevance(
        RetrievalResult(chunks=chunks, context="x", citations=["policy.pdf", "invoice.pdf"], citation_details=[])
    )
    assert [c.id for c in kept.chunks] == ["c1", "c2"]
    assert kept.citations == ["policy.pdf"]


def _scenario_result():
    """Two sources, one of which supports a single line of a long answer."""
    policy = RetrievedChunk(
        id="p1",
        text=(
            "The incident response sequence is detection, reporting, security assessment, "
            "containment, investigation, remediation, recovery and closure. Escalate a ticket "
            "that exceeds its service target, affects several teams, or raises a compliance "
            "concern. Record the incident identifier, date, category, severity, description, "
            "status and assigned personnel for every incident."
        ),
        filename="security_policy.pdf",
        path="kb/security_policy.pdf",
        rerank_score=0.4,
    )
    minutes = RetrievedChunk(
        id="m1",
        text="Weekly standup noted the refreshment rota and the new coffee supplier.",
        filename="05_Sprint_Meeting_Minutes_Revised.md",
        path="kb/05_Sprint_Meeting_Minutes_Revised.md",
        rerank_score=0.2,
    )
    return RetrievalResult(
        chunks=[policy, minutes],
        context=policy.text + "\n\n" + minutes.text,
        citations=[policy.filename, minutes.filename],
        citation_details=[_detail(policy.filename, policy.text, 0.4), _detail(minutes.filename, minutes.text, 0.2)],
    )


SCENARIO_ANSWER = (
    "### Documented procedures\n\n"
    "- Report a suspected incident through the designated process; the documented sequence runs "
    "from detection through reporting, security assessment, containment, investigation, "
    "remediation, recovery and closure. **Source:** security_policy.pdf, p. 2, §8.\n"
    "- Escalate when a ticket exceeds its service target, affects multiple teams, needs "
    "specialist access, or raises security and compliance concerns. **Source:** "
    "security_policy.pdf, p. 3, §3.\n"
    "- The high-severity incidents in the register were resolved or are still under "
    "investigation by the security team, and the closing entries record resolution dates. "
    "**Source:** security_policy.pdf, chunk 4.\n\n"
    "### Recommended response\n\n"
    "Report the new incident promptly, begin the documented assessment and containment "
    "sequence, and keep the unresolved incident open until its investigation closes. The "
    "routing decision recorded in 05_Sprint_Meeting_Minutes_Revised.md sends high-severity "
    "security alerts to the security team for review.\n\n"
    "No critical classification or response-time target is documented in these passages, so "
    "the recommended ordering above is a recommendation rather than a recorded rule, and it "
    "should be confirmed with the team that owns the register before it is applied."
)


def test_grounding_filter_keeps_a_source_the_answer_names_by_file():
    result = _scenario_result()
    minutes = result.chunks[-1]
    # Premise: the minutes chunk supports one clause of a long multi-source answer,
    # so its overlap with the answer sits under the grounding floor.
    assert ef._grounding_overlap(SCENARIO_ANSWER, minutes.text) < settings.evidence_grounding_threshold

    grounded = ef.filter_by_grounding(result, SCENARIO_ANSWER)

    assert {chunk.id for chunk in grounded.chunks} == {"p1", "m1"}
    assert "05_Sprint_Meeting_Minutes_Revised.md" in grounded.citations
    # Exact source references keep their original names and order.
    assert grounded.citations == ["security_policy.pdf", "05_Sprint_Meeting_Minutes_Revised.md"]


def test_grounding_filter_still_drops_an_unnamed_weak_source():
    result = _scenario_result()
    answer = SCENARIO_ANSWER.replace(
        "05_Sprint_Meeting_Minutes_Revised.md", "the sprint meeting notes"
    )
    assert ef._grounding_overlap(answer, result.chunks[-1].text) < settings.evidence_grounding_threshold

    grounded = ef.filter_by_grounding(result, answer)

    assert [chunk.id for chunk in grounded.chunks] == ["p1"]
    assert grounded.citations == ["security_policy.pdf"]


def test_details_filter_keeps_a_source_the_answer_names_by_file():
    details = _scenario_result().citation_details
    assert [d["documentName"] for d in ef.filter_details_by_grounding(details, SCENARIO_ANSWER)] == [
        "security_policy.pdf",
        "05_Sprint_Meeting_Minutes_Revised.md",
    ]

