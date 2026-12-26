import os
import re
import sqlite3
import time

ROOT = os.environ.get("MUSNAD_DATA_DIR", r"C:\Users\الوقاد\CosmosWorkspace\musnad-ahmad")
DB_PATH = os.path.join(ROOT, "db", "musnad.sqlite")
REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TSV_OUT = os.path.join(REPO_DIR, "data", "alignment_maknaz_risalah.tsv")

TOKEN_RE = re.compile(r"[\u0621-\u064A]{2,}")
STOP = frozenset({
    "حدثنا", "اخبرنا", "انبانا", "ثنا", "انا", "عن", "قال", "قالت",
    "بن", "ابو", "ابي", "عبد", "الله", "صلي", "عليه", "وسلم", "رسول",
    "من", "في", "ان", "علي", "الي", "لا", "ما", "هو", "هي", "كان", "كانت",
    "قد", "ثم", "او", "ولا", "لم", "لن", "به", "له", "لها", "فيها", "عنه", "عنها",
    "النبي", "رضي", "تعالي", "انه", "انها", "فقال", "فقلت", "قلت", "سمعت", "يقول"
})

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
    union_sig = len(m_sig) + len(r_sig) - inter_sig
    jacc_sig = inter_sig / union_sig
    min_sig = min(len(m_sig), len(r_sig))
    cont_sig = inter_sig / min_sig

    inter_all = len(m_all & r_all)
    union_all = len(m_all) + len(r_all) - inter_all
    jacc_all = inter_all / union_all if union_all else 0.0

    return 0.45 * jacc_sig + 0.30 * cont_sig + 0.25 * jacc_all

def main():
    t0 = time.time()
    con = sqlite3.connect(DB_PATH)
    cur = con.cursor()

    print("Loading Maknaz records...")
    maknaz = []
    for row in cur.execute(
        "SELECT id, hadith_num, is_zawaid, norm_text FROM hadiths WHERE edition='maknaz_minhaj' ORDER BY hadith_num"
    ):
        a, s = tokenize(row[3])
        maknaz.append((row[0], row[1], row[2], a, s))

    print("Loading Risalah records...")
    risalah_map = {}
    for row in cur.execute(
        "SELECT id, hadith_num, is_zawaid, norm_text FROM hadiths WHERE edition='risalah_arnaut' ORDER BY hadith_num, length(norm_text) DESC"
    ):
        rnum = row[1]
        if rnum not in risalah_map:
            a, s = tokenize(row[3])
            risalah_map[rnum] = [row[0], rnum, row[2], a, s]
        else:
            # Merge zawaid flag if duplicate number exists
            if row[2]:
                risalah_map[rnum][2] = 1

    risalah = [risalah_map[k] for k in sorted(risalah_map.keys())]
    n_m = len(maknaz)
    n_r = len(risalah)
    print(f"Loaded Maknaz={n_m}, Risalah(unique)={n_r} in {time.time()-t0:.1f}s")

    # Monotonic sliding-window alignment
    alignments = []
    est_r = 0
    high_cnt = 0
    med_cnt = 0
    low_cnt = 0
    unmatched_cnt = 0
    inherited_zawaid_nums = []

    for m_idx, (m_id, m_num, m_zaw, m_all, m_sig) in enumerate(maknaz):
        # Primary window
        lo = max(0, est_r - 35)
        hi = min(n_r, est_r + 75)
        best_sc = -1.0
        best_r_idx = -1
        for r_idx in range(lo, hi):
            r = risalah[r_idx]
            sc = score_pair(m_all, m_sig, r[3], r[4])
            # Tiny monotonic tie-breaker
            adj = sc - 0.0002 * abs(r_idx - est_r)
            if adj > best_sc:
                best_sc = adj
                best_r_idx = r_idx

        # Compute raw score of best candidate
        raw_sc = 0.0
        if best_r_idx >= 0:
            r = risalah[best_r_idx]
            raw_sc = score_pair(m_all, m_sig, r[3], r[4])

        method = "window_narrow"
        if raw_sc < 0.35:
            # Widen search window
            lo2 = max(0, est_r - 250)
            hi2 = min(n_r, est_r + 250)
            for r_idx in range(lo2, hi2):
                if lo <= r_idx < hi:
                    continue
                r = risalah[r_idx]
                sc = score_pair(m_all, m_sig, r[3], r[4])
                if sc > raw_sc:
                    raw_sc = sc
                    best_r_idx = r_idx
                    method = "window_wide"

        if best_r_idx >= 0 and raw_sc >= 0.25:
            r_id, r_num, r_zaw, _, _ = risalah[best_r_idx]
            inh = 1 if (r_zaw == 1 and raw_sc >= 0.35) else 0
            if inh and m_zaw == 0:
                inherited_zawaid_nums.append(m_num)
            alignments.append((m_num, r_num, round(raw_sc, 4), method, inh))
            if raw_sc >= 0.50:
                high_cnt += 1
                est_r = best_r_idx + 1
            elif raw_sc >= 0.35:
                med_cnt += 1
                if abs(best_r_idx - est_r) <= 25:
                    est_r = best_r_idx + 1
            else:
                low_cnt += 1
        else:
            unmatched_cnt += 1

        if (m_idx + 1) % 5000 == 0:
            print(f"  Aligned {m_idx+1}/{n_m} ({time.time()-t0:.1f}s) | est_r={est_r}")

    print(f"Alignment done in {time.time()-t0:.1f}s:")
    print(f"  High (>=0.50): {high_cnt}")
    print(f"  Medium (0.35-0.49): {med_cnt}")
    print(f"  Low (0.25-0.34): {low_cnt}")
    print(f"  Unmatched (<0.25): {unmatched_cnt}")
    print(f"  Newly inherited Zawaid into Maknaz: {len(inherited_zawaid_nums)}")

    # Write alignment table into SQLite
    cur.execute("DROP TABLE IF EXISTS alignment")
    cur.execute("""
        CREATE TABLE alignment (
            maknaz_num INTEGER PRIMARY KEY,
            risalah_num INTEGER NOT NULL,
            score REAL NOT NULL,
            method TEXT NOT NULL,
            inherited_zawaid INTEGER NOT NULL DEFAULT 0
        )
    """)
    cur.execute("CREATE INDEX idx_align_risalah ON alignment(risalah_num)")
    cur.executemany(
        "INSERT INTO alignment (maknaz_num, risalah_num, score, method, inherited_zawaid) VALUES (?, ?, ?, ?, ?)",
        alignments
    )

    # Update Maknaz is_zawaid from inherited flags
    before_zaw = cur.execute("SELECT SUM(is_zawaid) FROM hadiths WHERE edition='maknaz_minhaj'").fetchone()[0]
    cur.executemany(
        "UPDATE hadiths SET is_zawaid = 1 WHERE edition = 'maknaz_minhaj' AND hadith_num = ?",
        [(n,) for n in inherited_zawaid_nums]
    )
    after_zaw = cur.execute("SELECT SUM(is_zawaid) FROM hadiths WHERE edition='maknaz_minhaj'").fetchone()[0]
    con.commit()

    print(f"Maknaz Zawaid updated: {before_zaw} -> {after_zaw} (delta=+{after_zaw - before_zaw})")

    # Export compact TSV for Git repo
    os.makedirs(os.path.dirname(TSV_OUT), exist_ok=True)
    with open(TSV_OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write("maknaz_num\trisalah_num\tscore\tinherited_zawaid\n")
        for m_num, r_num, sc, _, inh in alignments:
            f.write(f"{m_num}\t{r_num}\t{sc:.4f}\t{inh}\n")
    print(f"Wrote compact TSV: {TSV_OUT} ({os.path.getsize(TSV_OUT):,} bytes)")

    # Spot check Hadith #1 routes (1, 17, 30, 31, 54)
    print("Spot check Musnad Abi Bakr routes (1, 17, 30, 31, 54):")
    for m_num in (1, 17, 30, 31, 54):
        row = cur.execute(
            "SELECT a.maknaz_num, a.risalah_num, a.score, a.inherited_zawaid, h.is_zawaid FROM alignment a JOIN hadiths h ON h.edition='maknaz_minhaj' AND h.hadith_num=a.maknaz_num WHERE a.maknaz_num=?",
            (m_num,)
        ).fetchone()
        print(" ", row)

    con.close()

if __name__ == "__main__":
    main()
