#!/usr/bin/env python3
# Copied unchanged (apart from this note) from original/scripts/07_reg_qc.py (lab WMH pipeline, release 2026-10-26).
# Run by 02_finish/finish.sbatch with WMH_PIPELINE_CONFIG = a generated config: DERIV_ROOT/<DATASET>/<session tag>
# links to the session bases, the manifests list the finished sessions (site = dataset, subject = sub-X_ses-Y).
"""
07_reg_qc.py
Generates a focused HTML page for human review of FLAIR->T1, T1->MNI,
and JHU-atlas registration. Raw translation is shown only as information and
is never used by this script to flag a subject.

Usage:
    python scripts/07_reg_qc.py
    python scripts/07_reg_qc.py --scope flagged

Output:
    <DERIV_ROOT>/group_stats/reg_qc.html
"""

import os, sys, json, argparse, csv, math, statistics
from pathlib import Path
from urllib.parse import quote

# ── Args ──────────────────────────────────────────────────────────────────────
parser = argparse.ArgumentParser()
parser.add_argument(
    "--scope", choices=("all", "flagged"), default="all",
    help="Review all subjects (default) or only automated registration WARN/FAIL records",
)
args = parser.parse_args()

# ── Load config ───────────────────────────────────────────────────────────────
CFG_PATH = Path(os.environ.get(
    "WMH_PIPELINE_CONFIG",
    Path(__file__).resolve().parent.parent / "config" / "pipeline.cfg",
))

def load_cfg(path):
    cfg = {}
    with open(path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            v = v.split("#")[0].strip().strip('"').strip("'")
            cfg[k.strip()] = v
    return cfg

cfg = load_cfg(CFG_PATH)
DERIV_ROOT = Path(cfg["DERIV_ROOT"])
COHORT_MANIFEST = Path(cfg.get("ANALYSIS_MANIFEST", cfg["INPUT_MANIFEST"]))
OUT_HTML = DERIV_ROOT / "group_stats" / "reg_qc.html"
OUT_SUBLIST = DERIV_ROOT / "group_stats" / "reg_qc_flagged_subjects.tsv"
OUT_HTML.parent.mkdir(parents=True, exist_ok=True)

if not COHORT_MANIFEST.exists():
    print(f"ERROR: Analysis manifest not found: {COHORT_MANIFEST}")
    print("Create the post-QC analysis manifest before generating group QC.")
    sys.exit(1)

with open(COHORT_MANIFEST, newline="") as f:
    input_rows = list(csv.DictReader(f, delimiter="\t"))

# ── Collect subjects ──────────────────────────────────────────────────────────
qc_records = []
for inputs in input_rows:
    jfile = DERIV_ROOT / inputs["site"] / inputs["subject"] / "qc" / "qc_metrics.json"
    if jfile.exists():
        with open(jfile) as f:
            qc_records.append((inputs, json.load(f)))

if not qc_records:
    print("No QC JSON files found. Run 05_qc.sh first.")
    sys.exit(1)

def add_site_robust_outliers(records, metric, direction, label):
    by_site = {}
    for inputs, data in records:
        try:
            value = float(data.get("metrics", {}).get(metric))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            by_site.setdefault(inputs["site"], []).append((data, value))
    for site_records in by_site.values():
        if len(site_records) < 10:
            continue
        values = [value for _, value in site_records]
        median = statistics.median(values)
        mad = statistics.median(abs(value - median) for value in values)
        if mad == 0:
            continue
        for data, value in site_records:
            robust_z = 0.67448975 * (value - median) / mad
            is_outlier = robust_z < -3.5 if direction == "low" else robust_z > 3.5
            if is_outlier:
                data.setdefault("checks", {})[f"{metric}_site_outlier"] = (
                    f"WARN - {label} within-site outlier (robust z={robust_z:.2f})"
                )

add_site_robust_outliers(
    qc_records, "t1_mni_brain_dice", "low", "T1-to-MNI brain Dice"
)
add_site_robust_outliers(
    qc_records, "t1_mni_jacobian_extreme_percent", "high",
    "extreme-Jacobian percentage",
)

selected = []
print(f"Scanning {len(qc_records)} subjects...")

for inputs, d in qc_records:
    site = inputs["site"]
    subj = inputs["subject"]
    session = inputs["session"]
    metrics = d.get("metrics", {})
    checks  = d.get("checks", {})
    trans = metrics.get("flair2t1_translation_mm")

    try:
        trans_val = float(trans)
    except (TypeError, ValueError):
        trans_val = None

    registration_keys = (
        "flair2t1_reg", "t12mni_reg", "t1_mni_brain_overlap",
        "t1_mni_jacobian", "flair_in_t1", "t1_in_mni", "jhu_labels_t1", "jhu_labels_flair",
        "bullseye_labels_flair",
        "t1_mni_brain_dice_site_outlier",
        "t1_mni_jacobian_extreme_percent_site_outlier",
    )
    reg_messages = {key: str(checks.get(key, "NOT ASSESSED"))
                    for key in registration_keys}
    is_flagged = any(
        "WARN" in value or "FAIL" in value
        for value in reg_messages.values()
    )
    if args.scope == "flagged" and not is_flagged:
        continue

    print(f"  Selected: {site}/{subj}/{session}  (automated_flag={is_flagged})")

    images = d.get("images", {})

    def load_png(key):
        path = Path(images.get(key, "")) if images.get(key) else None
        if not path or not path.exists():
            return ""
        try:
            relative = os.path.relpath(path, OUT_HTML.parent)
            return quote(Path(relative).as_posix(), safe="/")
        except Exception:
            return ""

    snap_flair_t1 = load_png("flair_t1_alignment")
    snap_t1_mni = load_png("t1_mni_alignment")
    snap_jhu_flair = load_png("jhu_flair_alignment")
    snap_bullseye_flair = load_png("bullseye_flair_alignment")

    try:
        vol = f"{float(metrics.get('wmh_mm3', 0)):.0f} mm³"
    except Exception:
        vol = "—"

    selected.append({
        "site":       site,
        "subj":       subj,
        "session":    session,
        "trans":      f"{trans_val:.1f} mm" if trans_val is not None else "N/A",
        "flagged": is_flagged,
        "reg_messages": reg_messages,
        "snap_flair_t1": snap_flair_t1,
        "snap_t1_mni": snap_t1_mni,
        "snap_jhu_flair": snap_jhu_flair,
        "snap_bullseye_flair": snap_bullseye_flair,
        "brain_dice": metrics.get("t1_mni_brain_dice", "N/A"),
        "jac_extreme": metrics.get("t1_mni_jacobian_extreme_percent", "N/A"),
        "wmh_mm3":    vol,
    })

print(f"\n{len(selected)} subjects selected ({sum(s['flagged'] for s in selected)} automated flags).")

# ── Build HTML ────────────────────────────────────────────────────────────────
def snap_html(src, label):
    if src:
        return f'<div class="snap"><div class="snap-label">{label}</div><img src="{src}" loading="lazy"/></div>'
    return f'<div class="snap missing"><div class="snap-label">{label}</div><div class="msg">not available</div></div>'

rows = ""
for s in selected:
    all_messages = " | ".join(f"{key}: {value}" for key, value in s["reg_messages"].items())
    cls = "warn" if s["flagged"] else "pass"
    rows += f"""
    <div class="subj-card {cls}" data-subject="{s['site']}/{s['subj']}/{s['session']}">
      <div class="subj-header">
        <span class="subj-id">{s['site']} / {s['subj']} / {s['session']}</span>
        <span class="pill {cls}">{'AUTOMATED FLAG' if s['flagged'] else 'NO AUTOMATED FLAG'}</span>
        <span class="vol">FLAIR→T1 translation (info only): {s['trans']}</span>
        <span class="vol">T1→MNI brain Dice: {s['brain_dice']}</span>
        <span class="vol">extreme Jacobian: {s['jac_extreme']}%</span>
        <span class="vol">WMH: {s['wmh_mm3']}</span>
      </div>
      <div class="snaps">
        {snap_html(s['snap_flair_t1'], 'T1 + registered FLAIR anatomical edges')}
        {snap_html(s['snap_t1_mni'], 'Warped T1 + MNI anatomical edges')}
        {snap_html(s['snap_jhu_flair'], 'Native FLAIR + transformed JHU labels used for measurement')}
        {snap_html(s['snap_bullseye_flair'], 'Native FLAIR + subject-specific bullseye parcels')}
      </div>
      <div class="review-row">
        <label>FLAIR→T1 <select data-domain="flair_t1"><option>Unrated</option><option>Pass</option><option>Fail</option><option>Uncertain</option></select></label>
        <label>T1→MNI <select data-domain="t1_mni"><option>Unrated</option><option>Pass</option><option>Fail</option><option>Uncertain</option></select></label>
        <label>JHU overlay <select data-domain="jhu"><option>Unrated</option><option>Pass</option><option>Fail</option><option>Uncertain</option></select></label>
        <label class="comment-label">Comment <input data-domain="comment" type="text" placeholder="optional note"/></label>
      </div>
      <details><summary>Automated evidence</summary><pre>{all_messages}</pre></details>
    </div>"""

if not rows:
    rows = '<p style="color:#8b949e;font-family:monospace;padding:32px">No subjects matched the selected scope.</p>'

html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<title>FLAIR→T1 Registration QC</title>
<style>
  :root {{
    --bg:#0d1117; --bg2:#161b22; --border:#30363d;
    --text:#c9d1d9; --dim:#8b949e;
    --warn:#d29922; --fail:#f85149; --accent:#4fc3f7;
    --mono:'IBM Plex Mono',monospace;
  }}
  * {{ box-sizing:border-box; margin:0; padding:0; }}
  body {{ background:var(--bg); color:var(--text); font-family:var(--mono); font-size:13px; }}
  .header {{ background:var(--bg2); border-bottom:1px solid var(--border);
             padding:24px 40px; position:sticky; top:0; z-index:10; }}
  .header h1 {{ color:var(--accent); font-size:16px; }}
  .header .sub {{ color:var(--dim); font-size:11px; margin-top:4px; }}
  .main {{ padding:32px 40px; max-width:1600px; margin:0 auto; }}
  .subj-card {{ background:var(--bg2); border:1px solid var(--border);
                border-radius:8px; margin-bottom:24px; overflow:hidden; }}
  .subj-card.pass {{ border-left:4px solid #3fb950; }}
  .subj-card.warn {{ border-left:4px solid var(--warn); }}
  .subj-card.fail {{ border-left:4px solid var(--fail); }}
  .subj-header {{ display:flex; align-items:center; gap:16px; padding:12px 20px;
                  flex-wrap:wrap; border-bottom:1px solid var(--border); }}
  .subj-id {{ color:var(--accent); font-size:14px; font-weight:600; min-width:120px; }}
  .pill {{ padding:3px 10px; border-radius:4px; font-size:11px; font-weight:700; }}
  .pill.warn {{ color:var(--warn); background:rgba(210,153,34,.12); border:1px solid var(--warn); }}
  .pill.pass {{ color:#3fb950; background:rgba(63,185,80,.12); border:1px solid #3fb950; }}
  .pill.fail {{ color:var(--fail); background:rgba(248,81,73,.12); border:1px solid var(--fail); }}
  .vol {{ color:var(--dim); font-size:11px; }}
  .msg-text {{ color:var(--dim); font-size:11px; margin-left:auto; }}
  .snaps {{ display:grid; grid-template-columns:repeat(3, 1fr); }}
  .snap {{ border-right:1px solid var(--border); }}
  .snap:last-child {{ border-right:none; }}
  .snap-label {{ padding:6px 12px; font-size:10px; color:var(--dim);
                 background:#1c2128; border-bottom:1px solid var(--border);
                 letter-spacing:0.5px; }}
  .snap img {{ width:100%; display:block; background:#000; }}
  .snap.missing {{ padding:40px; text-align:center; color:var(--dim); }}
  .msg {{ font-size:11px; }}
  .review-row {{ display:flex; gap:18px; flex-wrap:wrap; padding:12px 20px; border-top:1px solid var(--border); }}
  .review-row label {{ color:var(--dim); font-size:11px; }}
  .review-row select, .review-row input {{ margin-left:6px; background:var(--bg); color:var(--text); border:1px solid var(--border); padding:4px; }}
  .comment-label {{ flex:1; }}
  .comment-label input {{ width:70%; }}
  details {{ padding:8px 20px 14px; color:var(--dim); }}
  details pre {{ white-space:pre-wrap; margin-top:8px; font-size:10px; }}
  .export {{ margin-left:auto; background:var(--accent); color:#000; border:0; padding:6px 12px; border-radius:4px; cursor:pointer; font-family:var(--mono); }}
  @media (max-width:1000px) {{ .snaps {{ grid-template-columns:1fr; }} }}
</style>
</head>
<body>
<div class="header">
  <h1>Registration QC: FLAIR → T1 → MNI and JHU</h1>
  <div class="sub">{len(selected)} subjects shown &nbsp;·&nbsp; scope: {args.scope} &nbsp;·&nbsp; translations are informational only</div>
  <button class="export" onclick="exportRatings()">Export ratings TSV</button>
</div>
<div class="main">
{rows}
</div>
<script>
const storageKey = 'wmh-registration-qc-v2';
const saved = JSON.parse(localStorage.getItem(storageKey) || '{{}}');
document.querySelectorAll('.subj-card').forEach(card => {{
  const subject = card.dataset.subject;
  card.querySelectorAll('[data-domain]').forEach(input => {{
    const key = subject + '|' + input.dataset.domain;
    if (saved[key] !== undefined) input.value = saved[key];
    input.addEventListener('change', () => {{
      saved[key] = input.value;
      localStorage.setItem(storageKey, JSON.stringify(saved));
    }});
  }});
}});
function exportRatings() {{
  const lines = ['site\\tsubject\\tsession\\tflair_to_t1\\tt1_to_mni\\tjhu_overlay\\tcomment'];
  document.querySelectorAll('.subj-card').forEach(card => {{
    const parts = card.dataset.subject.split('/');
    const value = domain => (card.querySelector(`[data-domain="${{domain}}"]`).value || '').replace(/\\t|\\n/g, ' ');
    lines.push([...parts, value('flair_t1'), value('t1_mni'), value('jhu'), value('comment')].join('\\t'));
  }});
  const blob = new Blob([lines.join('\\n') + '\\n'], {{type:'text/tab-separated-values'}});
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = 'registration_qc_ratings.tsv';
  link.click();
  URL.revokeObjectURL(link.href);
}}
</script>
</body>
</html>"""

with open(OUT_HTML, "w") as f:
    f.write(html)

with open(OUT_SUBLIST, "w") as f:
    f.write("site\tsubject\tsession\n")
    for s in selected:
        if s["flagged"]:
            f.write(f"{s['site']}\t{s['subj']}\t{s['session']}\n")

print(f"Report written to:\n  {OUT_HTML}")
print(f"Flagged subject list:\n  {OUT_SUBLIST}")
