"""Run 20 uncached dashboard requests for reliability verification."""
import json
import time
import requests
import uuid
from datetime import datetime

BASE_URL = "http://localhost:8001"
QUESTION = "Describe the sales performance dashboard and report the displayed metrics."

def get_auth_token():
    """Get authentication token."""
    response = requests.post(
        f"{BASE_URL}/auth/login",
        json={
            "email": "test@reliability.local",
            "password": "test123",
        },
        timeout=30
    )
    response.raise_for_status()
    return response.json().get("access_token")

def run_dashboard_requests(count=20):
    """Run count uncached dashboard requests."""
    token = get_auth_token()
    results = []
    start_time = time.time()

    for i in range(1, count + 1):
        request_id = str(uuid.uuid4())
        timestamp = datetime.utcnow().isoformat() + "Z"

        try:
            start = time.time()
            response = requests.post(
                f"{BASE_URL}/agent/chat",
                json={
                    "question": QUESTION,
                    "workspace": "enterprise",
                    "session_id": request_id,
                    "use_semantic_cache": True,
                },
                headers={"Authorization": f"Bearer {token}"},
                timeout=60
            )
            elapsed = time.time() - start

            data = response.json()
            answer = data.get("answer", "")
            cache_status = data.get("cache_status", "unknown")
            citations = data.get("citations", [])
            citation_details = data.get("citation_details", [])

            # Check if both metrics are present
            has_product_sold = "99067" in answer
            has_order_shipped = "2617" in answer
            both_metrics = has_product_sold and has_order_shipped

            result = {
                "seq": i,
                "timestamp": timestamp,
                "request_id": request_id,
                "question": QUESTION,
                "cache_status": cache_status,
                "answer": answer,
                "citations": citations,
                "citation_details": citation_details,
                "latency_ms": round(elapsed * 1000, 2),
                "http_status": response.status_code,
                "has_product_sold": has_product_sold,
                "has_order_shipped": has_order_shipped,
                "both_metrics": both_metrics,
            }
            results.append(result)

            print(f"Run {i}/{count}: cache={cache_status}, both_metrics={both_metrics}, latency={elapsed:.2f}s")

        except Exception as e:
            print(f"Run {i}/{count} failed: {e}")
            results.append({
                "seq": i,
                "timestamp": timestamp,
                "request_id": request_id,
                "error": str(e),
            })

        # Small delay between requests
        time.sleep(0.5)

    total_elapsed = time.time() - start_time

    # Save results
    output_file = f".pytest_tmp/reliability_live_20_complete_{datetime.now().strftime('%Y%m%d%H%M%S')}.jsonl"
    with open(output_file, "w") as f:
        for result in results:
            f.write(json.dumps(result) + "\n")

    # Summary
    successful = [r for r in results if "error" not in r]
    uncached = [r for r in successful if r.get("cache_status") == "bypassed"]
    complete = [r for r in successful if r.get("both_metrics", False)]

    print(f"\n=== SUMMARY ===")
    print(f"Total requests: {count}")
    print(f"Successful: {len(successful)}")
    print(f"Uncached: {len(uncached)}")
    print(f"Complete (both metrics): {len(complete)}")
    print(f"Total time: {total_elapsed:.2f}s")
    print(f"Results saved to: {output_file}")

    return results

if __name__ == "__main__":
    run_dashboard_requests(20)
