from __future__ import annotations

import json
import re
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
INPUT_PATH = PROJECT_ROOT / "data" / "processed" / "statute_documents.jsonl"

TARGETS = {
    "CONST_INDIA_1950": ["1.", "2.", "3.", "395.", "1975."],
    "IPC_1860": ["505."],
    "EVIDENCE_ACT_1872": ["161.", "1161."],
    "CRPC_1973": ["484."],
    "IT_ACT_2000": ["36.", "37.", "43.", "66.", "79.", "94."],
    "BNS_2023": [
        "104.", "168.", "192.", "287.",
        "289.", "299.", "301.", "331.",
    ],
    "BNSS_2023": [
        "117.", "141.", "300.", "337.", "382.",
        "532.", "533.", "2023.",
    ],
}


def load_documents() -> dict[str, dict]:
    docs: dict[str, dict] = {}

    with INPUT_PATH.open("r", encoding="utf-8") as file:
        for line in file:
            line = line.strip()
            if not line:
                continue

            row = json.loads(line)
            docs[row["statute_id"]] = row

    return docs


def normalized_lines(text: str) -> list[str]:
    return text.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def target_regex(target: str) -> re.Pattern[str]:
    number = re.escape(target[:-1])

    # Require a real numeric token boundary so "104." does not match "2104."
    return re.compile(
        rf"(?<!\d){number}\.(?!\d)",
        re.IGNORECASE,
    )


def print_occurrences(
    statute_id: str,
    lines: list[str],
    target: str,
    max_occurrences: int = 8,
) -> None:
    pattern = target_regex(target)

    matches: list[int] = []

    for i, line in enumerate(lines):
        if pattern.search(line):
            matches.append(i)

    print()
    print(f"TARGET {target} | occurrences={len(matches)}")

    if not matches:
        print("  NO MATCHES IN RAW TEXT")
        return

    for occurrence_no, idx in enumerate(matches[:max_occurrences], start=1):
        print(f"  occurrence {occurrence_no} | raw line index={idx + 1}")

        start = max(0, idx - 2)
        end = min(len(lines), idx + 3)

        for j in range(start, end):
            marker = ">>" if j == idx else "  "
            print(
                f"  {marker} {j + 1:05d}: {repr(lines[j])}"
            )

        print()


def main() -> None:
    docs = load_documents()

    print()
    print("Raw Statute PDF-Text Format Diagnostics")
    print("=" * 88)

    for statute_id, targets in TARGETS.items():
        print()
        print("#" * 88)
        print(statute_id)
        print("#" * 88)

        doc = docs.get(statute_id)

        if doc is None:
            print("MISSING STATUTE DOCUMENT")
            continue

        text = str(doc.get("text", ""))
        lines = normalized_lines(text)

        print(f"characters={len(text)}")
        print(f"raw_lines={len(lines)}")

        for target in targets:
            print_occurrences(
                statute_id,
                lines,
                target,
            )

    print()
    print("=" * 88)


if __name__ == "__main__":
    main()
