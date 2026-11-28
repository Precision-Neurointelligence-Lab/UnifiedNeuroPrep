#!/usr/bin/env python3
"""Automatic QC tables of a WMH dataset in the lab's common format (the fMRI auto_qc.py / DWI qc_dwi.py tables), from
what the original pipeline's per-session QC (01_wmh/qc_session.sh = original step 5) wrote, with the original rules of
its group report (original step 6, 02_finish/qc_report.py). Nothing is measured again except the lobar coverage.

  flair_qc.py --config <sessions.tsv> --out <qc dir> [--preflight <tsv>] [--reports <dir with qc_report.html, reg_qc.html>]

Severity of a session (the original review triggers; none of them is an exclusion rule):
  FAIL    any original check FAIL: a missing / unreadable image, an implausible FLAIR->T1 or T1->MNI affine,
          non-positive Jacobian voxels inside the MNI brain, a missing BIANCA mask, QC not completed
  CHECK   any original WARN: empty WMH mask, WMH > 200 cc, T1->MNI brain Dice < 0.80, > 1 % of MNI-brain voxels
          outside the Jacobian range 0.2-5; within-dataset robust outliers (|robust z| > 3.5, >= 10 sessions) of the
          brain Dice and the extreme-Jacobian percentage; total WMH |z| > 3 within the dataset (>= 3 sessions);
          and (added, from the original step 3 stdout rule) > 5 % of the WMH outside the MNI lobar atlas
  OK      none of these
  NOT_DONE  a config row without finished outputs (known issues: not_processed)
Not a QC criterion (lab decision 2026-11-10, with the original authors): the share of the WMH that the BIANCA mask
removes (the original step 5 WARN above BIANCA_EXCLUDED_WARN_PERCENT and its within-dataset outlier). It depends on
where the lesions are (juxtacortical, periventricular), not on a processing failure, and BIANCA only feeds the
sensitivity tables; at 10 % it flagged every validation case. The value stays in qc_sessions.tsv and in the WMH
tables (bianca_excluded_wmh_mm3 / _percent); a missing or unreadable BIANCA mask is still FAIL.
The original 10 % is a subjective choice, not a validated cut-off: a study for which the share matters (e.g. one that
reports the BIANCA-masked outcomes, or a sample with many juxtacortical lesions) sets its own threshold from its data
and question: BIANCA_EXCLUDED_CHECK_PERCENT=<p> makes "> p % removed" a CHECK again (default: empty = not QC).
Every FAIL and CHECK is a picture case: the AI review looks at figures/<session>.png (the original snapshots stacked:
WMH on FLAIR, FLAIR->T1 edges, T1->MNI edges, JHU labels and bullseye parcels on FLAIR) and fills ai_review.tsv.
Writes into --out: qc_flags.tsv (session, sub, ses, severity, flags, figure), qc_sessions.tsv (one row per session:
volumes and every metric), ai_review_list.tsv, figures/<session>.png, notes_known_issues.tsv (pre-flight warnings and
input choices, read by known_issues.py --manual), index.html, README_qc.md.
Needs pandas, matplotlib, Pillow (the lab's shared venv).
"""
import argparse
import csv
import json
import math
import os
import statistics
import sys
from pathlib import Path

SNAPS = [("flair_wmh_overlay", "WMH mask on FLAIR"), ("flair_t1_alignment", "FLAIR edges on T1 (FLAIR->T1)"),
         ("t1_mni_alignment", "MNI edges on warped T1 (T1->MNI)"), ("jhu_flair_alignment", "JHU labels on FLAIR"),
         ("bullseye_flair_alignment", "bullseye parcels on FLAIR"), ("flair_bianca_excluded_overlay", "WMH removed by BIANCA mask")]
NOT_QC = {"bianca_excluded_fraction"}   # original step 5 checks whose WARN is information only (lab decision 2026-11-10)
# optional, per study: a CHECK when the BIANCA mask removes more than this share of the WMH (subjective: set it from the
# dataset and the question; empty = off)
BIANCA_CHECK = os.environ.get("BIANCA_EXCLUDED_CHECK_PERCENT", "").strip()


def rows_of(config):
    out = []
    for i, r in enumerate(csv.DictReader(open(config), delimiter="\t"), 1):
        r["row"], r["tag"] = i, f"sub-{r['sub']}_ses-{r['ses']}"
        out.append(r)
    return out


def num(v):
    try:
        x = float(v)
        return x if math.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def robust(values, direction, z=3.5, min_n=10):
    """indices of within-dataset robust outliers (original step 6 rule)."""
    ok = [(i, v) for i, v in values if v is not None]
    if len(ok) < min_n:
        return {}
    med = statistics.median(v for _, v in ok)
    mad = statistics.median(abs(v - med) for _, v in ok)
    if mad == 0:
        return {}
    out = {}
    for i, v in ok:
        rz = 0.67448975 * (v - med) / mad
        if (rz < -z) if direction == "low" else (rz > z):
            out[i] = rz
    return out


def lobar_outside(base):
    """% of the WMH outside the MNI lobar atlas (region 'unlabeled' / total), or None."""
    p = Path(base) / "regional_stats" / "wmh_mni_lobar_stats.csv"
    if not p.exists():
        return None
    try:   # columns compartment, kind, structure, wmh_voxels, wmh_mm3 (mni_lobar_wmh.py count); compartment "all"
        d = {r["structure"]: r for r in csv.DictReader(open(p)) if r.get("compartment") == "all"}
        tot, unl = num(d.get("total", {}).get("wmh_voxels")), num(d.get("unlabeled", {}).get("wmh_voxels"))
        return 100.0 * unl / tot if tot and unl is not None else None
    except Exception:
        return None


def figure(base, out):
    """Stack the original snapshots of a session into one picture (for the AI review and the person)."""
    from PIL import Image, ImageDraw
    ims = []
    for key, label in SNAPS:
        p = Path(base) / "qc" / f"{key}.png"
        if p.exists():
            try:
                ims.append((label, Image.open(p).convert("RGB")))
            except Exception:
                pass
    if not ims:
        return ""
    w = max(i.width for _, i in ims)
    pad = 22
    canvas = Image.new("RGB", (w, sum(i.height + pad for _, i in ims)), "black")
    y = 0
    draw = ImageDraw.Draw(canvas)
    for label, im in ims:
        draw.text((6, y + 4), label, fill=(255, 255, 0))
        canvas.paste(im, (0, y + pad))
        y += im.height + pad
    if canvas.width > 1400:
        canvas = canvas.resize((1400, int(canvas.height * 1400 / canvas.width)))
    out.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out, optimize=True)
    return str(out)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--preflight", default="")
    ap.add_argument("--selection", default="")
    ap.add_argument("--reports", default="")
    a = ap.parse_args()
    out = Path(a.out)
    (out / "figures").mkdir(parents=True, exist_ok=True)
    recs = []
    for r in rows_of(a.config):
        j = Path(r["base"]) / "qc" / "qc_metrics.json"
        rec = {"row": r["row"], "session": r["tag"], "sub": r["sub"], "ses": r["ses"], "base": r["base"],
               "checks": {}, "metrics": {}, "done": False}
        if j.exists() and (Path(r["base"]) / "regional_stats" / "wmh_summary.csv").exists():
            try:
                d = json.load(open(j))
                rec["checks"], rec["metrics"] = d.get("checks", {}), d.get("metrics", {})
                # finished = what lib/common.sh wmh_done says: QC complete AND LST-AI with the fixed registration
                # (outputs of an older method are stale, e.g. while a rerun is under way or after it failed)
                stamp = Path(r["base"]) / "lst_ai" / "lst_ai_method.txt"
                s3 = Path(r["base"]) / "registrations" / "step3_method.txt"
                fresh = (stamp.exists() and "greedy_affine_jitter=0" in stamp.read_text().split() and s3.exists()
                         and s3.stat().st_mtime >= stamp.stat().st_mtime and j.stat().st_mtime >= s3.stat().st_mtime)
                rec["done"] = rec["checks"].get("qc_complete") == "PASS" and fresh
            except Exception as e:
                rec["checks"] = {"qc_json": f"FAIL - unreadable qc_metrics.json ({e})"}
                rec["done"] = True
        summ = Path(r["base"]) / "regional_stats" / "wmh_summary.csv"
        if summ.exists():
            try:
                rec["summary"] = next(csv.DictReader(open(summ)))
            except StopIteration:
                rec["summary"] = {}
        recs.append(rec)
    done = [x for x in recs if x["done"]]
    idx = list(range(len(done)))
    extra = {i: [] for i in idx}
    for metric, direction, label in (("t1_mni_brain_dice", "low", "T1-to-MNI brain Dice"),
                                     ("t1_mni_jacobian_extreme_percent", "high", "extreme-Jacobian percentage")):
        for i, rz in robust([(i, num(done[i]["metrics"].get(metric))) for i in idx], direction).items():
            extra[i].append(f"{metric}_dataset_outlier ({label}, robust z {rz:.2f})")
    vols = [(i, num(done[i]["metrics"].get("wmh_mm3"))) for i in idx]
    vv = [v for _, v in vols if v is not None]
    if len(vv) >= 3 and statistics.stdev(vv) > 0:
        mu, sd = statistics.mean(vv), statistics.stdev(vv)
        for i, v in vols:
            if v is not None and abs((v - mu) / sd) > 3:
                extra[i].append(f"wmh_volume_dataset_outlier (z {(v - mu) / sd:+.2f})")
    flags, ses_rows, review = [], [], []
    for i, rec in enumerate(done):
        c = rec["checks"]
        fails = [f"{k}: {v}" for k, v in c.items() if "FAIL" in str(v)]
        # the BIANCA-removed share is information, not QC (see the module help); its FAIL (mask missing) still counts
        warns = [f"{k}: {v}" for k, v in c.items() if "WARN" in str(v) and k not in NOT_QC] + extra[i]
        bp = num(rec["metrics"].get("bianca_excluded_wmh_percent"))
        if BIANCA_CHECK and bp is not None and bp > float(BIANCA_CHECK):
            warns.append(f"bianca_excluded_share: {bp:.1f} % of WMH removed by the BIANCA mask "
                         f"(> {BIANCA_CHECK} %, study setting BIANCA_EXCLUDED_CHECK_PERCENT)")
        lo = lobar_outside(rec["base"])
        if lo is not None and lo > 5:
            warns.append(f"lobar_outside_atlas: {lo:.1f} % of WMH outside the MNI lobar atlas (> 5 %)")
        sev = "FAIL" if fails else ("CHECK" if warns else "OK")
        fig = ""
        if sev != "OK" or os.environ.get("FIGURES_ALL", "1") == "1":
            fig = figure(rec["base"], out / "figures" / f"{rec['session']}.png")
        fl = "; ".join(fails + warns)
        flags.append([rec["session"], rec["sub"], rec["ses"], sev, fl, os.path.relpath(fig, out) if fig else ""])
        if sev != "OK":
            review.append([rec["session"], sev, fl, os.path.relpath(fig, out) if fig else "", "", ""])
        m = dict(rec["metrics"])
        m.update({f"summary_{k}": v for k, v in rec.get("summary", {}).items() if k != "subject"})
        m["lobar_outside_atlas_percent"] = "" if lo is None else f"{lo:.3f}"
        ses_rows.append({"session": rec["session"], "sub": rec["sub"], "ses": rec["ses"], "severity": sev, **m})
    for rec in recs:
        if not rec["done"]:
            flags.append([rec["session"], rec["sub"], rec["ses"], "NOT_DONE",
                          "no finished WMH outputs (see the failure review / logs of row %d)" % rec["row"], ""])
    with open(out / "qc_flags.tsv", "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["session", "sub", "ses", "severity", "flags", "figure"])
        w.writerows(flags)
    keys = []
    for r in ses_rows:
        keys += [k for k in r if k not in keys]
    with open(out / "qc_sessions.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=keys, delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(ses_rows)
    with open(out / "ai_review_list.tsv", "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["session", "severity", "review_flags", "figure", "ai_verdict", "ai_note"])
        w.writerows(review)
    # notes for the known issues: pre-flight warnings / errors and the input choices (known_issues.py --manual)
    notes = []
    if a.preflight and os.path.isfile(a.preflight):
        for r in csv.DictReader(open(a.preflight), delimiter="\t"):
            if not r.get("sub"):
                continue
            tag = f"sub-{r['sub']}_ses-{r['ses']}"
            if r["severity"] == "ERROR":
                notes.append({"category": "not_processed", "bids_session": tag, "issue": f"pre-flight {r['code']}: {r['detail']}",
                              "effect_in_package": "session not in the package (raw input unusable)",
                              "evidence": os.path.basename(a.preflight), "to_check": "fix or re-download the raw image"})
            elif r["severity"] == "WARN":
                notes.append({"category": f"preflight_{r['code']}", "bids_session": tag, "issue": r["detail"],
                              "effect_in_package": "processed; result may be less reliable",
                              "evidence": os.path.basename(a.preflight), "to_check": "analysis: decide whether to use it"})
    if a.selection and os.path.isfile(a.selection):
        for r in csv.DictReader(open(a.selection), delimiter="\t"):
            if r["result"] == "row" and (r["t1w_rule"].startswith(("auto", "override")) or r["flair_rule"].startswith(("auto", "override"))):
                notes.append({"category": "input_choice", "bids_session": f"sub-{r['sub']}_ses-{r['ses']}",
                              "issue": f"T1w {r['t1w']} ({r['t1w_rule']}); FLAIR {r['flair']} ({r['flair_rule']})",
                              "effect_in_package": "one of several images used", "evidence": os.path.basename(a.selection),
                              "to_check": "-"})
    with open(out / "notes_known_issues.tsv", "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["category", "bids_session", "issue", "effect_in_package", "evidence", "to_check"],
                           delimiter="\t", lineterminator="\n")
        w.writeheader()
        w.writerows(notes)
    n = {s: sum(1 for f in flags if f[3] == s) for s in ("OK", "CHECK", "FAIL", "NOT_DONE")}
    rep = Path(a.reports) if a.reports else None
    links = ""
    if rep:
        links = " ".join(f'<a href="{os.path.relpath(rep / h, out)}">{h}</a>' for h in ("qc_report.html", "reg_qc.html")
                         if (rep / h).exists())
    trs = "\n".join(f"<tr><td>{f[0]}</td><td class='{f[3]}'>{f[3]}</td><td>{f[4]}</td><td>"
                    + (f"<a href='{f[5]}'>figure</a>" if f[5] else "") + "</td></tr>"
                    for f in sorted(flags, key=lambda f: ({"FAIL": 0, "NOT_DONE": 1, "CHECK": 2, "OK": 3}[f[3]], f[0])))
    (out / "index.html").write_text(f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>WMH QC</title>
<style>body{{font-family:sans-serif}} td{{border-bottom:1px solid #ddd;padding:3px 8px;vertical-align:top}}
.FAIL{{color:#b00;font-weight:bold}} .CHECK{{color:#b60}} .OK{{color:#070}} .NOT_DONE{{color:#555}}</style></head><body>
<h2>WMH automatic QC</h2><p>OK {n['OK']}, CHECK {n['CHECK']}, FAIL {n['FAIL']}, NOT_DONE {n['NOT_DONE']}. {links}</p>
<table><tr><th>session</th><th>severity</th><th>flags</th><th>figure</th></tr>{trs}</table></body></html>
""")
    (out / "README_qc.md").write_text(f"""# WMH automatic QC

Sessions: OK {n['OK']}, CHECK {n['CHECK']}, FAIL {n['FAIL']}, NOT_DONE {n['NOT_DONE']}.

- `qc_flags.tsv`: one row per session (severity FAIL / CHECK / OK / NOT_DONE and why). The rules are the original
  WMH pipeline's review triggers (step 5 checks, step 6 within-dataset outliers); they are not exclusion rules. The
  share of the WMH removed by the BIANCA mask is not a QC criterion by default (lab decision 2026-11-10; the original
  10 % is subjective): see qc_sessions.tsv; a study sets its own threshold with BIANCA_EXCLUDED_CHECK_PERCENT.
- `qc_sessions.tsv`: every per-session metric (WMH volumes, registration metrics, BIANCA fractions).
- `ai_review_list.tsv`: every FAIL and CHECK with its figure; the AI review writes `ai_review.tsv` (session,
  ai_verdict, failed_layers: wmh = segmentation, flair_t1 = FLAIR->T1, mni = T1->MNI, atlas = JHU / bullseye labels).
- `figures/<session>.png`: the original snapshots of the session, stacked.
- `qc_report.html` (original step 6) and `reg_qc.html` (original step 7, every session; ratings can be exported as
  registration_qc_ratings.tsv) are in the reports folder.
""")
    print(f"QC: OK {n['OK']}, CHECK {n['CHECK']}, FAIL {n['FAIL']}, NOT_DONE {n['NOT_DONE']} -> {out}")


if __name__ == "__main__":
    sys.exit(main())
