#!/usr/bin/env python3
"""Run existing Nilearn denoising, ROI extraction and FC for one subject or one of its sessions."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys


def catalog_name(name: str) -> str:
    name = name.removesuffix("_2mm")
    if name.startswith("fromNLin6_"):
        name = name.removeprefix("fromNLin6_")
    if name.startswith("Schaefer2018_100Parcels_7Networks_order_plusSubcort"):
        return "Schaefer100PlusSubcort35"
    match = re.match(r"Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S([1-4])_", name)
    if match:
        return "Schaefer100PlusSubcortTian" + {"1": "16", "2": "32", "3": "50", "4": "54"}[match.group(1)]
    match = re.match(r"Schaefer2018_(200|300|400)Parcels_", name)
    if match:
        return "Schaefer" + match.group(1)
    if name.startswith("Power264_"):
        return "Power264"
    for prefix in ("AAL116", "AAL3v1", "Gordon333", "Shen268"):
        if name == prefix or name.startswith(prefix + "_"):
            return prefix
    return name


def atlas_paths(directory: Path, space: str) -> dict[str, Path]:
    original = Path(__file__).resolve().parents[3] / "assets/Parcellation"
    if directory.resolve() == original.resolve() and space == "MNI152NLin6Asym":
        paths: dict[str, Path] = {}
        for path in sorted([*directory.glob("*.nii"), *directory.glob("*.nii.gz")]):
            stem = path.name.removesuffix(".gz").removesuffix(".nii")
            name = catalog_name(stem)
            if name in paths:
                raise ValueError(f"duplicate atlas name {name}")
            paths[name] = path
        if len(paths) != 13:
            raise ValueError(f"expected 13 original NLin6 atlases in {directory}, found {len(paths)}")
        return paths
    pattern = re.compile(r"atlas-([A-Za-z][A-Za-z0-9_-]*)_space-" + re.escape(space) + r"_dseg\.nii(?:\.gz)?$")
    bundled = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)_space-" + re.escape(space) + r"_res-2\.nii(?:\.gz)?$")
    paths: dict[str, Path] = {}
    for path in sorted(directory.glob("*.nii*")):
        match = pattern.fullmatch(path.name) or bundled.fullmatch(path.name)
        if not match:
            continue
        name = catalog_name(match.group(1))
        if name in paths:
            raise ValueError(f"duplicate atlas name {name}")
        paths[name] = path
    if not paths:
        raise ValueError(f"no matching {space} atlas images in {directory}")
    return paths


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fmriprep-dir", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--atlas-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--space", required=True)
    parser.add_argument("--session", default="", help="only this ses-<label> (one fMRIPrep visit run)")
    args = parser.parse_args()
    if not re.fullmatch(r"sub-[A-Za-z0-9]+", args.subject):
        raise ValueError("subject must be a BIDS sub-ID")
    if args.session and not re.fullmatch(r"ses-[A-Za-z0-9]+", args.session):
        raise ValueError("session must be a BIDS ses-ID")
    os.environ["ROI_SPACE"] = args.space + "_res-2"
    if args.session:
        os.environ["ROI_ONLY_SESSION"] = args.session
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "02_denoise_roi_fc"))
    import denoise_roi_fc as pipeline

    atlases = atlas_paths(args.atlas_dir, args.space)
    bolds = [path for path in pipeline.bold_files_for_subject(args.fmriprep_dir / args.subject)
             if f"_task-{args.task}_" in path.name]
    if not bolds:
        raise ValueError(f"no task-{args.task} preprocessed BOLD in {args.space}:res-2 for {args.subject}")
    pipeline.check_settings(args.output)
    rows = [pipeline.extract_one_run_all_atlases(bold, atlases, args.output) for bold in bolds]
    (args.output / "run_summary.json").write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
