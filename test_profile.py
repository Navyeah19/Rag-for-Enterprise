#!/usr/bin/env python3
"""Quick test to see if profiling infrastructure works."""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from backend.services.agent_service import run_agentic_rag

print("Starting profiling test...", flush=True)

query = "What is the leave policy?"
print(f"Query: {query}", flush=True)

start = time.perf_counter()

try:
    result = run_agentic_rag(question=query, workspace="enterprise")
    elapsed = (time.perf_counter() - start) * 1000
    
    print(f"\nTotal elapsed: {elapsed:.1f} ms", flush=True)
    print(f"Timings: {result.get('timings', {})}", flush=True)
    print(f"Answer length: {len(result.get('answer', ''))}", flush=True)
    print(f"Citations: {len(result.get('citations', []))}", flush=True)
    
except Exception as e:
    print(f"Error: {e}", flush=True)
    import traceback
    traceback.print_exc()

print("\nDone!", flush=True)
