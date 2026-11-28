#!/usr/bin/env python3
"""Automatic QC of a DWI dataset (added 2026-11-02, after the fMRI pipeline's 06_box_package/auto_qc.py).
Runs at the end of the run_all.sh chain (the last job of the dataset, tools/relay.sh) or alone:
  apptainer exec <qsirecon.sif> python tools/qc_dwi.py <sessions.tsv> --out <dir>
Reads only finished outputs; nothing is recomputed. For every config row:
  QSIPrep  report "No errors to report!"; T1w images used (report) = T1w files of the session; desc-image_qc.tsv:
           mean / max framewise displacement, largest relative translation, t1_dice_distance (DWI brain vs T1w brain
           after registration), slices with signal dropout before / after eddy, neighbouring-volume correlation,
           CNR of b0 and DWI volumes, directions, max b
  FreeSurfer (FIVETT=hsvs)  recon-all finished, topology holes per hemisphere before the fix (orig.nofix), whether the
           tiny-vessel-label fix of the five-tissue image was needed
  MRtrix   tckgen ran with -act, SIFT2 weights = 10,000,000, SIFT2 mu
  step 04  every atlas in both .mat files, no Inf, NaN only as whole rows/columns of nodes_no_dwi, symmetric, non-negative; per atlas the fraction of atlas
           voxels inside the brain mask and the labels lost on the DWI grid (atlas_qc.tsv); nodes with < 10% of their
           voxels inside the DWI brain mask (outside the DWI field of view: SC zero by coverage, e.g. cerebellum cut),
           listed per atlas in nodes_outside_dwi_by_atlas (label values)
Flags (qc_flags.tsv, severity FAIL / CHECK / OK with reasons; thresholds in README_qc.md):
  FAIL   something is wrong: report errors, anatomy from another number of T1w images, MRtrix without ACT, SIFT2 weight
         count, NaN / Inf / asymmetric / negative SC, an atlas missing from a .mat file
  CHECK  look at it: motion, registration, dropout slices, topology holes, low atlas coverage, dataset outliers
         (robust z of median / MAD over the dataset, |z| > 3.5 and beyond a floor, only with >= 8 sessions)
Figure per session (figures/<sub>_<ses>.png): QSIPrep b0 reference with the T1w brain-mask outline in three planes,
for a quick look at the DWI-to-T1w registration (the check behind t1_dice_distance).
Dataset outliers (robust z > 3.5, from 8 sessions on) are flagged only when the value is also beyond an absolute floor
(TH["outlier_floor"]), the rule the fMRI QC settled on (its docs/qc_review_guide.md section 4); CNR and SIFT2 mu are
not flagged by z. ai_review_list.tsv = FAIL sessions + CHECKs a picture settles (registration, coverage, holes, SDC).
Outputs: <out>/qc_sessions.tsv, qc_flags.tsv, ai_review_list.tsv, index.html, README_qc.md, figures/.
"""
import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path

import numpy as np

# Preliminary values calibrated on ExampleStudy (2026-11-03, 50 single-shell young-adult scans; distribution in docs/qc_checklist.md
# section 2b): mean FD median 0.21 / max 0.49 mm, Dice distance median 0.050 / p95 0.071, raw dropout slices max 7, holes max 63,
# nodes outside the DWI field of view median 12 / p95 45 (sum over the 13 atlases). Revisit with an aging or multi-shell dataset.
TH = {"mean_fd": 0.5, "max_fd": 3.0, "t1_dice_distance": 0.10, "bad_slices": 0, "raw_bad_slices": 5, "holes": 100,
      "frac_in_mask": 0.85, "node_in_mask": 0.10, "nodes_outside_dwi": 50, "n_weights": 10_000_000, "z": 3.5, "min_n_for_z": 8,
      # severe = FAIL (clearly broken registration); these sessions go to the picture review first
      "severe_t1_dice_distance": 0.20,
      # fMRI QC rule (2026-11-02): a dataset outlier is flagged only when the value is ALSO outside the range that is
      # normal everywhere; pure robust-z flags hit trivial values in tight cohorts, fixed limits hit aging cohorts
      "outlier_floor": {"t1_dice_distance": 0.07, "raw_neighbor_corr": 0.90, "sc_density_mr_aal116": 0.70,
                        "sc_density_dsi_aal116": 0.15}}
# CHECK flags a picture settles (the figure / report): listed in ai_review_list.tsv with every FAIL session; motion,
# CNR and SIFT2 numbers are threshold decisions for a person (as in the fMRI QC)
IMAGE_FLAG = re.compile(r"Dice distance|registration|field of view|brain mask|topology holes|distortion correction")
ENV = os.environ


def expand(p):
    for k in ("SCRATCH", "GROUP_HOME", "HOME", "OAK"):
        p = p.replace(f"${k}", ENV.get(k, f"${k}"))
    return p


def first(pattern):
    hits = sorted(glob.glob(pattern))
    return hits[0] if hits else None


def read_tsv(path):
    lines = [l.rstrip("\n").split("\t") for l in open(path) if l.strip()]
    return [dict(zip(lines[0], l)) for l in lines[1:]]


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return np.nan


def session(row, sub, ses, bids, base, a):
    q = base / "qsiprep" / f"sub-{sub}"
    # QSIPrep keeps acq-/run- entities of the raw name (lib/common.sh resolve_pre): take the prefix from the one output
    found = sorted((q / f"ses-{ses}" / "dwi").glob(f"sub-{sub}_ses-{ses}_*space-ACPC_desc-preproc_dwi.nii.gz"))
    pre = found[0].name[:-len("_desc-preproc_dwi.nii.gz")] if len(found) == 1 else f"sub-{sub}_ses-{ses}_space-ACPC"
    r = {"row": row, "sub": sub, "ses": ses}
    fail, check = [], []
    # QSIPrep
    iq = q / f"ses-{ses}" / "dwi" / f"{pre}_desc-image_qc.tsv"
    r["qsiprep"] = "done" if (q / f"ses-{ses}" / "dwi" / f"{pre}_desc-preproc_dwi.nii.gz").exists() else "missing"
    if r["qsiprep"] == "missing":
        return r, None, []   # not processed (yet): severity NOT_DONE, not a QC failure
    html = base / "qsiprep" / f"sub-{sub}.html"
    if html.exists():
        t = html.read_text(errors="ignore")
        i = t.find('id="errors"')
        r["report_errors"] = "none" if i >= 0 and "No errors to report" in t[i:i + 2000] else "listed"
        m = re.search(r"Input T1w images: (\d+)", t)
        r["t1w_used"] = int(m.group(1)) if m else -1
        m = re.search(r"Susceptibility distortion correction:\s*(?:<[^>]+>\s*)*([^<\n]+)", t)
        r["sdc_report"] = m.group(1).strip() if m else "?"
    else:
        r["report_errors"], r["t1w_used"] = "no report", -1
    r["t1w_raw"] = len(glob.glob(str(bids / f"sub-{sub}" / f"ses-{ses}" / "anat" / "*_T1w.nii*")))
    # distortion correction: what QSIPrep did vs what the raw data offer (the SUDMEX-CONN lesson of the fMRI pipeline)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from check_raw_dwi import inherited_json, sdc_sources
    srcs = []
    for dwi in sorted((bids / f"sub-{sub}" / f"ses-{ses}" / "dwi").glob("*_dwi.nii*")):
        srcs += sdc_sources(bids, sub, ses, dwi, inherited_json(dwi, bids))[0]
    r["sdc_expected"] = "; ".join(sorted(set(srcs))) or "none"
    if "sdc_report" in r and r["sdc_report"] != "?":
        did = r["sdc_report"].lower() not in ("none", "")
        if srcs and not did:
            fail.append(f"no distortion correction although the raw data have {r['sdc_expected']}")
        elif did and not srcs:
            check.append(f"distortion correction '{r['sdc_report']}' without a source found by the pre-flight")
    if r["report_errors"] != "none":
        fail.append(f"QSIPrep report: {r['report_errors']}")
    if r["t1w_used"] != r["t1w_raw"]:
        fail.append(f"QSIPrep used {r['t1w_used']} T1w, session has {r['t1w_raw']}")
    if iq.exists():
        d = read_tsv(iq)[0]
        for k in ("mean_fd", "max_fd", "max_rel_translation", "t1_dice_distance", "raw_num_bad_slices",
                  "t1_num_bad_slices", "raw_neighbor_corr", "t1_neighbor_corr", "CNR0_median", "CNR1_median",
                  "raw_num_directions", "raw_max_b"):
            r[k] = fnum(d.get(k))
        if r["mean_fd"] > TH["mean_fd"]:
            check.append(f"mean FD {r['mean_fd']:.2f} mm > {TH['mean_fd']}")
        if r["max_fd"] > TH["max_fd"]:
            check.append(f"max FD {r['max_fd']:.2f} mm > {TH['max_fd']}")
        if r["t1_dice_distance"] > TH["severe_t1_dice_distance"]:
            fail.append(f"DWI-T1w Dice distance {r['t1_dice_distance']:.3f} > {TH['severe_t1_dice_distance']} (registration failed?)")
        elif r["t1_dice_distance"] > TH["t1_dice_distance"]:
            check.append(f"DWI-T1w Dice distance {r['t1_dice_distance']:.3f} > {TH['t1_dice_distance']}")
        if r["t1_num_bad_slices"] > TH["bad_slices"]:
            check.append(f"{r['t1_num_bad_slices']:.0f} dropout slices after eddy")
        if r.get("raw_num_bad_slices", 0) > TH["raw_bad_slices"]:
            check.append(f"{r['raw_num_bad_slices']:.0f} dropout slices before eddy > {TH['raw_bad_slices']} (sudden motion; eddy replaced them)")
    else:
        check.append("no desc-image_qc.tsv")
    # FreeSurfer
    if a.fivett == "hsvs":
        log = base / a.fs_dirname / f"sub-{sub}" / "scripts" / "recon-all.log"
        r["freesurfer"] = "done" if log.exists() and "finished without error" in log.read_text(errors="ignore") else "missing"
        if log.exists():
            m = re.search(r"orig\.nofix lhholes\s*=\s*(\d+),\s*rhholes\s*=\s*(\d+)", log.read_text(errors="ignore"))
            if m:
                r["lh_holes"], r["rh_holes"] = int(m.group(1)), int(m.group(2))
                if max(r["lh_holes"], r["rh_holes"]) > TH["holes"]:
                    check.append(f"topology holes {r['lh_holes']}/{r['rh_holes']} > {TH['holes']} (look at the T1w)")
        r["vessel_fix"] = "yes" if (base / f"{a.fs_dirname}_vesselfix" / f"sub-{sub}").exists() else "no"
    # MRtrix
    r["mrtrix"] = "missing"
    for name in a.mr_out_names:
        cmd = base / "qsirecon_out" / name / f"commands_sub-{sub}_ses-{ses}.txt"
        w = first(str(base / "qsirecon_out" / name / "derivatives" / "*" / f"sub-{sub}" / f"ses-{ses}" / "dwi" / "*_model-sift2_streamlineweights.csv"))
        if not (cmd.exists() and w):
            continue
        r["mrtrix"] = name
        r["mr_act"] = "yes" if "tckgen -act" in cmd.read_text(errors="ignore") else "no"
        raw = b"\n".join(l for l in open(w, "rb").read().splitlines() if not l.startswith(b"#"))
        r["n_weights"] = int(np.fromstring(raw.replace(b",", b" "), sep=" ").size)   # one line or one value per line
        mu = first(str(Path(w).parent / "*_model-sift2_mu.txt"))
        r["sift2_mu"] = fnum(open(mu).read().split()[0]) if mu else np.nan
        if r["mr_act"] != "yes":
            fail.append("MRtrix tracked without -act")
        if abs(r["n_weights"] - TH["n_weights"]) > 1:
            fail.append(f"{r['n_weights']} SIFT2 weights, expected {TH['n_weights']}")
        break
    # step 04
    sc = a.sc_root / f"sub-{sub}" / f"ses-{ses}"
    aq = sc / f"sub-{sub}_ses-{ses}_atlas_qc.tsv"
    if aq.exists():
        rows = read_tsv(aq)
        fr = [fnum(x.get("frac_atlas_in_brainmask")) for x in rows]
        r["min_frac_atlas_in_mask"] = float(np.nanmin(fr)) if fr else np.nan
        r["labels_lost"] = sum(len([v for v in x.get("missing_labels", "").split(",") if v]) for x in rows)
        r["sc_density_mr_aal116"] = next((fnum(x.get("mr_density_sift_radius2_count")) for x in rows if x["atlas"] == "AAL116"), np.nan)
        r["sc_density_dsi_aal116"] = next((fnum(x.get("dsi_density_count_end")) for x in rows if x["atlas"] == "AAL116"), np.nan)
        # nodes outside the DWI field of view / brain mask: their SC rows are zero because nothing was measured there,
        # not because there are no connections (the DWI counterpart of the fMRI no-signal ROIs)
        import nibabel as nib
        dmask = q / f"ses-{ses}" / "dwi" / f"{pre}_desc-brain_mask.nii.gz"
        unc = {}
        if dmask.exists():
            mk = np.asanyarray(nib.load(str(dmask)).dataobj) > 0
            for x in rows:
                f = sc / "atlases" / f"{x['atlas']}_dseg.nii.gz"
                if not f.exists():
                    continue
                lab = np.rint(np.asanyarray(nib.load(str(f)).dataobj)).astype(np.int64)
                if lab.shape != mk.shape:
                    continue
                vals = np.unique(lab[lab > 0])
                tot = np.bincount(lab.ravel(), minlength=vals.max() + 1)
                inm = np.bincount(lab[mk].ravel(), minlength=vals.max() + 1)
                bad = [int(v) for v in vals if inm[v] < TH["node_in_mask"] * tot[v]]
                if bad:
                    unc[x["atlas"]] = bad
        r["nodes_outside_dwi"] = sum(len(v) for v in unc.values())
        r["nodes_outside_dwi_by_atlas"] = ";".join(f"{k}:{','.join(map(str, v))}" for k, v in unc.items())
        if r["nodes_outside_dwi"] > TH["nodes_outside_dwi"]:   # a few are normal (ExampleStudy: median 12 of ~2900 nodes)
            check.append(f"{r['nodes_outside_dwi']} atlas nodes have < {TH['node_in_mask']:.0%} of their voxels inside the DWI "
                         f"brain mask (field of view): their SC is zero by coverage, not by anatomy")
        if r["min_frac_atlas_in_mask"] < TH["frac_in_mask"]:
            check.append(f"an atlas has only {r['min_frac_atlas_in_mask']:.2f} of its voxels inside the brain mask")
        import scipy.io as sio
        for pipe in ("dsistudio", "mrtrix"):
            f = sc / f"sub-{sub}_ses-{ses}_pipeline-{pipe}_sc.mat"
            if not f.exists():
                r[f"sc_{pipe}"] = "missing"
                continue
            m = sio.loadmat(str(f), squeeze_me=True, struct_as_record=False)
            atl = [k for k in m if not k.startswith("__") and k != "info"]
            r[f"sc_{pipe}"] = f"{len(atl)} atlases"
            if len(atl) != len(rows):
                fail.append(f"{pipe} .mat has {len(atl)} atlases, atlas_qc has {len(rows)}")
            for k in atl:
                for fld in m[k]._fieldnames:
                    x = getattr(m[k], fld)
                    if not isinstance(x, np.ndarray) or x.ndim != 2 or x.shape[0] != x.shape[1] or x.dtype.kind not in "fiu":
                        continue
                    # NaN is allowed only as whole rows / columns of the nodes without DWI measurement (nodes_no_dwi)
                    nod = set(np.atleast_1d(getattr(m[k], "nodes_no_dwi", np.array([]))).astype(int).tolist())
                    lab = np.atleast_1d(m[k].labels).astype(int)
                    badi = [i for i, v in enumerate(lab) if v in nod]
                    keep = np.setdiff1d(np.arange(x.shape[0]), badi)
                    xin = x[np.ix_(keep, keep)]
                    if np.isinf(x).any() or not np.isfinite(xin).all():
                        fail.append(f"{pipe} {k}.{fld}: Inf, or NaN outside the nodes without DWI measurement")
                    elif badi and not np.isnan(x[badi, :]).all():
                        fail.append(f"{pipe} {k}.{fld}: a node without DWI measurement is not NaN")
                    elif (xin < 0).any():
                        fail.append(f"{pipe} {k}.{fld}: negative values")
                    elif not np.allclose(xin, xin.T, rtol=1e-5, atol=1e-6 * max(1.0, float(np.abs(xin).max()))):
                        fail.append(f"{pipe} {k}.{fld}: not symmetric")
    else:
        r["sc_dsistudio"] = r["sc_mrtrix"] = "missing"
    dsi = first(str(base / "qsirecon_out" / a.dsi_out_name / "derivatives" / "*" / f"sub-{sub}" / f"ses-{ses}" / "dwi" / "*_model-gqi_dwimap.fib.gz"))
    r["dsistudio"] = "done" if dsi else "missing"
    r["missing_steps"] = ",".join(k for k, ok in (("freesurfer", r.get("freesurfer", "done") == "done"), ("dsistudio", bool(dsi)),
                                                  ("mrtrix", r["mrtrix"] != "missing"),
                                                  ("sc", r.get("sc_dsistudio", "missing") != "missing" and r.get("sc_mrtrix", "missing") != "missing")) if not ok)
    # figure: b0 reference + T1w brain-mask outline
    try:
        figure(q / f"ses-{ses}" / "dwi" / f"{pre}_dwiref.nii.gz", q / "anat" / f"sub-{sub}_space-ACPC_desc-brain_mask.nii.gz",
               a.out / "figures" / f"sub-{sub}_ses-{ses}.png", f"sub-{sub} ses-{ses}")
        r["figure"] = f"figures/sub-{sub}_ses-{ses}.png"
    except Exception as e:  # a figure is a convenience, never a reason to stop
        r["figure"] = f"failed: {str(e)[:60]}"
    return r, fail, check


def figure(ref, mask, out, title):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import nibabel as nib
    from nibabel.processing import resample_from_to
    img = nib.as_closest_canonical(nib.load(str(ref)))
    m = resample_from_to(nib.as_closest_canonical(nib.load(str(mask))), img, order=0)
    d, md = np.asanyarray(img.dataobj).astype(float), np.asanyarray(m.dataobj) > 0
    if d.ndim == 4:
        d = d[..., 0]
    c = [int(np.mean(np.nonzero(md)[i])) for i in range(3)] if md.any() else [s // 2 for s in d.shape]
    vmax = np.percentile(d[md], 99) if md.any() else d.max()
    fig, ax = plt.subplots(1, 3, figsize=(12, 4.2), facecolor="black")
    for i, (sl, ms) in enumerate([(d[c[0]], md[c[0]]), (d[:, c[1]], md[:, c[1]]), (d[:, :, c[2]], md[:, :, c[2]])]):
        ax[i].imshow(sl.T, origin="lower", cmap="gray", vmin=0, vmax=vmax)
        ax[i].contour(ms.T.astype(float), levels=[0.5], colors="#ff5555", linewidths=0.8)
        ax[i].axis("off")
    fig.suptitle(f"{title}: QSIPrep b0 reference, red = T1w brain mask", color="white", fontsize=10)
    out.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(str(out), dpi=90, bbox_inches="tight", facecolor="black")
    plt.close(fig)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--sc-root", type=Path, required=True, help="step 04 output folder of the dataset")
    ap.add_argument("--fivett", default=ENV.get("FIVETT", "hsvs"))
    ap.add_argument("--fs-dirname", default=ENV.get("FS_DIRNAME", "freesurfer_fs732"))
    ap.add_argument("--dsi-out-name", default=ENV.get("DSI_OUT_NAME", "dsi_studio_gqi"))
    ap.add_argument("--mr-out-names", default=None, help="space-separated MRtrix output folders (default from FIVETT)")
    a = ap.parse_args()
    v = "fsl" if a.fivett == "fsl" else "hsvs_fs732"
    a.mr_out_names = (a.mr_out_names or f"ss3t_{v} msmt_{v}").split()
    a.out.mkdir(parents=True, exist_ok=True)
    lines = [l.rstrip("\n").split("\t") for l in open(a.config) if l.strip()][1:]
    recs, flags = [], []
    for i, l in enumerate(lines, 1):
        r, fail, check = session(i, l[0], l[1], Path(expand(l[2])), Path(expand(l[3])), a)
        recs.append(r)
        flags.append([i, l[0], l[1], fail, check])
    # dataset outliers (robust z)
    # robust-z outliers, only beyond the floor (CNR and SIFT2 mu are not flagged by z: tight cohorts make normal values
    # look extreme, see the fMRI qc_review_guide.md section 4)
    for k, sign, what in (("t1_dice_distance", 1, "registration"), ("raw_neighbor_corr", -1, "neighbouring-volume correlation"),
                          ("sc_density_mr_aal116", -1, "MRtrix SC density"), ("sc_density_dsi_aal116", -1, "DSI Studio SC density")):
        x = np.array([r.get(k, np.nan) for r in recs], float)
        ok = np.isfinite(x)
        if ok.sum() < TH["min_n_for_z"]:
            continue
        med = np.median(x[ok]); mad = 1.4826 * np.median(np.abs(x[ok] - med)) or np.nan
        z = (x - med) / mad
        fl_ = TH["outlier_floor"][k]
        for j, zz in enumerate(z):
            beyond = x[j] > fl_ if sign > 0 else x[j] < fl_
            if np.isfinite(zz) and sign * zz > TH["z"] and beyond:
                flags[j][4].append(f"{what} outlier (robust z {zz:+.1f}, value {x[j]:.3g} beyond {fl_})")
    cols = []
    for r in recs:
        cols += [k for k in r if k not in cols]
    with open(a.out / "qc_sessions.tsv", "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in recs:
            fh.write("\t".join("" if r.get(k) is None else (f"{r[k]:.4g}" if isinstance(r.get(k), float) else str(r.get(k, ""))) for k in cols) + "\n")
    miss = {r["row"]: r.get("missing_steps", "") for r in recs}
    sev = lambda f: ("NOT_DONE" if f[3] is None else "FAIL" if f[3] else "INCOMPLETE" if miss.get(f[0]) else
                     "CHECK" if f[4] else "OK")
    for f in flags:
        if f[3] is not None and miss.get(f[0]):
            f[4].insert(0, f"steps not finished: {miss[f[0]]}")
    for f in flags:
        if f[3] is None:
            f[3], f[4] = None, ["QSIPrep output missing (session not processed, or QSIPrep failed: see the log)"]
    with open(a.out / "qc_flags.tsv", "w") as fh:
        fh.write("row\tsub\tses\tseverity\treasons\n")
        for f in flags:
            fh.write(f"{f[0]}\t{f[1]}\t{f[2]}\t{sev(f)}\t{'; '.join((f[3] or []) + f[4])}\n")
    n = {s: sum(sev(f) == s for f in flags) for s in ("FAIL", "INCOMPLETE", "CHECK", "OK", "NOT_DONE")}
    with open(a.out / "ai_review_list.tsv", "w") as fh:   # what the picture review looks at (fMRI rule)
        fh.write("row\tsub\tses\tseverity\twhy\tfigure\n")
        for f, r in zip(flags, recs):
            pic = [x for x in f[4] if IMAGE_FLAG.search(x)]
            if sev(f) == "FAIL" or pic:
                fh.write(f"{f[0]}\t{f[1]}\t{f[2]}\t{sev(f)}\t{'; '.join((f[3] or []) + pic)}\t{r.get('figure', '')}\n")
    rows_html = "".join(
        f"<tr class='{sev(f)}'><td>{f[0]}</td><td>sub-{f[1]}</td><td>ses-{f[2]}</td><td>{sev(f)}</td><td>{'; '.join((f[3] or []) + f[4])}</td>"
        f"<td>{'<a href=' + repr(r['figure']) + '>figure</a>' if str(r.get('figure', '')).startswith('figures/') else ''}</td></tr>"
        for f, r in zip(flags, recs))
    (a.out / "index.html").write_text(
        "<html><head><meta charset='utf-8'><style>body{font-family:sans-serif}td,th{padding:3px 8px;border-bottom:1px solid #ddd}"
        ".FAIL td{background:#fde2e2}.CHECK td{background:#fff4d6}</style></head><body>"
        f"<h3>DWI QC {a.config.name}: {n['FAIL']} FAIL, {n['INCOMPLETE']} incomplete, {n['CHECK']} CHECK, {n['OK']} OK, {n['NOT_DONE']} not processed</h3>"
        "<p>Columns and thresholds: README_qc.md. Numbers per session: qc_sessions.tsv.</p>"
        f"<table><tr><th>row</th><th>sub</th><th>ses</th><th>severity</th><th>reasons</th><th></th></tr>{rows_html}</table></body></html>")
    (a.out / "README_qc.md").write_text(
        "# DWI automatic QC\n\n" + __doc__.split("Outputs:")[0] + "\nThresholds: " +
        ", ".join(f"{k} = {v}" for k, v in TH.items()) +
        "\n\nFAIL needs a fix before the session is used. CHECK needs a look (the figure, the QSIPrep report, the T1w); "
        "a person decides exclusions and writes them down with the reason. Motion thresholds are an analysis decision.\n")
    print(f"QC {a.config.name}: {len(flags)} sessions, {n['FAIL']} FAIL, {n['INCOMPLETE']} incomplete, {n['CHECK']} CHECK, {n['OK']} OK, "
          f"{n['NOT_DONE']} not processed -> {a.out}")


if __name__ == "__main__":
    sys.exit(main())
