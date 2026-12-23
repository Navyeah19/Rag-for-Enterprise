"""Regression tests for visual retrieval precision and grounding improvements.

Covers:
1. Security architecture query:
   - Retrieves 'Enterprise RAG System Architecture.png'
   - High visual evidence confidence (>= 0.90)
   - Accurately identifies 'Security & Access Control' and distinguishes general infrastructure
   - Cites exact image
2. Chart/dashboard query:
   - Detects requested visual type (chart, graph, dashboard, report)
   - Prioritizes actual charts/dashboards ('sales.png') over diagrams/floor plans
   - Extracts and verifies readable numeric values ($10,032,628.85, 2617, 99067)
   - Cites exact image
3. Non-matching / missing chart query:
   - Refuses cleanly with explicit message when no chart/dashboard exists in context
"""

import pytest
from backend.services.query_routing import (
    detect_requested_visual_types,
    classify_image_visual_types,
    VISUAL_TYPE_CHART,
    VISUAL_TYPE_GRAPH,
    VISUAL_TYPE_DASHBOARD,
    VISUAL_TYPE_REPORT,
    VISUAL_TYPE_ARCHITECTURE,
    VISUAL_TYPE_DIAGRAM,
    VISUAL_TYPE_FLOOR_PLAN,
    VISUAL_TYPE_OCR,
)
from backend.services.chat_service import generate_answer
from backend.services.evidence_filter import (
    filter_by_relevance,
    focus_visual_retrieval,
    normalized_similarity,
)
from backend.services.hybrid_search import hybrid_search_service


def test_visual_type_detection_taxonomy():
    """Verify query visual type parser accurately detects requested visual categories."""
    assert VISUAL_TYPE_ARCHITECTURE in detect_requested_visual_types(
        "Find images showing the security architecture of our Enterprise RAG system."
    )
    chart_types = detect_requested_visual_types(
        "Search for images containing charts, graphs, or visual reports in the knowledge base."
    )
    assert {VISUAL_TYPE_CHART, VISUAL_TYPE_GRAPH, VISUAL_TYPE_REPORT}.issubset(chart_types)

    dashboard_types = detect_requested_visual_types("Examine the dashboard images in our knowledge base.")
    assert VISUAL_TYPE_DASHBOARD in dashboard_types

    floor_plan_types = detect_requested_visual_types("Where is room 204 located on the second floor plan?")
    assert VISUAL_TYPE_FLOOR_PLAN in floor_plan_types

    ocr_types = detect_requested_visual_types("Find the scanned ID card or badge image using OCR.")
    assert VISUAL_TYPE_OCR in ocr_types


def test_classify_image_visual_types_distinguishes_charts_from_diagrams():
    """Verify that images are classified correctly and boilerplate negative text does not trigger charts."""
    # Chart with positive elements
    sales_text = (
        "**Sales Performance Dashboard**\n"
        "Bar chart comparing sales for Classic Cars and Motorcycles from 2003 to 2005.\n"
        "Pie chart showing yearly sales distribution.\n"
        "Total Sales: $10,032,628.85. Order Shipped: 2617. Product Sold: 99067."
    )
    sales_types = classify_image_visual_types(sales_text, "sales.png")
    assert VISUAL_TYPE_CHART in sales_types
    assert VISUAL_TYPE_DASHBOARD in sales_types

    # Architecture diagram with boilerplate 'no specific chart'
    arch_text = (
        "**Enterprise RAG System Architecture**\n"
        "Security & Access Control: User authentication and role-based access.\n"
        "Semantic Cache: Caches similar queries.\n"
        "Backend Services (FastAPI): Retrieval APIs.\n"
        "**Chart Information:** - The diagram does not contain any charts or data visualizations."
    )
    arch_types = classify_image_visual_types(arch_text, "Enterprise RAG System Architecture.png")
    assert VISUAL_TYPE_ARCHITECTURE in arch_types
    assert VISUAL_TYPE_CHART not in arch_types
    assert VISUAL_TYPE_DASHBOARD not in arch_types

    # Flowchart / mechanism diagram
    flow_text = (
        "Ingestion pipeline data sources diagram showing central hub with multiple connections.\n"
        "**Chart Information:** - No specific chart information provided."
    )
    flow_types = classify_image_visual_types(flow_text, "02_data_sources.png")
    assert VISUAL_TYPE_DIAGRAM in flow_types
    assert VISUAL_TYPE_CHART not in flow_types

    # Floor plan
    plan_text = "Second floor map showing room 204, restroom, conference hall."
    plan_types = classify_image_visual_types(plan_text, "floor_plan.png")
    assert VISUAL_TYPE_FLOOR_PLAN in plan_types
    assert VISUAL_TYPE_CHART not in plan_types


def test_visual_evidence_confidence_calibration():
    """Verify that visual evidence confidence is calibrated >= 0.90 for validated visual candidates."""
    # Text cross-encoder produces negative logits for visual items
    conf = normalized_similarity(
        rerank_score=-1.67,
        keyword_score=30.5,
        is_visual=True,
    )
    assert conf is not None
    assert conf >= 0.90
    assert conf == 0.95


def test_security_architecture_query_retrieval_and_grounding():
    """Verify security architecture query returns Enterprise RAG System Architecture.png with high confidence."""
    query = (
        "Find images showing the security architecture of our Enterprise RAG system. "
        "Explain the security components visible in the diagram and cite the exact image used."
    )
    retrieval = hybrid_search_service.retrieve(query, "enterprise")
    relevant = filter_by_relevance(retrieval)
    focused = focus_visual_retrieval(relevant, query)

    # Must retrieve Enterprise RAG System Architecture.png
    filenames = {
        d.get("documentName") or d.get("filename")
        for d in focused.citation_details
    }
    assert "Enterprise RAG System Architecture.png" in filenames

    # Confidence must be >= 0.90 (was 16% before fix)
    for detail in focused.citation_details:
        if detail.get("documentName") == "Enterprise RAG System Architecture.png":
            score = detail.get("similarity_score")
            assert score is not None
            assert score >= 0.90

    # Answer grounding check
    answer = generate_answer(query, focused.context)
    assert "Enterprise RAG System Architecture.png" in answer
    assert "Security & Access Control" in answer or "authentication" in answer.lower()


def test_chart_dashboard_query_prioritizes_actual_charts_with_legible_values():
    """Verify chart/dashboard query selects sales.png, excludes diagrams/floor plans, and grounds numbers."""
    query = (
        "Search for images containing charts, graphs, or visual reports in the knowledge base. "
        "Identify the relevant image, describe what it shows, and report any visible values only if they can be read clearly."
    )
    retrieval = hybrid_search_service.retrieve(query, "enterprise")
    relevant = filter_by_relevance(retrieval)
    focused = focus_visual_retrieval(relevant, query)

    filenames = {
        d.get("documentName") or d.get("filename")
        for d in focused.citation_details
    }
    # Must retrieve sales.png as the primary chart/dashboard
    assert "sales.png" in filenames
    # Must NOT select 02_data_sources.png, 04_retrieval_mechanism.png, or floor_plan.png as primary
    assert "02_data_sources.png" not in filenames
    assert "floor_plan.png" not in filenames
    assert "04_retrieval_mechanism.png" not in filenames

    # Answer must ground exact visible numbers
    answer = generate_answer(query, focused.context)
    assert "sales.png" in answer
    assert "$10,032,628.85" in answer
    assert "2617" in answer
    assert "99067" in answer


def test_chart_query_refusal_when_no_charts_in_evidence():
    """When only non-chart diagrams or floor plans are present, refuses with exact required message."""
    query = (
        "Search for images containing charts, graphs, or visual reports in the knowledge base. "
        "Identify the relevant image, describe what it shows, and report any visible values only if they can be read clearly."
    )
    unrelated_context = (
        "[Visual Evidence from 02_data_sources.png]\n"
        "Ingestion pipeline data sources diagram showing central hub with multiple connections.\n"
        "[Visual Evidence from floor_plan.png]\n"
        "Second floor map showing room layout."
    )
    answer = generate_answer(query, unrelated_context)
    assert answer == (
        "No suitable image containing charts, graphs, or visual reports was found "
        "in the enterprise knowledge base."
    )
