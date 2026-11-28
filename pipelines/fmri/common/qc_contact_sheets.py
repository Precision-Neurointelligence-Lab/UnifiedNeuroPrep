#!/usr/bin/env python3
"""Contact sheets for the AI picture review (rule 6 of common/README.md): many per-session QC figures on a few pages,
so that the assistant reviews a whole dataset's CHECK / FAIL list in minutes instead of one figure at a time.

Input: the QC review list of any pipeline (TSV with a session column or sub + ses, a figure column relative to the QC
folder, and flags / review_flags / why): fMRI rest_qc/<DS>_ai_review_list.tsv (06_box_package/auto_qc.sbatch runs this
after every merge), DWI $RUN_DIR/qc/<DS>/ai_review_list.tsv (lib/common.sh run_qc), FLAIR $RUN_DIR/qc/<DS>/
ai_review_list.tsv (02_finish/finish.sbatch); the sheets go next to the QC folder, never into the Box folder. Sessions that already have a verdict in --reviewed are skipped.
Each tile = the figure (or only the rows that the flags point to, --crop fmri) with session + flags as a caption.
Output: <out>/sheet_NN.png + <out>/sheets.tsv (sheet, position, session, severity, flags). The verdicts go back into
the pipeline's ai_review table as usual; this tool only arranges the pictures.

  qc_contact_sheets.py --list rest_qc/<DS>_ai_review_list.tsv --qc-dir rest_qc --out <dir> \
      [--reviewed rest_qc/<DS>_ai_review.tsv] [--per-sheet 8] [--crop fmri|none]
"""
import argparse
import csv
import os
import re
import textwrap

from PIL import Image, ImageDraw, ImageFont

# rows of the fMRI auto_qc figure (06_box_package/auto_qc.py, 1050 x ~868): T1w + masks, MNI T1, BOLD reference
FMRI_ROWS = {"t1": (0.06, 0.25), "mni": (0.31, 0.48), "bold": (0.54, 0.72), "fd": (0.73, 1.0)}
RULES = [(r"MNI|Jacobian|template", "mni"), (r"BOLD mask|registration|BBR|coreg|tSNR|DVARS", "bold"),
         (r"FD|motion|volumes FD", "fd"), (r"mask ANTs|CNR|Euler|defect|gray|white|eTIV|T1", "t1")]


def rows_for(flags):
    want = {row for rx, row in RULES if re.search(rx, flags)}
    return [r for r in ("t1", "mni", "bold", "fd") if r in want] or ["t1", "mni", "bold"]


def tile(path, flags, crop, width):
    im = Image.open(path).convert("RGB")
    if crop == "fmri":
        h = im.height
        parts = [im.crop((0, int(a * h), im.width, int(b * h))) for a, b in (FMRI_ROWS[r] for r in rows_for(flags))]
        im = Image.new("RGB", (max(p.width for p in parts), sum(p.height for p in parts)), "white")
        y = 0
        for p in parts:
            im.paste(p, (0, y)); y += p.height
    if im.height > 1.6 * im.width:   # tall stacked figures (FLAIR snapshots): cut into columns side by side
        n = -(-im.height // int(1.2 * im.width))
        step = -(-im.height // n)
        cols = Image.new("RGB", (im.width * n, step), "white")
        for k in range(n):
            cols.paste(im.crop((0, k * step, im.width, min(im.height, (k + 1) * step))), (k * im.width, 0))
        im = cols
    s = width / im.width
    return im.resize((width, int(im.height * s)))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--list", required=True)
    ap.add_argument("--qc-dir", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--reviewed")
    ap.add_argument("--per-sheet", type=int, default=8)
    ap.add_argument("--crop", choices=("fmri", "none"), default="fmri")
    ap.add_argument("--width", type=int, default=0, help="sheet width in pixels (default 1050 for --crop fmri, 2100 else)")
    ap.add_argument("--max-height", type=int, default=3200, help="a new sheet starts when a sheet would be taller")
    ap.add_argument("--only", help="comma list of sessions (default: every listed session without a verdict)")
    a = ap.parse_args()
    a.width = a.width or (1050 if a.crop == "fmri" else 2100)
    rows = list(csv.DictReader(open(a.list), delimiter="\t"))
    # review lists of the three pipelines: fMRI session_id + flags, FLAIR session + review_flags, DWI sub + ses + why
    for r in rows:
        r.setdefault("session_id", r.get("session") or (f"sub-{r['sub'].removeprefix('sub-')}_ses-{r['ses'].removeprefix('ses-')}"
                                                         if r.get("sub") and r.get("ses") else ""))
        r["flags"] = r.get("flags") or r.get("review_flags") or r.get("why") or ""
    key = "session_id"
    done = set()
    if a.reviewed and os.path.isfile(a.reviewed):
        rv = list(csv.DictReader(open(a.reviewed), delimiter="\t"))
        done = {r.get("session_id") or r.get("session") or
                (f"sub-{r['sub'].removeprefix('sub-')}_ses-{r['ses'].removeprefix('ses-')}" if r.get("sub") else None)
                for r in rv if (r.get("ai_verdict") or "").strip()}
    only = set(a.only.split(",")) if a.only else None
    todo = [r for r in rows if r[key] not in done and (only is None or r[key] in only) and r.get("figure")]
    os.makedirs(a.out, exist_ok=True)
    font = ImageFont.load_default()
    index = []
    sheets, cur, h = [], [], 0
    for r in todo:
        f = os.path.join(a.qc_dir, r["figure"])
        if not os.path.isfile(f):
            continue
        t = tile(f, r.get("flags", ""), a.crop, a.width)
        if cur and (len(cur) >= a.per_sheet or h + t.height > a.max_height):
            sheets.append(cur); cur, h = [], 0
        cur.append((r, t)); h += t.height + 50
    if cur:
        sheets.append(cur)
    for n, chunk in enumerate(sheets, 1):
        tiles = []
        for i, (r, t) in enumerate(chunk):
            cap = textwrap.wrap(f"[{i + 1}] {r[key]} {r.get('severity', '')}: {r.get('flags', '')}", a.width // 6)[:3]
            c = Image.new("RGB", (a.width, 14 * len(cap) + 6), "white")
            d = ImageDraw.Draw(c)
            for j, line in enumerate(cap):
                d.text((4, 3 + 14 * j), line, fill="black", font=font)
            tiles.append((c, t))
            index.append([n, i + 1, r[key], r.get("severity", ""), r.get("flags", "")])
        sheet = Image.new("RGB", (a.width, sum(c.height + t.height + 8 for c, t in tiles)), (200, 200, 200))
        y = 0
        for c, t in tiles:
            sheet.paste(c, (0, y)); y += c.height
            sheet.paste(t, (0, y)); y += t.height + 8
        sheet.save(os.path.join(a.out, f"sheet_{n:02d}.png"))
    with open(os.path.join(a.out, "sheets.tsv"), "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t")
        w.writerow(["sheet", "position", "session", "severity", "flags"])
        w.writerows(index)
    print(f"{len(index)} sessions on {len(sheets)} sheets -> {a.out} "
          f"({len(done)} already reviewed)")


if __name__ == "__main__":
    main()
