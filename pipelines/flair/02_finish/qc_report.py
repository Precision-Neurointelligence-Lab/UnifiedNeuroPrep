#!/usr/bin/env python3
# Copied unchanged (apart from this note) from original/scripts/06_qc_report.py (lab WMH pipeline, release 2026-10-26).
# Run by 02_finish/finish.sbatch with WMH_PIPELINE_CONFIG = a generated config: DERIV_ROOT/<DATASET>/<session tag>
# links to the session bases, the manifests list the finished sessions (site = dataset, subject = sub-X_ses-Y).
"""
06_qc_report.py
Reads per-subject QC JSON files from Step 5 and generates
an HTML QC report with linked, lazy-loaded QC images:
  - Summary table (all subjects, pass/warn/fail badges)
  - WMH volume distribution plot
  - Per-subject expandable panels with snapshots + metrics
  - Site-specific WMH outlier flagging
  - Separate FLAIR-to-T1, T1-to-MNI and atlas registration evidence

Usage:
    python scripts/06_qc_report.py

Output:
    <DERIV_ROOT>/group_stats/qc_report.html
"""

import os, sys, json, math, statistics, csv
from html import escape
from pathlib import Path
from urllib.parse import quote

# ── Load config ──────────────────────────────────────────────────────────────
CFG_PATH = Path(os.environ.get(
    "WMH_PIPELINE_CONFIG",
    Path(__file__).resolve().parent.parent / "config" / "pipeline.cfg",
))

def load_cfg(cfg_path):
    cfg = {}
    with open(cfg_path) as f:
        for line in f:
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            k, _, v = line.partition("=")
            v = v.strip()
            if ' #' in v:
                v = v[:v.index(' #')]
            cfg[k.strip()] = v.strip().strip('"').strip("'")
    return cfg

cfg = load_cfg(CFG_PATH)
DERIV_ROOT = Path(cfg["DERIV_ROOT"])
COHORT_MANIFEST = Path(cfg.get("ANALYSIS_MANIFEST", cfg["INPUT_MANIFEST"]))
OUT_HTML = DERIV_ROOT / "group_stats" / "qc_report.html"
OUT_HTML.parent.mkdir(parents=True, exist_ok=True)

# ── Load site/subject/session records ─────────────────────────────────────────
if not COHORT_MANIFEST.exists():
    sys.exit(f"ERROR: Analysis manifest not found: {COHORT_MANIFEST}")
with open(COHORT_MANIFEST, newline="") as f:
    subjects = list(csv.DictReader(f, delimiter="\t"))

# ── Load per-subject QC JSON ──────────────────────────────────────────────────
qc_data = []
for record in subjects:
    site = record["site"]
    subj = record["subject"]
    session = record["session"]
    jfile = DERIV_ROOT / site / subj / "qc" / "qc_metrics.json"
    if jfile.exists():
        with open(jfile) as f:
            data = json.load(f)
        # The manifest is authoritative, including for QC JSON generated before
        # multi-site support was added.
        data["site"] = site
        data["subject"] = subj
        data["session"] = session
        if data.get("checks", {}).get("qc_complete") != "PASS":
            data.setdefault("checks", {})["qc_complete"] = (
                "FAIL - Step 5 did not reach successful completion"
            )
        qc_data.append(data)
    else:
        qc_data.append({
            "site": site,
            "subject": subj,
            "session": session,
            "checks": {"all_files": "FAIL - QC not run"},
            "metrics": {},
            "images": {}
        })

# ── Site-specific registration outliers ──────────────────────────────────────
# Fixed thresholds in Step 5 catch gross failures. This second layer catches a
# subject that is unusual relative to the same site's acquisition distribution.
def add_site_robust_outliers(records, metric, direction, label):
    by_site = {}
    for data in records:
        value = data.get("metrics", {}).get(metric)
        try:
            value = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(value):
            by_site.setdefault(data["site"], []).append((data, value))

    for site_records in by_site.values():
        # Small cohorts do not provide a stable empirical reference.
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
                    f"WARN - {label} is a within-site robust outlier "
                    f"(value={value:.4g}, robust z={robust_z:.2f})"
                )

add_site_robust_outliers(
    qc_data, "t1_mni_brain_dice", "low", "T1-to-MNI brain Dice"
)
add_site_robust_outliers(
    qc_data, "t1_mni_jacobian_extreme_percent", "high",
    "extreme-Jacobian percentage",
)
add_site_robust_outliers(
    qc_data, "bianca_excluded_wmh_percent", "high",
    "BIANCA-excluded WMH percentage",
)

# ── Outlier detection on WMH volume ──────────────────────────────────────────
wmh_vols = []
for d in qc_data:
    v = d.get("metrics", {}).get("wmh_mm3")
    wmh_vols.append(float(v) if v not in (None, "NA", "") else None)

valid_vols = [v for v in wmh_vols if v is not None]
mu = statistics.mean(valid_vols) if valid_vols else None
sd = statistics.stdev(valid_vols) if len(valid_vols) >= 2 else None

# Scanner/site effects can shift volume distributions. Calculate outlier
# z-scores within site so SU and RU are never treated as one scanner cohort.
zscores = [None] * len(wmh_vols)
site_indices = {}
for idx, d in enumerate(qc_data):
    site_indices.setdefault(d["site"], []).append(idx)
for indices in site_indices.values():
    site_vols = [wmh_vols[i] for i in indices if wmh_vols[i] is not None]
    if len(site_vols) < 3:
        continue
    site_mu = statistics.mean(site_vols)
    site_sd = statistics.stdev(site_vols)
    if site_sd > 0:
        for i in indices:
            if wmh_vols[i] is not None:
                zscores[i] = (wmh_vols[i] - site_mu) / site_sd

# ── Image path relative to report ────────────────────────────────────────────
# Do not base64-embed the cohort's PNGs. Embedding duplicates every image in
# Python strings and can exceed tens of GB for a large cohort. Relative links
# keep report generation memory-bounded and remain portable when the derivative
# tree is copied with its directory structure intact.
def image_src(path):
    try:
        relative = os.path.relpath(Path(path), OUT_HTML.parent)
        return quote(Path(relative).as_posix(), safe="/")
    except Exception:
        return ""

# ── Per-subject status ────────────────────────────────────────────────────────
def subject_status(d, zscore):
    checks = d.get("checks", {})
    vals   = list(checks.values())
    if any("FAIL" in str(v) for v in vals):
        return "FAIL"
    if any("WARN" in str(v) for v in vals):
        return "WARN"
    if zscore is not None and abs(zscore) > 3:
        return "WARN"
    return "PASS"

statuses = [subject_status(d, z) for d, z in zip(qc_data, zscores)]
n_pass = statuses.count("PASS")
n_warn = statuses.count("WARN")
n_fail = statuses.count("FAIL")

# ── Sparkline data for WMH distribution (inline SVG) ─────────────────────────
def make_histogram_svg(values, width=560, height=80):
    vals = [v for v in values if v is not None]
    if not vals:
        return ""
    n_bins = min(20, max(5, len(vals) // 3))
    mn, mx = min(vals), max(vals)
    if mx == mn:
        mx = mn + 1
    bins = [0] * n_bins
    for v in vals:
        idx = min(int((v - mn) / (mx - mn) * n_bins), n_bins - 1)
        bins[idx] += 1
    max_count = max(bins) or 1
    bar_w = width / n_bins
    pad = 4
    bars = ""
    for i, count in enumerate(bins):
        bh = max(2, (count / max_count) * (height - pad * 2))
        x  = i * bar_w + 1
        y  = height - pad - bh
        bars += f'<rect x="{x:.1f}" y="{y:.1f}" width="{bar_w-2:.1f}" height="{bh:.1f}" rx="2" fill="#4fc3f7" opacity="0.85"/>'
    # mean line
    mean_x = (statistics.mean(vals) - mn) / (mx - mn) * width
    bars += f'<line x1="{mean_x:.1f}" y1="{pad}" x2="{mean_x:.1f}" y2="{height-pad}" stroke="#ff7043" stroke-width="2" stroke-dasharray="4,2"/>'
    label_mn = f"{mn/1000:.1f}cc" if mx > 5000 else f"{mn:.0f}mm³"
    label_mx = f"{mx/1000:.1f}cc" if mx > 5000 else f"{mx:.0f}mm³"
    return f'''<svg viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" style="width:100%;max-width:{width}px">
  {bars}
  <text x="2" y="{height}" font-size="9" fill="#90a4ae">{label_mn}</text>
  <text x="{width-2}" y="{height}" font-size="9" fill="#90a4ae" text-anchor="end">{label_mx}</text>
</svg>'''

hist_svg = make_histogram_svg(wmh_vols)

# ── Build subject rows for summary table ─────────────────────────────────────
def badge(status):
    colors = {"PASS": ("#1b5e20","#a5d6a7"), "WARN": ("#4a2c00","#ffcc80"), "FAIL": ("#4a0000","#ef9a9a")}
    bg, fg = colors.get(status, ("#222","#ccc"))
    return f'<span class="badge" style="background:{bg};color:{fg}">{status}</span>'

def fmt_vol(v):
    if v is None or v == "":
        return "—"
    try:
        v = float(v)
        return f"{v/1000:.2f} cc" if v > 5000 else f"{v:.0f} mm³"
    except:
        return str(v)

def fmt_z(z):
    if z is None:
        return "—"
    flag = " ⚠" if abs(z) > 3 else ""
    return f"{z:+.2f}{flag}"

def fmt(v):
    try:
        return f"{float(v):.1f}"
    except:
        return str(v) if v else "—"

def fmt_pct(v):
    try:
        return f"{float(v):.1f}%"
    except (TypeError, ValueError):
        return "—"

# ── Build per-subject detail panel ────────────────────────────────────────────
def build_detail(d, idx):
    checks  = d.get("checks", {})
    metrics = d.get("metrics", {})
    images  = d.get("images", {})

    # Checks table
    check_rows = ""
    for k, v in checks.items():
        v = str(v)
        if "FAIL" in v:
            cls, icon = "fail", "✗"
        elif "WARN" in v:
            cls, icon = "warn", "⚠"
        elif "INFO" in v:
            cls, icon = "info", "ℹ"
        else:
            cls, icon = "pass", "✓"
        check_rows += f'<tr class="{cls}"><td>{icon}</td><td>{k}</td><td>{v}</td></tr>'

    # Metrics table
    metric_rows = ""
    for k, v in metrics.items():
        try:
            v_fmt = f"{float(v):.3f}"
        except:
            v_fmt = str(v)
        metric_rows += f"<tr><td>{k}</td><td>{v_fmt}</td></tr>"

    # Image panels
    img_panels = ""
    img_labels = {
        "flair_wmh_overlay":  "FLAIR + all WMH (primary)",
        "flair_bianca_retained_overlay": "FLAIR + WMH retained by BIANCA mask",
        "flair_bianca_excluded_overlay": "FLAIR + WMH excluded by BIANCA mask",
        "t1_wmh_overlay":     "T1 + WMH mask (after reg)",
        "flair_t1_alignment": "T1 + registered FLAIR edges",
        "t1_in_mni":          "T1-in-MNI + WMH",
        "t1_mni_alignment":   "T1-in-MNI + MNI anatomical edges",
        "jhu_flair_alignment": "Native FLAIR + transformed JHU labels",
        "bullseye_flair_alignment": "Native FLAIR + subject-specific bullseye parcels"
    }
    for key, label in img_labels.items():
        path = images.get(key, "")
        if path and os.path.exists(path):
            src = image_src(path)
            img_panels += f'''
            <div class="img-panel">
              <div class="img-label">{label}</div>
              <img src="{src}" alt="{label}" loading="lazy"/>
            </div>'''
        else:
            img_panels += f'<div class="img-panel missing"><div class="img-label">{label}</div><div class="missing-msg">Image not found</div></div>'

    return f'''
    <div class="detail-inner">
      <div class="detail-col">
        <h4>Checks</h4>
        <table class="check-table"><tbody>{check_rows}</tbody></table>
        <h4 style="margin-top:16px">Metrics</h4>
        <table class="metric-table"><tbody>{metric_rows}</tbody></table>
      </div>
      <div class="detail-snapshots">
        <h4>Snapshots</h4>
        <div class="img-grid">{img_panels}</div>
      </div>
    </div>'''

# Need to reorder — build detail after defining the function
summary_rows = ""
for i, (d, z, st) in enumerate(zip(qc_data, zscores, statuses)):
    subj  = d["subject"]
    vol   = d.get("metrics", {}).get("wmh_mm3")
    trans = d.get("metrics", {}).get("flair2t1_translation_mm", "—")
    brain_dice = d.get("metrics", {}).get("t1_mni_brain_dice", "—")
    bianca_excluded = d.get("metrics", {}).get("bianca_excluded_wmh_percent", "—")
    checks = d.get("checks", {})
    fail_checks = [(k, str(v)) for k, v in checks.items() if "FAIL" in str(v)]
    warn_checks = [(k, str(v)) for k, v in checks.items() if "WARN" in str(v)]
    issue_lines = []
    for key, value in fail_checks:
        message = value.replace("FAIL - ", "", 1)
        issue_lines.append(
            f'<div class="issue-message fail"><strong>FAIL · {escape(key)}</strong>: '
            f'{escape(message)}</div>'
        )
    for key, value in warn_checks:
        message = value.replace("WARN - ", "", 1)
        issue_lines.append(
            f'<div class="issue-message warn"><strong>WARN · {escape(key)}</strong>: '
            f'{escape(message)}</div>'
        )
    # A within-site WMH-volume z score is a report-level warning and therefore
    # is not stored as a Step 5 check in qc_metrics.json.
    if z is not None and abs(z) > 3:
        issue_lines.append(
            f'<div class="issue-message warn"><strong>WARN · wmh_volume_site_outlier</strong>: '
            f'within-site z={z:.2f}</div>'
        )
    issues_html = "".join(issue_lines) or '<span class="no-issues">✓</span>'
    summary_rows += f'''
    <tr onclick="toggleSubject('s{i}')" class="subj-row {st.lower()}">
      <td>{badge(st)}</td>
      <td>{d["site"]}</td>
      <td class="subj-id">{d["subject"]}</td>
      <td>{d["session"]}</td>
      <td>{fmt_vol(vol)}</td>
      <td>{fmt_z(z)}</td>
      <td>{fmt(trans)} mm</td>
      <td>{fmt(brain_dice)}</td>
      <td>{fmt_pct(bianca_excluded)}</td>
      <td class="issues-cell">{issues_html}</td>
    </tr>
    <tr id="s{i}" class="detail-row" style="display:none">
      <td colspan="10">{build_detail(d, i)}</td>
    </tr>'''

# ── Compose HTML ─────────────────────────────────────────────────────────────
html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>WMH Pipeline QC Report</title>
<link href="https://fonts.googleapis.com/css2?family=IBM+Plex+Mono:wght@400;600&family=IBM+Plex+Sans:wght@300;400;600&display=swap" rel="stylesheet">
<style>
  :root {{
    --bg:        #0d1117;
    --bg2:       #161b22;
    --bg3:       #1c2128;
    --border:    #30363d;
    --text:      #c9d1d9;
    --text-dim:  #8b949e;
    --pass:      #3fb950;
    --warn:      #d29922;
    --fail:      #f85149;
    --accent:    #4fc3f7;
    --mono:      'IBM Plex Mono', monospace;
    --sans:      'IBM Plex Sans', sans-serif;
  }}

  * {{ box-sizing: border-box; margin: 0; padding: 0; }}

  body {{
    background: var(--bg);
    color: var(--text);
    font-family: var(--sans);
    font-size: 14px;
    line-height: 1.6;
    min-height: 100vh;
  }}

  /* ── Header ── */
  .header {{
    background: var(--bg2);
    border-bottom: 1px solid var(--border);
    padding: 28px 40px 24px;
    position: sticky;
    top: 0;
    z-index: 100;
    backdrop-filter: blur(8px);
  }}
  .header-inner {{
    max-width: 1400px;
    margin: 0 auto;
    display: flex;
    align-items: flex-end;
    gap: 40px;
    flex-wrap: wrap;
  }}
  .header h1 {{
    font-family: var(--mono);
    font-size: 18px;
    font-weight: 600;
    color: var(--accent);
    letter-spacing: -0.5px;
  }}
  .header .subtitle {{
    font-size: 12px;
    color: var(--text-dim);
    font-family: var(--mono);
    margin-top: 2px;
  }}
  .stat-pills {{
    display: flex;
    gap: 10px;
    margin-left: auto;
  }}
  .pill {{
    padding: 4px 14px;
    border-radius: 20px;
    font-family: var(--mono);
    font-size: 12px;
    font-weight: 600;
    border: 1px solid;
  }}
  .pill.pass {{ color: var(--pass); border-color: var(--pass); background: rgba(63,185,80,.08); }}
  .pill.warn {{ color: var(--warn); border-color: var(--warn); background: rgba(210,153,34,.08); }}
  .pill.fail {{ color: var(--fail); border-color: var(--fail); background: rgba(248,81,73,.08); }}

  /* ── Main layout ── */
  .main {{
    max-width: 1400px;
    margin: 0 auto;
    padding: 32px 40px;
  }}

  /* ── Section headings ── */
  .section-title {{
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 2px;
    text-transform: uppercase;
    color: var(--text-dim);
    margin-bottom: 14px;
    padding-bottom: 8px;
    border-bottom: 1px solid var(--border);
  }}

  /* ── Distribution card ── */
  .dist-card {{
    background: var(--bg2);
    border: 1px solid var(--border);
    border-radius: 8px;
    padding: 20px 24px;
    margin-bottom: 32px;
  }}
  .dist-card .dist-header {{
    display: flex;
    align-items: baseline;
    gap: 20px;
    margin-bottom: 12px;
  }}
  .dist-card .dist-title {{
    font-family: var(--mono);
    font-size: 13px;
    color: var(--text);
  }}
  .dist-card .dist-stats {{
    font-size: 12px;
    color: var(--text-dim);
    font-family: var(--mono);
  }}
  .dist-legend {{
    font-size: 11px;
    color: var(--text-dim);
    margin-top: 8px;
    font-family: var(--mono);
  }}
  .dist-legend span {{ color: #ff7043; }}

  /* ── Filter bar ── */
  .filter-bar {{
    display: flex;
    gap: 8px;
    margin-bottom: 14px;
    flex-wrap: wrap;
    align-items: center;
  }}
  .filter-btn {{
    padding: 5px 14px;
    border-radius: 6px;
    border: 1px solid var(--border);
    background: var(--bg2);
    color: var(--text-dim);
    font-family: var(--mono);
    font-size: 12px;
    cursor: pointer;
    transition: all 0.15s;
  }}
  .filter-btn:hover {{ border-color: var(--accent); color: var(--accent); }}
  .filter-btn.active {{ background: var(--accent); color: #000; border-color: var(--accent); }}
  .search-box {{
    margin-left: auto;
    padding: 5px 12px;
    background: var(--bg2);
    border: 1px solid var(--border);
    border-radius: 6px;
    color: var(--text);
    font-family: var(--mono);
    font-size: 12px;
    width: 200px;
    outline: none;
  }}
  .search-box:focus {{ border-color: var(--accent); }}

  /* ── Summary table ── */
  .table-wrap {{
    background: var(--bg2);
    border: 1px solid var(--border);
    border-radius: 8px;
    overflow: hidden;
    margin-bottom: 32px;
  }}
  table {{
    width: 100%;
    border-collapse: collapse;
  }}
  thead th {{
    background: var(--bg3);
    color: var(--text-dim);
    font-family: var(--mono);
    font-size: 11px;
    font-weight: 600;
    letter-spacing: 1px;
    text-transform: uppercase;
    padding: 10px 16px;
    text-align: left;
    border-bottom: 1px solid var(--border);
    white-space: nowrap;
    cursor: pointer;
    user-select: none;
  }}
  thead th:hover {{ color: var(--accent); }}
  .subj-row {{
    cursor: pointer;
    transition: background 0.12s;
    border-bottom: 1px solid var(--border);
  }}
  .subj-row:hover {{ background: var(--bg3); }}
  .subj-row.fail {{ border-left: 3px solid var(--fail); }}
  .subj-row.warn {{ border-left: 3px solid var(--warn); }}
  .subj-row.pass {{ border-left: 3px solid transparent; }}
  .subj-row td {{
    padding: 9px 16px;
    font-family: var(--mono);
    font-size: 12px;
    white-space: nowrap;
  }}
  .subj-row td.issues-cell {{
    min-width: 360px;
    max-width: 560px;
    white-space: normal;
    line-height: 1.35;
  }}
  .issue-message {{ margin: 2px 0; }}
  .issue-message.warn {{ color: #ffcc80; }}
  .issue-message.fail {{ color: #ef9a9a; }}
  .no-issues {{ color: var(--pass); }}
  .subj-id {{ color: var(--accent); }}
  .badge {{
    display: inline-block;
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 10px;
    font-weight: 700;
    letter-spacing: 0.5px;
    font-family: var(--mono);
  }}

  /* ── Detail row ── */
  .detail-row td {{
    padding: 0;
    background: var(--bg);
  }}
  .detail-inner {{
    display: grid;
    grid-template-columns: 300px 1fr;
    gap: 0;
    border-top: 1px solid var(--border);
  }}
  .detail-col {{
    padding: 20px 24px;
    border-right: 1px solid var(--border);
  }}
  .detail-col h4, .detail-snapshots h4 {{
    font-family: var(--mono);
    font-size: 11px;
    letter-spacing: 1.5px;
    text-transform: uppercase;
    color: var(--text-dim);
    margin-bottom: 10px;
  }}
  .check-table, .metric-table {{
    width: 100%;
    font-family: var(--mono);
    font-size: 11px;
    border-collapse: collapse;
  }}
  .check-table tr, .metric-table tr {{
    border-bottom: 1px solid var(--border);
  }}
  .check-table td, .metric-table td {{
    padding: 5px 8px;
    vertical-align: top;
  }}
  .check-table .pass td:first-child {{ color: var(--pass); }}
  .check-table .warn td:first-child {{ color: var(--warn); }}
  .check-table .fail td:first-child {{ color: var(--fail); }}
  .check-table .info td:first-child {{ color: var(--accent); }}
  .check-table .warn td, .check-table .fail td {{ color: inherit; }}
  .check-table .fail {{ background: rgba(248,81,73,.05); }}
  .check-table .warn {{ background: rgba(210,153,34,.05); }}

  /* ── Snapshots ── */
  .detail-snapshots {{
    padding: 20px 24px;
  }}
  .img-grid {{
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
    gap: 12px;
  }}
  .img-panel {{
    background: var(--bg2);
    border: 1px solid var(--border);
    border-radius: 6px;
    overflow: hidden;
  }}
  .img-label {{
    padding: 6px 12px;
    font-size: 10px;
    font-family: var(--mono);
    color: var(--text-dim);
    background: var(--bg3);
    border-bottom: 1px solid var(--border);
    letter-spacing: 0.5px;
  }}
  .img-panel img {{
    width: 100%;
    display: block;
    background: #000;
  }}
  .img-panel.missing {{
    opacity: 0.4;
  }}
  .missing-msg {{
    padding: 24px;
    text-align: center;
    color: var(--text-dim);
    font-family: var(--mono);
    font-size: 11px;
  }}

  /* ── Expand arrow ── */
  .subj-row .expand-arrow {{
    transition: transform 0.2s;
    display: inline-block;
    color: var(--text-dim);
    font-size: 10px;
  }}
  .subj-row.open .expand-arrow {{
    transform: rotate(90deg);
  }}

  /* ── Footer ── */
  .footer {{
    text-align: center;
    padding: 32px;
    color: var(--text-dim);
    font-family: var(--mono);
    font-size: 11px;
    border-top: 1px solid var(--border);
    margin-top: 40px;
  }}

  /* ── Scrollbar ── */
  ::-webkit-scrollbar {{ width: 6px; height: 6px; }}
  ::-webkit-scrollbar-track {{ background: var(--bg); }}
  ::-webkit-scrollbar-thumb {{ background: var(--border); border-radius: 3px; }}

  @media (max-width: 900px) {{
    .main {{ padding: 16px; }}
    .header {{ padding: 16px; }}
    .detail-inner {{ grid-template-columns: 1fr; }}
    .detail-col {{ border-right: none; border-bottom: 1px solid var(--border); }}
  }}
</style>
</head>
<body>

<header class="header">
  <div class="header-inner">
    <div>
      <h1>WMH Pipeline // QC Report</h1>
      <div class="subtitle">{DERIV_ROOT} &nbsp;·&nbsp; {len(subjects)} subjects across {len(site_indices)} sites</div>
    </div>
    <div class="stat-pills">
      <span class="pill pass">✓ {n_pass} pass</span>
      <span class="pill warn">⚠ {n_warn} warn</span>
      <span class="pill fail">✗ {n_fail} fail</span>
    </div>
  </div>
</header>

<main class="main">

  <!-- WMH distribution -->
  <div class="section-title">WMH Volume Distribution</div>
  <div class="dist-card">
    <div class="dist-header">
      <span class="dist-title">Total WMH volume across sites</span>
      <span class="dist-stats">
        n={len(valid_vols)}
        {"· mean=" + fmt_vol(mu) if mu is not None else ""}
        {"· sd=" + fmt_vol(sd) if sd is not None else ""}
      </span>
    </div>
    {hist_svg if hist_svg else '<div style="color:var(--text-dim);font-family:var(--mono);font-size:12px">No volume data available</div>'}
    <div class="dist-legend"><span>─</span> pooled display mean &nbsp; outlier z-scores calculated within site and flagged at |z| &gt; 3</div>
  </div>

  <!-- Subject table -->
  <div class="section-title">Subject Summary</div>

  <div class="filter-bar">
    <button class="filter-btn active" onclick="filterTable('all', this)">All ({len(subjects)})</button>
    <button class="filter-btn" onclick="filterTable('pass', this)">Pass ({n_pass})</button>
    <button class="filter-btn" onclick="filterTable('warn', this)">Warn ({n_warn})</button>
    <button class="filter-btn" onclick="filterTable('fail', this)">Fail ({n_fail})</button>
    <input class="search-box" type="text" placeholder="Search site or subject..." oninput="searchTable(this.value)">
  </div>

  <div class="table-wrap">
    <table id="qc-table">
      <thead>
        <tr>
          <th>Status</th>
          <th>Site</th>
          <th>Subject</th>
          <th>Session</th>
          <th onclick="sortTable(4)">WMH Volume ↕</th>
          <th onclick="sortTable(5)">Within-site Z ↕</th>
          <th>FLAIR→T1 Trans.</th>
          <th>T1→MNI Brain Dice</th>
          <th>BIANCA Excluded</th>
          <th>Issues</th>
        </tr>
      </thead>
      <tbody id="qc-tbody">
        {summary_rows}
      </tbody>
    </table>
  </div>

</main>

<footer class="footer">
  Generated by wmh_pipeline/scripts/06_qc_report.py
</footer>

<script>
function toggleSubject(id) {{
  const row = document.getElementById(id);
  const triggerRow = row.previousElementSibling;
  const isOpen = row.style.display !== 'none';
  row.style.display = isOpen ? 'none' : 'table-row';
  triggerRow.classList.toggle('open', !isOpen);
}}

function filterTable(status, btn) {{
  document.querySelectorAll('.filter-btn').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.subj-row').forEach(row => {{
    const detailRow = row.nextElementSibling;
    if (status === 'all' || row.classList.contains(status)) {{
      row.style.display = '';
      // keep detail row state
    }} else {{
      row.style.display = 'none';
      if (detailRow) detailRow.style.display = 'none';
    }}
  }});
}}

function searchTable(query) {{
  query = query.toLowerCase();
  document.querySelectorAll('.subj-row').forEach(row => {{
    const detailRow = row.nextElementSibling;
    const identity = row.textContent.toLowerCase();
    const show = identity.includes(query);
    row.style.display = show ? '' : 'none';
    if (!show && detailRow) detailRow.style.display = 'none';
  }});
}}

function sortTable(colIdx) {{
  const tbody = document.getElementById('qc-tbody');
  // Collect pairs of [subj-row, detail-row]
  const pairs = [];
  const rows = Array.from(tbody.querySelectorAll('tr'));
  for (let i = 0; i < rows.length; i += 2) {{
    pairs.push([rows[i], rows[i+1]]);
  }}
  const asc = tbody.dataset.sortAsc === String(colIdx);
  tbody.dataset.sortAsc = asc ? '' : String(colIdx);
  pairs.sort((a, b) => {{
    const ta = a[0].cells[colIdx]?.textContent.replace(/[^0-9.+-]/g,'') || '';
    const tb = b[0].cells[colIdx]?.textContent.replace(/[^0-9.+-]/g,'') || '';
    const na = parseFloat(ta), nb = parseFloat(tb);
    if (!isNaN(na) && !isNaN(nb)) return asc ? nb - na : na - nb;
    return asc ? tb.localeCompare(ta) : ta.localeCompare(tb);
  }});
  pairs.forEach(([sr, dr]) => {{ tbody.appendChild(sr); tbody.appendChild(dr); }});
}}
</script>

</body>
</html>"""

with open(OUT_HTML, "w") as f:
    f.write(html)

print(f"\nQC report written to:\n  {OUT_HTML}")
print(f"\nSummary: {n_pass} PASS  {n_warn} WARN  {n_fail} FAIL  (of {len(subjects)} subjects)")
if n_fail > 0:
    print("\nFailed subjects:")
    for d, st in zip(qc_data, statuses):
        if st == "FAIL":
            fails = [k for k, v in d.get("checks", {}).items() if "FAIL" in str(v)]
            print(f"  {d['subject']}: {', '.join(fails)}")
