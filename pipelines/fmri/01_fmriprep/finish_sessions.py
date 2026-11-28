#!/usr/bin/env python3
"""List sessions whose fMRIPrep run finished but was never post-processed (no done marker), e.g. a task that was
preempted or timed out inside post_session.sh. A session qualifies when: no $FMRIPREP_DIR/<tag>.html marker; its
Slurm task (recorded in $SES_OUT_DIR/<tag>/.slurm_task) is no longer queued or running; a report html exists;
FreeSurfer finished (tools/fs_status.py: recon-all.done is not enough, FreeSurfer also writes it when it fails); and
there are as many *desc-preproc_bold.nii.gz files as raw BOLD runs minus the runs listed for that session in
$DATA_ROOT/excluded_runs.tsv (raw runs = only the rest labels of $DATA_ROOT/task_types.tsv when that file exists,
tools/task_types.py); sessions staged by tools/import_fmriprep.py (.imported, no raw BIDS) skip the count. The BOLD count alone cannot catch a failed FreeSurfer in a session without BOLD (0 = 0).
Every counted run must also be complete: next to its *desc-preproc_bold.nii.gz the confounds
(<run>_desc-confounds_timeseries.tsv, read by steps 2, 3 and 6) and the brain mask (<run>_<space>_desc-brain_mask.nii.gz,
read by the step 6 QC) must exist. fMRIPrep can crash after writing the preproc BOLD (2026-11-19, ExampleStudy: bet2
segfault in the BOLD reference skull strip left preproc BOLD + boldref + transforms but no mask and no confounds),
so the count alone marked such sessions done.
usage: finish_sessions.py <out_list>     (environment: DATA_ROOT, BIDS_DIR, FMRIPREP_DIR, SES_OUT_DIR from config.sh)
Writes "<sub> <ses>" lines and prints why the other session folders were skipped. Sessions whose FreeSurfer failed
are written to <out_list stem>_freesurfer_failed.tsv ("<sub> <ses> <reason>"), sessions with an incomplete BOLD run
to <out_list stem>_incomplete_runs.tsv ("<sub> <ses> <preproc BOLD file> <missing files>", one line per run): they keep
no done marker, so the next submission reruns them; read their log first (a failure caused by the input recurs).
"""
import csv
import glob
import os
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fs_status  # noqa: E402
import task_types  # noqa: E402

out_list = Path(sys.argv[1])
root = Path(os.environ["DATA_ROOT"])
bids = Path(os.environ["BIDS_DIR"])
fmriprep = Path(os.environ["FMRIPREP_DIR"])
ses_out = Path(os.environ["SES_OUT_DIR"])

q = subprocess.run(["squeue", "--me", "-h", "-r", "-o", "%i"], capture_output=True, text=True).stdout
alive = {x.strip() for x in q.split("\n") if x.strip()}
tt = root / "task_types.tsv"; tt_exists = tt.is_file()
excl = {}
xf = root / "excluded_runs.tsv"   # sub, ses, run, reason, ...: runs left out on purpose
if xf.exists():
    for r in csv.DictReader(open(xf), delimiter="\t"):
        excl[(r["sub"], r["ses"])] = excl.get((r["sub"], r["ses"]), 0) + 1


NO_FS = set()   # sessions run without FreeSurfer on purpose ($DATA_ROOT/no_freesurfer_sessions.tsv, see config.sh)
_nf = Path(os.environ.get("NO_FS_LIST", str(Path(os.environ.get("DATA_ROOT", ".")) / "no_freesurfer_sessions.tsv")))
if _nf.exists():
    for line in _nf.read_text().splitlines():
        p = line.split()
        if len(p) >= 2:
            NO_FS.add((p[0].removeprefix("sub-"), p[1].removeprefix("ses-")))


def fs_problem(o, sub, ses):
    if (sub, ses) in NO_FS:
        return ""
    # same subject dir as post_session.sh: sub-X_ses-Y (fMRIPrep >= 25.2 with session tracking), else sub-X
    for d in (f"sub-{sub}_ses-{ses}", f"sub-{sub}"):
        if (o / "sourcedata/freesurfer" / d).is_dir():
            return fs_status.problem(o / "sourcedata/freesurfer" / d)
    return "no FreeSurfer subject dir"


def run_missing(bold):
    """Files a finished run has next to its preproc BOLD but this one lacks (same names as denoise_roi_fc.py)."""
    base = bold.name[: -len("_desc-preproc_bold.nii.gz")]
    prefix = base.split("_space-")[0]
    need = (f"{prefix}_desc-confounds_timeseries.tsv", f"{base}_desc-brain_mask.nii.gz")
    return [n for n in need if not (bold.parent / n).exists()]


todo, reasons, fs_failed, incomplete = [], {}, [], []
for o in sorted(ses_out.glob("sub-*_ses-*")):
    sub, ses = o.name[4:].split("_ses-", 1)
    task = (o / ".slurm_task").read_text().strip() if (o / ".slurm_task").exists() else ""
    if (fmriprep / f"{o.name}.html").exists():
        why = "already done"
    elif task in alive:
        why = "task still queued or running"
    elif not any((o / f"{n}.html").exists() for n in (f"sub-{sub}", f"sub-{sub}_anat", f"sub-{sub}_ses-{ses}")):
        why = "no report (unfinished or failed: read its log)"
    elif fsp := fs_problem(o, sub, ses):
        why = "FreeSurfer failed or incomplete (see the _freesurfer_failed list)"
        fs_failed.append(f"{sub} {ses}\t{fsp}\n")
    elif (o / ".imported").exists():
        why = None   # staged from an fMRIPrep output made elsewhere (tools/import_fmriprep.py writes .imported last)
    else:
        raw = glob.glob(str(bids / f"sub-{sub}/ses-{ses}/func/*_bold.nii.gz"))
        # multi-echo: the echoes of a run give ONE fMRIPrep output (named without _echo-<n>) -> count echo groups
        raw = sorted({re.sub(r"_echo-[0-9]+", "", r) for r in raw})
        n_raw = len([r for r in raw if task_types.is_rest(Path(r).name, tt)] if tt_exists else raw) - excl.get((sub, ses), 0)
        outs = sorted(glob.glob(str(o / f"sub-{sub}/ses-{ses}/func/*desc-preproc_bold.nii.gz")))
        n_out = len(outs)
        bad = [(Path(b).name, m) for b in outs if (m := run_missing(Path(b)))]
        if n_out != n_raw:
            why = f"BOLD outputs {n_out} != raw {n_raw}"
        elif bad:
            why = "BOLD run without confounds or brain mask (fMRIPrep crashed late; see the _incomplete_runs list)"
            for b, m in bad:
                incomplete.append(f"{sub} {ses}\t{b}\tmissing {','.join(m)}\n")
                print(f"incomplete run {sub} {ses}: {b} missing {', '.join(m)}")
        else:
            why = None
    if why:
        reasons[why] = reasons.get(why, 0) + 1
    else:
        todo.append(f"{sub} {ses}\n")
out_list.parent.mkdir(parents=True, exist_ok=True)
out_list.write_text("".join(todo))
print(f"{len(todo)} sessions to post-process -> {out_list}; others: {reasons}")
if fs_failed:
    ff = out_list.with_name(out_list.stem + "_freesurfer_failed.tsv")
    ff.write_text("".join(fs_failed))
    print(f"{len(fs_failed)} sessions with a failed FreeSurfer (no done marker, rerun by the next submission) -> {ff}")
if incomplete:
    fi = out_list.with_name(out_list.stem + "_incomplete_runs.tsv")
    fi.write_text("".join(incomplete))
    print(f"{len({x.split(chr(9))[0] for x in incomplete})} sessions with an incomplete BOLD run "
          f"(no done marker, rerun by the next submission) -> {fi}")
