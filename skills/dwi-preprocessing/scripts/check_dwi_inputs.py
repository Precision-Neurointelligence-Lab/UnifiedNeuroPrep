#!/usr/bin/env python3
"""Pre-flight check of the DWI inputs of a raw BIDS tree BEFORE QSIPrep (any dataset). Standard library only.

QSIPrep reads its inputs when a job starts, so fix or decide on every finding before submitting; a metadata repair
after submission only reaches jobs that have not started. Repairs go into a working copy (a "view") of the BIDS
folder, never into the raw tree.

usage: check_dwi_inputs.py <bids_dir> [--report findings.tsv] [--gzip-test] [--sessions sub-X_ses-Y ...]
                           [--dup-actions duplicates.tsv] [--dup-decisions duplicate_decisions.tsv]
                           [--dup-cache preflight_digest_cache.jsonl] [--no-dup-check]

Per DWI run (JSON sidecars merged with BIDS inheritance: dataset > subject > session > run level):
  ERROR  header_unreadable      NIfTI header cannot be read
  ERROR  no_orientation         (DWI, T1w) qform_code = sform_code = 0: the header does not say how the voxel axes lie
                                in the head; every tool guesses (turned or mirrored head, b-vectors in the wrong frame).
                                Fix only with a header-fixed copy when the orientation is known; never guess. A valid
                                but WRONG orientation passes this check: look at the images
  ERROR  truncated              gzip stream ends early (only with --gzip-test; reads every byte, run it in a job)
  ERROR  too_few_volumes        fewer than 7 volumes: no diffusion model can be fitted
  WARN   derived_or_trace       name says FA / ADC / TRACE / ColFA / MD, or 1-2 volumes: a derived map or clinical
                                trace series, not a raw diffusion series; leave it out of the processing view
  ERROR  missing_bval / missing_bvec
  ERROR  gradients_invalid      non-numeric, non-finite or negative values, bvec not 3 rows of the bval length
  ERROR  bval_count             number of b-values != number of image volumes
  ERROR  no_b0                  no volume with b <= 50: no reference for registration, eddy and the models
                                (a part of a split acquisition: treat the parts as runs of one acquisition)
  WARN   bvec_norm              a b > 50 vector norm differs from 1 by > 0.05: scaled or corrupted table
  INFO   shells                 shell structure with MRtrix3 3.0.4 default rules (b <= 10 is b=0; non-zero b-values
                                within 80 s/mm^2 link, a shell needs >= 3 linked volumes)
  WARN   unassigned_volumes     volumes MRtrix would leave outside every shell
  INFO   unshelled              fewer than 80 % of the b > 50 volumes lie on b-values (rounded to 100) that have
                                >= 6 volumes each: eddy, CSD and shell-based models cannot run; use SHORELine head
                                motion (tensor or 3dSHORE) and a model-free reconstruction (GQI)
  WARN   per_volume_bvalues     nearly every diffusion volume has its own b-value: never round to invent shells
  ERROR  json_invalid           a sidecar on the inheritance path is not valid JSON (tools drop it silently)
  ERROR  no_run_sidecar         the DWI has no JSON sidecar of its own (only inherited ones): QSIPrep 1.1.1 reads the
                                run's own sidecar and stops; write a run-level copy of the merged metadata in the view
  ERROR  no_phase_encoding      PhaseEncodingDirection missing: eddy cannot run
  ERROR  no_readout_time        neither TotalReadoutTime nor EffectiveEchoSpacing (QSIPrep 1.1.1 has no default)
  WARN   readout_from_estimate  only Estimated* readout fields: copy them into the view after review
  ERROR  voxel_size_vs_sidecar  a header voxel > 1.5 x SliceThickness with a header extent > 250 mm on that axis
                                (stretched head); a head-sized extent gives WARN sidecar_slice_mismatch instead
  WARN   large_fov              header field of view > 350 mm on an axis
Per visit:
  ERROR  no_t1w / WARN several_t1w   QSIPrep averages several T1w; give FreeSurfer the same images
  INFO   several_dwi_runs / WARN dwi_runs_differ (matrix or voxel size)   QSIPrep concatenates the runs
  ERROR  intendedfor_missing_dwi     a field map names a DWI file that does not exist (distortion correction is
                                     then silently skipped)
  ERROR  fmap_not_linked             the visit's field maps name other DWI runs but not this one
  WARN   dwi_b0field_only_link       the run's only link to a field map is B0FieldSource = the field map's
                                     B0FieldIdentifier (no IntendedFor naming the run, no reverse-PE DWI run): QSIPrep
                                     1.1.1 finds field maps with pybids get_fieldmap, which reads IntendedFor only, so
                                     the run gets no distortion correction (sdc_source none). Add IntendedFor
                                     (subject-relative path) to the field-map sidecars in the view, or accept and record
                                     "no distortion correction"
  WARN   fmap_same_pe_as_dwi         no reverse phase encoding for this run: its linked field maps are all EPI (*_epi)
                                     with the run's own PhaseEncodingDirection and no DWI run of the visit has the
                                     reversed one, so TOPUP / DRBUDDI have nothing to work with: expect no distortion
                                     correction. Unlink the field map in the view (or run the visit with field-map-less
                                     SyN) and record it. No finding when a PhaseEncodingDirection is missing or a
                                     non-EPI field map is linked
  INFO   sdc_source                  field map (IntendedFor) / reverse phase-encoded DWI run (sidecar
                                     PhaseEncodingDirection, never the dir- label) / none, to compare with what QSIPrep
                                     did; a B0FieldIdentifier link is not a source
Duplicate scans over the WHOLE dataset (every DWI run and T1w of the checked visits; duplicate_runs.py
dataset_duplicates: header + first 4 MB after leading zeros, every voxel byte only for candidates; digests cached in
--dup-cache; every hit also in --dup-actions). QSIPrep would concatenate a copy with the visit's other runs:
  WARN   duplicate_run               a DWI run equal to an earlier run of its visit: keep the earlier run, leave the copy
                                     out with a QSIPrep --bids-filter-file {"dwi": {"run": ["1", ...]}} (values as
                                     strings; one filter per QSIPrep call, i.e. per subject when it runs all visits)
  WARN   duplicate_scan_session      a DWI run equal to a scan of an earlier session of the subject: left out the same way
  WARN   duplicate_session           every DWI run and T1w of the visit (or every DWI run) is a copy: leave the visit out
  WARN   duplicate_t1w_run           identical T1w runs of one visit (QSIPrep averages them; note)
  ERROR  duplicate_t1w_session       the T1w equals another session's T1w while the DWI differ: whose anatomy is it? A
                                     person decides (--dup-decisions: file, decision exclude|keep, reason, decided_by,
                                     date); stop until then
  ERROR  duplicate_scan_subject      the same data under several subjects: which subject owns it is never guessed; stop
                                     until a person decides (a group is resolved when at most one copy is undecided)
  ERROR  duplicate_run_unfilterable  a copy no run filter can leave out (a run without run entity, or the same run number
                                     as a kept run of the subject): make a working BIDS view without the copy
  INFO   duplicate_not_read          a copy in the T1w of a visit without DWI: recorded, no stop
  WARN   same_acquisition            same SeriesNumber + AcquisitionTime as an earlier DWI run, different data: look at
                                     both

Exit code 1 when any ERROR was found, else 0.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
import re
import struct
import sys
from pathlib import Path

sys.dont_write_bytecode = True   # keep an installed skill folder free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import duplicate_runs  # noqa: E402

DERIVED = re.compile(r"(?i)(^|[_-])(fa|adc|trace|tracew|colfa|md)([_-]|$)")
B0_MAX = 50.0
MRTRIX_BZERO = 10.0
MRTRIX_EPS = 80.0
MRTRIX_MIN_LINKED = 3


def nifti_header(path: Path) -> dict:
    opener = gzip.open if path.name.endswith(".gz") else open
    with opener(path, "rb") as stream:
        raw = stream.read(540)
    if len(raw) < 348:
        raise ValueError("file shorter than a NIfTI header")
    for endian in "<>":
        size = struct.unpack(endian + "i", raw[:4])[0]
        if size == 348:
            dim = struct.unpack(endian + "8h", raw[40:56])
            pixdim = struct.unpack(endian + "8f", raw[76:108])
            codes = struct.unpack(endian + "2h", raw[252:256])
            break
        if size == 540:
            dim = struct.unpack(endian + "8q", raw[16:80])
            pixdim = struct.unpack(endian + "8d", raw[104:168])
            codes = struct.unpack(endian + "2i", raw[344:352])
            break
    else:
        raise ValueError("not a NIfTI-1 or NIfTI-2 header")
    ndim = max(1, min(int(dim[0]), 7))
    shape = [int(d) for d in dim[1:4]]
    volumes = int(dim[4]) if ndim >= 4 and dim[4] > 0 else 1
    return {"shape": shape, "volumes": volumes, "voxel": [abs(float(v)) for v in pixdim[1:4]],
            "orientation_known": codes[0] > 0 or codes[1] > 0}


def gzip_complete(path: Path) -> bool:
    try:
        with gzip.open(path, "rb") as stream:
            while stream.read(1 << 24):
                pass
        return True
    except (OSError, EOFError):
        return False


def stem_of(path: Path) -> str:
    return path.name.removesuffix(".nii.gz").removesuffix(".nii")


def entities(name: str) -> dict:
    return dict(part.split("-", 1) for part in name.split("_") if "-" in part)


def inherited_metadata(run: Path, bids: Path) -> tuple[dict, list[tuple[str, str]], bool]:
    """Merged sidecar metadata (top level first), invalid files, and whether the run has its own sidecar."""
    stem = stem_of(run)
    ents = entities(stem)
    suffix = stem.rsplit("_", 1)[-1]
    folders = [bids]
    rel = run.parent.relative_to(bids).parts
    for depth in range(1, len(rel) + 1):
        folders.append(bids.joinpath(*rel[:depth]))
    merged, invalid, own = {}, [], False
    for folder in folders:
        # less specific sidecars first, so that the run's own values win (sub-X_ses-Y_dwi.json before
        # sub-X_ses-Y_dir-PA_dwi.json, which an alphabetical order would reverse)
        for sidecar in sorted(folder.glob(f"*{suffix}.json"), key=lambda p: (p.name.count("_"), p.name)):
            name = sidecar.name[: -len(".json")]
            parts = name.split("_")
            if parts[-1] != suffix:
                continue
            side_ents = dict(p.split("-", 1) for p in parts[:-1] if "-" in p)
            if any(ents.get(key) != value for key, value in side_ents.items()):
                continue
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                invalid.append((str(sidecar), str(exc)[:120]))
                continue
            if isinstance(data, dict):
                merged.update(data)
            if sidecar.parent == run.parent and name == stem:
                own = True
    return merged, invalid, own


def read_gradients(run: Path) -> tuple[list[float], list[list[float]]]:
    stem = stem_of(run)
    values = [float(v) for v in run.with_name(stem + ".bval").read_text(encoding="utf-8").split()]
    vectors = [[float(v) for v in line.split()] for line in
               run.with_name(stem + ".bvec").read_text(encoding="utf-8").splitlines() if line.strip()]
    if not values or not all(math.isfinite(v) and v >= 0 for v in values):
        raise ValueError("b-values must be finite and nonnegative")
    if len(vectors) != 3 or any(len(row) != len(values) for row in vectors):
        raise ValueError("b-vectors must have three rows of the b-value count")
    if not all(math.isfinite(v) for row in vectors for v in row):
        raise ValueError("b-vectors contain non-finite values")
    return values, vectors


def mrtrix_shells(values: list[float]) -> tuple[list[tuple[float, int]], int, int]:
    """MRtrix3 3.0.4 default shell clustering: (mean b, count) per shell, b=0 count, unassigned count."""
    nonzero = sorted(v for v in values if v > MRTRIX_BZERO)
    bzero = len(values) - len(nonzero)
    shells, unassigned, group = [], 0, []
    for value in nonzero:
        if group and value - group[-1] > MRTRIX_EPS:
            if len(group) >= MRTRIX_MIN_LINKED:
                shells.append((sum(group) / len(group), len(group)))
            else:
                unassigned += len(group)
            group = []
        group.append(value)
    if group:
        if len(group) >= MRTRIX_MIN_LINKED:
            shells.append((sum(group) / len(group), len(group)))
        else:
            unassigned += len(group)
    return shells, bzero, unassigned


def is_shelled(values: list[float]) -> bool:
    diffusion = [v for v in values if v > B0_MAX]
    if not diffusion:
        return False
    counts: dict[int, int] = {}
    for value in diffusion:
        counts[int(round(value / 100.0) * 100)] = counts.get(int(round(value / 100.0) * 100), 0) + 1
    on_shell = sum(n for n in counts.values() if n >= 6)
    return on_shell >= 0.8 * len(diffusion)


def listify(value) -> list[str]:
    return [str(x) for x in ([value] if isinstance(value, str) else (value if isinstance(value, list) else []))]


def opposite(a: str, b: str) -> bool:
    """Two PhaseEncodingDirection values on the same axis with opposite polarity (j / j-)."""
    return bool(a and b) and a.rstrip("-") == b.rstrip("-") and a != b


def intended_targets(fmap_json: Path, bids: Path, subject_dir: Path) -> list[Path]:
    try:
        data = json.loads(fmap_json.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    items = data.get("IntendedFor") or []
    if isinstance(items, str):
        items = [items]
    targets = []
    for item in items:
        if not isinstance(item, str):
            continue
        if item.startswith("bids::"):
            targets.append(bids / item[len("bids::"):])
        else:
            targets.append(subject_dir / item)
    return targets


def check_run(run: Path, bids: Path, gzip_test: bool) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    add = lambda level, code, detail: found.append((level, code, detail))  # noqa: E731
    try:
        header = nifti_header(run)
    except (OSError, EOFError, ValueError, struct.error) as exc:
        add("ERROR", "header_unreadable", str(exc))
        return found
    if not header["orientation_known"]:
        add("ERROR", "no_orientation", "qform_code = sform_code = 0")
    if gzip_test and run.name.endswith(".gz") and not gzip_complete(run):
        add("ERROR", "truncated", "gzip stream ends early")
    if DERIVED.search(stem_of(run)) or header["volumes"] <= 2:
        add("WARN", "derived_or_trace", f"{header['volumes']} volume(s); leave derived maps out of the view")
    if header["volumes"] < 7:
        add("ERROR", "too_few_volumes", f"{header['volumes']} volumes")
    stem = stem_of(run)
    missing = False
    for ext in ("bval", "bvec"):
        if not run.with_name(f"{stem}.{ext}").is_file():
            add("ERROR", f"missing_{ext}", "ask for the source DICOMs or the provider's table; never copy another "
                "session's table")
            missing = True
    if not missing:
        try:
            values, vectors = read_gradients(run)
        except (OSError, ValueError) as exc:
            add("ERROR", "gradients_invalid", str(exc))
        else:
            if len(values) != header["volumes"]:
                add("ERROR", "bval_count", f"{len(values)} b-values for {header['volumes']} volumes")
            if min(values) > B0_MAX:
                add("ERROR", "no_b0", f"smallest b = {min(values):g}")
            for index, value in enumerate(values):
                if value > B0_MAX:
                    norm = math.sqrt(sum(row[index] ** 2 for row in vectors))
                    if abs(norm - 1) > 0.05:
                        add("WARN", "bvec_norm", f"volume {index + 1}: norm {norm:.3f}")
                        break
            shells, bzero, unassigned = mrtrix_shells(values)
            text = ", ".join(f"{mean:.0f}({count})" for mean, count in shells) or "none"
            add("INFO", "shells", f"b=0 volumes {bzero}; non-zero shells {len(shells)}: {text}")
            if unassigned:
                add("WARN", "unassigned_volumes", f"{unassigned} volume(s) outside every MRtrix shell")
            diffusion = [v for v in values if v > B0_MAX]
            if diffusion and not is_shelled(values):
                add("INFO", "unshelled", "use SHORELine head motion and GQI; no eddy / CSD")
            if len(diffusion) >= 6 and len(set(diffusion)) >= 0.9 * len(diffusion):
                add("WARN", "per_volume_bvalues", f"{len(set(diffusion))} distinct b-values in {len(diffusion)} "
                    "volumes")
    metadata, invalid, own = inherited_metadata(run, bids)
    for path, error in invalid:
        add("ERROR", "json_invalid", f"{path}: {error}")
    if not own:
        add("ERROR", "no_run_sidecar", "write the merged metadata as a run-level sidecar in the view")
    if not metadata.get("PhaseEncodingDirection"):
        add("ERROR", "no_phase_encoding", "PhaseEncodingDirection missing")
    if not metadata.get("TotalReadoutTime") and not metadata.get("EffectiveEchoSpacing"):
        if metadata.get("EstimatedTotalReadoutTime") or metadata.get("EstimatedEffectiveEchoSpacing"):
            add("WARN", "readout_from_estimate", "only Estimated* fields; copy after review")
        else:
            add("ERROR", "no_readout_time", "neither TotalReadoutTime nor EffectiveEchoSpacing")
    thickness = metadata.get("SliceThickness") or metadata.get("SpacingBetweenSlices")
    for axis, (size, count) in enumerate(zip(header["voxel"], header["shape"])):
        extent = size * count
        if extent > 350:
            add("WARN", "large_fov", f"axis {axis}: {extent:.0f} mm")
    if isinstance(thickness, (int, float)) and thickness > 0:
        size, count = header["voxel"][2], header["shape"][2]
        if size > 1.5 * thickness:
            level, code = ("ERROR", "voxel_size_vs_sidecar") if size * count > 250 else \
                ("WARN", "sidecar_slice_mismatch")
            add(level, code, f"header {size:.2f} mm vs sidecar {thickness} mm")
    return found


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bids", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--gzip-test", action="store_true")
    parser.add_argument("--sessions", nargs="*", default=[], help="visit labels sub-X or sub-X_ses-Y to check")
    parser.add_argument("--dup-actions", type=Path, help="write every duplicate-scan hit (action exclude / decide / note)")
    parser.add_argument("--dup-decisions", type=Path, help="a person's duplicate decisions (file, decision, reason, "
                        "decided_by, date)")
    parser.add_argument("--dup-cache", type=Path, help="digest cache (JSON lines) of the duplicate check")
    parser.add_argument("--no-dup-check", action="store_true", help="skip the dataset-wide duplicate check")
    args = parser.parse_args(argv)
    bids = args.bids.resolve()
    rows = []
    runs = sorted({*bids.glob("sub-*/dwi/*_dwi.nii*"), *bids.glob("sub-*/ses-*/dwi/*_dwi.nii*")})
    visits: dict[Path, list[Path]] = {}
    for run in runs:
        visits.setdefault(run.parent.parent, []).append(run)
    dup_items, dup_main, dup_read, label_of = [], {}, set(), {}
    for visit, visit_runs in sorted(visits.items()):
        subject_dir = visit if visit.name.startswith("sub-") else visit.parent
        label = subject_dir.name + ("" if visit == subject_dir else "_" + visit.name)
        if args.sessions and label not in args.sessions:
            continue
        t1 = sorted((visit / "anat").glob("*_T1w.nii*"))
        if not t1:
            rows.append(("ERROR", "no_t1w", label, str(visit), "no T1w in this visit"))
        elif len(t1) > 1:
            rows.append(("WARN", "several_t1w", label, str(visit), f"{len(t1)} T1w (QSIPrep averages them)"))
        for image in t1:
            try:
                if not nifti_header(image)["orientation_known"]:
                    rows.append(("ERROR", "no_orientation", label, str(image), "qform_code = sform_code = 0"))
            except (OSError, EOFError, ValueError, struct.error) as exc:
                rows.append(("ERROR", "header_unreadable", label, str(image), str(exc)[:120]))
        if len(visit_runs) > 1:
            geometry = set()
            for run in visit_runs:
                try:
                    header = nifti_header(run)
                    geometry.add((tuple(header["shape"]), tuple(round(v, 2) for v in header["voxel"])))
                except (OSError, EOFError, ValueError, struct.error):
                    pass
            rows.append(("INFO", "several_dwi_runs", label, str(visit), f"{len(visit_runs)} runs"))
            if len(geometry) > 1:
                rows.append(("WARN", "dwi_runs_differ", label, str(visit), "matrix or voxel size differs"))
        targets, map_meta = {}, {}
        for fmap_json in sorted((visit / "fmap").glob("*.json")):
            targets[fmap_json] = intended_targets(fmap_json, bids, subject_dir)
            # B0FieldIdentifier / PhaseEncodingDirection with BIDS inheritance
            map_meta[fmap_json] = inherited_metadata(fmap_json.with_name(fmap_json.name[:-len(".json")] + ".nii.gz"),
                                                     bids)[0]
        dwi_named = {t.resolve() for ts in targets.values() for t in ts if "/dwi/" in t.as_posix()}
        for fmap_json, ts in targets.items():
            for target in ts:
                if "/dwi/" in target.as_posix() and not target.exists():
                    rows.append(("ERROR", "intendedfor_missing_dwi", label, str(fmap_json), f"names {target}"))
        for run in visit_runs:
            for level, code, detail in check_run(run, bids, args.gzip_test):
                rows.append((level, code, label, str(run), detail))
            metadata, _, _ = inherited_metadata(run, bids)
            intended = [j for j, ts in targets.items() if run.resolve() in {t.resolve() for t in ts}]
            wanted = set(listify(metadata.get("B0FieldSource")))
            b0_only = [j for j in targets if j not in intended and
                       wanted & set(listify(map_meta[j].get("B0FieldIdentifier")))]
            pe = metadata.get("PhaseEncodingDirection", "")
            reverse = any(other != run and opposite(pe, inherited_metadata(other, bids)[0].get("PhaseEncodingDirection", ""))
                          for other in visit_runs)
            used = intended or b0_only   # the maps QSIPrep uses; the B0-linked ones only when there are none
            same_pe = bool(used and pe and not reverse and all(j.name.endswith("_epi.json") for j in used)
                           and all(map_meta[j].get("PhaseEncodingDirection") == pe for j in used))
            if same_pe:
                rows.append(("WARN", "fmap_same_pe_as_dwi", label, str(run),
                             f"the run and its field maps {', '.join(j.name for j in used)} all have "
                             f"PhaseEncodingDirection {pe}: TOPUP / DRBUDDI need a reversed one, expect no correction"))
            if b0_only and not intended and not reverse:
                rows.append(("WARN", "dwi_b0field_only_link", label, str(run),
                             f"{', '.join(j.name for j in b0_only)} linked only by B0FieldIdentifier / B0FieldSource: "
                             "QSIPrep 1.1.1 reads IntendedFor only, expect no distortion correction"
                             + (" (same phase encoding as the run: IntendedFor would not help either)" if same_pe else "")))
            elif dwi_named and not intended and not reverse:
                rows.append(("ERROR", "fmap_not_linked", label, str(run), "field maps name other DWI runs only"))
            source = "field map" if intended else "reverse phase-encoded DWI run" if reverse else "none"
            rows.append(("INFO", "sdc_source", label, str(run), source))
        key = (subject_dir.name, "" if visit == subject_dir else visit.name)
        label_of[key] = label
        dup_items += [(p, key[0], key[1], "dwi") for p in visit_runs] + [(p, key[0], key[1], "T1w") for p in t1]
        dup_main[key] = list(visit_runs)
        dup_read |= {str(p) for p in visit_runs + t1}
    if not args.no_dup_check:   # one scan stored twice: within a visit, across sessions and subjects
        hits = duplicate_runs.dataset_duplicates(dup_items, {"dwi"}, duplicate_runs.read_decisions(args.dup_decisions),
                                                 meta=lambda x: inherited_metadata(Path(x), bids)[0],
                                                 cache=args.dup_cache)
        out = duplicate_runs.route_rules(hits, dup_items, "dwi", dup_read, dup_main, "subject")
        for h in hits:
            keep = f" [keep {Path(h['keep']).name}]" if h["keep"] else ""
            rows.append((h["level"], h["code"], label_of.get((h["sub"], h["ses"]), h["sub"]), h["path"],
                         h["detail"] + keep))
        if args.dup_actions:
            duplicate_runs.write_actions(args.dup_actions, hits, out)
    header = ("level", "code", "visit", "path", "detail")
    if args.report:
        with args.report.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(header)
            writer.writerows(rows)
    counts: dict[str, int] = {}
    for row in rows:
        counts[row[0]] = counts.get(row[0], 0) + 1
        if row[0] != "INFO":
            print("\t".join(row))
    print(f"{len(runs)} DWI runs; " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())), file=sys.stderr)
    return 1 if counts.get("ERROR") else 0


if __name__ == "__main__":
    sys.exit(main())
