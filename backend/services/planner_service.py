"""
AI Planner — Dynamic retrieval planning for Agentic RAG.

Analyzes the user query and generates a multi-step retrieval plan selecting
the appropriate tools (vector_retrieval, bm25_retrieval, structured_table_retrieval,
structured_join, entity_grounding, visual_evidence, hybrid_retrieval, etc.).
"""

from __future__ import annotations

import logging
from typing import Any

from dotenv import load_dotenv
from backend.config import settings
from backend.services.llm_service import LLMError, generate_text, parse_json_response
from backend.services.query_requirements import analyze_query
from backend.services.structured_query_detector import detect_structured_intent

load_dotenv()
logger = logging.getLogger(__name__)

VALID_TOOLS = {
    "vector_retrieval",
    "bm25_retrieval",
    "structured_table_retrieval",
    "structured_join",
    "entity_grounding",
    "visual_evidence",
    "hybrid_retrieval",
    "employee_directory",
    "uploaded_pdfs",
    "enterprise_kb",
    "csv",
    "excel",
    "multi_document",
    "comparison",
}

DEFAULT_PLAN = {
    "tools": ["hybrid_retrieval"],
    "steps": [
        {
            "step": 1,
            "tool": "hybrid_retrieval",
            "query": "",
            "purpose": "Retrieve relevant enterprise evidence via hybrid search",
        }
    ],
    "search_queries": [],
    "needs_follow_up": False,
    "reasoning": "Default hybrid retrieval plan.",
}


def _extract_json(text: str) -> dict | None:
    """Extract JSON object from LLM response."""
    return parse_json_response(text)


def _heuristic_plan(question: str, session_id: str | None = None) -> dict[str, Any]:
    """Generate a dynamic multi-step retrieval plan based on query characteristics.

    Used when LLM planning is unavailable or for deterministic fast-path routing.
    No domain-specific entity names or filenames are hardcoded.
    """
    structured_intent = detect_structured_intent(question)
    requirements = analyze_query(question)
    is_visual = "visual" in requirements.requirements or any(
        kw in question.lower() for kw in ("floor", "room", "map", "diagram", "chart", "where is", "located")
    )
    has_join_intent = any(
        kw in question.lower()
        for kw in ("department", "location", "who works on", "team member", "assigned to", "manager", "role")
    )

    steps: list[dict[str, Any]] = []
    tools: list[str] = []

    if session_id:
        tools.append("uploaded_pdfs")
        steps.append({
            "step": len(steps) + 1,
            "tool": "uploaded_pdfs",
            "query": question,
            "purpose": "Search user-uploaded session documents",
        })

    if structured_intent.structured:
        tools.extend(["structured_table_retrieval", "structured_join", "entity_grounding"])
        steps.append({
            "step": len(steps) + 1,
            "tool": "structured_table_retrieval",
            "query": question,
            "purpose": "Retrieve complete matching structured table rows without truncation",
        })
        if has_join_intent:
            steps.append({
                "step": len(steps) + 1,
                "tool": "entity_grounding",
                "query": question,
                "purpose": "Exact-join related entities (directory, roles, departments) using stable keys",
            })
        if is_visual:
            tools.append("visual_evidence")
            steps.append({
                "step": len(steps) + 1,
                "tool": "visual_evidence",
                "query": question,
                "purpose": "Retrieve visual location/floor-plan evidence",
            })
    elif is_visual:
        tools.extend(["visual_evidence", "hybrid_retrieval"])
        steps.append({
            "step": len(steps) + 1,
            "tool": "visual_evidence",
            "query": question,
            "purpose": "Retrieve visual diagram/layout/image evidence",
        })
        steps.append({
            "step": len(steps) + 1,
            "tool": "hybrid_retrieval",
            "query": question,
            "purpose": "Retrieve supporting text evidence via hybrid search",
        })
    else:
        tools.append("hybrid_retrieval")
        steps.append({
            "step": 1,
            "tool": "hybrid_retrieval",
            "query": question,
            "purpose": "Execute hybrid vector and BM25 retrieval with RRF and Cross-Encoder reranking",
        })

    return {
        "tools": list(dict.fromkeys(tools)),
        "steps": steps,
        "search_queries": [question],
        "needs_follow_up": len(steps) > 1,
        "reasoning": f"Heuristic multi-step plan with {len(steps)} step(s) based on query requirements.",
    }


def create_retrieval_plan(
    question: str,
    session_id: str | None = None,
    available_sources: list[str] | None = None,
) -> dict:
    """
    Analyze the user question and produce a dynamic multi-step retrieval plan.

    Returns:
        {
            "tools": ["structured_table_retrieval", "entity_grounding", ...],
            "steps": [
                {
                    "step": 1,
                    "tool": "structured_table_retrieval",
                    "query": "...",
                    "purpose": "..."
                },
                ...
            ],
            "search_queries": ["refined query 1", ...],
            "needs_follow_up": bool,
            "reasoning": str,
        }
    """
    session_note = (
        f"An upload session is active (session_id={session_id}). "
        "Uploaded documents are available for search."
        if session_id
        else "No upload session is active."
    )

    prompt = f"""You are an enterprise Agentic RAG retrieval planner.

Analyze the user question and design a dynamic multi-step retrieval plan.

Available Tools:
- structured_table_retrieval: Retrieve complete matching structured records from tables/spreadsheets without Top-K truncation
- structured_join: Exact-join related structured tables using stable identifier keys (e.g. Employee ID)
- entity_grounding: Ground and verify entity relationships (projects, employees, departments, managers)
- visual_evidence: Retrieve image understanding, visual floor plans, maps, layout, charts, or diagram evidence
- vector_retrieval: Dense semantic similarity search over enterprise document embeddings
- bm25_retrieval: Exact keyword lexical search over document token index
- hybrid_retrieval: Unified hybrid search (vector + BM25 + RRF + Cross-Encoder reranking)
- uploaded_pdfs: Search user-uploaded documents for this session
- employee_directory: Direct employee directory lookup

{session_note}

User question:
{question}

Respond with ONLY valid JSON:
{{
  "tools": ["tool_name1", "tool_name2"],
  "steps": [
    {{
      "step": 1,
      "tool": "tool_name1",
      "query": "search query for step 1",
      "purpose": "what information this step retrieves"
    }},
    {{
      "step": 2,
      "tool": "tool_name2",
      "query": "search query for step 2",
      "purpose": "what information this step retrieves"
    }}
  ],
  "search_queries": ["refined query 1", "refined query 2"],
  "needs_follow_up": false,
  "reasoning": "Brief explanation of your multi-step strategy"
}}

Rules:
- If the question asks for membership, lists, employees assigned to a project/team, or tabular records, plan structured_table_retrieval followed by entity_grounding.
- If the question asks for locations, rooms, floors, charts, or visual layout, include visual_evidence.
- For general policy, handbook, or descriptive questions, use hybrid_retrieval.
- Keep steps logical, sequential, and minimal.
- Never guess or fabricate answers.
"""

    try:
        response_text = generate_text(prompt)
        parsed = _extract_json(response_text)
        if not parsed:
            return _heuristic_plan(question, session_id)

        raw_tools = parsed.get("tools", [])
        tools = [t for t in raw_tools if t in VALID_TOOLS]
        if not tools:
            tools = ["hybrid_retrieval"]

        steps = parsed.get("steps") or []
        cleaned_steps = []
        for idx, step in enumerate(steps, start=1):
            tool = step.get("tool")
            if tool in VALID_TOOLS:
                cleaned_steps.append({
                    "step": idx,
                    "tool": tool,
                    "query": step.get("query") or question,
                    "purpose": step.get("purpose", f"Execute {tool}"),
                })

        if not cleaned_steps:
            cleaned_steps = [
                {
                    "step": 1,
                    "tool": tools[0],
                    "query": question,
                    "purpose": f"Execute {tools[0]}",
                }
            ]

        queries = parsed.get("search_queries") or [question]
        if isinstance(queries, str):
            queries = [queries]

        return {
            "tools": tools,
            "steps": cleaned_steps,
            "search_queries": queries[:3],
            "needs_follow_up": bool(parsed.get("needs_follow_up", len(cleaned_steps) > 1)),
            "reasoning": parsed.get("reasoning", "Agent-generated multi-step retrieval plan."),
        }

    except LLMError as exc:
        logger.debug("llm_planner_fallback", extra={"error": str(exc)})
        return _heuristic_plan(question, session_id)
