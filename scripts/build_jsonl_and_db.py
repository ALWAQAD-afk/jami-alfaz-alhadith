import os, zipfile, re, html, json, sqlite3

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
EPUB_DIR = os.path.join(ROOT, "epub")
JSONL_DIR = os.path.join(ROOT, "jsonl")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")
os.makedirs(JSONL_DIR, exist_ok=True)
os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)

AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
def to_en(s): return s.translate(AR_DIGITS)

DIAC_RE = re.compile(r'[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED]')
def norm_ar(s):
    s = DIAC_RE.sub('', s)
    return s.replace('أ', 'ا').replace('إ', 'ا').replace('آ', 'ا').replace('ى', 'ي').replace('ة', 'ه')

def detect_zawaid_text(text):
    head = norm_ar(text[:160])
    if "وجدت في كتاب ابي" in head or "قال عبد الله" in head[:40]:
        return False
    if re.match(r'^(?:حدثنا|اخبرنا|قال)\s+عبد\s*الله(?:\s+بن\s+احمد)?\s*[،,]?\s*(?:قال\s*[:،]?\s*)?(?:حدثنا|حدثني|اخبرنا|اخبرني|انبانا)', head):
        if "ابي" not in head[:90]:
            return True
    return False

def split_isnad_matn(text):
    m = re.search(r'(?:رَسُولَ اللَّهِ|رَسُولُ اللَّهِ|رَسُولَ اللهِ|رَسُولُ اللهِ|النَّبِيَّ|النَّبِيُّ|رسول الله|النبي)[^:؛،\n]{0,45}(?:قَالَ|يَقُولُ|قال|يقول)\s*[:：]?\s*', text)
    if m:
        return text[:m.start()].strip(), text[m.start():].strip(), "high"
    m2 = list(re.finditer(r'(?:قَالَ|قَالَتْ|قال|قالت)\s*[:：]\s*', text[:450]))
    if m2:
        return text[:m2[-1].end()].strip(), text[m2[-1].end():].strip(), "medium"
    return "", text, "unsplit"

def build_maknaz():
    epub = os.path.join(EPUB_DIR, "musnad_ahmad_maknaz_minhaj.epub")
    with zipfile.ZipFile(epub) as z:
        ch4 = z.read("ch004.xhtml").decode("utf-8", errors="replace")
    lines = []
    for p in re.findall(r'<p[^>]*>(.*?)</p>', ch4, flags=re.S):
        for sub in html.unescape(re.sub(r'<[^>]+>', '', p)).splitlines():
            sub = sub.strip()
            if sub: lines.append(sub)
    h_re = re.compile(r'^([٠-٩0-9]+)\s*[-–—]\s*(.+)$')
    m_re = re.compile(r'^(?:مسند|مُسْنَد|أَوَّلُ مُسْنَد|بَقِيَّةُ|ومِنْ مُسْنَد|تَتِمَّةُ|ذِكْرُ)\b')
    recs, cur_m, cur, in_fn = [], "", None, False
    for ln in lines:
        if ln == "_" or re.match(r'^_+حاشية_+$', ln) or re.match(r'^_+$', ln):
            in_fn = ("حاشية" in ln); continue
        m = h_re.match(ln)
        if m:
            in_fn = False
            hn, body = int(to_en(m.group(1))), m.group(2).strip()
            cross = {}
            mm = re.search(r'\(([٠-٩0-9]+)/([٠-٩0-9]+)\)', body[-60:])
            if mm: cross["maymaniyya"] = f"{to_en(mm.group(1))}/{to_en(mm.group(2))}"
            mk = re.search(r'كتب\s*\(([٠-٩0-9]+)\)', body[-60:])
            if mk: cross["alam_alkutub"] = int(to_en(mk.group(1)))
            isnad, matn, conf = split_isnad_matn(body)
            cur = {"edition": "maknaz_minhaj", "hadith_num": hn, "is_zawaid": detect_zawaid_text(body),
                   "vol": None, "page": None, "musnad": cur_m, "isnad": isnad, "matn": matn,
                   "full_text": body, "footnotes": [], "cross_refs": cross, "split_confidence": conf}
            recs.append(cur)
        elif ln.startswith("$") or in_fn or re.match(r'^\([٠-٩0-9]+\)\s', ln):
            if cur: cur["footnotes"].append(ln.lstrip("$").strip())
        elif m_re.match(ln) and len(ln) < 140:
            in_fn = False; cur_m = ln
        else:
            in_fn = False
            if cur and len(ln) > 30 and not ln.startswith(("الكتاب:", "المؤلف:", "المحقق:", "الناشر:", "الطبعة:")):
                cur["full_text"] += "\n" + ln
    out = os.path.join(JSONL_DIR, "maknaz_minhaj.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for r in recs: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return recs

def build_risalah():
    epub = os.path.join(EPUB_DIR, "musnad_ahmad_risalah_arnaut.epub")
    recs, cur_m, cur, last_n = [], "", None, 0
    with zipfile.ZipFile(epub) as z:
        pfs = sorted([n for n in z.namelist() if re.match(r'^OEBPS/xhtml/P\d+\.xhtml$', n)],
                     key=lambda n: int(re.search(r'P(\d+)\.xhtml$', n).group(1)))
        for pf in pfs:
            if int(re.search(r'P(\d+)\.xhtml$', pf).group(1)) < 154: continue
            raw = z.read(pf).decode("utf-8", errors="replace")
            mvp = re.search(r'الجزء:\s*([0-9٠-٩]+)\s*¦\s*الصفحة:\s*([0-9٠-٩]+)', raw)
            vol, pg = (int(to_en(mvp.group(1))), int(to_en(mvp.group(2)))) if mvp else (1, 0)
            mb = re.search(r'<div id="book-container">(.*?)</div>\s*<hr\s*/?>\s*<div class="center">', raw, flags=re.S)
            inner = mb.group(1) if mb else raw
            bhtml, fhtml = inner.split('<span class="footnote-hr">', 1) if '<span class="footnote-hr">' in inner else (inner, "")
            ftxt = html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<br\s*/?>', '\n', fhtml))).strip() if fhtml else ""
            bh = re.sub(r'<span class="title">(.*?)</span>', lambda m: f"\n@@T@@{html.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip()}\n", bhtml, flags=re.S)
            def mred(m):
                t = html.unescape(re.sub(r'<[^>]+>', '', m.group(1))).strip()
                mh = re.match(r'^([0-9٠-٩]+)\s*-\s*$', t)
                return f"\n@@H@@{to_en(mh.group(1))}@@" if mh else t + " "
            bh = re.sub(r'<span class="red">(.*?)</span>', mred, bh, flags=re.S)
            bh = html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<br\s*/?>', '\n', bh)))
            for ln in bh.splitlines():
                ln = ln.strip()
                if not ln: continue
                if ln.startswith("@@T@@"): cur_m = ln[5:].strip(); continue
                ms = re.match(r'^@@H@@(\d+)@@(.*)$', ln)
                mz = re.match(r'^[•●]\s*([0-9٠-٩]+)\s*-\s*(.*)$', ln)
                mp = re.match(r'^([0-9٠-٩]+)\s*-\s*(.+)$', ln) if not ms and not mz else None
                nn, nz, nt = None, False, ""
                if ms: nn, nz, nt = int(ms.group(1)), False, ms.group(2).strip()
                elif mz: nn, nz, nt = int(to_en(mz.group(1))), True, mz.group(2).strip()
                elif mp:
                    cand = int(to_en(mp.group(1)))
                    if last_n < cand <= last_n + 15: nn, nz, nt = cand, False, mp.group(2).strip()
                if nn is not None:
                    if not nz and detect_zawaid_text(nt): nz = True
                    last_n = max(last_n, nn)
                    cur = {"edition": "risalah_arnaut", "hadith_num": nn, "is_zawaid": nz,
                           "vol": vol, "page": pg, "musnad": cur_m, "full_text": nt,
                           "footnotes": [], "cross_refs": {}}
                    recs.append(cur)
                elif cur:
                    cur["full_text"] += (" " if cur["full_text"] else "") + ln
            if ftxt and cur:
                cur["footnotes"].append(f"[ج {vol}، ص {pg}] {ftxt}")
    for r in recs:
        r["isnad"], r["matn"], r["split_confidence"] = split_isnad_matn(r["full_text"])
    out = os.path.join(JSONL_DIR, "risalah_arnaut.jsonl")
    with open(out, "w", encoding="utf-8") as f:
        for r in recs: f.write(json.dumps(r, ensure_ascii=False) + "\n")
    return recs

def build_sqlite(all_recs):
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()
    cur.executescript("""
        DROP TABLE IF EXISTS hadiths;
        DROP TABLE IF EXISTS hadiths_fts;
        CREATE TABLE hadiths (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            edition TEXT NOT NULL,
            hadith_num INTEGER NOT NULL,
            is_zawaid INTEGER NOT NULL DEFAULT 0,
            vol INTEGER,
            page INTEGER,
            musnad TEXT,
            isnad TEXT,
            matn TEXT,
            full_text TEXT NOT NULL,
            norm_text TEXT NOT NULL,
            footnotes TEXT,
            cross_refs TEXT,
            split_confidence TEXT
        );
        CREATE INDEX idx_ed_num ON hadiths(edition, hadith_num);
        CREATE INDEX idx_ed_zaw ON hadiths(edition, is_zawaid);
        CREATE VIRTUAL TABLE hadiths_fts USING fts5(norm_text, musnad, content='hadiths', content_rowid='id');
    """)
    rows = []
    for r in all_recs:
        rows.append((
            r["edition"], r["hadith_num"], 1 if r["is_zawaid"] else 0,
            r["vol"], r["page"], r["musnad"], r["isnad"], r["matn"],
            r["full_text"], norm_ar(r["full_text"]),
            "\n".join(r["footnotes"]), json.dumps(r["cross_refs"], ensure_ascii=False),
            r["split_confidence"]
        ))
    cur.executemany("""INSERT INTO hadiths
        (edition, hadith_num, is_zawaid, vol, page, musnad, isnad, matn, full_text, norm_text, footnotes, cross_refs, split_confidence)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    cur.execute("INSERT INTO hadiths_fts(hadiths_fts) VALUES('rebuild')")
    con.commit()
    con.close()

if __name__ == "__main__":
    m = build_maknaz()
    r = build_risalah()
    build_sqlite(m + r)
    print(f"BUILT_OK: maknaz={len(m)} (zaw={sum(x['is_zawaid'] for x in m)}), risalah={len(r)} (zaw={sum(x['is_zawaid'] for x in r)}), db_mb={os.path.getsize(DB_PATH)/1024/1024:.2f}")
