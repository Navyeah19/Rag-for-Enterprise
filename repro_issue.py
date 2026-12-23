
import sys
from pathlib import Path

# Add project root to path
project_root = Path(r"C:\Users\Navya\Desktop\Rag1\Rag1")
sys.path.append(str(project_root))

from backend.services.query_routing import classify_query, detect_requested_visual_types
from backend.services.structured_query_detector import detect_structured_intent
from backend.services.planner_service import create_retrieval_plan

queries = [
    "Find images of dashboards or charts in our Enterprise RAG knowledge base that display system performance metrics. Identify each relevant image, describe the metrics shown, and report the exact values and labels only when they are clearly readable. Cite the image containing each value.",
    "Find images of dashboards",
    "Show charts that contain latency metrics",
    "Read the values and labels from a graph",
]

for q in queries:
    print(f"\nQuery: {q}")
    route = classify_query(q)
    print(f"Route: {route}")
    vtypes = detect_requested_visual_types(q)
    print(f"Visual Types: {vtypes}")
    structured = detect_structured_intent(q)
    print(f"Structured Intent: {structured.structured} (Operation: {structured.operation}, Hints: {structured.hints})")
    plan = create_retrieval_plan(q)
    print(f"Tools in Plan: {plan['tools']}")
