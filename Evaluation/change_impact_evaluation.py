"""Change Impact & Risk Analyzer — evaluation harness.

Runs the manually verified scenarios in Evaluation/change_impact_testset.json
against a fixed fixture corpus and reports:

* impact identification precision / recall (macro-averaged over scenarios)
* evidence coverage (share of evidence-backed impacts carrying citation + text)
* unsupported-claim rate (share of confirmed impacts without evidence)
* risk-ranking quality (Kendall tau against the hand-labeled ordering)
* latency (mean / median / p95 of end-to-end analysis time)

The harness is deterministic and offline: BM25 corpus instead of Pinecone,
semantic search disabled, LLM extraction disabled — it evaluates the
deterministic analysis pipeline, not model quality.

Usage: python Evaluation/change_impact_evaluation.py
"""

import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.config import settings  # noqa: E402
from backend.services import change_impact_service as cis  # noqa: E402
from backend.services import entity_grounding, hybrid_search as hs  # noqa: E402
from backend.services.cache_service import BM25CorpusCache  # noqa: E402
from backend.services.hybrid_search import HybridSearchService  # noqa: E402

TESTSET_PATH = Path(__file__).resolve().parent / "change_impact_testset.json"
RESULTS_DIR = Path(__file__).resolve().parent / "evaluation_results" / "change_impact"


def fixture_records() -> list[dict]:
    """Fixed corpus every scenario is labeled against (hand-verifiable)."""

    def record(record_id, text, filename, title, source_type="document"):
        return {
            "id": record_id,
            "text": text,
            "filename": filename,
            "path": filename,
            "metadata": {
                "document_title": title,
                "source_type": source_type,
                "filename": filename,
            },
        }

    records = [
        record(
            "policy:001",
            "Remote Work Policy. Employees may work remotely up to 3 days per "
            "week. The People Operations team owns this policy. Policy "
            "violations require manager review. This policy applies to all "
            "departments.",
            "remote_work_policy.md",
            "Remote Work Policy",
        ),
        record(
            "atlas:001",
            "Project Atlas Charter. Project Atlas delivers the Beacon data "
            "integration. The Atlas API integration with Beacon syncs daily "
            "through the reporting platform system. Project Atlas runs until "
            "2026-12-31.",
            "project_atlas.md",
            "Project Atlas Charter",
        ),
        record(
            "roster:001",
            "Atlas Team Roster.\nEmployee ID: EMP501\nAssigned Team: Cyber "
            "Security\nProject ID: PRJ010\nProject Name: Atlas\nRole: Engineer",
            "atlas_team.xlsx",
            "Atlas Team Roster",
            source_type="data",
        ),
        record(
            "procedure:001",
            "Deployment Procedure. The deployment procedure requires two "
            "approvals before promoting a build to the production system. The "
            "reporting platform system is deployed weekly.",
            "deployment_procedure.md",
            "Deployment Procedure",
        ),
        record(
            "system:001",
            "Reporting Platform System. The reporting platform hosts company "
            "dashboards and reports. The platform integrates with the Atlas "
            "API and the Beacon connector. Platform upgrades require a change "
            "window.",
            "reporting_platform_system.md",
            "Reporting Platform System",
        ),
        record(
            "integration:001",
            "Integration Catalog. The Beacon connector syncs with the CRM "
            "system nightly. Connector schedules are owned by the Data "
            "Engineering team.",
            "integration_catalog.md",
            "Integration Catalog",
        ),
        record(
            "oncall:v1",
            "On-call policy: The handbook permits engineers on-call "
            "compensation of 2 percent.",
            "oncall_policy_v1.md",
            "On-call Policy v1",
        ),
        record(
            "oncall:v2",
            "On-call policy: Engineers are prohibited from receiving on-call "
            "compensation.",
            "oncall_policy_v2.md",
            "On-call Policy v2",
        ),
    ]
    fillers = [
        "Finance quarterly revenue targets and budget reviews.",
        "Sales onboarding checklist for new regional partners.",
        "Support escalation workflow for tier two tickets.",
        "Procurement vendor evaluation scorecards.",
        "Facilities parking allocation waitlist process.",
    ]
    records.extend(
        record(f"filler:{index}", text, f"filler_{index}.md", f"Filler {index}")
        for index, text in enumerate(fillers, start=1)
    )
    return records


def _norm(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip().lower())


def _match(predicted: set[str], expected: set[str]) -> tuple[set[str], set[str]]:
    """Match expected items to predicted items by normalized containment.

    An expected item matches when a predicted item equals it, or when one
    contains the other ("project atlas" vs "atlas"), so label granularity does
    not penalize either side spuriously.
    """
    matched_expected = set()
    matched_predicted = set()
    for want in expected:
        for got in predicted:
            if want == got or want in got or got in want:
                matched_expected.add(want)
                matched_predicted.add(got)
                break
    return matched_expected, matched_predicted


def evaluate_scenario(entry: dict, service) -> dict:
    expected = entry["expected"]
    started = time.perf_counter()
    if "comparison" in entry:
        comparison = cis.compare_change_scenarios(
            entry["comparison"]["current_scenario"],
            entry["comparison"]["alternatives"],
        )
        latency_ms = (time.perf_counter() - started) * 1000.0

        predicted_order = comparison["ranking"]
        expected_order = expected.get("risk_order") or predicted_order
        tau = _kendall_tau(expected_order, predicted_order)
        return {
            "id": entry["id"],
            "category": entry["category"],
            "kind": "comparison",
            "predicted_risk_order": predicted_order,
            "expected_risk_order": expected_order,
            "kendall_tau": tau,
            "latency_ms": round(latency_ms, 1),
            "pass": tau == 1.0,
        }

    analysis = cis.analyze_change_impact(
        entry["scenario"],
        current_document=entry.get("current_document"),
        proposed_document=entry.get("proposed_document"),
    )
    latency_ms = (time.perf_counter() - started) * 1000.0
    impacts = analysis["impact_map"]
    predicted_items = {_norm(impact["affected_item"]) for impact in impacts}
    expected_items = {_norm(item) for item in expected["affected_items"]}
    expected_confirmed = {_norm(item) for item in expected.get("confirmed_items", [])}
    expected_hypothetical = {_norm(item) for item in expected.get("hypothetical_items", [])}

    matched_expected, matched_predicted = _match(predicted_items, expected_items)
    precision = len(matched_expected) / len(predicted_items) if predicted_items else 0.0
    recall = len(matched_expected) / len(expected_items) if expected_items else 1.0

    status_by_item = {
        _norm(impact["affected_item"]): impact["status"] for impact in impacts
    }

    def _status_matches(want_items: set[str], want_status: str) -> bool:
        return all(status_by_item.get(item) == want_status for item in want_items)

    evidence_backed = [
        impact for impact in impacts if impact["status"] in {"confirmed", "inferred"}
    ]
    with_evidence = [
        impact
        for impact in evidence_backed
        if impact["evidence"] and impact["citation"]
    ]
    confirmed = [impact for impact in impacts if impact["status"] == "confirmed"]
    confirmed_without_evidence = [
        impact for impact in confirmed if not (impact["evidence"] and impact["citation"])
    ]

    situation = analysis["evidence"]["situation"]
    expect_situation = expected.get("expect_situation")
    conflict_ok = analysis["evidence"]["conflicts"] if expected.get("expect_conflict") else True
    diff_ok = True
    if expected.get("expect_diff_changes"):
        diff_ok = bool(analysis["inputs"]["explicit_changes_from_diff"])

    checks = [
        precision == 1.0,
        recall == 1.0,
        _status_matches(expected_confirmed, "confirmed"),
        _status_matches(expected_hypothetical, "hypothetical"),
        expect_situation is None or situation == expect_situation,
        bool(conflict_ok),
        diff_ok,
    ]
    return {
        "id": entry["id"],
        "category": entry["category"],
        "kind": "analysis",
        "predicted_items": sorted(predicted_items),
        "expected_items": sorted(expected_items),
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "evidence_coverage": (
            len(with_evidence) / len(evidence_backed) if evidence_backed else 1.0
        ),
        "unsupported_claim_rate": (
            len(confirmed_without_evidence) / len(confirmed) if confirmed else 0.0
        ),
        "situation": situation,
        "expected_situation": expect_situation,
        "latency_ms": round(latency_ms, 1),
        "limitations_count": len(analysis["limitations"]),
        "pass": all(checks),
        "failed_checks": [
            name
            for name, ok in zip(
                [
                    "precision",
                    "recall",
                    "confirmed_status",
                    "hypothetical_status",
                    "situation",
                    "conflict",
                    "diff",
                ],
                checks,
            )
            if not ok
        ],
    }


def _kendall_tau(expected: list[str], predicted: list[str]) -> float:
    """Kendall tau between two orderings of the same labels."""
    if sorted(expected) != sorted(predicted) or len(expected) < 2:
        return 0.0
    index = {label: position for position, label in enumerate(expected)}
    concordant = discordant = 0
    for i in range(len(predicted)):
        for j in range(i + 1, len(predicted)):
            # Pair (i, j) is in predicted order; it agrees with the expected
            # ordering iff predicted[i] also comes first in `expected`.
            if index[predicted[i]] < index[predicted[j]]:
                concordant += 1
            else:
                discordant += 1
    total = concordant + discordant
    return (concordant - discordant) / total if total else 1.0


def main() -> dict:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    cache = BM25CorpusCache(str(RESULTS_DIR / "bm25_corpus.json"))
    cache.replace_collection("enterprise", fixture_records())

    changed = {
        "change_impact_use_semantic": False,
        "change_impact_use_llm": False,
        "semantic_cache_enabled": False,
    }
    previous = {name: getattr(settings, name) for name in changed}
    for name, value in changed.items():
        object.__setattr__(settings, name, value)

    service = HybridSearchService(cache)
    hs.hybrid_search_service = service
    hs.hybrid_search_service._bm25_indexes.clear()
    entity_grounding.clear_relational_store_cache()

    try:
        testset = json.loads(TESTSET_PATH.read_text(encoding="utf-8"))
        # Warmup: the first analysis that retrieves actual results pays
        # one-time init (BM25 index build, CrossEncoder load); run it before
        # measured scenarios so latency stats reflect steady-state analysis.
        cis.analyze_change_impact(
            "Reduce remote work from 3 days to 2 days per week for all departments"
        )
        results = [evaluate_scenario(entry, service) for entry in testset["scenarios"]]
    finally:
        for name, value in previous.items():
            object.__setattr__(settings, name, value)
        hs.hybrid_search_service._bm25_indexes.clear()
        entity_grounding.clear_relational_store_cache()

    analyses = [result for result in results if result["kind"] == "analysis"]
    comparisons = [result for result in results if result["kind"] == "comparison"]
    latencies = [result["latency_ms"] for result in results]
    report = {
        "testset": testset["metadata"],
        "scenario_results": results,
        "aggregate": {
            "impact_precision_macro": round(
                statistics.mean(r["precision"] for r in analyses), 4
            ),
            "impact_recall_macro": round(
                statistics.mean(r["recall"] for r in analyses), 4
            ),
            "evidence_coverage_macro": round(
                statistics.mean(r["evidence_coverage"] for r in analyses), 4
            ),
            "unsupported_claim_rate_macro": round(
                statistics.mean(r["unsupported_claim_rate"] for r in analyses), 4
            ),
            "risk_ranking_kendall_tau": round(
                statistics.mean(r["kendall_tau"] for r in comparisons), 4
            )
            if comparisons
            else None,
            "latency_ms_mean": round(statistics.mean(latencies), 1),
            "latency_ms_median": round(statistics.median(latencies), 1),
            "latency_ms_p95": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 1),
            "scenarios_passed": sum(1 for result in results if result["pass"]),
            "scenarios_total": len(results),
        },
        "limitations": [
            "The harness evaluates the deterministic pipeline (semantic search "
            "and LLM extraction disabled); it does not measure LLM extraction "
            "quality.",
            "Scenarios run against a small fixed fixture corpus; precision and "
            "recall on a production knowledge base will differ.",
            "Risk-ranking quality is measured against one hand-labeled "
            "ordering; it is not a statistical evaluation.",
        ],
    }
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = RESULTS_DIR / "report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    aggregate = report["aggregate"]
    print("Change Impact evaluation —", report_path)
    print(
        f"  precision={aggregate['impact_precision_macro']}  "
        f"recall={aggregate['impact_recall_macro']}  "
        f"evidence_coverage={aggregate['evidence_coverage_macro']}  "
        f"unsupported_claim_rate={aggregate['unsupported_claim_rate_macro']}"
    )
    print(
        f"  risk_ranking_tau={aggregate['risk_ranking_kendall_tau']}  "
        f"latency_ms(mean/median/p95)="
        f"{aggregate['latency_ms_mean']}/{aggregate['latency_ms_median']}/"
        f"{aggregate['latency_ms_p95']}"
    )
    print(
        f"  scenarios passed: {aggregate['scenarios_passed']}/{aggregate['scenarios_total']}"
    )
    for result in results:
        marker = "PASS" if result["pass"] else "FAIL"
        if result["kind"] == "comparison":
            print(f"  [{marker}] {result['id']} tau={result['kendall_tau']}")
        else:
            print(
                f"  [{marker}] {result['id']} p={result['precision']} "
                f"r={result['recall']} failed={result['failed_checks']}"
            )
    return report


if __name__ == "__main__":
    main()
