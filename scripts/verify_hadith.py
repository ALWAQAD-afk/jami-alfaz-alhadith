#!/usr/bin/env python3
"""Verify synthesized hadith matn against raw Shamela source JSON.

Checks:
1. Every cited hadith number exists in sources JSON.
2. Every cited hadith has status == 'accepted'.
3. Every bracketed insertion [... <nums>] and parenthetical variant
   (وفي روايةٍ: ... <nums>) / (وفي طريقٍ: ... <nums>) matches verbatim
   (after Arabic orthographic normalization) inside its cited source(s).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
PUNCT_RE = re.compile(r"[\"'«»﴿﴾،؛:.!؟\-–—()\[\]]+")
SPACE_RE = re.compile(r"\s+")


def normalize_arabic(text: str) -> str:
    text = text.translate(ARABIC_DIGITS)
    text = DIACRITICS_RE.sub("", text)
    text = (
        text.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ٱ", "ا")
        .replace("ى", "ي")
        .replace("ة", "ه")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    text = PUNCT_RE.sub(" ", text)
    return SPACE_RE.sub(" ", text).strip()


def extract_synthesized_block(md_text: str) -> str:
    m = re.search(
        r"<!--\s*SYNTHESIZED_MATN_START\s*-->(.*?)<!--\s*SYNTHESIZED_MATN_END\s*-->",
        md_text,
        flags=re.DOTALL,
    )
    if not m:
        raise ValueError("Missing SYNTHESIZED_MATN_START / SYNTHESIZED_MATN_END markers.")
    return m.group(1).strip()


def parse_citations(block: str) -> list[tuple[str, str, list[int]]]:
    """Return list of (kind, phrase, [hadith_numbers])."""
    results: list[tuple[str, str, list[int]]] = []

    # 1. Bracketed insertions: [text num1، num2]
    # Skip Quranic surah refs like [المائدة: ١٠٥]
    for m in re.finditer(r"\[([^\]]+)\]", block):
        inner = m.group(1).strip()
        if ":" in inner:
            continue
        num_match = re.search(r"([٠-٩0-9]+(?:[،,\s]+[٠-٩0-9]+)*)\s*$", inner)
        if not num_match:
            continue
        nums = [int(x) for x in re.findall(r"\d+", num_match.group(1).translate(ARABIC_DIGITS))]
        phrase = inner[: num_match.start()].strip()
        results.append(("bracket", phrase, nums))

    # 2. Parenthetical variants: (وفي روايةٍ: text num1، num2)
    for m in re.finditer(r"\((وفي\s+(?:روايةٍ?|طريقٍ?(?:\s+\S+)?)\s*:\s*[^)]+)\)", block):
        inner = m.group(1).strip()
        prefix_split = re.split(r":", inner, maxsplit=1)
        if len(prefix_split) != 2:
            continue
        body = prefix_split[1].strip()
        num_match = re.search(r"([٠-٩0-9]+(?:[،,\s]+[٠-٩0-9]+)*)\s*$", body)
        if not num_match:
            raise ValueError(f"Variant missing hadith number citation: ({inner})")
        nums = [int(x) for x in re.findall(r"\d+", num_match.group(1).translate(ARABIC_DIGITS))]
        phrase = body[: num_match.start()].strip()
        results.append(("variant", phrase, nums))

    return results


def verify(sources_path: Path, hadith_md_path: Path) -> int:
    sources_data = json.loads(sources_path.read_text(encoding="utf-8"))
    routes = {r["hadith_number"]: r for r in sources_data["routes"]}

    md_text = hadith_md_path.read_text(encoding="utf-8")
    block = extract_synthesized_block(md_text)
    citations = parse_citations(block)

    if not citations:
        print("ERROR: No citations found in synthesized matn block.", file=sys.stderr)
        return 1

    errors = 0
    for kind, phrase, nums in citations:
        norm_phrase = normalize_arabic(phrase)
        for n in nums:
            if n not in routes:
                print(f"FAIL [{kind}] '{phrase}': hadith #{n} not found in sources JSON.")
                errors += 1
                continue
            route = routes[n]
            if route["status"] != "accepted":
                print(f"FAIL [{kind}] '{phrase}': hadith #{n} has status '{route['status']}' (not accepted).")
                errors += 1
                continue
            norm_source = normalize_arabic(route["matn"])
            if norm_phrase not in norm_source:
                print(f"FAIL [{kind}] '{phrase}' not matched in hadith #{n}.")
                print(f"  Normalized phrase: {norm_phrase}")
                print(f"  Normalized source: {norm_source}")
                errors += 1
            else:
                print(f"PASS [{kind}] '{phrase}' -> verified in hadith #{n} ({route['grading']})")

    if errors:
        print(f"\nVerification FAILED with {errors} error(s).", file=sys.stderr)
        return 1

    print(f"\nVerification PASSED: {len(citations)} citation group(s) checked against {len(routes)} source route(s).")
    return 0


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print("Usage: verify_hadith.py <sources.json> <hadith.md>", file=sys.stderr)
        sys.exit(2)
    sys.exit(verify(Path(sys.argv[1]), Path(sys.argv[2])))
