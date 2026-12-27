import html
import json
import os
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
import zipfile

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
EPUB_PATH = os.path.join(ROOT, "epub", "musnad_ahmad_shakir_dar_alhadith.epub")
MD_DIR = os.path.join(ROOT, "markdown", "shakir_dar_alhadith")
JSONL_PATH = os.path.join(ROOT, "jsonl", "shakir_dar_alhadith.jsonl")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TSV_OUT = os.path.join(REPO_DIR, "data", "alignment_maknaz_risalah.tsv")

DIAC_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
TAG_RE = re.compile(r"<[^>]+>")
TOKEN_RE = re.compile(r"[\u0621-\u064A]{2,}")

STOP = frozenset({
    "حدثنا", "اخبرنا", "انبانا", "ثنا", "انا", "عن", "قال", "قالت",
    "بن", "ابو", "ابي", "عبد", "الله", "صلي", "عليه", "وسلم", "رسول",
    "من", "في", "ان", "علي", "الي", "لا", "ما", "هو", "هي", "كان", "كانت",
    "قد", "ثم", "او", "ولا", "لم", "لن", "به", "له", "لها", "فيها", "عنه", "عنها",
    "النبي", "رضي", "تعالي", "انه", "انها", "فقال", "فقلت", "قلت", "سمعت", "يقول"
})

ZAWAID_RE = re.compile(
    r"(?:^|\s)(?:قال\s+عبد\s*الله\s+بن\s+احمد|حدثنا\s+عبد\s*الله\s+(?!حدثني\s+ابي|بن\s+نمير|بن\s+يزيد|بن\s+محمد|بن\s+ادريس|بن\s+وهب|بن\s+بكر|بن\s+عمر|بن\s+مسعود|بن\s+عباس|بن\s+الزبير|بن\s+المبارك|بن\s+مسلمه|بن\s+صالح|بن\s+رجاء|بن\s+داود|بن\s+الحارث|بن\s+جعفر|بن\s+الوليد)|وجدت\s+في\s+كتاب\s+ابي\s+بخط\s+يده|سمعت\s+ابي\s+يقول|قال\s+عبد\s*الله\s*:)"
)

MATN_SPLIT_RE = re.compile(
    r"(رسول\s+الله\s*(?:صلى\s+الله\s+عليه\s+وسلم|-\s*صلى\s+الله\s+عليه\s+وسلم\s*-|-\s*صلي\s+الله\s+عليه\s+وسلم\s*-|ﷺ)\s*(?:يقول|قال)?\s*:?)"
)


def norm_ar(s: str) -> str:
    s = DIAC_RE.sub("", s or "")
    return s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")


def clean_html(fragment: str) -> str:
    s = re.sub(r"<br\s*/?>", "\n", fragment, flags=re.I)
    s = TAG_RE.sub("", s)
    s = html.unescape(s)
    s = s.replace("\xa0", " ")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def tokenize(norm_text: str):
    toks = TOKEN_RE.findall(norm_text or "")
    all_set = frozenset(toks)
    sig_set = frozenset(t for t in toks if t not in STOP)
    return all_set, (sig_set if len(sig_set) >= 3 else all_set)


def score_pair(m_all, m_sig, r_all, r_sig):
    if not m_sig or not r_sig:
        return 0.0
    inter_sig = len(m_sig & r_sig)
    if inter_sig == 0:
        return 0.0
    jacc_sig = inter_sig / (len(m_sig) + len(r_sig) - inter_sig)
    inter_all = len(m_all & r_all)
    jacc_all = inter_all / (len(m_all) + len(r_all) - inter_all)
    cont_sig = inter_sig / min(len(m_sig), len(r_sig))
    return 0.55 * jacc_sig + 0.35 * jacc_all + 0.10 * cont_sig


def split_isnad_matn(full_text: str):
    m = MATN_SPLIT_RE.search(full_text)
    if m and m.start() > 15:
        return full_text[:m.start()].strip(), full_text[m.start():].strip()
    return "", full_text


def main():
    t0 = time.time()
    os.makedirs(MD_DIR, exist_ok=True)
    os.makedirs(os.path.dirname(JSONL_PATH), exist_ok=True)

    vol_pages = {}
    hadiths = {}
    footnotes_by_num = {}
    current_hadith = None
    current_musnad = ""
    last_fn_num = None
    in_musnad = False  # Guard: ignore introduction (vol 1, pages 1..164) for hadith extraction!

    with zipfile.ZipFile(EPUB_PATH, "r") as z:
        opf = [n for n in z.namelist() if n.endswith(".opf")][0]
        base = opf.rsplit("/", 1)[0] + "/" if "/" in opf else ""
        root = ET.fromstring(z.read(opf))
        ns = {"opf": "http://www.idpf.org/2007/opf"}
        manifest = {el.attrib["id"]: el.attrib["href"] for el in root.findall(".//opf:manifest/opf:item", ns)}
        spine = [manifest[el.attrib["idref"]] for el in root.findall(".//opf:spine/opf:itemref", ns)]

        for href in spine:
            if not href.endswith(".xhtml") or href.endswith("info.xhtml"):
                continue
            raw = z.read(base + href).decode("utf-8", errors="ignore")

            m_meta = re.search(r"الجزء:\s*(\d+)\s*¦\s*الصفحة:\s*(\d+)", raw)
            vol = int(m_meta.group(1)) if m_meta else 0
            page = int(m_meta.group(2)) if m_meta else 0

            m_body = re.search(r'<div[^>]*id="book-container"[^>]*>(.*?)</div>', raw, re.S)
            if not m_body:
                continue
            body_html = m_body.group(1)

            fn_html = ""
            m_fn = re.search(r'<span class="footnote-hr"[^>]*>.*?</span>\s*<span class="footnote"[^>]*>(.*)</span>', body_html, re.S)
            if m_fn:
                fn_html = m_fn.group(1)
                main_html = body_html[:m_fn.start()]
            else:
                main_html = body_html

            if vol > 0:
                main_md = clean_html(main_html)
                fn_md = clean_html(fn_html) if fn_html else ""
                block = f"## [ج {vol}، ص {page}]\n\n{main_md}"
                if fn_md:
                    block += "\n\n> **حاشية أحمد شاكر:**\n> " + fn_md.replace("\n", "\n> ")
                vol_pages.setdefault(vol, []).append(block)

            # Activate hadith extraction strictly at Musnad Abi Bakr (vol 1, page 165)
            if not in_musnad:
                if vol == 1 and page >= 165 and "مسند أبي بكر" in main_html:
                    in_musnad = True
                else:
                    continue

            if fn_html:
                fn_text = clean_html(fn_html)
                parts = re.split(r"(?:^|\n)\((\d{1,4})\)\s*", fn_text)
                if parts[0].strip() and last_fn_num is not None:
                    footnotes_by_num.setdefault(last_fn_num, []).append(parts[0].strip())
                for i in range(1, len(parts), 2):
                    fnum = int(parts[i])
                    ftxt = parts[i + 1].strip() if i + 1 < len(parts) else ""
                    if ftxt and fnum <= 9000:
                        footnotes_by_num.setdefault(fnum, []).append(f"[ج {vol}، ص {page}] ({fnum}) {ftxt}")
                        last_fn_num = fnum

            titles = re.findall(r'<span class="title"[^>]*>(.*?)</span>', main_html, re.S)
            tokens = re.split(r'<span class="red"[^>]*>\s*(\d{1,5})\s*-\s*</span>', main_html)
            prefix = clean_html(tokens[0])
            if titles and len(tokens) == 1:
                current_musnad = clean_html(titles[-1])
            if prefix and current_hadith is not None:
                if not (titles and prefix.strip() in (clean_html(titles[0]), f"({clean_html(titles[0])})")):
                    hadiths[current_hadith]["chunks"].append(prefix)

            for i in range(1, len(tokens), 2):
                hnum = int(tokens[i])
                htxt_html = tokens[i + 1]
                prev_html = tokens[i - 1]
                prev_titles = re.findall(r'<span class="title"[^>]*>(.*?)</span>', prev_html, re.S)
                if prev_titles:
                    current_musnad = clean_html(prev_titles[-1])
                htxt = clean_html(htxt_html)

                # Monotonic guard: reject typo red numbers (>9000 or wild jump)
                valid_num = (1 <= hnum <= 9000) and (
                    current_hadith is None or (current_hadith - 20 <= hnum <= current_hadith + 60)
                )
                if not valid_num:
                    if current_hadith is not None and htxt:
                        hadiths[current_hadith]["chunks"].append(f"{hnum} - {htxt}")
                    continue

                if hnum not in hadiths:
                    hadiths[hnum] = {
                        "hadith_num": hnum,
                        "vol": vol,
                        "page": page,
                        "musnad": current_musnad,
                        "chunks": [htxt] if htxt else [],
                    }
                else:
                    if htxt:
                        hadiths[hnum]["chunks"].append(htxt)
                current_hadith = hnum

    html_leaks = 0
    for vol in sorted(vol_pages.keys()):
        md_path = os.path.join(MD_DIR, f"vol_{vol:02d}.md")
        content = f"# مسند الإمام أحمد — تحقيق أحمد محمد شاكر (ط. دار الحديث) — الجزء {vol}\n\n" + "\n\n".join(vol_pages[vol])
        if re.search(r"<(?:span|div|br|p|a|hr)\b", content, re.I):
            html_leaks += 1
        with open(md_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(content)
    print(f"Wrote {len(vol_pages)} Markdown volumes | html_leaks={html_leaks}")

    records = []
    for hnum in sorted(hadiths.keys()):
        h = hadiths[hnum]
        full_text = re.sub(r"\s+", " ", " ".join(h["chunks"])).strip()
        if not full_text:
            continue
        isnad, matn = split_isnad_matn(full_text)
        nt = norm_ar(full_text)
        is_zaw = 1 if ZAWAID_RE.search(nt[:180]) else 0
        fn = "\n".join(footnotes_by_num.get(hnum, []))
        records.append({
            "edition": "shakir_dar_alhadith",
            "hadith_num": hnum,
            "is_zawaid": is_zaw,
            "vol": h["vol"],
            "page": h["page"],
            "musnad": h["musnad"],
            "isnad": isnad,
            "matn": matn,
            "full_text": full_text,
            "norm_text": nt,
            "footnotes": fn,
            "cross_refs": "",
            "split_confidence": "high" if isnad else "unsplit",
        })

    with open(JSONL_PATH, "w", encoding="utf-8", newline="\n") as f:
        for r in records:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"Wrote JSONL: records={len(records)} (min={records[0]['hadith_num']}, max={records[-1]['hadith_num']})")

    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.execute("DELETE FROM hadiths WHERE edition='shakir_dar_alhadith'")
    cur.executemany(
        """INSERT INTO hadiths (edition, hadith_num, is_zawaid, vol, page, musnad, isnad, matn, full_text, norm_text, footnotes, cross_refs, split_confidence)
           VALUES (:edition, :hadith_num, :is_zawaid, :vol, :page, :musnad, :isnad, :matn, :full_text, :norm_text, :footnotes, :cross_refs, :split_confidence)""",
        records,
    )
    cur.execute("INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild')")
    cur.execute("UPDATE alignment SET shakir_num = NULL, shakir_score = NULL")
    con.commit()
    print(f"SQLite + FTS rebuilt in {time.time()-t0:.1f}s")

    maknaz = []
    for row in cur.execute(
        "SELECT hadith_num, is_zawaid, norm_text FROM hadiths WHERE edition='maknaz_minhaj' AND hadith_num <= 9150 ORDER BY hadith_num"
    ):
        a, s = tokenize(row[2])
        maknaz.append((row[0], row[1], a, s))

    shakir_toks = []
    for r in records:
        a, s = tokenize(r["norm_text"])
        shakir_toks.append((r["hadith_num"], r["is_zawaid"], a, s))

    n_s = len(shakir_toks)
    est_s = 0
    updates = []
    high_cnt = 0
    med_cnt = 0
    shakir_zaw_inherit = []

    for m_num, m_zaw, m_all, m_sig in maknaz:
        lo = max(0, est_s - 35)
        hi = min(n_s, est_s + 75)
        best_adj = -1.0
        best_s_idx = -1
        for s_idx in range(lo, hi):
            st = shakir_toks[s_idx]
            sc = score_pair(m_all, m_sig, st[2], st[3])
            adj = sc - 0.002 * abs(s_idx - est_s)
            if adj > best_adj:
                best_adj = adj
                best_s_idx = s_idx
        raw_sc = score_pair(m_all, m_sig, shakir_toks[best_s_idx][2], shakir_toks[best_s_idx][3]) if best_s_idx >= 0 else 0.0
        if raw_sc < 0.35:
            lo2 = max(0, est_s - 200)
            hi2 = min(n_s, est_s + 200)
            for s_idx in range(lo2, hi2):
                if lo <= s_idx < hi:
                    continue
                st = shakir_toks[s_idx]
                sc = score_pair(m_all, m_sig, st[2], st[3])
                if sc > raw_sc:
                    raw_sc = sc
                    best_s_idx = s_idx
        if best_s_idx >= 0 and raw_sc >= 0.35:
            s_num = shakir_toks[best_s_idx][0]
            updates.append((s_num, round(raw_sc, 4), m_num))
            if m_zaw == 1 and raw_sc >= 0.35:
                shakir_zaw_inherit.append((s_num,))
            if raw_sc >= 0.50:
                high_cnt += 1
                est_s = best_s_idx + 1
            else:
                med_cnt += 1
                if abs(best_s_idx - est_s) <= 25:
                    est_s = best_s_idx + 1

    cur.executemany("UPDATE alignment SET shakir_num = ?, shakir_score = ? WHERE maknaz_num = ?", updates)
    cur.executemany("UPDATE hadiths SET is_zawaid = 1 WHERE edition='shakir_dar_alhadith' AND hadith_num = ?", shakir_zaw_inherit)
    con.commit()

    with open(TSV_OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("maknaz_num\trisalah_num\tscore\tinherited_zawaid\tshakir_num\tshakir_score\n")
        for row in cur.execute("SELECT maknaz_num, risalah_num, score, inherited_zawaid, shakir_num, shakir_score FROM alignment ORDER BY maknaz_num"):
            sn = "" if row[4] is None else str(row[4])
            ss = "" if row[5] is None else f"{row[5]:.4f}"
            f.write(f"{row[0]}\t{row[1]}\t{row[2]:.4f}\t{row[3]}\t{sn}\t{ss}\n")

    print(f"Done in {time.time()-t0:.1f}s | Shakir matched={len(updates)} (high={high_cnt}, med={med_cnt}) | zawaid_inherited={len(shakir_zaw_inherit)}")
    print("Spot check 3-way alignment (Maknaz 1, 17, 30, 31, 54):")
    for m_num in (1, 17, 30, 31, 54):
        print(" ", cur.execute("SELECT maknaz_num, risalah_num, score, shakir_num, shakir_score FROM alignment WHERE maknaz_num=?", (m_num,)).fetchone())
    con.close()


if __name__ == "__main__":
    main()
