#!/usr/bin/env python3
"""
List finished sessions whose FreeSurfer output lacks the BA_exvivo step of a hemisphere.

Why: an preemptible preemption while recon-all runs the -balabels step leaves only part of the 28 <hemi>.*_exvivo labels
and no <hemi>.BA_exvivo.stats / <hemi>.BA_exvivo.thresh.stats; the restarted fMRIPrep resumes recon-all with
-nobalabels, so the report still says "No errors to report" (DLBS 2026-11-01: 3 of 956 sessions). anat_manifests.py
then reports FALSE_SUCCESS (fewer than 19 stats files). fs_balabels_fix.sbatch completes the step from the session tar.

Reads only $FS_MIN_DIR/<tag> (stats/ and recon-all.done, copied there by post_session.sh) for every session with a
done marker ($FMRIPREP_DIR/<tag>.html). Writes one line per session to fix: "<tag> <hemis>" (hemis = lh, rh or lh,rh).

Sessions whose FreeSurfer failed or misses other stats (tools/fs_status.py) cannot be fixed here and are written to
--rerun-out instead ("<sub> <ses> <reason>"). Before 2026-11-03 such sessions could get a done marker: recon-all
writes recon-all.done also when it fails, and a session without BOLD has no other check (ExampleStudy: anatomy-only
sessions stopped by the Talairach check were packaged without FreeSurfer results and marked done). Rerun them with
01_fmriprep/rerun_sessions.sh <rerun list> (read the reason first: a failure caused by the input recurs).
Usage: find_fs_incomplete.py --data-root <DATA_ROOT> --out <list file> [--rerun-out <list file>]
"""
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
import fs_status  # noqa: E402

BA = ("BA_exvivo.stats", "BA_exvivo.thresh.stats")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--rerun-out", type=Path, help="sessions to rerun (default: <out dir>/rerun_<out name>)")
    a = ap.parse_args()
    rerun_out = a.rerun_out or a.out.with_name("rerun_" + a.out.name)
    fmriprep = Path(os.environ.get("FMRIPREP_DIR", a.data_root / "fmriprep"))
    fsmin = Path(os.environ.get("FS_MIN_DIR", a.data_root / "freesurfer_min"))
    tags = sorted(p.name[:-5] for p in fmriprep.glob("sub-*_ses-*.html"))
    fix, rerun, no_fs = [], [], []
    for t in tags:
        if not (fsmin / t).is_dir():
            no_fs.append(t)
            continue
        why = fs_status.problem(fsmin / t)
        if why:
            sub, ses = t[4:].split("_ses-", 1)
            rerun.append(f"{sub} {ses}\t{why}")
            continue
        have = {p.name for p in (fsmin / t / "stats").iterdir()}
        hemis = [h for h in ("lh", "rh") if any(f"{h}.{b}" not in have for b in BA)]
        if hemis:
            fix.append(f"{t} {','.join(hemis)}")
    a.out.parent.mkdir(parents=True, exist_ok=True)
    a.out.write_text("".join(f"{x}\n" for x in fix))
    print(f"{len(tags)} finished sessions; BA_exvivo incomplete: {len(fix)} -> {a.out}")
    for x in fix:
        print(f"  {x}")
    if no_fs:
        print(f"no {fsmin.name}/<tag> (session not post-processed, or anat-less): {len(no_fs)}, e.g. {no_fs[:3]}")
    if rerun:
        rerun_out.write_text("".join(f"{x}\n" for x in rerun))
        print(f"WARNING: {len(rerun)} sessions have a done marker but their FreeSurfer failed or is incomplete (not "
              f"fixable here) -> {rerun_out}; rerun them: bash 01_fmriprep/rerun_sessions.sh {rerun_out}")
        for x in rerun[:20]:
            print(f"  {x}")


if __name__ == "__main__":
    main()
