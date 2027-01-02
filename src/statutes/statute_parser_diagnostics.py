from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INPUT_PATH = PROJECT_ROOT / "data" / "processed" / "statute_provisions.jsonl"

EXPECTED_NUMERIC_RANGES = {
    "IT_ACT_2000": 94,
    "BNS_2023": 358,
    "BNSS_2023": 531,
    "BSA_2023": 170,
}

TOP_LEVEL_TYPE = {
    "CONST_INDIA_1950": "ARTICLE",
    "IPC_1860": "SECTION",
    "EVIDENCE_ACT_1872": "SECTION",
    "CRPC_1973": "SECTION",
    "IT_ACT_2000": "SECTION",
    "BNS_2023": "SECTION",
    "BNSS_2023": "SECTION",
    "BSA_2023": "SECTION",
}


def load_rows() -> list[dict]:
    rows = []
    with INPUT_PATH.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def numeric_base(value: str) -> int | None:
    value = str(value or "").strip().upper()
    digits = ""
    for char in value:
        if char.isdigit():
            digits += char
        else:
            break
    return int(digits) if digits else None


def main() -> None:
    rows = load_rows()

    by_statute = defaultdict(list)
    for row in rows:
        by_statute[row["statute_id"]].append(row)

    print()
    print("Statute Parser Diagnostics")
    print("=" * 78)

    for statute_id, top_type in TOP_LEVEL_TYPE.items():
        statute_rows = by_statute.get(statute_id, [])
        top_rows = [
            row for row in statute_rows
            if row.get("provision_type") == top_type
        ]

        numbers = [str(row.get("number", "")).upper() for row in top_rows]
        bases = [numeric_base(n) for n in numbers]
        bases = [n for n in bases if n is not None]

        print()
        print(statute_id)
        print("-" * 78)
        print(f"Top-level type: {top_type}")
        print(f"Top-level count: {len(top_rows)}")
        print(f"First 15 numbers: {numbers[:15]}")
        print(f"Last 15 numbers: {numbers[-15:]}")
        print(f"Duplicate parsed numbers: "
              f"{[k for k, v in Counter(numbers).items() if v > 1][:20]}")

        expected_max = EXPECTED_NUMERIC_RANGES.get(statute_id)
        if expected_max:
            present = set(bases)
            missing = [n for n in range(1, expected_max + 1) if n not in present]
            out_of_range = sorted(n for n in present if n > expected_max)

            print(f"Expected numeric base range: 1..{expected_max}")
            print(f"Missing numeric bases ({len(missing)}): {missing}")
            print(f"Out-of-range numeric bases ({len(out_of_range)}): {out_of_range}")

            suffix_sections = [
                n for n in numbers
                if any(char.isalpha() for char in n)
            ]
            print(f"Alphanumeric provisions ({len(suffix_sections)}): "
                  f"{suffix_sections[:80]}")

    print()
    print("=" * 78)


if __name__ == "__main__":
    main()
