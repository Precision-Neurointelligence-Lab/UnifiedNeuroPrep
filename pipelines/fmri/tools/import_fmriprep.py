#!/usr/bin/env python3
"""Import an fMRIPrep output made elsewhere (someone else's run, a Box folder) into this pipeline's per-session layout,
so that steps 2-8 and the Box package run on it exactly as on our own step-1 output (tools/run_import.sh drives it).

Nothing is copied from the source and the source is never modified: a session is staged as a tree of symbolic links
in $SES_OUT_DIR/<tag> with the layout of one of our per-session fMRIPrep runs, then 01_fmriprep/post_session.sh turns
it into the usual products (FMRIPREP_DIR view, freesurfer_min, session tar, done marker, T1 export, ROI/FC). The
session tar is written with dereferenced links but without the preprocessed BOLD (it stays at the source and is read
through the links). A file `.imported` in the staged tree tells post_session.sh to do so.

  plan    one row per session to import -> --out (tag, sub, ses, n_bold, anat, freesurfer dir, note) and the sessions
          that cannot be imported -> --skipped (tag, reason). Rules:
            - BOLD: runs with space-MNI152NLin6Asym_res-2 desc-preproc_bold AND their confounds (--tasks filters the
              task label by prefix); a subject whose BOLD output is incomplete keeps its anatomy (note func_incomplete)
            - anatomy: <anat-src>/sub-X/[ses-Y/]anat + FreeSurfer <anat-src>/sourcedata/freesurfer/sub-X[_ses-Y];
              FreeSurfer must have finished (tools/fs_status.py), otherwise the session is skipped
            - outputs without a session level get ses-<--session-if-missing> (default 01) in every file name
            - NO ANATOMY AVERAGED ACROSS SESSIONS (lab rule): a session is imported only when its anatomy provably
              belongs to that session alone: session-level anat + FreeSurfer sub-X_ses-Y (fMRIPrep
              --subject-anatomical-reference sessionwise), or a subject-level anatomy whose fMRIPrep run saw at most
              one session in the raw data (fmriprep.toml "layout ... Sessions: K", K <= 1). fMRIPrep's default
              (first-lex, and unbiased/longitudinal) registers and averages the T1w of ALL sessions of the subject,
              also when only one session has BOLD; such sessions are skipped (reason shared_subject_anatomy). When
              neither proof exists the session is skipped too (anatomy_unverified). The number of T1w averaged
              within the session is read from the anatomical summary ("Structural images: N T1-weighted").
  stage   build $SES_OUT_DIR/<tag> for one or more tags of the plan (links only; an existing staged tree is rebuilt)
  record  fmriprep_source.tsv (where the fMRIPrep output lives, who made it, version, settings), the README notes for
          the Box package (external_fmriprep_notes.md) and the dataset rows of known_issues_manual.tsv for every
          setting that differs from this pipeline's defaults (one row per setting, replaced on every call)

usage: import_fmriprep.py plan   --func-src F [--anat-src A] [--tasks rest] [--session-if-missing 01] --out L --skipped S
       import_fmriprep.py stage  --func-src F [--anat-src A] [--tasks rest] [--session-if-missing 01] --plan L
                                 --stage-dir D (--tag T ... | --task-id i --n-tasks n)
       import_fmriprep.py record --func-src F [--anat-src A] --data-root R --ds DS [--func-box B] [--anat-box B]
                                 [--made-by NAME] [--plan L]
"""
import argparse
import csv
import datetime
import json
import os
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import fs_status  # noqa: E402

TAG_SPACE = "_space-MNI152NLin6Asym_res-2"
# settings of this pipeline's fMRIPrep call (01_fmriprep/fmriprep_array.sbatch); an imported run that differs gets a
# known-issues row so the difference is visible next to the data
OUR = {"version": "25.1.3", "dummy_scans": None, "ignore": ["flair", "t2w"], "bold2anat_init": "auto",
       "hires": False, "run_reconall": True, "output_spaces": "MNI152NLin6Asym:res-2"}


def sessions_of(subdir, kind):
    """{ses or None: dir with <kind>/} for one subject folder"""
    out = {}
    if (subdir / kind).is_dir():
        out[None] = subdir / kind
    for s in sorted(subdir.glob("ses-*")):
        if (s / kind).is_dir():
            out[s.name[4:]] = s / kind
    return out


def run_key(name):
    """sub-X[_ses-Y]_task-Z[_run-N]...: the name before the first derivative entity (space, desc, from, ...)"""
    return re.split(r"_(?:space|desc|from|to|mode|label|hemi)-|_boldref|_bold\.|_timeseries", name)[0]


def task_ok(name, tasks):
    t = (re.search(r"_task-([A-Za-z0-9]+)", name) or [None, ""])[1]
    return not tasks or any(t.startswith(x) for x in tasks)


def bold_runs(funcdir, tasks):
    """(complete runs, incomplete runs): run prefix (name before _space-) of NLin6 res-2 preproc BOLD with confounds"""
    ok, bad = [], []
    for b in sorted(funcdir.glob(f"*{TAG_SPACE}_desc-preproc_bold.nii.gz")):
        if not task_ok(b.name, tasks):
            continue
        pre = b.name.split(TAG_SPACE)[0]
        conf = [funcdir / f"{pre}_desc-confounds_timeseries.tsv", funcdir / f"{pre}_desc-confounds_regressors.tsv"]
        (ok if any(c.exists() for c in conf) else bad).append(pre)
    return ok, bad


def layout_sessions(src, sub, ses=None):
    """number of sessions fMRIPrep saw in the raw data of this participant ("layout = ... | Sessions: K |" in
    fmriprep.toml), None when no log says it"""
    logs = (sorted((src / f"sub-{sub}" / f"ses-{ses}" / "log").glob("*/fmriprep.toml")) if ses else []) + \
        sorted((src / f"sub-{sub}" / "log").glob("*/fmriprep.toml"))
    for t in logs:
        m = re.search(r'^layout = ".*Sessions: (\d+)', t.read_text(errors="replace"), re.M)
        if m:
            return int(m.group(1))
    return None


def n_t1w_used(src, sub, ses=None):
    names = ([f"sub-{sub}_ses-{ses}_desc-summary_T1w.html"] if ses else []) + [f"sub-{sub}_desc-summary_T1w.html"]
    for n in names:
        f = src / f"sub-{sub}" / "figures" / n
        if f.is_file():
            m = re.search(r"Structural images:\s*(\d+)\s*T1-weighted", re.sub(r"<[^>]+>", " ", f.read_text(errors="replace")))
            if m:
                return int(m.group(1))
    return None


def anatomy_of(anat_src, sub, ses, a_ses):
    """(anat dir, FreeSurfer dir, proof) of a session, or (None, None, skip reason). Never an anatomy averaged across
    sessions (see the module docstring)."""
    root = anat_src / "sourcedata" / "freesurfer"
    if ses is not None and ses in a_ses:
        fsd = root / f"sub-{sub}_ses-{ses}"
        if fsd.is_dir():
            return a_ses[ses], fsd, "session-level anatomy and FreeSurfer (sessionwise)"
        if not (None in a_ses or (root / f"sub-{sub}").is_dir()):
            return None, None, "no_freesurfer: no FreeSurfer subject folder for the session"
    if None not in a_ses and ses not in a_ses:
        return None, None, "no_anatomy: no anat folder for this session"
    adir = a_ses.get(None) or a_ses.get(ses)
    fsd = root / f"sub-{sub}"
    if not fsd.is_dir():
        return None, None, "no_freesurfer: no FreeSurfer subject folder"
    k = layout_sessions(anat_src, sub)
    if k is None:
        return None, None, "anatomy_unverified: no fmriprep.toml with the raw layout, cross-session averaging cannot be excluded"
    if k > 1:
        return None, None, f"shared_subject_anatomy: subject-level anatomy of a participant with {k} sessions in the raw data (T1w averaged across visits)"
    return adir, fsd, f"subject-level anatomy, raw data with {k} session level(s)"


def plan(a):
    func_src, anat_src = a.func_src, a.anat_src or a.func_src
    subs = sorted({p.name[4:] for src in {func_src, anat_src} for p in src.glob("sub-*") if p.is_dir()})
    rows, skipped = [], []
    for sub in subs:
        f_ses = sessions_of(func_src / f"sub-{sub}", "func") if (func_src / f"sub-{sub}").is_dir() else {}
        a_ses = sessions_of(anat_src / f"sub-{sub}", "anat") if (anat_src / f"sub-{sub}").is_dir() else {}
        ses_all = sorted({s for s in list(f_ses) + list(a_ses) if s is not None}) or [None]
        for ses in ses_all:
            tag = f"sub-{sub}_ses-{ses or a.session_if_missing}"
            if not a_ses:
                skipped.append((tag, "no_anatomy: no anat folder for this subject")); continue
            adir, fsd, proof = anatomy_of(anat_src, sub, ses, a_ses)
            if adir is None:
                skipped.append((tag, proof)); continue
            prob = fs_status.problem(fsd)
            if prob:
                skipped.append((tag, f"freesurfer_not_finished: {prob}")); continue
            n_t1 = n_t1w_used(anat_src, sub, ses if adir.parent.name.startswith("ses-") else None)
            fdir = f_ses.get(ses) if ses in f_ses else (f_ses.get(None) if len(ses_all) == 1 else None)
            ok, bad = bold_runs(fdir, a.tasks) if fdir else ([], [])
            note = []
            if bad:
                note.append(f"func_incomplete: {len(bad)} run(s) without confounds at the source")
            if fdir and not ok and not bad:
                note.append(f"no_selected_bold: no {TAG_SPACE[1:]} run" + (f" of task {','.join(a.tasks)}" if a.tasks else ""))
            rows.append((tag, sub, ses or a.session_if_missing, len(ok), str(adir), str(fsd),
                         f"{proof}; T1w averaged within the session: {n_t1 if n_t1 is not None else 'unknown'}", "; ".join(note)))
    write_tsv(a.out, ["tag", "sub", "ses", "n_bold", "anat_dir", "freesurfer_dir", "anatomy_check", "note"], rows)
    write_tsv(a.skipped, ["tag", "reason"], skipped)
    print(f"plan: {len(rows)} sessions ({sum(1 for r in rows if r[3])} with BOLD, {sum(1 for r in rows if not r[3])} "
          f"anatomy only), {len(skipped)} skipped -> {a.out}, {a.skipped}")
    for reason in sorted({r.split(":")[0] for _, r in skipped}):
        print(f"  skipped {reason}: {sum(1 for _, r in skipped if r.startswith(reason))}")


def write_tsv(path, header, rows):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f, delimiter="\t", lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    os.replace(tmp, path)


def read_plan(p):
    with open(p) as f:
        return {r["tag"]: r for r in csv.DictReader(f, delimiter="\t")}


def renamed(name, sub, ses, src_has_ses):
    """file name with the session entity the pipeline expects (only added when the source has no session level)"""
    pre = f"sub-{sub}_"
    if src_has_ses or not name.startswith(pre) or name.startswith(f"sub-{sub}_ses-"):
        return name
    return f"sub-{sub}_ses-{ses}_" + name[len(pre):]


def link(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.is_symlink() or dst.exists():
        return False
    os.symlink(os.path.abspath(src), dst)
    return True


def stage_one(r, a):
    func_src, anat_src = a.func_src, a.anat_src or a.func_src
    tag, sub, ses = r["tag"], r["sub"], r["ses"]
    out = a.stage_dir / tag
    if out.is_symlink() or out.is_file():
        out.unlink()
    elif out.exists():
        # rebuild only an earlier staged tree of links: never delete a real fMRIPrep run of step 1 by mistake
        real = [os.path.join(d, f) for d, _, fs in os.walk(out) for f in fs   # os.walk does not enter linked dirs
                if f != ".imported" and not os.path.islink(os.path.join(d, f))]
        if real:
            raise RuntimeError(f"{out} holds files that are not links (a step-1 fMRIPrep run?): not touched")
        shutil.rmtree(out)   # links only (rmtree never follows them)
    adir = Path(r["anat_dir"])
    a_has_ses = adir.parent.name.startswith("ses-")
    sd = out / f"sub-{sub}" / f"ses-{ses}"
    # anatomy: the anatomical run first, then what only the functional run wrote (e.g. its MNI-space T1w)
    for f in sorted(adir.iterdir()):
        if f.is_file():
            link(f, sd / "anat" / renamed(f.name, sub, ses, a_has_ses))
    n_bold = int(r["n_bold"])
    fsub = func_src / f"sub-{sub}"
    fdirs = sessions_of(fsub, "func") if fsub.is_dir() else {}
    fdir = fdirs.get(ses) or fdirs.get(None)
    f_has_ses = fdir is not None and fdir.parent.name.startswith("ses-")
    if fdir is not None:
        fanat = fdir.parent / "anat"
        if fanat.is_dir() and fanat.resolve() != adir.resolve():
            for f in sorted(fanat.iterdir()):
                if f.is_file():
                    link(f, sd / "anat" / renamed(f.name, sub, ses, f_has_ses))
    if n_bold:
        ok, _ = bold_runs(fdir, a.tasks)
        keep = set(ok)
        for f in sorted(fdir.iterdir()):
            if f.is_file() and run_key(f.name) in keep:
                link(f, sd / "func" / renamed(f.name, sub, ses, f_has_ses))
        fmap = fdir.parent / "fmap"
        if fmap.is_dir():
            for f in sorted(fmap.iterdir()):
                if f.is_file():
                    link(f, sd / "fmap" / renamed(f.name, sub, ses, f_has_ses))
    # figures keep their names (the HTML reports point to them); the anatomical run's version wins on a clash
    for src in [anat_src / f"sub-{sub}"] + ([fsub] if n_bold else []):
        for f in sorted((src / "figures").glob("*")) if (src / "figures").is_dir() else []:
            if f.is_file():
                link(f, out / f"sub-{sub}" / "figures" / f.name)
        for d in sorted((src / "log").glob("*")) if (src / "log").is_dir() else []:
            link(d, out / f"sub-{sub}" / "log" / d.name)
    # reports: anatomy + functional pair, the names 06_box_package reads for split reports
    for cand in ([anat_src / f"sub-{sub}_ses-{ses}.html"] if a_has_ses else []) + [anat_src / f"sub-{sub}.html"]:
        if cand.is_file():
            link(cand, out / f"sub-{sub}_anat.html"); break
    if n_bold:
        for cand in ([func_src / f"sub-{sub}_ses-{ses}.html"] if f_has_ses else []) + [func_src / f"sub-{sub}.html"]:
            if cand.is_file():
                link(cand, out / f"{tag}_func.html"); break
    dd = (func_src if n_bold else anat_src) / "dataset_description.json"
    if dd.is_file():
        link(dd, out / "dataset_description.json")
    fsd = Path(r["freesurfer_dir"])
    link(fsd, out / "sourcedata" / "freesurfer" / fsd.name)
    if not (out / f"sub-{sub}_anat.html").exists():
        raise RuntimeError(f"{tag}: no fMRIPrep report of the anatomy in {anat_src}")
    # written last: a complete staged tree (finish_sessions.py relies on it)
    (out / ".imported").write_text(json.dumps({"func_src": str(func_src), "anat_src": str(anat_src), "tag": tag,
                                               "staged": datetime.datetime.now().isoformat(timespec="seconds")}) + "\n")
    return out


def stage(a):
    p = read_plan(a.plan)
    tags = a.tag or sorted(p)[a.task_id::a.n_tasks]
    for t in tags:
        if t not in p:
            sys.exit(f"{t} is not in the plan {a.plan}")
        print(f"staged {stage_one(p[t], a)}")


def toml_settings(path):
    """the few fmriprep.toml keys compared with our defaults (plain parsing, no toml module needed)"""
    out = {}
    if not path:
        return out
    for line in Path(path).read_text(errors="replace").splitlines():
        m = re.match(r"^(\w+) = (.+)$", line.strip())
        if m and m.group(1) in ("version", "dummy_scans", "ignore", "bold2anat_init", "hires", "run_reconall",
                                "output_spaces", "skull_strip_t1w", "fs_subjects_dir", "anat_only", "cifti_output",
                                "subject_anatomical_reference", "use_syn_sdc", "force_syn"):
            v = m.group(2).strip()
            try:
                v = json.loads(re.sub(r",\s*\]", "]", v.replace("'", '"')))
            except Exception:
                v = v.strip('"')
            out[m.group(1)] = v
    return out


def first_toml(src):
    for t in sorted(src.glob("sub-*/log/*/fmriprep.toml"))[:1] + sorted(src.glob("sub-*/ses-*/log/*/fmriprep.toml"))[:1]:
        return t
    return None


def record(a):
    func_src, anat_src = a.func_src, a.anat_src or a.func_src
    dr = a.data_root
    ft, at = first_toml(func_src), first_toml(anat_src)
    fs_, as_ = toml_settings(ft), toml_settings(at) if at and at != ft else {}
    fsd = next(iter(sorted((anat_src / "sourcedata" / "freesurfer").glob("sub-*"))), None)
    build = (fsd / "scripts" / "build-stamp.txt").read_text().strip() if fsd and (fsd / "scripts" / "build-stamp.txt").is_file() else "unknown"
    t2pial = "unknown"
    if fsd and (fsd / "scripts" / "recon-all.log").is_file():
        head = (fsd / "scripts" / "recon-all.log").read_text(errors="replace")[:20000]
        t2pial = "yes" if re.search(r"-(T2|FLAIR)pial(?!\w)", head) and not re.search(r"-noT2pial", head) else "no (-noT2pial -noFLAIRpial)"
    n = {"sessions": 0, "with_bold": 0}
    if a.plan and Path(a.plan).is_file():
        p = read_plan(a.plan)
        n = {"sessions": len(p), "with_bold": sum(1 for r in p.values() if int(r["n_bold"]))}
    rows = [
        ("role", "functional", "anatomical"),
        ("source_path", str(func_src), str(anat_src)),
        ("box_path", a.func_box or "", a.anat_box or ""),
        ("made_by", a.made_by or "", a.made_by or ""),
        ("fmriprep_version", fs_.get("version", "unknown"), as_.get("version", fs_.get("version", "unknown"))),
        ("output_spaces", str(fs_.get("output_spaces", "")), str(as_.get("output_spaces", ""))),
        ("dummy_scans", str(fs_.get("dummy_scans")), ""),
        ("ignore", ",".join(fs_.get("ignore", []) or []), ",".join(as_.get("ignore", []) or [])),
        ("bold2anat_init", str(fs_.get("bold2anat_init", "")), ""),
        ("freesurfer", "", f"{build}; surfaces with T2/FLAIR: {t2pial}; submm: {as_.get('hires', fs_.get('hires'))}"),
        ("precomputed_anatomy", str(fs_.get("fs_subjects_dir", "")), ""),
        ("sessions_imported", f"{n['with_bold']} with BOLD", f"{n['sessions']} with anatomy"),
        ("recorded", datetime.date.today().isoformat(), ""),
    ]
    write_tsv(dr / "fmriprep_source.tsv", ["field", "functional", "anatomical"], rows[1:])
    # settings that differ from this pipeline (known issues, dataset level)
    diffs = []
    v = fs_.get("version")
    if v and v != OUR["version"]:
        diffs.append(("fmriprep_version", f"fMRIPrep {v} (this pipeline: {OUR['version']})"))
    if fs_.get("dummy_scans") not in (None, "None", ""):
        diffs.append(("dummy_scans", f"--dummy-scans {fs_['dummy_scans']} forced (this pipeline: automatic detection); step 2 cuts the leading non_steady_state_outlier block, here these {fs_['dummy_scans']} volumes"))
    ign = set(fs_.get("ignore", []) or [])
    if "fieldmaps" in ign:
        diffs.append(("no_sdc", "--ignore fieldmaps: no susceptibility distortion correction"))
    if "slicetiming" in ign:
        diffs.append(("no_slice_timing", "--ignore slicetiming: no slice-timing correction"))
    if fs_.get("bold2anat_init") not in (None, "auto"):
        diffs.append(("bold2anat_init", f"--bold2anat-init {fs_['bold2anat_init']} (this pipeline: auto, T1w only)"))
    if t2pial.startswith("yes"):
        diffs.append(("t2_surfaces", "FreeSurfer surfaces refined with T2w/FLAIR (-T2pial/-FLAIRpial); this pipeline uses T1w only"))
    if "7.3.2-20220804" not in build:
        diffs.append(("freesurfer_build", f"FreeSurfer {build} (this pipeline: 7.3.2-20220804-6354275)"))
    km = dr / "known_issues_manual.tsv"
    cols = ["category", "severity", "subject_id", "time_id", "bids_session", "run", "issue", "effect_in_package",
            "evidence", "to_check", "ai_verdict", "check_result", "checked_by"]
    mine = ("fmriprep_source.tsv", "import_skipped.tsv", "import_plan.tsv")
    old = []
    if km.is_file():
        with open(km) as f:
            rd = csv.DictReader(f, delimiter="\t")
            cols = rd.fieldnames or cols
            old = [r for r in rd if not str(r.get("evidence", "")).startswith(mine)]   # our rows are rebuilt
    new = []
    for cat, detail in diffs:
        new.append({"category": f"external_fmriprep_{cat}", "severity": "info", "issue": detail,
                    "effect_in_package": "every session (fMRIPrep made elsewhere, imported)",
                    "evidence": "fmriprep_source.tsv (fmriprep.toml of the imported run)",
                    "to_check": "keep in mind when pooling with datasets processed by this pipeline"})
    lists = Path(a.plan).parent if a.plan else None
    if lists and (lists / "import_skipped.tsv").is_file():
        with open(lists / "import_skipped.tsv") as f:
            for r in csv.DictReader(f, delimiter="\t"):
                new.append({"category": "not_processed", "severity": "problem", "bids_session": r["tag"],
                            "issue": f"not imported: {r['reason']}", "effect_in_package": "session not in the package",
                            "evidence": "import_skipped.tsv (tools/import_fmriprep.py plan)",
                            "to_check": "ask the person who made the fMRIPrep output, or rerun the session from the raw data"})
    if a.plan and Path(a.plan).is_file():
        for r in read_plan(a.plan).values():
            if r.get("note"):
                new.append({"category": "external_fmriprep_func_incomplete" if "func_incomplete" in r["note"] else "external_fmriprep_note",
                            "severity": "check", "bids_session": r["tag"], "issue": r["note"],
                            "effect_in_package": "anatomy packaged; incomplete runs left out",
                            "evidence": "import_plan.tsv (tools/import_fmriprep.py plan)",
                            "to_check": "ask the person who made the fMRIPrep output whether the run can be completed"})
    write_tsv(km, cols, [[r.get(c, "") for c in cols] for r in old + new])
    # README notes of the Box package
    box_f, box_a = a.func_box or str(func_src), a.anat_box or str(anat_src)
    notes = f"""## fMRIPrep output: made elsewhere, not duplicated here

The preprocessing (fMRIPrep) of {a.ds} was not run by this pipeline: it was imported from an existing output
(`tools/run_import.sh`, {datetime.date.today().isoformat()}) and every later step (ROI time series and FC for all
atlases, mean FD, FreeSurfer tables, the skull-stripped T1 in MNI152NLin6Asym 1 mm and the regional structural numbers,
reports, QC, index) was made by this pipeline from it. The fMRIPrep output itself is NOT in this folder (no
`rest_fmriprep_anat_freesurfer/sessions/` and no `rest_fmriprep_func/` tars): use the original.

| | functional (preprocessed BOLD, confounds) | anatomical (T1w, FreeSurfer) |
| --- | --- | --- |
| Box | `{box_f}` | `{box_a}` |
| made by | {a.made_by or 'unknown'} | {a.made_by or 'unknown'} |
| fMRIPrep | {fs_.get('version', 'unknown')}, output spaces `{fs_.get('output_spaces', '')}` | {as_.get('version', fs_.get('version', 'unknown'))} |
| FreeSurfer | | {build}; surfaces with T2/FLAIR: {t2pial} |
| sessions | {n['with_bold']} with BOLD | {n['sessions']} with anatomy |

Anatomy: no T1w averaged across sessions. Every imported session was checked: its anatomy is session-level
(FreeSurfer `sub-X_ses-Y`), or the subject-level anatomy comes from an fMRIPrep run whose raw data had at most one
session (`layout ... Sessions: K` in its fmriprep.toml). Sessions that fail the check are not in this package
(`rest_qc/{a.ds}_known_issues.csv`, category not_processed).

File names: the original has no session level; this package names every session `ses-{a.session_if_missing}`
(`sub-X_ses-{a.session_if_missing}`), the original file is `sub-X_<rest of the name>`.
Settings that differ from this pipeline (also in `rest_qc/{a.ds}_known_issues.csv`):
""" + "".join(f"- {d}\n" for _, d in diffs) + ("- none\n" if not diffs else "") + """
The automatic QC (`rest_qc/`) had no raw BIDS data to compare with: the checks against the raw images (volumes, TR and
slice timing in the raw sidecars, field-map links, phase-encoding direction, number of raw T1w) were not done; all
checks of the outputs themselves were.
"""
    (dr / "external_fmriprep_notes.md").write_text(notes)
    print(f"record: {dr / 'fmriprep_source.tsv'}, {dr / 'external_fmriprep_notes.md'}, {len(diffs)} setting differences -> {km}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=["plan", "stage", "record"])
    ap.add_argument("--func-src", type=Path, required=True)
    ap.add_argument("--anat-src", type=Path)
    ap.add_argument("--tasks", nargs="*", default=None)
    ap.add_argument("--session-if-missing", default="01")
    ap.add_argument("--out", type=Path); ap.add_argument("--skipped", type=Path); ap.add_argument("--plan", type=Path)
    ap.add_argument("--stage-dir", type=Path); ap.add_argument("--tag", nargs="*")
    ap.add_argument("--task-id", type=int, default=0); ap.add_argument("--n-tasks", type=int, default=1)
    ap.add_argument("--data-root", type=Path); ap.add_argument("--ds")
    ap.add_argument("--func-box"); ap.add_argument("--anat-box"); ap.add_argument("--made-by")
    a = ap.parse_args()
    a.func_src = a.func_src.resolve()
    a.anat_src = a.anat_src.resolve() if a.anat_src else None
    if a.mode == "plan":
        if not (a.out and a.skipped):
            sys.exit("plan needs --out and --skipped")
        plan(a)
    elif a.mode == "stage":
        if not (a.plan and a.stage_dir):
            sys.exit("stage needs --plan and --stage-dir")
        stage(a)
    else:
        if not (a.data_root and a.ds):
            sys.exit("record needs --data-root and --ds")
        record(a)


if __name__ == "__main__":
    main()
