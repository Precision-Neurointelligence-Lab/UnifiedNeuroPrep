#!/usr/bin/env python3
"""Review packet for the failures of one submission round that a rerun does not fix (rule 6 of common/README.md,
user 2026-11-10): the hard cases get pictures and log excerpts, so that the AI assistant (when a person asks for the
status) can look at them, write a verdict and one recommendation per case, and update the dataset's overall
assessment. Modality-neutral: every pipeline writes the input table, this script draws and collects.

Input TSV (header): item, decision, last_state, log_hint, logs, images
  item       session / row label (file-name safe, e.g. sub-X_ses-Y or row_12_qsiprep)
  decision   review | max_rounds (other rows are skipped)
  logs       ;-separated log / crash files (the last LOG_LINES lines of each are copied)
  images     ;-separated NIfTI files (raw T1w, raw BOLD / DWI, ...); 4D images are averaged over the first 10 volumes;
             a .png (a picture the pipeline already has, e.g. an EEG report preview; 2026-11-14) is shown as it is
Output <out>/:
  figures/<item>.png   one row per image: sagittal, coronal, axial mid slices (2-98 % intensity window)
  logs/<item>.txt      log excerpts
  review.tsv           item, decision, last_state, log_hint, figure, logs, ai_verdict, ai_cause, ai_recommendation,
                       person_decision (the AI fills ai_*; ai_recommendation = ONE action from the Reruns table)
  index.md             the list with links, and what the reviewer has to do
Existing rows of review.tsv are kept (the AI's notes survive a rerun of this script).
Usage: failure_review.py --input <tsv> --out <dir> [--title "<dataset> round <n>"]
Needs numpy, nibabel, matplotlib (fMRI: the shared venv pyenv.sh; DWI: the QSIRecon container's python).
"""
import argparse
import csv
import os
import sys

LOG_LINES = 60
COLS = ["item", "decision", "last_state", "log_hint", "figure", "logs", "ai_verdict", "ai_cause",
        "ai_recommendation", "person_decision"]


def tail(path, n=LOG_LINES, block=1 << 16, max_bytes=4 << 20):
    """last n lines, read backwards from the end: logs of a looping task reach several GB (ExampleStudy 2026-11-18: a
    1.8 GB fMRIPrep log made readlines() kill the 2G finish stage, so no packet was written); at most max_bytes"""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            pos = end = fh.tell()
            data = b""
            while pos > 0 and data.count(b"\n") <= n and end - pos < max_bytes:
                step = min(block, pos)
                pos -= step
                fh.seek(pos)
                data = fh.read(step) + data
    except OSError as e:
        return [f"(cannot read: {e})\n"]
    lines = data.decode(errors="replace").splitlines(keepends=True)
    if pos > 0 and lines:     # the first line is cut in the middle
        lines = lines[1:]
    lines = [ln if len(ln) <= 2000 else ln[:2000] + " ...(line cut)\n" for ln in lines]
    return lines[-n:]


def draw(images, png):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import nibabel as nib
    import numpy as np
    ok = [p for p in images if p and os.path.isfile(p)]
    if not ok:
        return False
    pngs = [p for p in ok if p.lower().endswith(".png")]
    if pngs:   # pictures the pipeline already has (modalities without NIfTI input, e.g. EEG): stacked as they are
        import matplotlib.image as mpimg
        fig, axes = plt.subplots(len(pngs), 1, figsize=(9, 3.5 * len(pngs)), squeeze=False)
        for r, p in enumerate(pngs):
            try:
                axes[r, 0].imshow(mpimg.imread(p))
            except Exception as e:
                axes[r, 0].text(0.02, 0.5, f"{type(e).__name__}", fontsize=8)
            axes[r, 0].axis("off")
            axes[r, 0].set_title(os.path.basename(p)[:80], fontsize=7, loc="left")
        fig.tight_layout()
        fig.savefig(png, dpi=80)
        plt.close(fig)
        return True
    fig, axes = plt.subplots(len(ok), 3, figsize=(9, 3 * len(ok)), squeeze=False)
    for r, p in enumerate(ok):
        try:
            img = nib.load(p)
            if len(img.shape) == 4:     # read only the first 10 volumes (long runs are several GB)
                d = np.asanyarray(img.dataobj[..., : min(10, img.shape[3])]).mean(axis=3)
            else:
                d = np.asanyarray(img.dataobj)
            d = np.asarray(d, dtype=float)
            lo, hi = np.percentile(d[d > 0], [2, 98]) if (d > 0).any() else (0, 1)
            cx, cy, cz = (s // 2 for s in d.shape[:3])
            for c, sl in enumerate((d[cx, :, :], d[:, cy, :], d[:, :, cz])):
                axes[r, c].imshow(np.rot90(sl), cmap="gray", vmin=lo, vmax=hi)
                axes[r, c].axis("off")
            axes[r, 0].set_title(os.path.basename(p)[:60], fontsize=7, loc="left")
        except Exception as e:   # unreadable image: say so in the picture
            for c in range(3):
                axes[r, c].axis("off")
            axes[r, 0].set_title(f"{os.path.basename(p)[:40]}: {type(e).__name__}", fontsize=7, loc="left")
    fig.tight_layout()
    fig.savefig(png, dpi=80)
    plt.close(fig)
    return True


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="failure review")
    a = ap.parse_args()
    rows = [r for r in csv.DictReader(open(a.input), delimiter="\t") if r.get("decision") in ("review", "max_rounds")]
    os.makedirs(os.path.join(a.out, "figures"), exist_ok=True)
    os.makedirs(os.path.join(a.out, "logs"), exist_ok=True)
    rev = os.path.join(a.out, "review.tsv")
    old = {}
    if os.path.isfile(rev):
        old = {r["item"]: r for r in csv.DictReader(open(rev), delimiter="\t")}
    out = []
    for r in rows:
        it = r["item"]
        png = os.path.join("figures", f"{it}.png")
        has_fig = draw([x for x in r.get("images", "").split(";") if x], os.path.join(a.out, png))
        txt = os.path.join("logs", f"{it}.txt")
        with open(os.path.join(a.out, txt), "w") as fh:
            for lp in [x for x in r.get("logs", "").split(";") if x]:
                fh.write(f"===== {lp} (last {LOG_LINES} lines)\n")
                fh.writelines(tail(lp))
        keep = old.get(it, {})
        out.append({"item": it, "decision": r["decision"], "last_state": r.get("last_state", ""),
                    "log_hint": r.get("log_hint", ""), "figure": png if has_fig else "", "logs": txt,
                    **{k: keep.get(k, "") for k in ("ai_verdict", "ai_cause", "ai_recommendation", "person_decision")}})
    for it, r in old.items():          # earlier cases stay in the list
        if it not in {o["item"] for o in out}:
            out.append({k: r.get(k, "") for k in COLS})
    with open(rev, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COLS, delimiter="\t")
        w.writeheader()
        w.writerows(out)
    with open(os.path.join(a.out, "index.md"), "w") as fh:
        fh.write(f"# {a.title}: {len(out)} failures a rerun does not fix\n\n"
                 "For the AI assistant, when a person asks for the status: open every figure and log excerpt, then\n"
                 "LOOK UP THE EARLIER CASES FIRST (common/README.md rule 9: the pipeline's lessons doc, its Reruns table,\n"
                 "the dataset's known issues; e.g. grep the error text in docs/*.md). Fill `ai_verdict` (data / processing\n"
                 "/ filesystem / unclear), `ai_cause` (one line, naming the lesson or Reruns row it matches, or \"no earlier\n"
                 "case\") and `ai_recommendation` (ONE action from the Reruns table, with the command) in review.tsv, then\n"
                 "update the dataset's overall assessment in its processing report. A new kind of failure gets a lesson in\n"
                 "the pipeline's docs once it is solved. Never delete or exclude anything without the person.\n\n"
                 "| item | decision | state | hint | figure | logs |\n|---|---|---|---|---|---|\n")
        for o in out:
            fig = f"[png]({o['figure']})" if o["figure"] else "-"
            fh.write(f"| {o['item']} | {o['decision']} | {o['last_state']} | {o['log_hint'][:80]} | {fig} | "
                     f"[txt]({o['logs']}) |\n")
    print(f"failure review: {len(rows)} new / {len(out)} total -> {a.out}/index.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
