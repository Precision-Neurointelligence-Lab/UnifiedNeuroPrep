#!/usr/bin/env python3
"""Map bundled Schaefer fsaverage annotations and extract native FreeSurfer statistics."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile


ATLASES = tuple(f"Schaefer2018_{size}Parcels_7Networks_order" for size in (100, 200, 300, 400))


def count_regions(path: Path) -> int:
    return sum(bool(line.strip()) and not line.startswith("#") for line in path.read_text().splitlines())


def run_subject(subject: Path, annotations: Path, destination: Path,
                fsaverage: Path, license_file: Path, run=subprocess.run) -> dict:
    if not (subject / "surf/lh.white").is_file() or not (subject / "surf/rh.white").is_file():
        raise ValueError(f"FreeSurfer surface is incomplete: {subject}")
    if not fsaverage.is_dir():
        raise ValueError(f"FreeSurfer fsaverage is missing: {fsaverage}")
    destination.mkdir(parents=True, exist_ok=True)
    products = []
    with tempfile.TemporaryDirectory(prefix="subjects-", dir=destination) as temp:
        subjects_dir = Path(temp)
        (subjects_dir / "fsaverage").symlink_to(fsaverage, target_is_directory=True)
        (subjects_dir / subject.name).symlink_to(subject.resolve(), target_is_directory=True)
        environment = dict(os.environ, SUBJECTS_DIR=str(subjects_dir), FS_LICENSE=str(license_file))
        for atlas in ATLASES:
            expected = int(re.search(r"_(\d+)Parcels", atlas).group(1)) // 2 - 1
            for hemi in ("lh", "rh"):
                annotation = annotations / f"{hemi}.{atlas}.annot"
                if not annotation.is_file():
                    raise ValueError(f"missing bundled surface annotation: {annotation}")
                mapped = destination / f"{hemi}.{atlas}.annot"
                stats = destination / f"{hemi}.{atlas}.stats"
                run(["mri_surf2surf", "--srcsubject", "fsaverage", "--trgsubject", subject.name,
                     "--hemi", hemi, "--sval-annot", str(annotation), "--tval", str(mapped)],
                    env=environment, check=True)
                run(["mris_anatomical_stats", "-th3", "-mgz", "-noglobal", "-cortex",
                     str(subject / "label" / f"{hemi}.cortex.label"), "-f", str(stats), "-b",
                     "-a", str(mapped), subject.name, hemi, "white"],
                    env=environment, check=True)
                if not stats.is_file() or count_regions(stats) < expected:
                    raise ValueError(f"{subject.name} {hemi}.{atlas}: too few cortical parcels")
                products.append({"atlas": atlas, "hemisphere": hemi, "annotation": str(mapped),
                                 "stats": str(stats), "regions": count_regions(stats)})
    return {"subject": subject.name, "products": products}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--freesurfer", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--session", default="", help="only the FreeSurfer subject of this visit run")
    parser.add_argument("--annotations", type=Path, required=True)
    parser.add_argument("--license", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    fsaverage = Path(os.environ.get("FREESURFER_HOME", "/opt/freesurfer")) / "subjects/fsaverage"
    name = f"{args.subject}_{args.session}" if args.session else args.subject
    if args.session:
        subjects = [args.freesurfer / name] if (args.freesurfer / name).is_dir() else []
    else:
        subjects = sorted(path for path in args.freesurfer.glob(args.subject + "*")
                          if path.is_dir() and (path.name == args.subject or
                                                path.name.startswith(args.subject + "_ses-")))
    if not subjects:
        raise ValueError(f"no FreeSurfer subjects for {name}")
    results = [run_subject(subject, args.annotations, args.out / subject.name, fsaverage,
                           args.license)
               for subject in subjects]
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{name}_surface_stats.json").write_text(
        json.dumps({"subject": args.subject, "session": args.session, "visits": results}, indent=2) + "\n")


if __name__ == "__main__":
    main()
