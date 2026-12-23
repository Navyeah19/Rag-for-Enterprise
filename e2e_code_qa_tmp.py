import io, sys, logging
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")
logging.disable(logging.CRITICAL)
from backend.services.agent_service import run_agentic_rag

Q1 = ("Explain the code in email_router.py step by step. Describe the purpose of each function "
      "and endpoint, explain the request models, identify the imported services and dependencies, "
      "and trace how a request is processed. Use only email_router.py as the source and include "
      "relevant line numbers.")
Q2 = "Explain the code in admit_router.py."
Q3 = "What does /agent-send do in email_router.py?"

for label, q in (("Q1 whole-file", Q1), ("Q2 absent file", Q2), ("Q3 narrow endpoint", Q3)):
    r = run_agentic_rag(question=q, workspace="enterprise")
    print("=" * 20, label, "=" * 20)
    print("citations:", r["citations"])
    print("citation locations:", [d.get("location") for d in r.get("citation_details", [])][:16])
    print(r["answer"][:2200])
    print()
