#!/usr/bin/env python3
"""
SPRINT 4 — SIMPLE TIMING DIAGNOSTIC

This script measures a single test query and writes detailed timing results to a log file.
It's designed to work even if normal output is broken.
"""

import sys
import time
import json
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

LOG_FILE = "sprint4_timing_log.json"

def log(msg: str):
    """Append a message to the log file."""
    with open(LOG_FILE, "a") as f:
        f.write(msg + "\n")

def main():
    # Clear log
    Path(LOG_FILE).write_text("")
    
    log("=== SPRINT 4 TIMING DIAGNOSTIC ===")
    log(f"Start time: {time.strftime('%Y-%m-%d %H:%M:%S')}")
    
    try:
        log("Importing modules...")
        from backend.services.agent_service import run_agentic_rag
        from backend.services.evaluation_timing import collect_stage_timings, current_timings
        log("OK: Imports successful")
        
        query = "What is the leave policy?"
        log(f"\nTest query: {query}")
        
        log("Starting request...")
        request_start = time.perf_counter()
        
        with collect_stage_timings() as timings:
            result = run_agentic_rag(question=query, workspace="enterprise")
        
        request_elapsed = (time.perf_counter() - request_start) * 1000
        measured_timings = current_timings()
        
        log(f"\nRequest completed in: {request_elapsed:.1f} ms")
        log(f"Number of timing stages: {len(measured_timings)}")
        
        log("\nStage Timings (ms):")
        for stage, ms in sorted(measured_timings.items(), key=lambda x: -x[1]):
            log(f"  {stage}: {ms:.1f}")
        
        log("\nAnswer Details:")
        log(f"  Length: {len(result.get('answer', ''))} chars")
        log(f"  Citations: {len(result.get('citations', []))}")
        log(f"  Agent action: {result.get('agent_action', 'unknown')}")
        
        # Calculate percentages
        total = sum(measured_timings.values())
        if total > 0:
            log("\nPercentage Breakdown:")
            retrieval_time = measured_timings.get("retrieval_time", 0)
            generation_time = measured_timings.get("generation_time", 0)
            
            log(f"  Retrieval: {retrieval_time:.1f} ms ({retrieval_time/total*100:.1f}%)")
            log(f"  Generation: {generation_time:.1f} ms ({generation_time/total*100:.1f}%)")
            
            if generation_time > retrieval_time * 2:
                log(">>> BOTTLENECK: Generation (LLM) is dominant")
            elif retrieval_time > generation_time * 2:
                log(">>> BOTTLENECK: Retrieval is dominant")
            else:
                log("OK: Retrieval and Generation balanced")
        
        log("\n=== DIAGNOSTIC COMPLETE ===")
        
    except Exception as e:
        log(f"ERROR: {e}")
        import traceback
        log(traceback.format_exc())

if __name__ == "__main__":
    main()
    
    # Print log to stdout
    if Path(LOG_FILE).exists():
        print(Path(LOG_FILE).read_text())
