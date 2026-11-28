#!/usr/bin/env python3
"""
Pilot acceptance check for run_all.sh PILOT=<n>: decides whether the full fMRIPrep submission may start.
Meant for datasets that are hard to start (hand-written sidecars, unusual protocols, new scanners). Every expectation
comes from the raw BIDS data of the pilot sessions; nothing is dataset-specific.

A session passes when all of these hold (any failure blocks the full submission; the report says which):
  1. its Slurm task ended COMPLETED with exit code 0 and the done marker fmriprep/sub-X_ses-Y.html exists
  2. every raw BOLD run (minus $DATA_ROOT/excluded_runs.tsv) has the preproc BOLD in the output space and the
     confounds; volumes = raw volumes, confound rows = volumes, output RepetitionTime = raw sidecar TR
  3. slice-timing correction applied exactly when the raw sidecar has SliceTiming
  4. distortion correction: with field maps linked to the run, the BOLD sources contain the fieldmap transform, the
     summary names a method, and every desc-preproc_fieldmap has a plausible range (99th percentile |Hz| 5-500)
  5. the phase-encoding direction in the BOLD summary equals the one implied by the sidecar PhaseEncodingDirection and
     the raw image orientation (fMRIPrep writes from-to, e.g. LAS + j- -> Anterior-Posterior)
  6. registration: BBR (bbregister) without fallback; Dice of the BOLD brain mask in the output space with the template
     brain mask >= --min-dice (finished sessions of several datasets: 0.90-0.95)
  7. anatomy: number of T1w used = raw T1w of the session, recon-all done, no T2w/FLAIR pial refinement
  8. ROI/FC for every atlas of 02_denoise_roi_fc/denoise_roi_fc.py: time-series rows = volumes - non-steady-state
     volumes, FC >= 95 % finite
Measured and written to <out>.json: per task elapsed hours and peak RSS, kept disk per session (fmriprep, session
tar, freesurfer_min, ROI files, T1 export) and the projection for --n-total sessions; space_ok when the projection is
<= 80 % of --free-tib.
Usage: check_pilot.py --data-root D --bids B --sessions <pilot list> --sacct <sacct -P file> --n-total N --out <prefix>
       [--space MNI152NLin6Asym:res-2] [--template-dir <TemplateFlow root>] [--min-dice 0.88] [--free-tib T]
"""
import argparse
import glob
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import task_types  # noqa: E402

import nibabel as nib
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_raw_bids import inherited_json  # noqa: E402

NAMES = {"L": "Left", "R": "Right", "A": "Anterior", "P": "Posterior", "S": "Superior", "I": "Inferior"}
OPP = {"L": "R", "R": "L", "A": "P", "P": "A", "S": "I", "I": "S"}


def atlas_names():
    src = (HERE.parent / "02_denoise_roi_fc" / "denoise_roi_fc.py").read_text()
    block = re.search(r"ATLAS_FILES[^=]*=\s*\{(.*?)\n\}", src, re.S).group(1)
    return re.findall(r'^\s*"([^"]+)"\s*:', block, re.M)


def text(path):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", open(path, errors="replace").read())) if os.path.exists(path) else ""


def pe_words(pe, axcodes):
    """Sidecar PhaseEncodingDirection + image orientation -> the from-to words fMRIPrep prints."""
    code = axcodes["ijk".index(pe[0])]
    a, b = (OPP[code], code) if not pe.endswith("-") else (code, OPP[code])
    return f"{NAMES[a]}-{NAMES[b]}"


def rss_gb(s):
    m = re.fullmatch(r"([\d.]+)([KMGT]?)", s or "")
    if not m:
        return 0.0
    return float(m.group(1)) * {"": 1, "K": 2**10, "M": 2**20, "G": 2**30, "T": 2**40}[m.group(2)] / 2**30


def main():
    ap = argparse.ArgumentParser()
    for k in ("--data-root", "--bids", "--sessions", "--sacct", "--out"):
        ap.add_argument(k, required=True)
    ap.add_argument("--n-total", type=int, required=True)
    ap.add_argument("--fmriprep-dir"); ap.add_argument("--roi-dir"); ap.add_argument("--t1-dir")
    ap.add_argument("--space", default="MNI152NLin6Asym:res-2")
    ap.add_argument("--template-dir", default="")
    ap.add_argument("--min-dice", type=float, default=0.88)
    ap.add_argument("--free-tib", type=float, default=-1)
    a = ap.parse_args()
    dr = Path(a.data_root); bids = Path(a.bids)
    fp = Path(a.fmriprep_dir or dr / "fmriprep"); roi = Path(a.roi_dir or dr / "ROISignals"); t1d = Path(a.t1_dir or dr / "brain_nii")
    tpl_name, _, res = a.space.partition(":")
    space = f"space-{tpl_name}" + (f"_{res}" if res else "")
    rnum = re.sub(r"\D", "", res) or "1"
    tpl_mask = Path(a.template_dir) / f"tpl-{tpl_name}" / f"tpl-{tpl_name}_res-{int(rnum):02d}_desc-brain_mask.nii.gz"
    tpl = nib.load(str(tpl_mask)).get_fdata() > 0 if tpl_mask.is_file() else None
    atlases = atlas_names()
    rows, fails, warns = [], [], []
    if tpl is None:
        warns.append(f"template brain mask {tpl_mask} not found: Dice check skipped")

    def check(ok, item, what, detail=""):
        rows.append((item, what, "OK" if ok else "FAIL", detail))
        if not ok:
            fails.append(f"{item}: {what} {detail}".strip())
        return ok

    excl = []
    ex = dr / "excluded_runs.tsv"
    if ex.is_file():
        e = pd.read_csv(ex, sep="\t", dtype=str).fillna("")
        excl = [(r["sub"], r["ses"], r["run"]) for _, r in e.iterrows()]

    # Slurm: "jobid|state|exitcode|elapsedraw|maxrss"; array task ids are <job>_<task>
    sacct = [l.rstrip("\n").split("|") for l in open(a.sacct) if l.strip()]
    tasks = {r[0]: r for r in sacct if re.fullmatch(r"\d+_\d+", r[0])}
    peak = {}
    for r in sacct:
        peak[r[0].split(".")[0]] = max(peak.get(r[0].split(".")[0], 0.0), rss_gb(r[4] if len(r) > 4 else ""))
    for tid, r in sorted(tasks.items()):
        check(r[1] == "COMPLETED" and r[2] == "0:0", "slurm", f"task {tid}",
              f"{r[1]} exit {r[2]}, {int(r[3] or 0) / 3600:.2f} h, peak {peak.get(tid, 0):.1f} GB")

    sessions = [l.split()[:2] for l in open(a.sessions) if l.strip() and not l.startswith("#")]
    kept = 0
    for sub, ses in sessions:
        tag = f"sub-{sub}_ses-{ses}"
        sraw = bids / f"sub-{sub}" / f"ses-{ses}"
        fig = fp / f"sub-{sub}" / "figures"
        check((fp / f"{tag}.html").exists(), tag, "done marker")
        # anatomy
        n_t1 = len(list((sraw / "anat").glob("*_T1w.nii.gz")))
        m = re.search(r"Structural images:\s*(\d+)\s*T1-weighted", text(fig / f"{tag}_desc-summary_T1w.html"))
        check(bool(m) and int(m.group(1)) == n_t1, tag, "T1w used", f"report {m.group(1) if m else 'n/a'}, raw {n_t1}")
        done = dr / "freesurfer_min" / tag / "recon-all.done"
        check(done.exists() and (dr / "freesurfer_min" / tag / "stats" / "aseg.stats").exists(), tag, "FreeSurfer done")
        cmd = done.read_text(errors="replace") if done.exists() else ""
        check(not re.search(r"(?<!no)(T2pial|FLAIRpial)", cmd), tag, "T1-only recon-all")
        if not list(t1d.glob(f"{tag}_desc-brain_T1w.nii.gz")):
            warns.append(f"{tag}: T1 export missing (step 5 of the chain redoes it)")
        # field maps
        has_fmap = any((sraw / "fmap").glob("*.nii*"))
        fmaps = sorted((fp / f"sub-{sub}" / f"ses-{ses}" / "fmap").glob("*desc-preproc_fieldmap.nii.gz"))
        if has_fmap:
            p99 = []
            for f in fmaps:
                v = np.abs(np.asarray(nib.load(str(f)).dataobj, dtype=np.float32)); v = v[v > 0]
                p99.append(float(np.percentile(v, 99)) if v.size else 0.0)
            check(bool(fmaps) and all(5 <= x <= 500 for x in p99), tag, "field maps", f"n={len(fmaps)}, p99 |Hz| {[round(x) for x in p99]}")
        # BOLD runs
        # multi-echo: one fMRIPrep output per echo group (named without _echo-<n>); the first echo stands for the run
        echo_groups = {}
        for raw in sorted((sraw / "func").glob("*_bold.nii.gz")):
            echo_groups.setdefault(re.sub(r"_echo-[0-9]+", "", raw.name), raw)
        for raw in echo_groups.values():
            stem = re.sub(r"_echo-[0-9]+", "", raw.name)[:-len("_bold.nii.gz")]
            if (dr / "task_types.tsv").is_file() and not task_types.is_rest(raw.name, dr / "task_types.tsv"):
                rows.append((stem, "not resting state", "SKIP", "task_types.tsv")); continue
            if any(s == sub and e == ses and r and r in stem for s, e, r in excl):
                rows.append((stem, "excluded run", "SKIP", "excluded_runs.tsv")); continue
            item = stem
            img = nib.load(str(raw)); vols = img.shape[3] if img.ndim == 4 else 1
            meta = inherited_json(bids, raw)
            fdir = fp / f"sub-{sub}" / f"ses-{ses}" / "func"
            prep = fdir / f"{stem}_{space}_desc-preproc_bold.nii.gz"
            conf = fdir / f"{stem}_desc-confounds_timeseries.tsv"
            if not check(prep.exists() and conf.exists(), item, "preproc BOLD + confounds"):
                continue
            cf = pd.read_csv(conf, sep="\t")
            pv = nib.load(str(prep)).shape[3]
            check(pv == vols and len(cf) == vols, item, "volumes", f"raw {vols}, preproc {pv}, confounds {len(cf)}")
            side = json.loads((Path(str(prep)[:-7] + ".json")).read_text())
            tr_raw = meta.get("RepetitionTime")
            check(tr_raw is not None and abs(float(side.get("RepetitionTime", -1)) - float(tr_raw)) < 1e-6, item, "TR",
                  f"output {side.get('RepetitionTime')}, raw sidecar {tr_raw}")
            check(bool(side.get("SliceTimingCorrected")) == bool(meta.get("SliceTiming")), item, "slice timing",
                  f"corrected {side.get('SliceTimingCorrected')}, raw SliceTiming {'yes' if meta.get('SliceTiming') else 'no'}")
            bsum = text(fig / f"{stem}_desc-summary_bold.html")
            sdc = re.search(r"Susceptibility distortion correction:\s*(.{0,60}?)\s*Registration:", bsum)
            if has_fmap:
                # the transform is named from-boldref_to-<fieldmap id>: to-auto00002 for IntendedFor field maps,
                # to-<B0FieldIdentifier without punctuation> otherwise (ExampleStudy: to-SpinEchoFieldMapfmap, 2026-11-01)
                check(any(re.search(r"_from-boldref_to-(?!T1w(_|$))[A-Za-z0-9]+", str(x)) for x in side.get("Sources", [])),
                      item, "SDC transform in sources")
                check(bool(sdc) and not re.match(r"None", sdc.group(1)), item, "SDC method", sdc.group(1) if sdc else "summary missing")
            pe = meta.get("PhaseEncodingDirection")
            if pe:
                want = pe_words(pe, nib.aff2axcodes(img.affine))
                got = re.search(r"Phase-encoding \(PE\) direction:\s*([A-Za-z]+-[A-Za-z]+)", bsum)
                check(bool(got) and got.group(1) == want, item, "PE direction", f"report {got.group(1) if got else 'n/a'}, expected {want} ({pe})")
            reg = re.search(r"Registration:(.{0,250}?)(Non-steady-state|$)", bsum)
            check(bool(reg) and "bbregister" in reg.group(1) and not re.search(r"fall", reg.group(1), re.I), item, "BBR registration",
                  reg.group(1).strip()[:90] if reg else "summary missing")
            mask = fdir / f"{stem}_{space}_desc-brain_mask.nii.gz"
            if tpl is not None:
                if mask.exists():
                    mk = nib.load(str(mask)).get_fdata() > 0
                    d = 2 * (mk & tpl).sum() / (mk.sum() + tpl.sum()) if mk.shape == tpl.shape else 0.0
                    check(d >= a.min_dice, item, "brain-mask Dice with template", f"{d:.3f} (min {a.min_dice})")
                else:
                    check(False, item, "BOLD brain mask in output space")
            nss = len([c for c in cf.columns if c.startswith("non_steady_state_outlier")])
            bad = []
            for at in atlases:
                base = roi / at / f"{stem}_{space}_desc-preproc_bold"
                ts, fc = Path(f"{base}_roi_ts_{at}.csv"), Path(f"{base}_fc_{at}.csv")
                if not (ts.exists() and fc.exists()):
                    bad.append(f"{at} missing"); continue
                kept += ts.stat().st_size + fc.stat().st_size
                n = sum(1 for _ in open(ts)) - 1
                fin = float(np.isfinite(pd.read_csv(fc, index_col=0).to_numpy(dtype=float)).mean())
                if n != vols - nss or fin < 0.95:
                    bad.append(f"{at} rows {n}/{vols - nss} finite {fin:.2f}")
            check(not bad, item, f"ROI/FC {len(atlases)} atlases", "; ".join(bad) if bad else f"rows {vols - nss}")
        for p in [fp / f"sub-{sub}" / f"ses-{ses}", dr / "fmriprep_ses_tars" / f"{tag}.tar.gz", dr / "freesurfer_min" / tag]:
            if p.is_file():
                kept += p.stat().st_size
            elif p.is_dir():
                kept += sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
        kept += sum(f.stat().st_size for f in t1d.glob(f"{tag}_*"))

    per = kept / max(len(sessions), 1)
    proj = per * a.n_total / 2**40
    res = {"pass": not fails, "fails": fails, "warns": warns, "n_pilot": len(sessions), "n_total": a.n_total,
           "max_elapsed_h": max((int(r[3] or 0) / 3600 for r in tasks.values()), default=0.0),
           "max_rss_gb": max((peak.get(t, 0.0) for t in tasks), default=0.0),
           "disk_per_session_gib": per / 2**30, "projected_tib": proj, "free_tib": a.free_tib,
           "space_ok": a.free_tib > 0 and proj <= 0.8 * a.free_tib}
    json.dump(res, open(a.out + ".json", "w"), indent=2)
    pd.DataFrame(rows, columns=["item", "check", "result", "detail"]).to_csv(a.out + ".tsv", sep="\t", index=False)
    print(json.dumps(res, indent=2))
    sys.exit(0 if res["pass"] else 1)


if __name__ == "__main__":
    main()
