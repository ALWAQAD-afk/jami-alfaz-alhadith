import argparse, sqlite3, os, re, json

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")
DIAC_RE = re.compile(r'[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]')
def norm_ar(s):
    s = DIAC_RE.sub('', s)
    return s.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ى', 'ي').replace('ة', 'ه')

def main():
    p = argparse.ArgumentParser(description="Musnad Ahmad Local CLI (excludes Zawaid of Abdullah by default)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_stat = sub.add_parser("stats")
    p_get = sub.add_parser("get")
    p_get.add_argument("num", type=int)
    p_get.add_argument("--edition", default="maknaz_minhaj", choices=["maknaz_minhaj", "risalah_arnaut", "all"])
    p_get.add_argument("--include-zawaid", action="store_true")

    p_s = sub.add_parser("search")
    p_s.add_argument("query")
    p_s.add_argument("--edition", default="maknaz_minhaj", choices=["maknaz_minhaj", "risalah_arnaut", "all"])
    p_s.add_argument("--limit", type=int, default=15)
    p_s.add_argument("--include-zawaid", action="store_true")

    args = p.parse_args()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    if args.cmd == "stats":
        for row in cur.execute("SELECT edition, COUNT(*) total, SUM(is_zawaid) zawaid, COUNT(*)-SUM(is_zawaid) active FROM hadiths GROUP BY edition"):
            print(dict(row))
    elif args.cmd == "get":
        sql = "SELECT * FROM hadiths WHERE hadith_num = ?"
        params = [args.num]
        if args.edition != "all":
            sql += " AND edition = ?"
            params.append(args.edition)
        if not args.include_zawaid:
            sql += " AND is_zawaid = 0"
        for row in cur.execute(sql, params):
            print(f"=== [{row['edition']}] #{row['hadith_num']} (vol={row['vol']}, pg={row['page']}, zawaid={row['is_zawaid']}) ===")
            print(f"المسند: {row['musnad']}")
            print(f"الإسناد: {row['isnad']}")
            print(f"المتن: {row['matn']}")
            if row['footnotes']:
                print(f"الحاشية: {row['footnotes'][:400]}")
    elif args.cmd == "search":
        nq = norm_ar(args.query)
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
