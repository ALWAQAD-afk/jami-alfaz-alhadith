#!/usr/bin/env python3
"""Verify a synthesized hadith Markdown file against the 3-edition SQLite database.

Checks:
1. Zawaid Guard: None of the declared routes (or their aligned counterparts) are Zawaid of Abdullah ibn Ahmad.
2. Methodology Guard:
   - No 'وفي رواية' / 'وفي طريق' inside the synthesized matn block.
   - No Eastern Arabic numerals (٠-٩) inside route citations.
   - Balanced square brackets [] and parentheses ().
3. Exact Citation Guard:
   - Every [addition num1, num2] and (variant num1, num2) cites only declared routes.
   - Every cited phrase matches verbatim (after Arabic orthographic normalization) inside its route
     in Maknaz (Priority 1), with automatic fallback check against aligned Risalah (Priority 2) & Shakir (Priority 3).
4. Base-Text Grounding Guard:
   - Every word of the base matn (after removing insertions/variants) exists in the primary base route.
"""

from __future__ import annotations

import argparse
import os
import re
import sqlite3
import sys
from pathlib import Path

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")

EASTERN_DIGITS_RE = re.compile(r"[٠-٩]")
DIACRITICS_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")
PUNCT_RE = re.compile(r"[\"'«»﴿﴾,،؛:.!؟\-–—()\[\]{}ﷺ﵁﷿]+")
SPACE_RE = re.compile(r"\s+")


def normalize_arabic(text: str) -> str:
    text = DIACRITICS_RE.sub("", text or "")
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


def extract_block(md_text: str) -> str:
    m = re.search(
        r"<!--\s*SYNTHESIZED_MATN_START\s*-->(.*?)<!--\s*SYNTHESIZED_MATN_END\s*-->",
        md_text,
        flags=re.DOTALL,
    )
    if not m:
        raise ValueError("Missing <!-- SYNTHESIZED_MATN_START --> / <!-- SYNTHESIZED_MATN_END --> markers.")
    return m.group(1).strip()


def extract_declared_routes(md_text: str, cli_routes: str | None) -> list[int]:
    if cli_routes:
        return [int(x) for x in re.findall(r"\d+", cli_routes)]
    m = re.search(r"<!--\s*ROUTES\s*:\s*([0-9,\s]+)\s*-->", md_text)
    if m:
        return [int(x) for x in re.findall(r"\d+", m.group(1))]
    raise ValueError("No routes provided. Pass --routes 1,17,... or add <!-- ROUTES: 1,17,... --> to the file.")


def parse_citations(block: str) -> list[tuple[str, str, list[int]]]:
    results: list[tuple[str, str, list[int]]] = []

    # 1. Bracketed harmonious additions: [text num1، num2]
    for m in re.finditer(r"\[([^\]]+)\]", block):
        inner = m.group(1).strip()
        if ":" in inner:
            # Skip Quranic surah references like [المائدة: 105]
            continue
        num_match = re.search(r"([0-9]+(?:[،,\s]+[0-9]+)*)\s*$", inner)
        if not num_match:
            continue
        nums = [int(x) for x in re.findall(r"\d+", num_match.group(1))]
        phrase = inner[: num_match.start()].strip()
        results.append(("addition", phrase, nums))

    # 2. Parenthetical variants (new methodology: NO 'وفي رواية:'): (text num1، num2)
    for m in re.finditer(r"\(([^)]+)\)", block):
        inner = m.group(1).strip()
        num_match = re.search(r"([0-9]+(?:[،,\s]+[0-9]+)*)\s*$", inner)
        if not num_match:
            continue
        nums = [int(x) for x in re.findall(r"\d+", num_match.group(1))]
        phrase = inner[: num_match.start()].strip()
        results.append(("variant", phrase, nums))

    return results


def load_route_bundle(cur, maknaz_num: int):
    m_row = cur.execute(
        "SELECT hadith_num, is_zawaid, full_text FROM hadiths WHERE edition='maknaz_minhaj' AND hadith_num=?",
        (maknaz_num,),
    ).fetchone()
    if not m_row:
        return None
    al = cur.execute(
        "SELECT risalah_num, score, shakir_num, shakir_score FROM alignment WHERE maknaz_num=?",
        (maknaz_num,),
    ).fetchone()
    r_row = None
    s_row = None
    if al and al["risalah_num"] is not None:
        r_row = cur.execute(
            "SELECT hadith_num, is_zawaid, full_text FROM hadiths WHERE edition='risalah_arnaut' AND hadith_num=? ORDER BY length(full_text) DESC LIMIT 1",
            (al["risalah_num"],),
        ).fetchone()
    if al and al["shakir_num"] is not None:
        s_row = cur.execute(
            "SELECT hadith_num, is_zawaid, full_text FROM hadiths WHERE edition='shakir_dar_alhadith' AND hadith_num=? ORDER BY length(full_text) DESC LIMIT 1",
            (al["shakir_num"],),
        ).fetchone()
    return {
        "maknaz": m_row,
        "risalah": r_row,
        "shakir": s_row,
        "norm_maknaz": normalize_arabic(m_row["full_text"]),
        "norm_risalah": normalize_arabic(r_row["full_text"]) if r_row else "",
        "norm_shakir": normalize_arabic(s_row["full_text"]) if s_row else "",
    }


def verify(md_path: Path, cli_routes: str | None) -> int:
    md_text = md_path.read_text(encoding="utf-8")
    routes = extract_declared_routes(md_text, cli_routes)
    block = extract_block(md_text)

    errors = 0
    warnings = 0

    # Check 1: Methodology & formatting guards
    if re.search(r"وفي\s+(?:رواية|طريق)", block):
        print("FAIL [methodology]: Found forbidden 'وفي رواية/طريق' inside synthesized matn.")
        errors += 1
    if EASTERN_DIGITS_RE.search(block):
        print("FAIL [methodology]: Found Eastern Arabic digits (٠-٩) inside synthesized matn; use Western digits (0-9).")
        errors += 1
    if block.count("[") != block.count("]") or block.count("(") != block.count(")"):
        print("FAIL [syntax]: Unbalanced brackets [] or parentheses () in synthesized matn.")
        errors += 1

    # Load all declared routes from 3-edition SQLite DB
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    bundles = {}
    for num in routes:
        b = load_route_bundle(cur, num)
        if not b:
            print(f"FAIL [db]: Maknaz route #{num} not found in database.")
            errors += 1
            continue
        bundles[num] = b
        # Zawaid Guard across all 3 editions
        if b["maknaz"]["is_zawaid"] or (b["risalah"] and b["risalah"]["is_zawaid"]) or (b["shakir"] and b["shakir"]["is_zawaid"]):
            print(f"FAIL [zawaid]: Route #{num} is flagged as Zawaid of Abdullah ibn Ahmad and must be excluded!")
            errors += 1
        else:
            r_id = b["risalah"]["hadith_num"] if b["risalah"] else "-"
            s_id = b["shakir"]["hadith_num"] if b["shakir"] else "-"
            print(f"PASS [route]: Maknaz #{num} <-> Risalah #{r_id} <-> Shakir #{s_id} (active, non-zawaid)")

    # Check 2: Exact citation grounding
    citations = parse_citations(block)
    if not citations:
        print("WARN [citations]: No bracketed additions or parenthetical variants found.")
        warnings += 1

    for kind, phrase, nums in citations:
        norm_phrase = normalize_arabic(phrase)
        for n in nums:
            if n not in bundles:
                print(f"FAIL [{kind}] '{phrase}': cites route #{n} not in declared routes {routes}.")
                errors += 1
                continue
            b = bundles[n]
            if norm_phrase in b["norm_maknaz"]:
                print(f"PASS [{kind}] '{phrase}' -> exact match in Maknaz #{n}")
            elif norm_phrase in b["norm_risalah"]:
                print(f"WARN [{kind}] '{phrase}' -> matched in Risalah #{b['risalah']['hadith_num']} (differs in Maknaz #{n})")
                warnings += 1
            elif norm_phrase in b["norm_shakir"]:
                print(f"WARN [{kind}] '{phrase}' -> matched in Shakir #{b['shakir']['hadith_num']} (differs in Maknaz #{n})")
                warnings += 1
            else:
                print(f"FAIL [{kind}] '{phrase}' -> NOT FOUND in route #{n} across any of the 3 editions!")
                print(f"  Normalized phrase: {norm_phrase}")
                errors += 1

    # Check 3: Base-text word grounding against base route (first declared route)
    base_num = routes[0]
    if base_num in bundles:
        base_only = re.sub(r"\[[^\]]+\]", " ", block)
        base_only = re.sub(r"\([^)]+\)", " ", base_only)
        base_words = [w for w in normalize_arabic(base_only).split() if len(w) >= 2]
        src_words = set(bundles[base_num]["norm_maknaz"].split())
        # Allow minor liturgical expansions like صلى الله عليه وسلم / رضي الله عنه
        exempt = {"صلي", "الله", "عليه", "وسلم", "رضي", "عنه", "عز", "وجل"}
        missing = [w for w in base_words if w not in src_words and w not in exempt]
        if missing:
            print(f"FAIL [base-text]: Unverified word(s) in base matn not in Maknaz #{base_num}: {missing}")
            errors += 1
        else:
            print(f"PASS [base-text]: All {len(base_words)} base-matn words verified in Maknaz #{base_num}")

    con.close()
    print(f"\nSummary: errors={errors}, warnings={warnings}, routes={len(routes)}, citations={len(citations)}")
    return 1 if errors else 0


def main():
    p = argparse.ArgumentParser(description="Verify synthesized hadith against 3-edition SQLite database.")
    p.add_argument("hadith_md", type=Path, help="Path to synthesized hadith Markdown file")
    p.add_argument("--routes", default=None, help="Comma-separated Maknaz route numbers (e.g. 1,17,30,31,54)")
    args = p.parse_args()
    sys.exit(verify(args.hadith_md, args.routes))


if __name__ == "__main__":
    main()
