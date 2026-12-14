#!/usr/bin/env python3
"""Recall@3 benchmark for hybrid search."""

import sys

sys.path.insert(0, "/app")

from app.rag import hybrid_search


TEST_CASES = [
    # 5 exact code/term queries
    ("SOP-202", "SOP-202"),
    ("SOP-303", "SOP-303"),
    ("SOP-101", "SOP-101"),
    ("SOP-107", "SOP-107"),
    ("SOP-202 excursion classification", "SOP-202"),
    # 5 natural language symptom queries
    ("freezer unit temperature rose above 8 degrees", "SOP-202"),
    ("vendor security assessment SOC2", "SOP-303"),
    ("deviation management escalation timeline", "SOP-101"),
    ("data integrity audit trail missing", "SOP-107"),
    ("equipment calibration drift two sigma", "SOP-104"),
]


def main():
    passed = 0
    total = len(TEST_CASES)

    print(f"Running Recall@3 benchmark ({total} queries)...\n")

    for query, expected_sop in TEST_CASES:
        results = hybrid_search(query, top_k=3)
        found_sops = [result["sop_id"] for result in results]

        if expected_sop in found_sops:
            status = "PASS"
            passed += 1
        else:
            status = "FAIL"

        print(f"[{status}] Query: '{query}'")
        print(f"       Expected: {expected_sop} | Top-3: {found_sops}")
        if status == "FAIL":
            for index, result in enumerate(results, 1):
                print(
                    f"       {index}. {result['chunk_id']} "
                    f"| score={result['rrf_score']:.4f}"
                )
        print()

    recall = (passed / total) * 100
    print(f"=== Recall@3: {passed}/{total} = {recall:.1f}% ===")

    if recall < 100:
        sys.exit(1)


if __name__ == "__main__":
    main()
