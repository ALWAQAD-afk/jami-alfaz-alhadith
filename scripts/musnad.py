import argparse
import os
import re
import sqlite3

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")
DIAC_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")
EDITIONS = ["maknaz_minhaj", "risalah_arnaut", "shakir_dar_alhadith", "all"]


def norm_ar(s: str) -> str:
    s = DIAC_RE.sub("", s)
    return s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")


def has_alignment_table(cur) -> bool:
    row = cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alignment'").fetchone()
    return row is not None


def fetch_aligned_counterparts(cur, maknaz_num: int):
    al = cur.execute(
        "SELECT risalah_num, score, method, inherited_zawaid, shakir_num, shakir_score FROM alignment WHERE maknaz_num = ?",
        (maknaz_num,),
    ).fetchone()
    if not al:
        return None, None, None
    r_row = cur.execute(
        "SELECT * FROM hadiths WHERE edition='risalah_arnaut' AND hadith_num = ? ORDER BY length(full_text) DESC LIMIT 1",
        (al["risalah_num"],),
    ).fetchone()
    s_row = None
    if al["shakir_num"] is not None:
        s_row = cur.execute(
            "SELECT * FROM hadiths WHERE edition='shakir_dar_alhadith' AND hadith_num = ? ORDER BY length(full_text) DESC LIMIT 1",
            (al["shakir_num"],),
        ).fetchone()
    return al, r_row, s_row


def print_hadith(row, full_footnotes: bool = False):
    loc = f"ج{row['vol']} ص{row['page']}" if row["vol"] else "ترقيم المكنز"
    print(f"=== [{row['edition']}] #{row['hadith_num']} ({loc} | zawaid={row['is_zawaid']}) ===")
    if row["musnad"]:
        print(f"المسند: {row['musnad']}")
    if row["isnad"]:
        print(f"الإسناد: {row['isnad']}")
    if row["matn"]:
        print(f"المتن: {row['matn']}")
    else:
        print(f"النص: {row['full_text']}")
    if row["footnotes"]:
        fn = row["footnotes"] if full_footnotes else row["footnotes"][:500]
        print(f"الحاشية: {fn}")


def main():
    p = argparse.ArgumentParser(description="Musnad Ahmad Local CLI (3 editions aligned; excludes Zawaid by default)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats")

    p_get = sub.add_parser("get")
    p_get.add_argument("num", type=int)
    p_get.add_argument("--edition", default="maknaz_minhaj", choices=EDITIONS)
    p_get.add_argument("--include-zawaid", action="store_true")
    p_get.add_argument("--full-footnotes", action="store_true")

    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("maknaz_num", type=int)
    p_cmp.add_argument("--include-zawaid", action="store_true")
    p_cmp.add_argument("--full-footnotes", action="store_true")

    p_s = sub.add_parser("search")
    p_s.add_argument("query")
    p_s.add_argument("--edition", default="maknaz_minhaj", choices=EDITIONS)
    p_s.add_argument("--limit", type=int, default=15)
    p_s.add_argument("--include-zawaid", action="store_true")

    args = p.parse_args()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()
    aligned = has_alignment_table(cur)

    if args.cmd == "stats":
        for row in cur.execute(
            "SELECT edition, COUNT(*) total, SUM(is_zawaid) zawaid, COUNT(*)-SUM(is_zawaid) active FROM hadiths GROUP BY edition"
        ):
            print(dict(row))
        if aligned:
            al_stat = cur.execute(
                """SELECT COUNT(*) risalah_matched,
                          SUM(CASE WHEN score>=0.5 THEN 1 ELSE 0 END) risalah_high,
                          SUM(inherited_zawaid) inherited_zawaid,
                          SUM(CASE WHEN shakir_num IS NOT NULL THEN 1 ELSE 0 END) shakir_matched,
                          SUM(CASE WHEN shakir_score>=0.5 THEN 1 ELSE 0 END) shakir_high
                   FROM alignment"""
            ).fetchone()
            print({"alignment": dict(al_stat)})

    elif args.cmd == "get":
        sql = "SELECT * FROM hadiths WHERE hadith_num = ?"
        params = [args.num]
        if args.edition != "all":
            sql += " AND edition = ?"
            params.append(args.edition)
        if not args.include_zawaid:
            sql += " AND is_zawaid = 0"
        rows = cur.execute(sql, params).fetchall()
        if not rows:
            print("لم يُعثر على حديث مطابق (قد يكون من زوائد عبد الله؛ استخدم --include-zawaid للتحقق).")
        for row in rows:
            print_hadith(row, full_footnotes=args.full_footnotes)
            if aligned and row["edition"] == "maknaz_minhaj":
                al, r_row, s_row = fetch_aligned_counterparts(cur, row["hadith_num"])
                if al and r_row:
                    print(f"--- [2. الرسالة: #{al['risalah_num']} | ج{r_row['vol']} ص{r_row['page']} | تطابق={al['score']:.2f}] ---")
                    if r_row["footnotes"]:
                        fn = r_row["footnotes"] if args.full_footnotes else r_row["footnotes"][:400]
                        print(f"حاشية الأرنؤوط: {fn}")
                if al and s_row:
                    print(f"--- [3. أحمد شاكر: #{al['shakir_num']} | ج{s_row['vol']} ص{s_row['page']} | تطابق={al['shakir_score']:.2f}] ---")
                    if s_row["footnotes"]:
                        fn = s_row["footnotes"] if args.full_footnotes else s_row["footnotes"][:400]
                        print(f"حاشية أحمد شاكر: {fn}")

    elif args.cmd == "compare":
        sql = "SELECT * FROM hadiths WHERE edition='maknaz_minhaj' AND hadith_num = ?"
        if not args.include_zawaid:
            sql += " AND is_zawaid = 0"
        m_row = cur.execute(sql, (args.maknaz_num,)).fetchone()
        if not m_row:
            print("لم يُعثر على الحديث في المكنز (قد يكون من زوائد عبد الله؛ استخدم --include-zawaid للتحقق).")
        else:
            print_hadith(m_row, full_footnotes=args.full_footnotes)
            if aligned:
                al, r_row, s_row = fetch_aligned_counterparts(cur, args.maknaz_num)
                if al and r_row:
                    print(f"\n[2. مقابل الرسالة | تطابق={al['score']:.4f} | زوائد موروثة={al['inherited_zawaid']}]")
                    print_hadith(r_row, full_footnotes=args.full_footnotes)
                if al and s_row:
                    print(f"\n[3. مقابل أحمد شاكر (دار الحديث) | تطابق={al['shakir_score']:.4f}]")
                    print_hadith(s_row, full_footnotes=args.full_footnotes)
                elif al:
                    print("\n[3. أحمد شاكر: خارج نطاق الأجزاء الثمانية الأولى]")

    elif args.cmd == "search":
        nq = norm_ar(args.query)
        if aligned and args.edition == "maknaz_minhaj":
            sql = """SELECT h.edition, h.hadith_num, h.vol, h.page, h.musnad, h.is_zawaid,
                            a.risalah_num, a.shakir_num, substr(h.full_text,1,140) snippet
                     FROM hadiths_fts f
                     JOIN hadiths h ON h.id = f.rowid
                     LEFT JOIN alignment a ON a.maknaz_num = h.hadith_num
                     WHERE hadiths_fts MATCH ? AND h.edition = 'maknaz_minhaj'"""
            params = [nq]
            if not args.include_zawaid:
                sql += " AND h.is_zawaid = 0"
            sql += " LIMIT ?"
            params.append(args.limit)
            for row in cur.execute(sql, params):
                r_tag = f" | الرسالة #{row['risalah_num']}" if row["risalah_num"] else ""
                s_tag = f" | شاكر #{row['shakir_num']}" if row["shakir_num"] else ""
                print(f"[المكنز #{row['hadith_num']}{r_tag}{s_tag}] {row['musnad']} | {row['snippet']}...")
        else:
            sql = """SELECT h.edition, h.hadith_num, h.vol, h.page, h.musnad, h.is_zawaid, substr(h.full_text,1,160) snippet
                     FROM hadiths_fts f JOIN hadiths h ON h.id = f.rowid
                     WHERE hadiths_fts MATCH ?"""
            params = [nq]
            if args.edition != "all":
                sql += " AND h.edition = ?"
                params.append(args.edition)
            if not args.include_zawaid:
                sql += " AND h.is_zawaid = 0"
            sql += " LIMIT ?"
            params.append(args.limit)
            for row in cur.execute(sql, params):
                print(f"[{row['edition']}] #{row['hadith_num']} (ج{row['vol']} ص{row['page']}) | {row['musnad']} | {row['snippet']}...")

    con.close()


if __name__ == "__main__":
    main()
