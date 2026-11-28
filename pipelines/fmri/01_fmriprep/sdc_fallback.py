#!/usr/bin/env python3
"""Field map fallback: when the field map fMRIPrep chose for a run gave a clearly wrong distortion correction (SDC) and
another field map is also meant for that run, redo the session with the other field map and keep the better result.

Installed 2026-11-16 (config.sh SDC_FALLBACK: 1 = score + judge + rerun, default; score = judge + record only; 0 = off;
docs/LESSONS.md Reruns row 15, lesson 49).

Why: fMRIPrep picks ONE field map per BOLD run. When several field maps are IntendedFor the run it takes the one with
the lowest estimator id (the log says "Several fieldmaps <auto_00001, auto_00002> are 'IntendedFor' <run>, using
auto_00001"); sdcflows numbers phase-difference / fieldmap estimators before PEPOLAR (spin-echo EPI) ones, so in a
dataset with both, the GRE phasediff always wins. That is fine almost always (ExampleStudy: 986 of the 988 runs with several
candidates were aligned), but a broken field map shows only after the run (MPI sub-010138: edge score -0.17 / -0.16,
dataset median 0.27). A fixed "prefer PEPOLAR" rule has no evidence, so the choice is judged after the fact.

How the decision is made (back-test: docs/LESSONS.md lesson 49):
  score   the SDC edge score of every run (06_box_package/sdc_check.py edge_score of the desc-fmapCoreg figure, the
          same number auto_qc.py uses) plus the field map the run used (from-boldref_to-<id> transform, the estimator's
          RawSources from the fieldmap derivative JSON).
  judge   the auto_qc.py SDC FAIL rule (robust z < -6 and below 0.65 x the median, or z < -3 and below 0.55 x the
          median), acted on only when the reference median is >= FB min_median (0.20; below it the score does not
          measure alignment and the run goes to a person). Reference = the same field map method when there are enough
          runs of it, else all runs.
          In the task (check): against the sessions finished so far, once they hold MIN_REF_RUNS runs (else deferred);
          PROVISIONAL (watch / flag / ok / deferred), for the daily check only: a running reference made aligned ExampleStudy
          runs triggers in the back-test. Final (sweep, start of the run_all post stage): every session against the
          whole dataset; only the sweep writes rerun requests.
  act     a triggered run with another candidate field map -> request a rerun of the session (the post stage submits
          sdc_fallback.sbatch through sdc_fallback_submit.sh); no candidate -> flag for a person (known_issues_manual.tsv). Never --ignore fieldmaps.
  rerun   a per-session BIDS overlay under $DATA_ROOT/sdc_fallback/<tag>/bids (directories real, files symlinks to
          BIDS_DIR, raw files never touched) in which the JSON sidecars of EVERY source file of the bad estimator
          (phasediff + magnitude1 + magnitude2, or both EPI directions) are edited copies without the triggered runs
          in IntendedFor (sdcflows takes the union of IntendedFor over all source files, so editing the phasediff JSON
          alone changes nothing: MPI v2 rerun 2026-11-15). Checked before fMRIPrep runs: the bad estimator no longer
          lists the run, the run gets the intended alternative, every other run keeps its field map
          (python emulation here + the container's own sdcflows/fMRIPrep code, in `prepare`).
  keep    attempt 2 replaces attempt 1 only when every triggered run is no longer a trigger AND gained at least
          KEEP_MIN_GAIN, and no other run of the session lost more than OTHER_RUNS_TOL; otherwise attempt 1 stays.

Files ($DATA_ROOT/sdc_fallback/):
  scores.tsv                    scores of every session (appended; the newest row of a run wins, so a kept attempt 2
                                replaces attempt 1); the running reference
  <tag>/decision.json           in-task: ok | deferred | watch | flag (provisional); sweep: ok | flag | requested ->
                                submitted -> prepared -> attempt2_done -> keep1 | keep2 -> applying -> applied;
                                reasons, candidates, edits, scores of both attempts
  <tag>/bids/                   the overlay view of attempt 2 (kept for the record, small: links + a few JSON)
  decisions.tsv                 one line per run and decision (append-only log)
  requests/<tag>                a rerun is wanted (removed when submitted)

usage (all read $DATA_ROOT and $BIDS_DIR from the environment like the other steps):
  sdc_fallback.py check   --tag sub-X_ses-Y            in-task, after post_session.sh: score + provisional verdict
                                                        (watch / flag / ok / deferred) for the daily check
  sdc_fallback.py sweep                                 post stage: score sessions without scores, judge every
                                                        deferred / not yet judged run against the whole dataset
  sdc_fallback.py prepare --tag sub-X_ses-Y            sdc_fallback.sbatch: overlay + edited copies + verification
  sdc_fallback.py compare --tag sub-X_ses-Y --out DIR  sdc_fallback.sbatch: score attempt 2 in DIR, keep1 / keep2
  sdc_fallback.py record  --tag sub-X_ses-Y            write the known_issues_manual.tsv row (idempotent)
  sdc_fallback.py candidates --bids DIR --sub X --ses Y  list the candidate field maps of every BOLD run (emulation)
"""
import argparse
import datetime
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
PL = Path(os.environ.get("PL_CODE_ROOT", HERE.parent))
sys.path.insert(0, str(PL / "06_box_package"))
import sdc_check  # noqa: E402  (edge_score, xfm_shift_rot: the one SDC score of the pipeline)

# The SDC FAIL thresholds are auto_qc.py's (one rule for QC and for the fallback). auto_qc.py imports the whole QC
# stack (nibabel, pandas, lab_ids, ...); read its TH dict without importing it when that fails.
try:
    import auto_qc  # noqa: E402
    QC_TH = auto_qc.TH
except Exception:   # pragma: no cover - fallback for a stripped environment
    QC_TH = {"sdc_z_fail": -6.0, "sdc_ratio_fail": 0.65, "sdc_z_fail2": -3.0, "sdc_ratio_fail2": 0.55,
             "sdc_min_runs": 20, "sdc_small_frac": 0.6, "sdc_min_median": 0.20}

FB = {
    "min_ref_runs": int(os.environ.get("SDC_FB_MIN_REF_RUNS", 50)),   # running reference size before judging in-task
    "min_method_runs": 50,          # use the same-method subset of the reference when it has this many runs
    "keep_min_gain": 0.10,          # attempt 2 must raise the edge score of a triggered run by at least this
    "other_runs_tol": 0.05,         # ... and may lower the other runs of the session by at most this
    # at most ONE automatic second fMRIPrep attempt per session in its lifetime (2 attempts in all, user 2026-11-16);
    # a fallback task that ended without a result (preemption, node failure) may be submitted again, max_submits in all
    "max_fallback_runs": 1,
    "max_submits": int(os.environ.get("SDC_FB_MAX_SUBMITS", 2)),
    # the edge score only measures alignment when the field map reference has edges: with a reference median below
    # this (NEBULA101 GRE magnitude, median 0.10) the FAIL rule fired on 2 aligned runs (back-test), so such a run is
    # flagged for a person (picture), never rerun automatically. Same value as auto_qc.py (FAIL becomes CHECK there).
    "min_median": QC_TH.get("sdc_min_median", 0.20),
}
# states in which a fallback task owns the session (submitted .. applying); final: ok, deferred, flag, keep1, applied
ACTIVE_TASK = ("submitted", "prepared", "attempt2_done", "keep2", "applying")   # a fallback task owns the session
ACTIVE = ("requested",) + ACTIVE_TASK
# provisional states of the in-task check (judged again by the sweep): ok, deferred, watch, flag
METHOD = {"phasediff": "PHASEDIFF", "phase1": "PHASEDIFF", "phase2": "PHASEDIFF", "fieldmap": "MAPPED",
          "epi": "PEPOLAR", "bold": "PEPOLAR", "sbref": "PEPOLAR", "dwi": "PEPOLAR"}


# ----------------------------------------------------------------------------------------------------------- rule
def robust(ref):
    """(median, 1.4826 x MAD) of the reference scores, as auto_qc.rz computes them."""
    ref = np.asarray([x for x in ref if np.isfinite(x)], dtype=float)
    if not ref.size:
        return np.nan, np.nan
    med = float(np.median(ref))
    return med, float(np.median(np.abs(ref - med)) * 1.4826)


def verdict(edge, med, mad, n_ref, min_ref=None, th=QC_TH):
    """Verdict of one run from the reference statistics (median, 1.4826 x MAD, number of reference runs).
    -> (verdict, z, ratio); verdict trigger | flag_low_median | ok | defer | no_score. The auto_qc.py SDC FAIL rule,
    acted on only when the reference median shows that the score is informative (FB min_median)."""
    min_ref = FB["min_ref_runs"] if min_ref is None else min_ref
    if edge is None or not np.isfinite(edge):
        return "no_score", np.nan, np.nan
    if n_ref < max(min_ref, 1):
        return "defer", np.nan, np.nan
    z = (edge - med) / mad if mad and mad > 0 else 0.0
    ratio = edge / med if med > 0 else 1.0
    fail = (z < th["sdc_z_fail"] and ratio < th["sdc_ratio_fail"]) or \
           (z < th["sdc_z_fail2"] and ratio < th["sdc_ratio_fail2"])
    if fail and not med >= FB["min_median"]:
        return "flag_low_median", z, ratio
    return ("trigger" if fail else "ok"), z, ratio


def judge(edge, ref, min_ref=None, th=QC_TH):
    """Verdict of one run against a reference of other runs' edge scores.
    -> (verdict, z, ratio, median, n_ref)."""
    ref = [x for x in ref if np.isfinite(x)]
    med, mad = robust(ref)
    v, z, ratio = verdict(edge, med, mad, len(ref), min_ref, th)
    return v, z, ratio, med, len(ref)


def pick_reference(rows, method):
    """Edge scores of the reference: the same field map method when there are enough of them, else all."""
    same = [r["edge"] for r in rows if r.get("method") == method]
    if method and len(same) >= FB["min_method_runs"]:
        return same, method
    return [r["edge"] for r in rows], "all"


# ------------------------------------------------------------------------------------- candidates (sdcflows logic)
def _listify(x):
    return [] if x is None else ([x] if isinstance(x, str) else list(x))


def _ents(name):
    base = name.split(".")[0]
    parts = base.split("_")
    return dict(p.split("-", 1) for p in parts[:-1] if "-" in p), parts[-1]


def _sidecar(nii):
    s = str(nii)
    return Path(s[:-7] + ".json") if s.endswith(".nii.gz") else Path(s[:-4] + ".json")


def _read_json(p):
    try:
        return json.loads(Path(p).read_text())
    except Exception:
        return {}


def _norm_intent(x, sub):
    """sdcflows _normalize_intent: bids::sub-X/ses-Y/func/f -> ses-Y/func/f (only for the estimator's main file)."""
    pre = f"bids::sub-{sub}/"
    return x[len(pre):] if x.startswith(pre) else x


def estimators_py(bids, sub, ses):
    """Emulation of sdcflows 2.13 find_estimators + fMRIPrep 25.1 get_estimator for one session (fmap filter
    {"session": ses}, no fieldmap-less SDC). Returns (estimators, runs):
      estimators  [{id, method, sources: [paths], intents: set of subject-relative paths}] in sdcflows' order
      runs        {bold relpath (ses-Y/func/...): [estimator ids in fMRIPrep's order]}  (first = the one used)
    Only the session's own files are read. The container check (verify) is the exact one; this one is for the
    decision (cheap) and the back-test."""
    bids = Path(bids)
    sroot = bids / f"sub-{sub}"
    sdir = sroot / f"ses-{ses}"
    files = sorted(p for p in sdir.rglob("*") if p.name.endswith((".nii", ".nii.gz")) and not p.name.startswith("."))
    est = []

    def add(method, sources, intents, bid=None):
        est.append({"id": bid or f"auto_{len([e for e in est if e['id'].startswith('auto_')]):05d}",
                    "method": method, "sources": [str(s) for s in sources], "intents": set(intents)})

    # Step 1: B0FieldIdentifier anywhere in the session -> only those estimators
    b0 = {}
    for f in files:
        for i in _listify(_read_json(_sidecar(f)).get("B0FieldIdentifier")):
            b0.setdefault(i, []).append(f)
    if b0:
        for i in sorted(b0):
            srcs = b0[i]
            sfx = {_ents(s.name)[1] for s in srcs}
            m = next((METHOD[x] for x in ("phasediff", "phase1", "fieldmap") if x in sfx), "PEPOLAR")
            intents = {x for s in srcs for x in _listify(_read_json(_sidecar(s)).get("IntendedFor"))}
            add(m, srcs, intents, bid=i)
    else:
        fm = [f for f in files if f.parent.name == "fmap"]
        # 2a: one estimator per fieldmap / phasediff / phase1 file; the magnitude (and phase2) files are added by
        #     name and their OWN sidecars count for IntendedFor (not normalized, as in sdcflows)
        for f in fm:
            _, sfx = _ents(f.name)
            if sfx not in ("fieldmap", "phasediff", "phase1"):
                continue
            srcs = [f]
            if sfx == "phase1":
                srcs.append(Path(str(f).replace("_phase1", "_phase2")))
            mags = ["_magnitude"] if sfx == "fieldmap" else ["_magnitude1", "_magnitude2"]
            for mg in mags:
                cand = Path(str(f).replace(f"_{sfx}", mg))
                if cand.exists():
                    srcs.append(cand)
            if not any("_magnitude" in s.name for s in srcs):
                continue   # sdcflows: no anatomical reference -> no estimator
            intents = {_norm_intent(x, sub) for x in _listify(_read_json(_sidecar(f)).get("IntendedFor"))}
            for s in srcs[1:]:
                intents |= set(_listify(_read_json(_sidecar(s)).get("IntendedFor")))
            add(METHOD[sfx], srcs, intents)
        # 2b: EPI field maps with >1 direction per (acq, ce), grouped by identical IntendedFor
        epi = [f for f in fm if _ents(f.name)[1] == "epi"]
        acqs = sorted({_ents(f.name)[0].get("acq") for f in epi if _ents(f.name)[0].get("acq")}) + [None]
        ces = sorted({_ents(f.name)[0].get("ce") for f in epi if _ents(f.name)[0].get("ce")}) + [None]
        used = set()
        for acq in acqs:
            for ce in ces:
                grp = [f for f in epi if _ents(f.name)[0].get("acq") == acq and _ents(f.name)[0].get("ce") == ce]
                if len({_ents(f.name)[0].get("dir") for f in grp}) < 2:
                    continue
                by_intent = {}
                for f in grp:
                    it = tuple(_norm_intent(x, sub) for x in _listify(_read_json(_sidecar(f)).get("IntendedFor")))
                    by_intent.setdefault(it, []).append(f)
                for it, col in by_intent.items():
                    pes = {_read_json(_sidecar(f)).get("PhaseEncodingDirection") for f in col}
                    if len(pes) < 2:
                        continue   # sdcflows: only one PE direction -> ValueError, skipped
                    add("PEPOLAR", col, set(it)); used.update(col)
        # 2c: single-PE EPI with IntendedFor, paired with each target run
        for f in epi:
            if f in used:
                continue
            for x in _listify(_read_json(_sidecar(f)).get("IntendedFor")):
                x = _norm_intent(x, sub)
                tgt = sroot / x
                if tgt.exists() and _read_json(_sidecar(tgt)).get("PhaseEncodingDirection") != \
                        _read_json(_sidecar(f)).get("PhaseEncodingDirection"):
                    add("PEPOLAR", [f, tgt], {x})
    runs = {}
    for b in files:
        e, sfx = _ents(b.name)
        if sfx != "bold" or b.parent.name != "func":
            continue
        rel = b.relative_to(sroot).as_posix()
        src = _listify(_read_json(_sidecar(b)).get("B0FieldSource"))
        ids = [i for i in src if any(x["id"] == i for x in est)] if src else \
            sorted(x["id"] for x in est if rel in x["intents"])
        runs[rel] = ids
    return est, runs


# The exact check: the container's own sdcflows + fMRIPrep code on a BIDS folder (used by `verify` on the overlay).
CONTAINER_SNIPPET = r'''
import json, sys
from bids.layout import BIDSLayout
from sdcflows.utils.wrangler import find_estimators
from fmriprep.workflows.base import get_estimator
root, sub, ses = sys.argv[1:4]
lay = BIDSLayout(root, validate=False)
est = find_estimators(layout=lay, subject=sub, fmapless=False, force_fmapless=False, bids_filters={"session": ses})
by_id = {e.bids_id: {"method": e.method.name, "sources": sorted(str(s.path) for s in e.sources)} for e in est}
runs = {}
for b in lay.get(subject=sub, session=ses, suffix="bold", extension=[".nii", ".nii.gz"]):
    runs[b.path] = [i for i in get_estimator(lay, b.path) if i in by_id]
print(json.dumps({"estimators": by_id, "runs": runs}))
'''


def estimators_container(bids, sub, ses, img, binds=()):
    cmd = ["apptainer", "exec", "--cleanenv", "-B", str(bids)] + [x for b in binds for x in ("-B", str(b))] + \
          [str(img), "python", "-c", CONTAINER_SNIPPET, str(bids), sub, ses]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if out.returncode:
        raise RuntimeError(f"container check failed: {out.stderr[-800:]}")
    return json.loads(out.stdout.strip().splitlines()[-1])


# --------------------------------------------------------------------------------------------------- scoring
def split_tag(tag):
    m = re.match(r"sub-([^_]+)_ses-(.+)$", tag)
    return m.group(1), m.group(2)


def score_session(root, sub, ses):
    """Scores of every preprocessed run of a session in an fMRIPrep output folder (the merged $FMRIPREP_DIR or the
    output of attempt 2): edge score, panels, field map id used, its method and raw sources, boldref->fmap shift."""
    root = Path(root)
    func = root / f"sub-{sub}" / f"ses-{ses}" / "func"
    figs = [root / f"sub-{sub}" / "figures", root / f"sub-{sub}" / f"ses-{ses}" / "figures"]
    fmeta = {}
    for j in (root / f"sub-{sub}" / f"ses-{ses}" / "fmap").glob("*_desc-preproc_fieldmap.json"):
        d = _read_json(j)
        raw = [str(x) for x in _listify(d.get("RawSources"))]
        sfx = {_ents(Path(x).name)[1] for x in raw}
        m = next((METHOD[x] for x in ("phasediff", "phase1", "fieldmap") if x in sfx), "PEPOLAR" if raw else "")
        fmeta[str(d.get("B0FieldIdentifier", "")).replace("_", "")] = {"id": d.get("B0FieldIdentifier"), "method": m,
                                                                     "raw": raw}
    rows = []
    # the runs: preprocessed BOLD files, or their confounds tables (a dataset written with TAR_EXCLUDE_BOLD or read
    # after the BOLD files were moved still has these)
    stems = {p.name.split("_space-")[0] for p in func.glob("*_space-*_desc-preproc_bold.nii.gz")}
    stems |= {p.name[:-len("_desc-confounds_timeseries.tsv")] for p in func.glob("*_desc-confounds_timeseries.tsv")}
    for stem in sorted(stems):
        r = {"run": stem, "edge": np.nan, "n_panels": 0, "fmapid": "", "method": "", "raw_sources": [],
             "shift_mm": np.nan, "rot_deg": np.nan}
        svg = next((d / f"{stem}_desc-fmapCoreg_bold.svg" for d in figs if (d / f"{stem}_desc-fmapCoreg_bold.svg").exists()), None)
        if svg:
            e, k = sdc_check.edge_score(svg.read_text(errors="replace"))
            r["edge"], r["n_panels"] = (round(e, 3) if k else np.nan), k
        xf = [x for x in func.glob(f"{stem}_from-boldref_to-*_mode-image_xfm.txt") if "_to-T1w_" not in x.name]
        if xf:
            fid = re.search(r"_to-([A-Za-z0-9]+)_mode-image", xf[0].name).group(1)
            r["shift_mm"], r["rot_deg"] = (round(v, 2) for v in sdc_check.xfm_shift_rot(xf[0].read_text()))
            meta = fmeta.get(fid, {})
            r.update(fmapid=meta.get("id") or fid, method=meta.get("method", ""), raw_sources=meta.get("raw", []))
        rows.append(r)
    return rows


# ------------------------------------------------------------------------------------------------- bookkeeping
def fb_dir(dr):
    return Path(dr) / "sdc_fallback"


def now():
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


SCORE_COLS = ["tag", "run", "edge", "n_panels", "fmapid", "method", "shift_mm", "rot_deg", "attempt", "time"]


def write_scores(dr, tag, rows, attempt):
    """Append the scores of a session to $DATA_ROOT/sdc_fallback/scores.tsv (one file for the whole dataset, appended
    under a lock: thousands of tasks read it, so no file per session). The newest row of a (tag, run) wins, so a kept
    attempt 2 replaces attempt 1 in the reference."""
    p = fb_dir(dr) / "scores.tsv"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        if fh.tell() == 0:
            fh.write("\t".join(SCORE_COLS) + "\n")
        t = now()
        for r in rows:
            fh.write("\t".join(str(x) for x in (tag, r["run"], r["edge"], r["n_panels"], r["fmapid"], r["method"],
                                                r["shift_mm"], r["rot_deg"], attempt, t)) + "\n")


def scored_tags(dr):
    p = fb_dir(dr) / "scores.tsv"
    return {ln.split("\t", 1)[0] for ln in p.read_text().splitlines()[1:]} if p.exists() else set()


def read_reference(dr, exclude_tag):
    """Edge scores (+ method) of every scored run of the OTHER sessions; newest row per (tag, run)."""
    p = fb_dir(dr) / "scores.tsv"
    if not p.exists():
        return []
    last = {}
    for ln in p.read_text().splitlines()[1:]:
        c = ln.split("\t")
        if len(c) < 6 or (exclude_tag is not None and c[0] == exclude_tag):
            continue
        last[(c[0], c[1])] = c
    out = []
    for c in last.values():
        try:
            e = float(c[2])
        except ValueError:
            continue
        if np.isfinite(e):
            out.append({"edge": e, "method": c[5]})
    return out


def load_state(dr, tag):
    p = fb_dir(dr) / tag / "decision.json"
    return json.loads(p.read_text()) if p.exists() else {"tag": tag, "history": []}


def save_state(dr, tag, st, state=None):
    if state:
        st["state"] = state
        st["history"].append([now(), state])
    p = fb_dir(dr) / tag / "decision.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, indent=1, default=str))
    os.replace(tmp, p)


def log_decisions(dr, tag, items):
    p = fb_dir(dr) / "decisions.tsv"
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        if fh.tell() == 0:
            fh.write("time\ttag\trun\tattempt\tedge\tverdict\tz\tratio\tref_median\tn_ref\treference\tfmapid\t"
                     "alternatives\taction\n")
        for it in items:
            fh.write("\t".join(str(it.get(k, "")) for k in ("time", "tag", "run", "attempt", "edge", "verdict", "z",
                                                             "ratio", "ref_median", "n_ref", "reference", "fmapid",
                                                             "alternatives", "action")) + "\n")


# ----------------------------------------------------------------------------------------------- check / sweep
def reference_stats(dr):
    """(median, 1.4826 x MAD, n) of the whole dataset, per field map method and over all runs ("all"); the sweep
    judges every run against these, as auto_qc.py does (the run itself included: one session changes nothing)."""
    ref = read_reference(dr, None)
    out = {"all": (*robust([r["edge"] for r in ref]), len(ref))}
    for m in {r["method"] for r in ref if r["method"]}:
        v = [r["edge"] for r in ref if r["method"] == m]
        if len(v) >= FB["min_method_runs"]:
            out[m] = (*robust(v), len(v))
    return out


def decide_session(dr, bids, tag, rows, min_ref, attempt=1, final=False, stats=None):
    """Judge the runs of one session, find alternatives for triggered runs, set the session action. final=True (the
    sweep): a dataset with fewer than sdc_min_runs scored runs is too small for the robust rule; as in auto_qc.py a run
    below sdc_small_frac x the median is then flagged for a person, never rerun automatically."""
    sub, ses = split_tag(tag)
    ref = read_reference(dr, tag) if stats is None else None
    items, trig = [], []
    for r in rows:
        if stats is None:
            vals, which = pick_reference(ref, r["method"])
            v, z, ratio, med, n = judge(r["edge"], vals, min_ref)
        else:
            which = r["method"] if r["method"] in stats else "all"
            med, mad, n = stats[which]
            v, z, ratio = verdict(r["edge"], med, mad, n, min_ref)
            vals = None
        it = {"time": now(), "tag": tag, "run": r["run"], "attempt": attempt, "edge": r["edge"], "verdict": v,
              "z": round(z, 2) if np.isfinite(z) else "", "ratio": round(ratio, 2) if np.isfinite(ratio) else "",
              "ref_median": round(med, 3) if np.isfinite(med) else "", "n_ref": n, "reference": which,
              "fmapid": r["fmapid"]}
        items.append(it)
        if v == "trigger":
            trig.append((r, it))
        elif v == "flag_low_median":
            it["action"] = "flag"
        elif v == "defer" and final:
            med_s = robust(vals)[0] if vals is not None else med
            small = np.isfinite(med_s) and med_s > 0 and r["edge"] < QC_TH.get("sdc_small_frac", 0.6) * med_s
            it.update(verdict="small_dataset", action="flag" if small else "",
                      ratio=round(r["edge"] / med_s, 2) if np.isfinite(med_s) and med_s > 0 else "")
    action = "ok" if not any(i["verdict"] == "defer" for i in items) else "deferred"
    if any(i.get("action") == "flag" for i in items):
        action = "flag"
    if trig:
        try:
            est, runs = estimators_py(bids, sub, ses)
        except Exception as ex:
            est, runs = [], {}
            print(f"{tag}: candidate listing failed: {ex!r}")
        byid = {e["id"]: e for e in est}
        for r, it in trig:
            rel = next((k for k in runs if Path(k).name.startswith(r["run"] + "_bold")), None)
            ids = runs.get(rel, []) if rel else []
            used = r["fmapid"]
            it["bold_rel"] = rel
            alts = [i for i in ids if i != used]
            if ids and used and ids[0] != used:
                # the emulation does not reproduce fMRIPrep's choice: no BIDS edit is trusted, but a retry with the
                # same field maps and a new seed needs none
                it["alternatives"] = f"emulation_disagrees(used {used}, emulated {ids[0]})"
                it["action"] = "rerun_seed"
            elif alts:
                it["alternatives"] = ",".join(f"{i}:{byid[i]['method']}" for i in alts)
                it["action"] = "rerun"
            else:
                # no other field map: the failure may be random on the BOLD side (no --random-seed: the seed drives
                # the boldref mask and the boldref -> field map registration; SDC mask patch v2 work 2026-11-16:
                # a rerun with a new seed fixed them), so retry once with the same field maps and a new seed
                it["alternatives"] = "none"
                it["action"] = "rerun_seed"
        lt = lifetime(dr, tag)
        if lt.get("fallback", 0) >= FB["max_fallback_runs"]:
            for r, it in trig:
                it["action"] = "flag"
                it["alternatives"] = f"{it.get('alternatives', '')}; automatic retry already made ({lt})"
            action, mode = "flag", ""
        else:
            # a field map switch also runs with a new seed, so it covers both causes; it wins when possible
            mode = "switch" if any(it["action"] == "rerun" for _, it in trig) else "seed"
            if mode == "switch":   # runs without an alternative are retried in the same attempt (new seed)
                for _, it in trig:
                    if it["action"] == "rerun_seed":
                        it["action"] = "rerun_seed_in_switch"
            action = "requested"
        return items, action, mode
    return items, action, ""


def lifetime(dr, tag):
    """Automatic second attempts of this session over its lifetime ({"fallback": n, "submits": k}); survives the
    archiving of decision.json when a person reruns the session from scratch."""
    p = fb_dir(dr) / tag / "lifetime.json"
    return json.loads(p.read_text()) if p.exists() else {}


def bump_lifetime(dr, tag, key):
    p = fb_dir(dr) / tag / "lifetime.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    d = json.loads(p.read_text()) if p.exists() else {}
    d[key] = int(d.get(key, 0)) + 1
    tmp = p.with_suffix(".tmp"); tmp.write_text(json.dumps(d)); os.replace(tmp, p)
    return d


def cmd_check(a):
    dr, bids, tag = Path(a.data_root), Path(a.bids), a.tag
    sub, ses = split_tag(tag)
    st = load_state(dr, tag)
    if os.environ.get("SDC_FB_APPLY") == "1":
        print(f"{tag}: attempt 2 is being applied by sdc_fallback.sbatch; not judged here"); return 0
    if st.get("state") in ACTIVE_TASK:
        print(f"{tag}: fallback state {st['state']} (a fallback task works on it), not judged again"); return 0
    (fb_dir(dr) / "requests" / tag).unlink(missing_ok=True)   # a request of an older result of this session is void
    if st.get("state") in ("flag", "applied", "keep1"):
        # a new first result of a session that went through the fallback before (rerun from scratch by a person):
        # the old record is kept aside and the new result is judged like any other
        old = fb_dir(dr) / tag / "decision.json"
        old.rename(old.with_name(f"decision_before_{datetime.datetime.now():%Y%m%d_%H%M%S}.json"))
        st = {"tag": tag, "history": []}
    rows = score_session(Path(a.fmriprep_dir), sub, ses)
    if not any(np.isfinite(r["edge"]) for r in rows):
        print(f"{tag}: no SDC figure (no field map used): nothing recorded"); return 0   # no files for such sessions
    write_scores(dr, tag, rows, 1)
    items, action, mode = decide_session(dr, bids, tag, rows, a.min_ref if a.min_ref is not None else FB["min_ref_runs"])
    for it in items:
        it.setdefault("action", "")
    log_decisions(dr, tag, items)
    # in-task decisions are provisional (the back-test: a running reference made 4 aligned ExampleStudy runs triggers that the
    # whole dataset does not): "watch" = would be rerun, "flag" = would go to a person; the sweep of the post stage
    # decides against the whole dataset and only it writes rerun requests
    action = {"requested": "watch"}.get(action, action)
    st.update(attempt1=rows, judged=items, mode=mode)
    save_state(dr, tag, st, action)
    print(f"{tag}: {action} " + "; ".join(f"{i['run']} {i['verdict']} edge {i['edge']} {i.get('alternatives', '')}"
                                           for i in items if i["verdict"] in ("trigger",)))
    return 0


def cmd_sweep(a):
    """Every session with a done marker: score it if not yet scored; judge again every session whose runs were
    deferred or judged with a smaller reference, now against the whole dataset."""
    dr, fp = Path(a.data_root), Path(a.fmriprep_dir)
    tags = sorted(p.name[:-5] for p in fp.glob("sub-*_ses-*.html"))
    done_scores = scored_tags(dr)
    n_new = n_req = 0
    # sessions finished without the in-task check (finish_sessions.sh, packs before the change, imports): score first,
    # so that the statistics include them
    for tag in tags:
        sub, ses = split_tag(tag)
        if tag not in done_scores and any((fp / f"sub-{sub}" / "figures").glob(f"{tag}_*desc-fmapCoreg_bold.svg")):
            st = load_state(dr, tag)
            if st.get("state") in ACTIVE + ("keep1", "applied"):
                continue
            rows = score_session(fp, sub, ses); write_scores(dr, tag, rows, 1); n_new += 1
            st["attempt1"] = rows; save_state(dr, tag, st, "scored")
    stats = reference_stats(dr)
    print("dataset reference:", {k: (round(v[0], 3), round(v[1], 3), v[2]) for k, v in stats.items()})
    for tag in tags:
        st = load_state(dr, tag)
        if st.get("state") in ACTIVE + ("keep1", "applied"):
            continue
        sub, ses = split_tag(tag)
        if not any((fp / f"sub-{sub}" / "figures").glob(f"{tag}_*desc-fmapCoreg_bold.svg")):
            continue                                  # no field map used in this session (cheap test, no state file)
        rows = st.get("attempt1") or score_session(fp, sub, ses)
        if not any(np.isfinite(float(r["edge"])) for r in rows):
            continue
        items, action, mode = decide_session(dr, Path(a.bids), tag, rows, QC_TH.get("sdc_min_runs", 20), final=True,
                                             stats=stats)
        for it in items:
            it.setdefault("action", ""); it["verdict"] = it["verdict"] + "(sweep)"
        log_decisions(dr, tag, items)
        st.update(judged_sweep=items, mode=mode); save_state(dr, tag, st, action)
        if action == "requested":
            (fb_dir(dr) / "requests").mkdir(parents=True, exist_ok=True)
            (fb_dir(dr) / "requests" / tag).write_text(now() + "\n"); n_req += 1
    n_flag = 0
    for tag in tags:   # sessions for a person (no alternative, or the check disagreed): their known issue row
        if load_state(dr, tag).get("state") == "flag":
            write_record(dr, tag); n_flag += 1
    print(f"sweep: {len(tags)} sessions, {n_new} scored now, {n_req} new rerun requests, {n_flag} flagged for a person")
    return 0


# -------------------------------------------------------------------------------------------- prepare / verify
def _link_tree(src, dst):
    """dst mirrors src: real directories, every file a symlink to the file in src (never a copy, never raw edits)."""
    for d, dirs, fls in os.walk(src):
        rel = Path(d).relative_to(src)
        (dst / rel).mkdir(parents=True, exist_ok=True)
        for f in fls:
            t = dst / rel / f
            if not t.exists() and not t.is_symlink():
                os.symlink(Path(d) / f, t)


def build_overlay(bids, sub, out):
    """BIDS overlay with the whole subject (all sessions, so fMRIPrep names its reports as in attempt 1) and the
    top-level files (dataset_description, inherited sidecars)."""
    bids, out = Path(bids), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for f in bids.iterdir():
        if f.is_file() and not (out / f.name).exists():
            os.symlink(f, out / f.name)
    _link_tree(bids / f"sub-{sub}", out / f"sub-{sub}")


def _replace_in_overlay(p, data, ov):
    """Write data as a regular file at p, replacing the link there. Refuses any path outside the overlay: the dataset's
    BIDS folder (a view or the raw download itself) is never written to."""
    p, ov = Path(p), Path(ov).resolve()
    pp = p.parent.resolve()                 # the folder is real inside the overlay; the file itself may be a link
    if pp != ov and ov not in pp.parents:
        raise RuntimeError(f"refusing to write outside the overlay {ov}: {p}")
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\n")
    if p.exists() or p.is_symlink():
        p.unlink()                          # removes the link only; its target stays untouched
    os.replace(tmp, p)


def drop_intents(json_path, targets, sub, ov):
    """Replace the overlay's link by an edited copy without the target runs in IntendedFor (both the relative and the
    bids:: form). Returns the removed entries."""
    p = Path(json_path)
    d = json.loads(p.read_text())          # follows the link: the original sidecar
    it = d.get("IntendedFor")
    if it is None:
        return []
    lst = _listify(it)
    gone = [x for x in lst if _norm_intent(x, sub) in targets]
    if gone:
        d["IntendedFor"] = [x for x in lst if x not in gone]
        _replace_in_overlay(p, d, ov)
    return gone


def cmd_prepare(a):
    dr, bids, tag = Path(a.data_root), Path(a.bids), a.tag
    sub, ses = split_tag(tag)
    st = load_state(dr, tag)
    # the new seed of attempt 2 (fMRIPrep --random-seed; attempt 1 ran without one, so with a random seed): kept
    # across a requeue so that a resumed attempt 2 keeps its seed
    seed = st.get("seed") or secrets.randbelow(65535) + 1
    if st.get("mode") == "seed":
        st.update(seed=seed, overlay="", edits=[], verify_problems=[])
        save_state(dr, tag, st, "prepared")
        print(json.dumps({"tag": tag, "mode": "seed", "seed": seed, "problems": []}, indent=1))
        return 0
    trig = [i for i in st.get("judged_sweep", st.get("judged", [])) if i.get("action") == "rerun"]
    if not trig:
        print(f"{tag}: nothing to prepare"); return 1
    ov = fb_dir(dr) / tag / "bids"
    if ov.exists():
        print(f"{tag}: overlay exists ({ov}); verifying it again", file=sys.stderr)
    else:
        build_overlay(bids, sub, ov)
    rows = {r["run"]: r for r in st["attempt1"]}
    edits = []
    est0, runs0 = estimators_py(bids, sub, ses)      # the choice fMRIPrep made in attempt 1 (original folder)
    byid0 = {e["id"]: e for e in est0}
    def in_overlay(x):
        """A source path (fMRIPrep's RawSources or the emulation, both in BIDS_DIR) -> the same file in the overlay."""
        x = Path(x)
        try:
            return ov / x.relative_to(bids)
        except ValueError:
            hit = list((ov / f"sub-{sub}" / f"ses-{ses}").rglob(x.name))
            return hit[0] if hit else None
    # group the triggered runs by the estimator they used: one edited copy per sidecar, all its runs removed at once
    by_bad = {}
    for it in trig:
        bad = rows[it["run"]]["fmapid"]
        srcs = [in_overlay(x) for x in rows[it["run"]].get("raw_sources", [])]   # fMRIPrep's own list (exact)
        if not any(srcs) and bad in byid0:
            srcs = [in_overlay(x) for x in byid0[bad]["sources"]]               # else the emulation's
        g = by_bad.setdefault(bad, {"srcs": set(), "runs": set()})
        g["srcs"].update(x for x in srcs if x); g["runs"].add(it["bold_rel"])
    for bad, g in by_bad.items():
        if bad.startswith("auto_"):
            for src in sorted(g["srcs"]):
                if src.parent.name != "fmap":
                    continue   # a BOLD/sbref source of a single-PE estimator: its IntendedFor is not used
                js = _sidecar(src)
                gone = drop_intents(js, g["runs"], sub, ov) if js.exists() or js.is_symlink() else []
                edits.append({"json": str(js), "removed": gone})
        else:
            # B0FieldIdentifier datasets: drop the bad id from each run's B0FieldSource (copy, never the original)
            for rel in sorted(g["runs"]):
                js = _sidecar(ov / f"sub-{sub}" / rel)
                d = json.loads(js.read_text()); src = _listify(d.get("B0FieldSource"))
                d["B0FieldSource"] = [x for x in src if x != bad]
                _replace_in_overlay(js, d, ov)
                edits.append({"json": str(js), "removed_b0fieldsource": bad})
    # verification 1 (emulation): the bad estimator is gone for the triggered runs, the alternative is used, every
    # other run keeps its field map (compared by source files, the ids may be renumbered)
    est1, runs1 = estimators_py(ov, sub, ses)
    src0 = {k: (sorted(Path(s).name for s in byid0[v[0]]["sources"]) if v else []) for k, v in runs0.items()}
    byid1 = {e["id"]: e for e in est1}
    src1 = {k: (sorted(Path(s).name for s in byid1[v[0]]["sources"]) if v else []) for k, v in runs1.items()}
    problems = []
    for it in trig:
        rel = it["bold_rel"]
        if not runs1.get(rel):
            problems.append(f"{rel}: no field map left after the edit")
        elif src1[rel] == src0[rel]:
            problems.append(f"{rel}: still uses the same field map after the edit ({src1[rel]})")
    for k in runs0:
        if k not in {i["bold_rel"] for i in trig} and src1.get(k) != src0.get(k):
            problems.append(f"{k}: field map of an untouched run changed ({src0.get(k)} -> {src1.get(k)})")
    # verification 2 (exact): the container's own code on the overlay, unless switched off
    exact = None
    if os.environ.get("FMRIPREP_IMG") and os.environ.get("SDC_FB_CONTAINER_CHECK", "1") == "1":
        try:
            exact = estimators_container(ov, sub, ses, os.environ["FMRIPREP_IMG"], binds=[bids])
            for it in trig:
                key = str(ov / f"sub-{sub}" / it["bold_rel"])
                ids = exact["runs"].get(key, [])
                if not ids:
                    problems.append(f"{it['bold_rel']}: container check: no field map"); continue
                got = sorted(Path(s).name for s in exact["estimators"][ids[0]]["sources"])
                if got == src0[it["bold_rel"]]:
                    problems.append(f"{it['bold_rel']}: container check: same field map as before ({got})")
            for k, ids in exact["runs"].items():
                rel = Path(k).relative_to(ov / f"sub-{sub}").as_posix()
                if rel in {i["bold_rel"] for i in trig}:
                    continue
                got = sorted(Path(s).name for s in exact["estimators"][ids[0]]["sources"]) if ids else []
                if got != src0.get(rel, []):
                    problems.append(f"{rel}: container check: untouched run changed field map ({src0.get(rel)} -> {got})")
        except Exception as ex:
            problems.append(f"container check could not run: {ex!r}"[:300])
    st.update(edits=edits, verify_problems=problems, overlay=str(ov), seed=seed,
              planned={i["bold_rel"]: src1.get(i["bold_rel"]) for i in trig}, container_check=exact is not None)
    save_state(dr, tag, st, "prepared" if not problems else "flag")
    print(json.dumps({"tag": tag, "mode": "switch", "seed": seed, "edits": edits, "problems": problems}, indent=1))
    return 0 if not problems else 2


# ------------------------------------------------------------------------------------------------- compare
def cmd_compare(a):
    dr, tag = Path(a.data_root), a.tag
    sub, ses = split_tag(tag)
    st = load_state(dr, tag)
    new = score_session(Path(a.out), sub, ses)
    old = {r["run"]: r for r in st["attempt1"]}
    judged = st.get("judged_sweep", st.get("judged", []))
    trig_runs = {i["run"] for i in judged if str(i.get("action", "")).startswith("rerun")}
    switched = {i["run"] for i in judged if i.get("action") == "rerun"}     # these must use another field map now
    ref = read_reference(dr, tag)
    reasons, ok = [], True
    if {r["run"] for r in new} != set(old):
        ok = False; reasons.append(f"run set differs: {sorted(set(old) ^ {r['run'] for r in new})}")
    for r in new:
        o = old.get(r["run"])
        if not o:
            continue
        e1, e2 = float(o["edge"]), float(r["edge"])
        if r["run"] in trig_runs:
            vals, _ = pick_reference(ref, r["method"])
            v, z, ratio, med, n = judge(e2, vals, 0)
            same = sorted(Path(x).name for x in r["raw_sources"]) == sorted(Path(x).name for x in o.get("raw_sources", []))
            if r["run"] in switched and same:
                ok = False; reasons.append(f"{r['run']}: attempt 2 used the same field map")
            if v != "ok" or not (e2 >= e1 + FB["keep_min_gain"]):
                ok = False
            reasons.append(f"{r['run']}: edge {e1:.3f} -> {e2:.3f} ({v} vs median {med:.2f}, {r['method']} {r['fmapid']})")
        elif np.isfinite(e1) and np.isfinite(e2) and e2 < e1 - FB["other_runs_tol"]:
            ok = False; reasons.append(f"{r['run']} (not triggered): edge {e1:.3f} -> {e2:.3f}")
    st.update(attempt2=new, compare=reasons)
    save_state(dr, tag, st, "keep2" if ok else "keep1")
    log_decisions(dr, tag, [{"time": now(), "tag": tag, "run": r["run"], "attempt": 2, "edge": r["edge"],
                             "verdict": "compare", "fmapid": r["fmapid"], "action": "keep2" if ok else "keep1"}
                            for r in new])
    print(("KEEP2 " if ok else "KEEP1 ") + "; ".join(reasons))
    return 0 if ok else 3


# -------------------------------------------------------------------------------------------------- record
MANUAL_COLS = ["category", "severity", "subject_id", "time_id", "bids_session", "run", "issue", "effect_in_package",
               "evidence", "to_check", "ai_verdict", "check_result", "checked_by"]


def cmd_record(a):
    return write_record(Path(a.data_root), a.tag)


# categories of the rows this module writes (06_box_package/known_issues.py CATS has the same names)
CAT_SWITCH, CAT_SEED, CAT_KEPT1, CAT_NONE = ("sdc_fieldmap_choice", "sdc_retry_seed", "sdc_fallback_kept_first",
                                             "sdc_fallback_none")


def write_record(dr, tag):
    """known_issues_manual.tsv rows of the session's fallback, ONE ROW PER RUN (the run column is the run's file stem,
    as in the automatic rows, so that the index runs table gets the flag; several runs in one cell match no run).
    Rows written earlier for this session by this module (evidence sdc_fallback/<tag>/) are replaced; rows written by
    a person stay."""
    sub, ses = split_tag(tag)
    st = load_state(dr, tag)
    s = st.get("state")
    judged = st.get("judged_sweep", st.get("judged", []))
    runs = [i for i in judged if str(i.get("verdict", "")).startswith("trigger") or i.get("action")]
    a2 = {r["run"]: r for r in st.get("attempt2", [])}
    ev = f"sdc_fallback/{tag}/decision.json"
    rows = []
    for i in runs:
        e1 = f"{float(i['edge']):.2f}"
        med = i.get("ref_median", "")
        base = f"SDC edge score {e1} (dataset median {med}, robust z {i.get('z', '')})"
        act = i.get("action", "")
        if s in ("keep2", "applying", "applied") and i["run"] in a2 and act.startswith("rerun"):
            e2 = f"{float(a2[i['run']]['edge']):.2f}"
            if act == "rerun":
                fm = ", ".join(Path(x).name for x in a2[i["run"]].get("raw_sources", []))
                cat, sev = CAT_SWITCH, "info"
                issue = (f"{base} with the field map fMRIPrep chose first ({i['fmapid']}); automatic fallback: the "
                         f"session was rerun with the other field map IntendedFor the run -> edge {e2}")
                eff = f"corrected with {fm} (FreeSurfer reused; sdc_fallback, attempt 2 kept)"
            else:
                cat, sev = CAT_SEED, "info"
                issue = (f"{base}; no other field map for the run: automatic retry with the same field map and a new "
                         f"random seed ({st.get('seed')}) -> edge {e2}")
                eff = "attempt 2 kept (same field map, new seed; FreeSurfer reused; sdc_fallback)"
            chk = f"desc-fmapCoreg figures of both attempts: sdc_fallback/{tag}/"
        elif s == "keep1" and act.startswith("rerun"):
            e2 = f"{float(a2[i['run']]['edge']):.2f}" if i["run"] in a2 else "n/a"
            cat, sev = CAT_KEPT1, "check"
            how = "the other field map" if act == "rerun" else f"the same field map and a new seed ({st.get('seed')})"
            issue = f"{base}; the automatic retry with {how} was not better (edge {e2}): first result kept"
            eff = "in the package as processed (the field map may be applied in the wrong place)"
            chk = "look at the picture; decide keep or --ignore fieldmaps for this run (person only)"
        elif act == "flag" or (s == "flag" and str(i.get("verdict", "")).startswith("trigger")):
            cat, sev = CAT_NONE, "check"
            v = str(i.get("verdict", ""))
            why = ("the dataset median is below the level where the score measures alignment" if "low_median" in v
                   else "too few runs in the dataset for the dataset rule" if "small_dataset" in v
                   else "; ".join(x for x in [str(i.get("alternatives", "")), "; ".join(st.get("verify_problems", []))] if x)
                   or "see decision.json")
            issue = f"{base}; no automatic retry ({why})"
            eff = "in the package as processed (the field map may be applied in the wrong place)"
            chk = "look at the picture (rest_qc/figures_sdc); decide keep or --ignore fieldmaps (person only)"
        else:
            continue   # requested / running: the row comes with the result
        rows.append({"category": cat, "severity": sev, "subject_id": f"sub-{sub}", "time_id": f"ses-{ses}",
                     "bids_session": tag, "run": i["run"], "issue": issue, "effect_in_package": eff, "evidence": ev,
                     "to_check": chk, "ai_verdict": "", "check_result": "", "checked_by": ""})
    p = dr / "known_issues_manual.tsv"
    with open(p, "a+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0); lines = fh.read().splitlines()
        cols = lines[0].split("\t") if lines else MANUAL_COLS
        keep = [ln for ln in lines[1:] if f"sdc_fallback/{tag}/" not in ln]
        new = ["\t".join(str(r.get(c, "")).replace("\t", " ").replace("\n", " ") for c in cols) for r in rows]
        fh.seek(0); fh.truncate()
        fh.write("\n".join(["\t".join(cols)] + keep + new) + "\n")
    print(f"{tag}: {len(rows)} known_issues_manual.tsv rows ({s})")
    return 0


def cmd_mark_submitted(a):
    """sdc_fallback_submit.sh: the session's fallback task is in the queue (state, job id, lifetime counters)."""
    dr, tag = Path(a.data_root), a.tag
    st = load_state(dr, tag)
    lt = lifetime(dr, tag)
    if not lt.get("fallback"):
        lt = bump_lifetime(dr, tag, "fallback")       # the one automatic second attempt of this session
    lt = bump_lifetime(dr, tag, "submits")
    st["job"] = a.job
    save_state(dr, tag, st, "submitted")
    (fb_dir(dr) / "requests" / tag).unlink(missing_ok=True)
    print(f"{tag}: submitted as {a.job} ({lt})")
    return 0


def cmd_status(a):
    """One line per session with a fallback record (state, mode, seed, job); for the daily check."""
    for p in sorted((fb_dir(Path(a.data_root))).glob("sub-*_ses-*/decision.json")):
        d = json.loads(p.read_text())
        lt = lifetime(Path(a.data_root), d.get("tag", p.parent.name))
        trig = [i["run"].split("_ses-", 1)[-1] for i in d.get("judged_sweep", d.get("judged", []))
                if str(i.get("action", "")) not in ("",)]
        print(f"{p.parent.name}\t{d.get('state', '')}\t{d.get('mode', '')}\tseed={d.get('seed', '')}\t"
              f"job={d.get('job', '')}\tlifetime={lt}\t{'; '.join(trig)}")
    return 0


def cmd_candidates(a):
    est, runs = estimators_py(a.bids, a.sub, a.ses)
    for e in est:
        print(e["id"], e["method"], " ".join(Path(s).name for s in e["sources"]))
    for k, v in runs.items():
        print(k, "->", v, "(several)" if len(v) > 1 else "")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    env = os.environ
    for name in ("check", "sweep", "prepare", "compare", "record", "mark-submitted", "status"):
        p = sp.add_parser(name)
        p.add_argument("--data-root", default=env.get("DATA_ROOT"))
        p.add_argument("--bids", default=env.get("BIDS_DIR"))
        p.add_argument("--fmriprep-dir", default=env.get("FMRIPREP_DIR") or (env.get("DATA_ROOT", "") + "/fmriprep"))
        if name not in ("sweep", "status"):
            p.add_argument("--tag", required=True)
        if name == "mark-submitted":
            p.add_argument("--job", required=True)
        if name == "compare":
            p.add_argument("--out", required=True, help="fMRIPrep output folder of attempt 2")
        if name == "check":
            p.add_argument("--min-ref", type=int, default=None)
    p = sp.add_parser("candidates")
    p.add_argument("--bids", required=True); p.add_argument("--sub", required=True); p.add_argument("--ses", required=True)
    a = ap.parse_args(argv)
    return {"check": cmd_check, "sweep": cmd_sweep, "prepare": cmd_prepare, "compare": cmd_compare,
            "record": cmd_record, "candidates": cmd_candidates, "mark-submitted": cmd_mark_submitted,
            "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
