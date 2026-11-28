#!/usr/bin/env python3
"""Pre-flight check of a raw BIDS tree BEFORE running fMRIPrep (any dataset). Every check below caught a real
failure or a silent inconsistency in real data; fix or decide on each finding first, because fMRIPrep reads inputs and
metadata when a job starts and changing them under running jobs breaks those jobs. Standard library only.

usage: check_raw_bids.py <bids_dir> [--report runs.tsv] [--gzip-test] [--sessions sub-X_ses-Y ...]
                         [--task-types task_types.tsv] [--dup-actions duplicates.tsv]
                         [--dup-decisions duplicate_decisions.tsv] [--dup-cache preflight_digest_cache.jsonl]
                         [--no-dup-check]

Per BOLD run (JSON sidecars merged with BIDS inheritance: dataset > subject > session > run level):
  ERROR  no_tr                RepetitionTime missing in every sidecar (fMRIPrep then trusts the NIfTI header)
  ERROR  tr_invalid           RepetitionTime is not a number
  WARN   header_tr_differs    NIfTI pixdim[4] != JSON TR: fMRIPrep uses the JSON TR, but its output NIfTI keeps the raw
                              pixdim[4]; any band-pass that reads the header TR filters the wrong band
  WARN   no_slicetiming       no SliceTiming: fMRIPrep silently skips slice-timing correction for this run
  ERROR  slicetiming_length   len(SliceTiming) != number of slices: 3dTshift fails (late, after hours of work)
  ERROR  slicetiming_range    a SliceTiming value is < 0 or >= TR (often milliseconds instead of seconds)
  ERROR  slicetiming_invalid  SliceTiming is not a list of numbers (e.g. strings or null inside)
  ERROR  run_too_short        fewer than 34 volumes: a 0.01-0.1 Hz band-pass (scipy filtfilt, padlen 33) cannot run
  ERROR  too_few_slices       fewer than 10 slices: not a whole-brain BOLD (e.g. an incomplete DICOM conversion with
                              1 slice; fMRIPrep's head-motion step then fails): leave the run out or convert it again
  WARN   near_min_volumes     34-39 volumes: after fMRIPrep drops the non-steady-state volumes (usually 1-4) fewer than
                              34 may remain and the band-pass cannot run; plan to leave the run out (other runs of the
                              session are still processed)
  WARN   short_run            fewer than 100 volumes (aborted scan?)
Per task label (resting state or task? see task_types.py; decisions in --task-types): one row per label, path = an
example run
  ERROR  task_type_unclear    the label could not be classified (e.g. restfilm, rs, bold, a rest label with a task
                              TaskName): ASK the person responsible, write rest / task / exclude and source=person into
                              the task-types table, run again
  WARN   task_bold            task fMRI (e.g. task-nback): not part of a resting-state route
  INFO   task_excluded        a person decided exclude: the label is not processed
  Run-level ERRORs (run_too_short, too_few_slices, no_tr, slicetiming_*, ...) of runs with a task / exclude label are
  reported as WARN with "task run, not processed by this pipeline": they never leave a session's rest runs out.
  ERROR  gzip                 (--gzip-test) the file does not decompress completely (truncated at the source)
  ERROR  unreadable_header    NIfTI header cannot be read (empty file, truncated before 348 bytes, broken gzip)
  ERROR  no_orientation       (T1w, T2w, FLAIR, BOLD) qform_code = sform_code = 0: the header does not say how the
                              voxel axes lie in the head. fMRIPrep and FreeSurfer then assume one, and the anatomy is
                              silently turned (often 90 degrees) or mirrored left-right; FreeSurfer stops at the Talairach
                              check for part of such images and runs on the wrong orientation for the rest. Determine
                              the orientation (in-plane from the image, left-right only against an image of the same
                              subject with a valid header), write header-fixed copies (voxel data unchanged), or leave
                              the images out. Never guess left-right
  ERROR  negative_intensity   (T1w, BOLD) more than half of the voxels of the first slices are negative after the
                              header scaling: the background is not 0, typically a missing intercept (scl_slope set,
                              scl_inter 0, integers stored centred on 0; seen with one vendor's T1w after dcm2niix:
                              ~97 % negative, recon-all failed Talairach `mpr2mni305 failed` or ran on the shifted
                              image). Compare with other images of the same scanner, then write header-fixed copies with
                              fix_nifti_intercept.py (voxel bytes unchanged) in a working copy, or leave the image out
  ERROR  voxel_size_vs_sidecar  (T1w, BOLD) the largest voxel side is > 1.5x SliceThickness / SpacingBetweenSlices of
                              the sidecar AND the header extent on that axis is > 250 mm: the header voxel size is wrong
                              and every tool gets a stretched head (seen: T1w header 203 x 2.0 = 406 mm, sidecar 1 mm,
                              brain mask over half of the brain). Check the head size on a picture, write a header-fixed
                              copy (voxel data unchanged) in a working copy, or leave the image out (nifti_geometry.py)
  WARN   sidecar_slice_mismatch (T1w, BOLD) the same mismatch with a head-sized header extent (<= 250 mm): the sidecar
                              value is probably wrong or slices are missing; look at the image
  WARN   voxel_smaller_than_sidecar  (T1w, BOLD) the largest voxel side is < SliceThickness / SpacingBetweenSlices / 1.5:
                              a squeezed head, or interpolated slices without SpacingBetweenSlices; look at the image
  WARN   fov_too_large        (T1w, BOLD) field of view > 350 mm on one axis: larger than a head, wrong voxel size?
Duplicate scans over the WHOLE dataset (BOLD + T1w of every checked session; duplicate_runs.dataset_duplicates:
header + first 4 MB after leading zeros first, every voxel byte only for candidates; digests cached in --dup-cache): the
archive listed one scan twice (second upload under a new image ID, one image converted twice, a copied "split" series,
a visit filed under a second subject). Every hit also goes to --dup-actions (action exclude / decide / note / keep):
  WARN   duplicate_run        (BOLD) same voxel data as an earlier run of the session: keep the earlier run, leave the
                              copy out (a BIDS filter "bold": {"run": [kept runs]} for that session, raw data unchanged)
  WARN   duplicate_scan_session (BOLD) the same as a BOLD of an earlier session of the subject: left out the same way
  WARN   duplicate_session    every BOLD and T1w of the session (or every BOLD) is a copy: leave the session out
  WARN   duplicate_t1w_run    (T1w) identical T1w runs in one session: averaged to the same image, no effect (note)
  ERROR  duplicate_t1w_session (T1w) a copy of another session's T1w while the BOLD data differ: a person decides whose
                              anatomy it is (--dup-decisions); stop until then
  ERROR  duplicate_scan_subject the same data under two subjects: which subject owns it is never guessed; a person
                              writes --dup-decisions (file, decision exclude/keep, reason, decided_by, date) and runs
                              again; a group is resolved when at most one copy is undecided
  ERROR  duplicate_run_unfilterable a copy no BIDS filter can leave out (a BOLD without run entity, or a kept file with
                              the same run number): make a working BIDS view without it
  INFO   duplicate_not_read   a copy only in files a resting-state run never reads (task runs, the T1w of a session
                              without BOLD): recorded, no stop
  WARN   same_acquisition     (BOLD, per session) same SeriesNumber and AcquisitionTime as an earlier run but different
                              data (a split or partial conversion?): look at both
Per session (field maps; fMRIPrep uses a field map only when IntendedFor names the BOLD file or the BOLD's
B0FieldSource (inheritance included) equals the field map's B0FieldIdentifier; otherwise it silently skips SDC):
  WARN   intendedfor_missing_target  an IntendedFor entry names a file that is not there (harmless when that run was
                                     deliberately not downloaded; a problem when a rebuilt BIDS view renamed the BOLD)
  ERROR  fmap_not_linked             the session has field maps for functional data but none is linked to this BOLD
                                     run: no SDC (seen when a single-visit dataset was given a ses-01 view whose
                                     IntendedFor entries still named the old paths)
  WARN   fmap_for_other_modality     the session's field maps all name another modality (dwi), or are DWI field maps
                                     by name without any link (acq-dwi / acq-dti / acq-diff, or a .bvec next to them):
                                     no SDC for BOLD, as intended by the release
  WARN   fmap_same_pe_as_bold        no reverse phase-encoding in the field-map estimator of this BOLD: every image of
                                     the PEPOLAR (*_epi) estimator has one and the same PhaseEncodingDirection, so
                                     fMRIPrep runs without distortion correction silently (sdcflows only logs "No
                                     fieldmap correction"). Estimator = the field maps whose B0FieldIdentifier is the
                                     BOLD's B0FieldSource plus the BOLD files carrying that B0FieldIdentifier
                                     themselves (single-EPI PEPOLAR), or else the EPI field maps whose IntendedFor names
                                     the BOLD plus the BOLD itself. Covers an AP/PA pair whose sidecars carry the same
                                     PhaseEncodingDirection and a single EPI with the BOLD's own PE. No finding when a
                                     PhaseEncodingDirection is missing or a non-EPI field map is linked. One row per
                                     echo file. Unlink the field map in the view and record "no distortion correction";
                                     never guess the polarity from the dir- label
  WARN   fmap_json_unlinked          a field-map JSON has neither IntendedFor nor B0FieldIdentifier
  (B0FieldIdentifier and PhaseEncodingDirection of field maps are read with BIDS inheritance, as pybids / sdcflows
  read them: an identifier set in a dataset- or subject-level sidecar is a link, not fmap_not_linked)
Per BOLD of a subject with session folders (also in sessions without fmap/; sdcflows looks B0FieldIdentifier up over
EVERY session of the subject, the per-session BIDS filter does not limit that step):
  ERROR  fmap_cross_session          the field-map estimator of this BOLD holds images of another session: its
                                     B0FieldSource (without one: the B0FieldIdentifier of the field maps whose
                                     IntendedFor names it) is also, or only, carried by files of another session of the
                                     subject (one value for every session, or a value inherited from a dataset- or
                                     subject-level sidecar). sdcflows then builds ONE field map from the images of all
                                     these sessions (other days, other scanners) and fMRIPrep applies it without a
                                     message. Give each session its own value in the view (e.g. <id>_ses<label>, keep
                                     the originals), or unlink and run without SDC (then decide for the subject's other
                                     sessions too, so that its sessions stay comparable)
  ERROR  fmap_intendedfor_ignored    no B0FieldSource, the BOLD is named in IntendedFor by field maps of its session,
                                     files of the subject (any session, DWI field maps in fmap/ too) carry a
                                     B0FieldIdentifier, and no field map with a B0FieldIdentifier names the BOLD by a
                                     plain path: sdcflows builds only the B0FieldIdentifier estimators (its IntendedFor
                                     step runs only when there is none), so the run gets no SDC without a message. Two
                                     forms: the naming field maps have no B0FieldIdentifier, or their IntendedFor is a
                                     bids:: URI. Link the subject's field maps one way (B0FieldSource with one
                                     identifier per session, or IntendedFor with subject-relative paths). A field map
                                     moved out to unlink it must leave the BIDS folder: fMRIPrep indexes every file
Per session:
  ERROR  no_t1w               BOLD but no T1w: fMRIPrep cannot run the session
  WARN   multiple_t1w         more than one T1w: decide explicitly (all of them are averaged within the session unless
                              a BIDS filter selects one; a common rule is the T1w confirmed by its JSON sidecar first,
                              else the one judged best from the image, else the lowest run number)
  WARN   t2w_would_be_used    T2w with voxels < 1.2 mm: recon-all -T2pial and T2w BOLD init unless --ignore t2w
  WARN   flair_would_be_used  FLAIR < 1.2 mm and no usable T2w: recon-all -FLAIRpial unless --ignore flair
  INFO   t2w_flair_present    present but too coarse to be used (no effect)
  WARN   non_bids_file        file in anat/func that BIDS does not name (ignored by fMRIPrep; check what it is)
Any level (dataset, subject, session, anat/func/fmap):
  ERROR  json_invalid         a sidecar the pipeline reads (T1w, bold, sbref, field maps, at any inheritance level) is
                              not valid JSON (e.g. an unescaped backslash in a string; pybids / sdcflows then lose or
                              reject the metadata). Write a valid copy into a working BIDS view, never edit raw files in
                              place. Other JSON files (dwi, T2w, participants.json, ...): WARN.
Dataset: ERROR no dataset_description.json.
Exit status 1 if any ERROR. Reads headers, JSON and the first 4 slices of each T1w / BOLD (fast); --gzip-test reads
every NIfTI completely: on a shared cluster run it inside a job.
"""
import argparse
import collections
import gzip
import json
import re
import struct
import sys
import zlib
from pathlib import Path

sys.dont_write_bytecode = True   # keep an installed skill folder free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import task_types  # noqa: E402
from nifti_intensity import negative_finding  # noqa: E402
from nifti_geometry import geometry_findings  # noqa: E402
import duplicate_runs  # noqa: E402

DWI_FMAP = re.compile(r"_acq-[A-Za-z0-9]*(dwi|dti|diff)", re.I)   # DWI field maps by name
ENT = re.compile(r"^sub-[A-Za-z0-9]+(_ses-[A-Za-z0-9]+)?(_[a-z]+-[A-Za-z0-9]+)*_[A-Za-z0-9]+\.(nii\.gz|nii|json|tsv|tsv\.gz|bval|bvec)$")


def nii_header(path):
    """Return (dim, pixdim) or None when the header cannot be read (empty or truncated file)."""
    op = gzip.open if str(path).endswith(".gz") else open
    try:
        with op(path, "rb") as fh:
            h = fh.read(352)
    except (OSError, EOFError, zlib.error):
        return None
    if len(h) < 348:
        return None
    dim = struct.unpack("<8h", h[40:56])
    pix = struct.unpack("<8f", h[76:108])
    return dim, pix


def xform_codes(path):
    """(qform_code, sform_code), or None when the header cannot be read."""
    op = gzip.open if str(path).endswith(".gz") else open
    try:
        with op(path, "rb") as fh:
            h = fh.read(256)
    except (OSError, EOFError, zlib.error):
        return None
    return struct.unpack("<2h", h[252:256]) if len(h) >= 256 else None


def gzip_ok(path):
    try:
        with gzip.open(path, "rb") as fh:
            while fh.read(1 << 24):
                pass
        return True
    except (OSError, EOFError, zlib.error):
        return False


def visible(d, pattern):
    """Files matching pattern, without hidden files (e.g. download .etag files; pybids ignores them too)."""
    if not d.exists():
        return []
    return sorted(p for p in d.glob(pattern) if not p.name.startswith(".") and p.name.endswith((".nii", ".nii.gz")))


def entities(name):
    return dict(p.split("-", 1) for p in name.split(".")[0].split("_")[:-1] if "-" in p)


def inherited_json(bids, nii):
    """Merge sidecars from the dataset level down to the run (BIDS inheritance principle)."""
    name = nii.name.replace(".nii.gz", "").replace(".nii", "")
    suffix = name.split("_")[-1]
    ent = entities(nii.name)
    keep = {k: v for k, v in ent.items() if k not in ("sub", "ses")}
    # a file without a BIDS name (e.g. a stray tmp.json in fmap/) has no inheritance chain: its own folder only
    levels = [bids, bids / f"sub-{ent['sub']}"] if "sub" in ent else []
    if "ses" in ent and levels:
        levels.append(levels[-1] / f"ses-{ent['ses']}")
    levels.append(nii.parent)
    meta = {}
    for d in levels:
        for js in sorted(j for j in d.glob(f"*_{suffix}.json") if not j.name.startswith(".")) if d.exists() else []:
            je = entities(js.name)
            if all(ent.get(k) == v for k, v in je.items() if k in ("sub", "ses")) and \
               all(keep.get(k) == v for k, v in je.items() if k not in ("sub", "ses")) and \
               (js.parent != nii.parent or js.name == name + ".json"):
                try:
                    meta.update(json.loads(js.read_text()))
                except ValueError:
                    pass                        # reported once as json_invalid by main()
    return meta


def duplicate_scans(a, items, is_rest, flag):
    """Duplicate BOLD / T1w scans over the dataset (duplicate_runs.py): BOLD of task runs and the T1w of sessions
    without resting-state BOLD are not read by the resting-state route; one BIDS filter per session."""
    main, read = {}, set()
    for p, sub, ses, kind in items:
        if kind == "bold" and is_rest(p):
            main.setdefault((sub, ses), []).append(Path(p))
    for p, sub, ses, kind in items:
        if (sub, ses) in main and (kind == "T1w" or is_rest(p)):
            read.add(str(p))
    hits = duplicate_runs.dataset_duplicates(items, {"bold"}, duplicate_runs.read_decisions(a.dup_decisions),
                                             meta=lambda x: inherited_json(a.bids, x), cache=a.dup_cache)
    out = duplicate_runs.route_rules(hits, items, "bold", read, main, "visit")
    for h in hits:
        keep = f" [keep {Path(h['keep']).name}]" if h["keep"] else ""
        flag(h["level"], h["code"], h["path"], h["detail"] + keep)
    n = collections.Counter(h["action"] for h in hits)
    if hits:
        print(f"duplicate scans: {n['exclude']} copies left out ({len(out)} whole sessions), {n['decide']} need a "
              f"person's decision, {n['note'] + n['keep']} notes")
        for h in hits:
            keep = f" [keep {Path(h['keep']).name}]" if h["keep"] else ""
            print(f"  {h['action']:7} {h['level']:5} {h['code']:26} {Path(h['path']).name}{keep}")
    if a.dup_actions:
        duplicate_runs.write_actions(a.dup_actions, hits, out)
    return hits


def listify(v):
    return [str(x) for x in ([v] if isinstance(v, str) else (v or []))]


def single_pe_estimator(bold, bmeta, fmaps, rels):
    """The PhaseEncodingDirection values of the field-map estimator(s) fMRIPrep would use for this BOLD and the
    field-map names, when NONE of them has a reverse phase encoding (every image of an estimator has the same PE),
    else ([], []).
    fmaps: [(IntendedFor, B0FieldIdentifier, suffix, PE, name)] of the session's field-map JSONs (inherited);
    bmeta: inherited sidecars of the session's BOLD files; rels: the paths an IntendedFor entry uses for this BOLD.
    As fMRIPrep's get_estimator: B0FieldSource first (estimator = field maps with that B0FieldIdentifier + BOLD files
    carrying it, the single-EPI PEPOLAR case), IntendedFor only without B0FieldSource (estimator = the field maps
    naming this BOLD + the BOLD itself). Nothing when an estimator is not PEPOLAR (phasediff, fieldmap, ...), has a
    reverse PE, or an image lacks PhaseEncodingDirection."""
    src = listify(bmeta[bold].get("B0FieldSource"))
    groups = []
    for sid in src:
        fm = [f for f in fmaps if sid in f[1]]
        if fm:
            groups.append((fm, [bmeta[x].get("PhaseEncodingDirection") for x in bmeta
                                if sid in listify(bmeta[x].get("B0FieldIdentifier"))]))
    if not src:
        fm = [f for f in fmaps if any((x.split("bids::", 1)[1] if x.startswith("bids::") else x) in rels for x in f[0])]
        if fm:
            groups.append((fm, [bmeta[bold].get("PhaseEncodingDirection")]))
    pes, names = set(), set()
    for fm, bold_pe in groups:
        pe = [f[3] for f in fm] + bold_pe
        if any(f[2] != "epi" for f in fm) or not all(isinstance(p, str) and p for p in pe) or len(set(pe)) > 1:
            return [], []
        pes |= set(pe)
        names |= {f[4] for f in fm}
    return sorted(pes), sorted(names)


def subject_rel(x, sub):
    """An IntendedFor entry as a path relative to the subject folder (bids:: URI and dataset-relative forms too)."""
    x = x.split("bids::", 1)[1] if x.startswith("bids::") else x
    return x[len(sub) + 1:] if x.startswith(sub + "/") else x


def b0_subject_index(bids, sub_dir):
    """The B0FieldIdentifier / IntendedFor records of every session of one subject, as fMRIPrep's layout holds them:
    {session folder name: [(file name, B0FieldIdentifiers, the ones inherited from a sidecar above the run level,
    IntendedFor targets written as plain paths, targets written as bids:: URIs)]} over the NIfTIs of fmap/ and func/
    (sidecars merged with BIDS inheritance; targets relative to the subject folder). sdcflows 2.13 looks
    B0FieldIdentifier up over ALL sessions of the subject: find_estimators applies the session filter only to its
    IntendedFor / heuristic steps, which run only when no B0FieldIdentifier estimator was found."""
    out = {}
    for ses in sorted(p for p in sub_dir.glob("ses-*") if p.is_dir()):
        recs = []
        for f in visible(ses / "fmap", "*") + visible(ses / "func", "*"):
            meta = inherited_json(bids, f)
            ids = listify(meta.get("B0FieldIdentifier"))
            own_js = f.with_name(re.sub(r"\.nii(\.gz)?$", "", f.name) + ".json")
            try:
                own = json.loads(own_js.read_text()) if own_js.is_file() else {}
            except ValueError:
                own = {}
            above = {i for i in ids if i not in listify(own.get("B0FieldIdentifier"))}
            it = listify(meta.get("IntendedFor")) if f.parent.name == "fmap" else []
            plain = {subject_rel(x, sub_dir.name) for x in it if not x.startswith("bids:")}
            uri = {subject_rel(x, sub_dir.name) for x in it if x.startswith("bids:")}
            if ids or it:
                recs.append((f.name, ids, above, plain, uri))
        out[ses.name] = recs
    return out


def cross_session_findings(bold, bmeta, sub_dir, index):
    """[(level, code, detail)] for one BOLD of a subject with session folders, following sdcflows 2.13
    find_estimators + fMRIPrep 25.1 get_estimator.
    fmap_cross_session: the estimator this BOLD gets is built from images of another session too: its B0FieldSource
    (without one: the B0FieldIdentifier of the field maps whose IntendedFor names it) is also, or only, carried by
    files of another session of the subject.
    fmap_intendedfor_ignored: no B0FieldSource, the run is named in IntendedFor by field maps of its session, files of
    the subject carry a B0FieldIdentifier (so sdcflows builds only those estimators), and no field map with a
    B0FieldIdentifier names the run by a plain path: no distortion correction, without a message."""
    ses = bold.parent.parent.name
    rel = bold.relative_to(sub_dir).as_posix()
    own, others = index.get(ses, []), {s: r for s, r in index.items() if s != ses}
    src = listify(bmeta.get("B0FieldSource"))
    holders = sorted({s for s, recs in index.items() for r in recs if r[1]})
    est = src or sorted({i for recs in index.values() for r in recs if r[1] and rel in r[3] for i in r[1]})
    why = []
    for i in est if holders else []:
        oth = sorted(s for s, recs in others.items() if any(i in r[1] for r in recs))
        if not oth:
            continue
        mine = any(i in r[1] for r in own)
        above = any(i in r[2] for recs in index.values() for r in recs if i in r[1])
        why.append(f"B0FieldIdentifier {i!r} is " + ("also carried by files of " if mine else "carried only by files of ")
                   + ", ".join(oth) + (" (inherited from a sidecar above the run level)" if above else ""))
    if why:
        return [("ERROR", "fmap_cross_session", "; ".join(why) + ": sdcflows builds ONE field map from the images of all "
                 "these sessions and applies it to this run without a message (B0FieldIdentifier is looked up over every "
                 "session of the subject). Give each session its own identifier in the view, or unlink and run without "
                 "SDC")]
    named = [r for r in own if rel in r[3] or rel in r[4]]
    if not src and not est and named and holders:
        no_id = sorted(r[0] for r in named if not r[1])
        why = (f"the field maps naming it ({', '.join(no_id)}) have no B0FieldIdentifier while files of "
               f"{', '.join(holders)} carry one" if no_id else
               f"the field maps naming it ({', '.join(sorted(r[0] for r in named))}) write IntendedFor as a bids:: URI, "
               "which the B0FieldIdentifier step of sdcflows does not match to the run")
        return [("ERROR", "fmap_intendedfor_ignored", f"linked only by IntendedFor, but {why}: sdcflows then uses only "
                 "B0FieldIdentifier estimators and this run gets no distortion correction without a message. Link the "
                 "subject's field maps one way: B0FieldSource on the BOLD (one identifier per session), or IntendedFor "
                 "with subject-relative paths")]
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("bids", type=Path)
    ap.add_argument("--report", type=Path)
    ap.add_argument("--gzip-test", action="store_true")
    ap.add_argument("--sessions", nargs="*", help="limit to these sub-X_ses-Y (or sub-X) names")
    ap.add_argument("--task-types", type=Path, help="decision table per task label (written / updated here; "
                    "see task_types.py), e.g. <work dir>/task_types.tsv")
    ap.add_argument("--dup-actions", type=Path, help="write every duplicate-scan hit (action exclude / decide / note)")
    ap.add_argument("--dup-decisions", type=Path, help="a person's duplicate decisions (file, decision, reason, "
                    "decided_by, date)")
    ap.add_argument("--dup-cache", type=Path, help="digest cache (JSON lines), e.g. <work dir>/preflight_digest_cache.jsonl")
    ap.add_argument("--no-dup-check", action="store_true", help="skip the dataset-wide duplicate check")
    a = ap.parse_args()
    rows, counts = [], collections.Counter()
    seen = {}   # task label -> TaskName values, number of runs, example run
    dup_items = []   # (path, sub, ses, kind) of every BOLD and T1w: the dataset-wide duplicate check after the loop
    b0_index = {}   # subject folder -> b0_subject_index, built once per subject

    def flag(level, code, where, detail=""):
        counts[(level, code)] += 1
        rows.append((level, code, str(where), detail))

    if not (a.bids / "dataset_description.json").exists():
        flag("ERROR", "no_dataset_description", a.bids)
    sess_dirs = []
    for sub in sorted(p for p in a.bids.glob("sub-*") if p.is_dir()):
        ses = sorted(p for p in sub.glob("ses-*") if p.is_dir())
        sess_dirs += ses if ses else [sub]
    if a.sessions:
        want = set(a.sessions)
        sess_dirs = [s for s in sess_dirs if s.name in want or s.parent.name in want or
                     f"{s.parent.name}_{s.name}" in want]
    # every sidecar the pipeline reads must be valid JSON (fmap/ files are checked in the session loop below);
    # dataset-level names have no leading entity (T1w.json, task-rest_bold.json), hence the "_" prefix
    used = ("_T1w.json", "_bold.json", "_sbref.json", "_epi.json", "_phasediff.json", "_phase1.json", "_phase2.json",
            "_magnitude.json", "_magnitude1.json", "_magnitude2.json", "_fieldmap.json")
    jdirs = {a.bids} | set(sess_dirs) | {s.parent for s in sess_dirs if s.name.startswith("ses-")}
    jdirs |= {s / m for s in sess_dirs for m in ("anat", "func")}
    for d in sorted(jdirs):
        for js in sorted(d.glob("*.json")) if d.is_dir() else []:
            if js.name.startswith("."):
                continue
            try:
                json.loads(js.read_text())
            except (OSError, ValueError) as e:
                flag("ERROR" if ("_" + js.name).endswith(used) else "WARN", "json_invalid", js, str(e)[:120])
    for sd in sess_dirs:
        anat, func = sd / "anat", sd / "func"
        bolds = visible(func, "*_bold.nii*")
        t1 = visible(anat, "*_T1w.nii*")
        t2 = visible(anat, "*_T2w.nii*")
        fl = visible(anat, "*_FLAIR.nii*")
        if bolds and not t1:
            flag("ERROR", "no_t1w", sd)
        if len(t1) > 1:
            flag("WARN", "multiple_t1w", sd, ", ".join(p.name for p in t1))
        hdr = {p: nii_header(p) for p in t1 + t2 + fl}
        for p in t1 + t2 + fl:
            if hdr[p] is None:
                flag("ERROR", "unreadable_header", p, f"{p.stat().st_size} bytes")
            elif xform_codes(p) == (0, 0):
                flag("ERROR", "no_orientation", p, "qform_code = sform_code = 0")
        for p in t1:
            neg = negative_finding(p) if hdr[p] else None
            if neg:
                flag("ERROR", neg[0], p, neg[1])
            for lvl, code, det in geometry_findings(p, inherited_json(a.bids, p)) if hdr[p] else []:
                flag(lvl, code, p, det)
        t2_used = [p for p in t2 if hdr[p] and max(hdr[p][1][1:4]) < 1.2]
        if t2_used:
            flag("WARN", "t2w_would_be_used", sd, t2_used[0].name)
        fl_used = [p for p in fl if hdr[p] and max(hdr[p][1][1:4]) < 1.2]
        if fl_used and not t2_used:
            flag("WARN", "flair_would_be_used", sd, fl_used[0].name)
        if (t2 or fl) and not t2_used and not fl_used:
            flag("INFO", "t2w_flair_present", sd, "too coarse to be used")
        for d in (anat, func):
            for f in sorted(d.iterdir()) if d.exists() else []:
                if f.is_file() and not f.name.startswith(".") and not ENT.match(f.name):
                    flag("WARN", "non_bids_file", f)
        for img in (t1 + t2 + fl + bolds) if a.gzip_test else []:
            if str(img).endswith(".gz") and not gzip_ok(img):
                flag("ERROR", "gzip", img)
        fmap_meta, has_fmap = [], bool(visible(sd / "fmap", "*"))
        dwi_unlinked = []   # per field-map JSON: a DWI field map by name (or with a .bvec) with no link at all
        fmap_est = []   # per field-map JSON: (IntendedFor, B0FieldIdentifier, suffix, inherited PE, name)
        sub_dir = sd.parent if sd.name.startswith("ses-") else sd
        for fj in sorted((sd / "fmap").glob("*.json")) if (sd / "fmap").exists() else []:
            try:
                d = json.loads(fj.read_text())
            except (OSError, ValueError) as e:
                flag("ERROR", "json_invalid", fj, str(e)[:120])
                continue
            it = d.get("IntendedFor"); it = [str(x) for x in ([it] if isinstance(it, str) else (it or []))]
            stem = fj.name[:-len(".json")]
            fmeta = inherited_json(a.bids, fj.with_name(stem + ".nii.gz"))
            # B0FieldIdentifier with inheritance (pybids / sdcflows read it so): one set in a dataset- or subject-level
            # sidecar is a link, not fmap_not_linked
            b0 = listify(fmeta.get("B0FieldIdentifier", d.get("B0FieldIdentifier")))
            for x in it:
                x2 = x.split("bids::", 1)[1] if x.startswith("bids::") else x
                if not ((sub_dir / x2).exists() or (a.bids / x2).exists()):
                    flag("WARN", "intendedfor_missing_target", fj, x)
            if not it and not b0:
                flag("WARN", "fmap_json_unlinked", fj)
            fmap_meta.append((it, b0))
            fmap_est.append((it, b0, stem.split("_")[-1], fmeta.get("PhaseEncodingDirection"), fj.name))
            dwi_unlinked.append(not it and not b0 and bool(
                DWI_FMAP.search(fj.name) or (fj.parent / (fj.name[:-len(".json")] + ".bvec")).exists()))
        bmeta = {b: inherited_json(a.bids, b) for b in bolds}
        for b in bolds:
            h = nii_header(b)
            if h is None:
                flag("ERROR", "unreadable_header", b, f"{b.stat().st_size} bytes")
                continue
            dim, pix = h
            if xform_codes(b) == (0, 0):
                flag("ERROR", "no_orientation", b, "qform_code = sform_code = 0")
            neg = negative_finding(b)
            if neg:
                flag("ERROR", neg[0], b, neg[1])
            nz, hdr_tr = dim[3], float(pix[4])
            if nz < 10:
                flag("ERROR", "too_few_slices", b, f"{nz} slices")
            if dim[4] < 34:
                flag("ERROR", "run_too_short", b, f"{dim[4]} volumes")
            elif dim[4] < 40:
                flag("WARN", "near_min_volumes", b, f"{dim[4]} volumes (non-steady volumes are dropped before the band-pass)")
            elif dim[4] < 100:
                flag("WARN", "short_run", b, f"{dim[4]} volumes")
            meta = bmeta[b]
            for lvl, code, det in geometry_findings(b, meta):
                flag(lvl, code, b, det)
            v = seen.setdefault(entities(b.name).get("task", ""), {"names": set(), "n": 0, "example": str(b)})
            v["n"] += 1
            if meta.get("TaskName"):
                v["names"].add(str(meta["TaskName"]))
            if has_fmap:
                rel_sub, rel_root = b.relative_to(sub_dir).as_posix(), b.relative_to(a.bids).as_posix()
                src = meta.get("B0FieldSource"); src = [src] if isinstance(src, str) else (src or [])
                linked = any((x.split("bids::", 1)[1] if x.startswith("bids::") else x) in (rel_sub, rel_root)
                             for it, _ in fmap_meta for x in it) or any(x in src for _, b0 in fmap_meta for x in b0)
                if not linked:
                    # a field map whose IntendedFor names only other modalities (e.g. dwi) is not meant for BOLD
                    named = [x for it, _ in fmap_meta for x in it]
                    if named and not any("/func/" in x or x.startswith("func/") for x in named):
                        flag("WARN", "fmap_for_other_modality", b, f"field maps are intended for {sorted({x.split('/')[-2] for x in named if '/' in x})} only")
                    elif dwi_unlinked and all(dwi_unlinked):
                        flag("WARN", "fmap_for_other_modality", b, "only DWI field maps (by name or .bvec) without any link: not for BOLD")
                    else:
                        flag("ERROR", "fmap_not_linked", b, "field maps in the session, none linked by IntendedFor or B0FieldSource")
                else:   # linked, but no reverse phase encoding in the estimator
                    pe, names = single_pe_estimator(b, bmeta, fmap_est, (rel_sub, rel_root))
                    if pe:
                        flag("WARN", "fmap_same_pe_as_bold", b, "no reverse phase-encoding in the field-map estimator "
                             f"(every image of the estimator has PhaseEncodingDirection {'/'.join(pe)}; field maps: "
                             f"{', '.join(names)}): fMRIPrep runs without distortion correction silently")
            if sd.name.startswith("ses-"):   # field maps shared across the subject's sessions, with or without fmap/ here
                if sub_dir not in b0_index:
                    b0_index[sub_dir] = b0_subject_index(a.bids, sub_dir)
                for lvl, code, det in cross_session_findings(b, meta, sub_dir, b0_index[sub_dir]):
                    flag(lvl, code, b, det)
            tr = meta.get("RepetitionTime")
            if tr is not None and not isinstance(tr, (int, float)):
                flag("ERROR", "tr_invalid", b, f"RepetitionTime {tr!r}"[:200])
                tr = None
            elif tr is None:
                flag("ERROR", "no_tr", b)
            if tr is None:
                pass
            elif abs(float(tr) - hdr_tr) > 1e-3 and abs(float(tr) * 1000 - hdr_tr) > 1:
                flag("WARN", "header_tr_differs", b, f"header {hdr_tr} JSON {tr}")
            st = meta.get("SliceTiming")
            if st is None:
                flag("WARN", "no_slicetiming", b)
            elif not isinstance(st, list) or not all(isinstance(x, (int, float)) and not isinstance(x, bool) for x in st):
                bad = [x for x in st if not isinstance(x, (int, float))][:3] if isinstance(st, list) else st
                flag("ERROR", "slicetiming_invalid", b, f"non-numeric values {bad!r}"[:200])
            else:
                if len(st) != nz:
                    flag("ERROR", "slicetiming_length", b, f"{len(st)} values, {nz} slices")
                if tr is not None and (min(st) < 0 or max(st) >= float(tr)):
                    flag("ERROR", "slicetiming_range", b, f"range {min(st)}..{max(st)}, TR {tr}")
            if not rows or rows[-1][2] != str(b):
                rows.append(("OK", "ok", str(b), ""))
        sub_dir = sd.parent if sd.name.startswith("ses-") else sd
        key = (sub_dir.name, sd.name if sd.name.startswith("ses-") else "")
        dup_items += [(p, key[0], key[1], "T1w") for p in t1] + [(p, key[0], key[1], "bold") for p in bolds]

    if seen:   # resting state or task, per task label
        tt = task_types.update(a.task_types, seen) if a.task_types else {
            k: dict(zip(("type", "reason"), task_types.infer(k, v["names"]))) for k, v in seen.items()}
        for tlabel, v in sorted(seen.items()):
            t, why = tt[tlabel]["type"], tt[tlabel].get("reason", "")
            if t == "unclear":
                flag("ERROR", "task_type_unclear", v["example"], f"task-{tlabel}: {v['n']} runs; {why}; ask, then write "
                     f"rest / task / exclude + source=person in {a.task_types or 'task_types.tsv'}")
            elif t == "task":
                flag("WARN", "task_bold", v["example"], f"task-{tlabel}: {v['n']} runs; {why}; not part of the resting-state pipeline")
            elif t == "exclude":
                flag("INFO", "task_excluded", v["example"], f"task-{tlabel}: {v['n']} runs; {why}")
        # run-level ERRORs of BOLD runs a resting-state route never processes (task / exclude labels) must not leave
        # the session's resting-state runs out: WARN instead (a 28-volume task run once excluded a session whose rest
        # run was fine)
        skip = {tlabel for tlabel in seen if tt[tlabel]["type"] in ("task", "exclude")}
        for i, (lvl, code, where, det) in enumerate(rows):
            if lvl == "ERROR" and "_bold.nii" in where and entities(Path(where).name).get("task", "") in skip:
                rows[i] = ("WARN", code, where, (det + "; " if det else "") + "task run, not processed by this pipeline")
                counts[("ERROR", code)] -= 1
                counts[("WARN", code)] += 1
        for k in [k for k, n in counts.items() if n <= 0]:
            del counts[k]
        print("task labels: " + ", ".join(f"{k}={tt[k]['type']}" for k in sorted(seen))
              + (f" (decisions: {a.task_types})" if a.task_types else ""))
    if not a.no_dup_check:
        skip = skip if seen else set()
        duplicate_scans(a, dup_items, lambda p: entities(Path(p).name).get("task", "") not in skip, flag)
    print(f"{a.bids}: {len(sess_dirs)} session dirs checked")
    for (level, code), n in sorted(counts.items()):
        print(f"  {level:5s} {code:22s} {n}")
    for r in [r for r in rows if r[0] == "ERROR"][:15]:
        print("  ", *r, sep="\t")
    if a.report:
        a.report.write_text("level\tcode\tpath\tdetail\n" + "".join("\t".join(r) + "\n" for r in rows))
        print(f"report -> {a.report}")
    sys.exit(1 if any(k[0] == "ERROR" for k in counts) else 0)


if __name__ == "__main__":
    main()
