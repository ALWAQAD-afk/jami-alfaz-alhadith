import argparse
import os
import re
import sqlite3

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")
DIAC_RE = re.compile(r"[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]")


def norm_ar(s: str) -> str:
    s = DIAC_RE.sub("", s)
    return s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ى", "ي").replace("ة", "ه")


def has_alignment_table(cur) -> bool:
    row = cur.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='alignment'").fetchone()
    return row is not None


def fetch_aligned_risalah(cur, maknaz_num: int):
    al = cur.execute(
        "SELECT risalah_num, score, method, inherited_zawaid FROM alignment WHERE maknaz_num = ?",
        (maknaz_num,),
    ).fetchone()
    if not al:
        return None, None
    r_row = cur.execute(
        "SELECT * FROM hadiths WHERE edition='risalah_arnaut' AND hadith_num = ? ORDER BY length(full_text) DESC LIMIT 1",
        (al["risalah_num"],),
    ).fetchone()
    return al, r_row


def print_hadith(row, full_footnotes: bool = False):
    print(f"=== [{row['edition']}] #{row['hadith_num']} (ج{row['vol']} ص{row['page']} | zawaid={row['is_zawaid']}) ===")
    if row["musnad"]:
        print(f"المسند: {row['musnad']}")
    if row["isnad"]:
        print(f"الإسناد: {row['isnad']}")
    if row["matn"]:
        print(f"المتن: {row['matn']}")
    else:
        print(f"النص: {row['full_text']}")
    if row["footnotes"]:
        fn = row["footnotes"] if full_footnotes else row["footnotes"][:600]
        print(f"الحاشية: {fn}")


def main():
    p = argparse.ArgumentParser(description="Musnad Ahmad Local CLI (excludes Zawaid of Abdullah by default)")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("stats")

    p_get = sub.add_parser("get")
    p_get.add_argument("num", type=int)
    p_get.add_argument("--edition", default="maknaz_minhaj", choices=["maknaz_minhaj", "risalah_arnaut", "all"])
    p_get.add_argument("--include-zawaid", action="store_true")
    p_get.add_argument("--full-footnotes", action="store_true")

    p_cmp = sub.add_parser("compare")
    p_cmp.add_argument("maknaz_num", type=int)
    p_cmp.add_argument("--include-zawaid", action="store_true")
    p_cmp.add_argument("--full-footnotes", action="store_true")

    p_s = sub.add_parser("search")
    p_s.add_argument("query")
    p_s.add_argument("--edition", default="maknaz_minhaj", choices=["maknaz_minhaj", "risalah_arnaut", "all"])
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
                "SELECT COUNT(*) matched, SUM(CASE WHEN score>=0.5 THEN 1 ELSE 0 END) high, SUM(inherited_zawaid) inherited_zawaid FROM alignment"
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
                al, r_row = fetch_aligned_risalah(cur, row["hadith_num"])
                if al and r_row:
                    print(f"--- [مقابل الرسالة: #{al['risalah_num']} | ج{r_row['vol']} ص{r_row['page']} | تطابق={al['score']:.2f}] ---")
                    if r_row["footnotes"]:
                        fn = r_row["footnotes"] if args.full_footnotes else r_row["footnotes"][:500]
                        print(f"حاشية الأرنؤوط: {fn}")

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
                al, r_row = fetch_aligned_risalah(cur, args.maknaz_num)
                if al and r_row:
                    print(f"\n[ربط المكنز ↔ الرسالة | درجة التطابق: {al['score']:.4f} | زوائد موروثة: {al['inherited_zawaid']}]")
                    print_hadith(r_row, full_footnotes=args.full_footnotes)
                else:
                    print("\n[لا يوجد مقابل مطابق في جدول الربط]")

    elif args.cmd == "search":
        nq = norm_ar(args.query)
        if aligned and args.edition == "maknaz_minhaj":
            sql = """SELECT h.edition, h.hadith_num, h.vol, h.page, h.musnad, h.is_zawaid,
                            a.risalah_num, a.score, substr(h.full_text,1,150) snippet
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
                r_tag = f" ↔ الرسالة #{row['risalah_num']}" if row["risalah_num"] else ""
                print(f"[المكنز #{row['hadith_num']}{r_tag}] (ج{row['vol']} ص{row['page']}) | {row['musnad']} | {row['snippet']}...")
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
