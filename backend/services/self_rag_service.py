"""
Self-RAG — evaluates retrieved context and retries search when insufficient.

Pipeline: Retrieve → Evaluate → (Retry if needed) → Generate Answer
"""

from typing import Callable

from dotenv import load_dotenv

from backend.services.chat_service import generate_answer
from backend.services.llm_service import LLMError, generate_text, parse_json_response
from backend.config import settings

load_dotenv()

INSUFFICIENT_MESSAGE = (
    "I couldn't find enough evidence in the knowledge base."
)

CONFIDENCE_THRESHOLD = settings.self_rag_confidence_threshold
RELEVANCE_THRESHOLD = settings.self_rag_relevance_threshold
MAX_RETRIES = settings.self_rag_max_retries


def _extract_json(text: str) -> dict | None:
    return parse_json_response(text)


def evaluate_context(
    question: str,
    context: str,
    citations: list[str],
) -> dict:
    """
    Evaluate whether retrieved context is sufficient to answer the question.

    Returns:
        {
            "sufficient": bool,
            "confidence": float (0-1),
            "relevance": float (0-1),
            "reason": str,
            "refined_query": str | None,
        }
    """
    if not context.strip():
        return {
            "sufficient": False,
            "confidence": 0.0,
            "relevance": 0.0,
            "reason": "No context retrieved.",
            "refined_query": question,
        }

    prompt = f"""You are a Self-RAG context evaluator for an enterprise knowledge system.

Evaluate whether the retrieved context is sufficient to answer the user's question accurately.
Do NOT hallucinate — if context is missing key facts, mark as insufficient.

User question:
{question}

Retrieved context:
{context[:6000]}

Sources cited: {", ".join(citations) if citations else "none"}

Respond with ONLY valid JSON:
{{
  "sufficient": true or false,
  "confidence": 0.0 to 1.0,
  "relevance": 0.0 to 1.0,
  "reason": "Brief explanation",
  "refined_query": "Improved search query if retry needed, else null"
}}

Scoring guide:
- confidence: How confident you are the context contains enough to answer correctly
- relevance: How relevant the context is to the question
- sufficient: true only if confidence >= 0.55 AND relevance >= 0.50 AND key facts are present
"""

    try:
        response_text = generate_text(prompt)
        parsed = _extract_json(response_text)
        if not parsed:
            return {
                "sufficient": len(context) > 200,
                "confidence": 0.5,
                "relevance": 0.5,
                "reason": "Could not parse evaluation; using heuristic.",
                "refined_query": None,
            }

        confidence = float(parsed.get("confidence", 0.0))
        relevance = float(parsed.get("relevance", 0.0))
        sufficient = bool(parsed.get("sufficient", False))

        if confidence < CONFIDENCE_THRESHOLD or relevance < RELEVANCE_THRESHOLD:
            sufficient = False

        return {
            "sufficient": sufficient,
            "confidence": confidence,
            "relevance": relevance,
            "reason": parsed.get("reason", ""),
            "refined_query": parsed.get("refined_query"),
        }

    except LLMError as e:
        return {
            "sufficient": len(context) > 200,
            "confidence": 0.5,
            "relevance": 0.5,
            "reason": f"Evaluation error: {e}",
            "refined_query": None,
        }


def retrieve_with_self_rag(
    question: str,
    retrieve_fn: Callable[[str], tuple[str, list[str], list[dict]]],
    max_retries: int = MAX_RETRIES,
) -> dict:
    """
    Run retrieval with Self-RAG evaluation loop.

    Args:
        question: User question
        retrieve_fn: Callable(query) -> (context_text, citations_list, citation_details)
        max_retries: Maximum additional retrieval attempts

    Returns:
        {
            "context": str,
            "citations": list[str],
            "citation_details": list[dict],
            "evaluation": dict,
            "retrieval_attempts": int,
            "sufficient": bool,
        }
    """
    current_query = question
    merged_context = ""
    all_citations: list[str] = []
    all_details: list[dict] = []
    evaluation = {}
    attempts = 0

    for attempt in range(max_retries + 1):
        attempts = attempt + 1
        context, citations, details = retrieve_fn(current_query)

        if context:
            merged_context = (
                f"{merged_context}\n\n{context}".strip()
                if merged_context
                else context
            )
        all_citations.extend(citations)
        all_details.extend(details or [])

        evaluation = evaluate_context(question, merged_context, list(set(all_citations)))

        if evaluation["sufficient"]:
            break

        refined = evaluation.get("refined_query")
        if refined and attempt < max_retries:
            current_query = refined
        elif attempt < max_retries:
            current_query = question
        else:
            break

    return {
        "context": merged_context,
        "citations": list(set(all_citations)),
        "citation_details": all_details,
        "evaluation": evaluation,
        "retrieval_attempts": attempts,
        "sufficient": evaluation.get("sufficient", False),
    }


def generate_answer_with_self_rag(
    question: str,
    retrieve_fn: Callable[[str], tuple[str, list[str], list[dict]]],
    max_retries: int = MAX_RETRIES,
) -> dict:
    """
    Full Self-RAG pipeline: retrieve → evaluate → retry → generate answer.
    """
    result = retrieve_with_self_rag(question, retrieve_fn, max_retries)

    if not result["sufficient"] and result["evaluation"].get("confidence", 0) < CONFIDENCE_THRESHOLD:
        return {
            "question": question,
            "answer": INSUFFICIENT_MESSAGE,
            "citations": result["citations"],
            "citation_details": result["citation_details"],
            "confidence": result["evaluation"].get("confidence", 0.0),
            "relevance": result["evaluation"].get("relevance", 0.0),
            "retrieval_attempts": result["retrieval_attempts"],
            "self_rag_reason": result["evaluation"].get("reason", ""),
        }

    answer = generate_answer(question, result["context"])

    return {
        "question": question,
        "answer": answer,
        "citations": result["citations"],
        "citation_details": result["citation_details"],
        "confidence": result["evaluation"].get("confidence", 0.0),
        "relevance": result["evaluation"].get("relevance", 0.0),
        "retrieval_attempts": result["retrieval_attempts"],
        "self_rag_reason": result["evaluation"].get("reason", ""),
    }
