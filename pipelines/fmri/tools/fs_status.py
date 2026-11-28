#!/usr/bin/env python3
"""
Did recon-all really finish? One check shared by post_session.sh, finish_sessions.py and find_fs_incomplete.py.

scripts/recon-all.done is NOT proof of success (FreeSurfer 7.3.2):
  1. recon-all writes it on failure too: the file then holds only "1" and scripts/recon-all.error is written
     (a failed Talairach check, for example, ends recon-all a few minutes after the start);
  2. fMRIPrep runs recon-all in several calls (autorecon1, autorecon2-volonly, one call per hemisphere, ...); every
     call that ends without error rewrites the file, so it exists long before the last step has run.
A subject counts as finished only when the last call ended without error (no recon-all.error, recon-all.done is the
normal multi-line summary) and the main outputs are there: mri/aparc+aseg.mgz and the 15 stats files other than
BA_exvivo. A BA_exvivo step lost to a preemption is completed by 05_smri/submit_fs_fix.sh and is not checked here.

Works on a FreeSurfer subject dir (<SUBJECTS_DIR>/sub-X) and on the freesurfer_min/<tag> copy (stats/,
recon-all.done next to it, mri/ with the kept volumes). Standard library only (also runs with the system python3).
A stats file cut short by a kill while FreeSurfer wrote it (2026-11-14) also counts as unfinished: a resumed recon-all
trusts every output that exists, so such a file would go into the FreeSurfer tables. damaged_stats() tests the shape:
not empty, ends with a newline, and every table row has as many fields as its "# ColHeaders" line (brainvol.stats:
at least one "# Measure" line). --remove-damaged-stats deletes such files (fmriprep_array.sbatch, before a resume) so
that recon-all writes them again.
usage: fs_status.py <dir> [<dir> ...]     prints "<dir><TAB>ok|<problem>"; exit 0 when all are ok, 1 otherwise
       fs_status.py --remove-damaged-stats <subject dir> [...]   delete damaged stats/*.stats, print their names
       fs_status.py --damaged-steps <subject dir>   the recon-all steps that rewrite its damaged / missing stats
"""
import sys
from pathlib import Path

STATS = ["aseg", "wmparc", "brainvol"] + ["%s.%s" % (h, s) for h in ("lh", "rh") for s in
         ("aparc", "aparc.a2009s", "aparc.DKTatlas", "aparc.pial", "w-g.pct", "curv")]


def damaged_stats(f):
    """None when the stats file f looks complete, else a short reason (file shape only, values are not judged)."""
    try:
        data = Path(f).read_bytes()
    except OSError as e:
        return "unreadable (%s)" % e
    if not data:
        return "empty"
    if not data.endswith(b"\n"):
        return "cut short (no newline at the end)"
    lines = data.decode("latin-1").splitlines()
    head = [x for x in lines if x.startswith("# ColHeaders")]
    rows = [x for x in lines if x.strip() and not x.startswith("#")]
    if head:
        n = len(head[-1].split()) - 2
        if not rows:
            return "no table rows"
        bad = [i for i, x in enumerate(rows) if len(x.split()) != n]
        if bad:
            return "row %d has %d fields, the header %d" % (bad[0] + 1, len(rows[bad[0]].split()), n)
    elif Path(f).name == "brainvol.stats" and not any(x.startswith("# Measure") for x in lines):
        return "no Measure lines"
    return None


# stats file -> the recon-all step that writes it (FreeSurfer 7.3.2); per hemisphere unless the hemi is "-"
STEP_OF = {"aparc": "parcstats", "aparc.pial": "parcstats", "aparc.a2009s": "parcstats2",
           "aparc.DKTatlas": "parcstats3", "BA_exvivo": "balabels", "BA_exvivo.thresh": "balabels",
           "w-g.pct": "pctsurfcon", "curv": "curvstats"}
WHOLE = {"aseg": "segstats", "brainvol": "segstats", "wmparc": "wmparc"}


def damaged_steps(d):
    """[(hemi or "-", step)] that rewrite the damaged or missing stats files of subject dir d; raises on unknown ones."""
    d, out = Path(d), []
    names = {f.name for f in (d / "stats").glob("*.stats") if damaged_stats(f)}
    names |= {"%s.stats" % s for s in STATS if not (d / "stats" / ("%s.stats" % s)).exists()}
    for n in sorted(names):
        base = n[:-len(".stats")]
        if base in WHOLE:
            step = ("-", WHOLE[base])
        elif base[:3] in ("lh.", "rh.") and base[3:] in STEP_OF:
            step = (base[:2], STEP_OF[base[3:]])
        else:
            raise SystemExit("no recon-all step known for %s" % n)
        if step not in out:
            out.append(step)
    return out


def problem(d):
    """None when the FreeSurfer run in d finished, else a short reason."""
    d = Path(d)
    done = d / "scripts" / "recon-all.done"
    if not done.exists():
        done = d / "recon-all.done"                       # freesurfer_min/<tag> layout
    err = d / "scripts" / "recon-all.error"
    if err.exists():
        cmd = next((x[4:].strip() for x in err.read_text(errors="replace").splitlines() if x.startswith("CMD ")), "")
        return "recon-all failed (recon-all.error%s)" % (": " + cmd[:120] if cmd else "")
    if not done.exists():
        return "no recon-all.done"
    text = done.read_text(errors="replace").strip()
    if text == "1" or "SUBJECT" not in text:
        return "recon-all failed (recon-all.done holds the error status %r)" % text[:20]
    missing = [s for s in STATS if not (d / "stats" / ("%s.stats" % s)).exists()]
    if missing:
        return "incomplete: %d of %d stats files missing (%s)" % (len(missing), len(STATS), ",".join(missing[:4]))
    for s in STATS:
        why = damaged_stats(d / "stats" / ("%s.stats" % s))
        if why:
            return "damaged stats file %s.stats: %s" % (s, why)
    if (d / "mri").is_dir() and not (d / "mri" / "aparc+aseg.mgz").exists():
        return "incomplete: no mri/aparc+aseg.mgz"
    return None


def main():
    if len(sys.argv) < 2 or sys.argv[1] in ("-h", "--help"):
        print(__doc__)
        sys.exit(0 if len(sys.argv) > 1 else 2)
    if sys.argv[1] == "--damaged-steps":   # "<hemi|-> <step>" per line (05_smri/fs_stats_fix.sbatch)
        for h, st in damaged_steps(sys.argv[2]):
            print("%s %s" % (h, st))
        sys.exit(0)
    if sys.argv[1] == "--remove-damaged-stats":
        for d in sys.argv[2:]:
            for f in sorted((Path(d) / "stats").glob("*.stats")):
                why = damaged_stats(f)
                if why:
                    print("removing damaged FreeSurfer stats file %s (%s)" % (f, why))
                    f.unlink()
        sys.exit(0)
    bad = 0
    for d in sys.argv[1:]:
        p = problem(d)
        print("%s\t%s" % (d, p or "ok"))
        bad += p is not None
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
