#!/usr/bin/env python3
"""Pre-flight check of the DWI inputs of a raw BIDS tree BEFORE QSIPrep (any dataset). Standard library only.

QSIPrep reads its inputs when a job starts, so fix or decide on every finding before submitting; a metadata repair
after submission only reaches jobs that have not started. Repairs go into a working copy (a "view") of the BIDS
folder, never into the raw tree.

usage: check_dwi_inputs.py <bids_dir> [--report findings.tsv] [--gzip-test] [--sessions sub-X_ses-Y ...]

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
  INFO   sdc_source                  field map / reverse phase-encoded DWI run / none, to compare with what QSIPrep did
  ERROR  duplicate_run               a DWI run whose voxel data equal an earlier DWI run of the visit (one scan listed
                                     twice in the archive: a second upload under a new image ID, one image converted
                                     twice). QSIPrep would concatenate the copy with the run. Stop on it (do not leave the
                                     visit out): keep the earlier run, move the copy out of the view, repoint field maps
                                     whose IntendedFor names it, run again (duplicate_runs.py)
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
from duplicate_runs import duplicate_findings  # noqa: E402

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
        for sidecar in sorted(folder.glob(f"*{suffix}.json")):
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
    args = parser.parse_args(argv)
    bids = args.bids.resolve()
    rows = []
    runs = sorted({*bids.glob("sub-*/dwi/*_dwi.nii*"), *bids.glob("sub-*/ses-*/dwi/*_dwi.nii*")})
    visits: dict[Path, list[Path]] = {}
    for run in runs:
        visits.setdefault(run.parent.parent, []).append(run)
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
        targets = {}
        for fmap_json in sorted((visit / "fmap").glob("*.json")):
            targets[fmap_json] = intended_targets(fmap_json, bids, subject_dir)
        dwi_named = {t.resolve() for ts in targets.values() for t in ts if "/dwi/" in t.as_posix()}
        for fmap_json, ts in targets.items():
            for target in ts:
                if "/dwi/" in target.as_posix() and not target.exists():
                    rows.append(("ERROR", "intendedfor_missing_dwi", label, str(fmap_json), f"names {target}"))
        for run in visit_runs:
            for level, code, detail in check_run(run, bids, args.gzip_test):
                rows.append((level, code, label, str(run), detail))
            metadata, _, _ = inherited_metadata(run, bids)
            linked = run.resolve() in dwi_named
            if not linked and metadata.get("B0FieldSource"):
                linked = True
            if dwi_named and not linked:
                rows.append(("ERROR", "fmap_not_linked", label, str(run), "field maps name other DWI runs only"))
            reverse = any(other != run and entities(stem_of(other)).get("dir") and
                          entities(stem_of(other)).get("dir") != entities(stem_of(run)).get("dir")
                          for other in visit_runs)
            source = "field map" if linked else "reverse phase-encoded DWI run" if reverse else "none"
            rows.append(("INFO", "sdc_source", label, str(run), source))
        if len(visit_runs) > 1:   # one scan stored as two runs
            for level, code, path, detail in duplicate_findings(visit_runs, lambda x: inherited_metadata(x, bids)[0]):
                rows.append((level, code, label, str(path), detail))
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
