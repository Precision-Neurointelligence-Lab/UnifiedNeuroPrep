#!/usr/bin/env python3
"""Subject-space volume estimates on the original bundled MNI152NLin6Asym atlases.

Uses the fMRIPrep T1w-to-MNI transform, its native GM probability map and
the same ANTs Jacobian method as the original structural route. All files
remain in the local sMRI output tree.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import subprocess

import nibabel as nib
from nibabel.processing import resample_from_to
import numpy as np


def unique(folder: Path, pattern: str) -> Path:
    matches = sorted(folder.glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"{folder}: expected one {pattern}, found {len(matches)}")
    return matches[0]


def standard_t1(anat: Path) -> Path:
    """Prefer the requested res-2 image; accept fMRIPrep's anatomy naming."""
    matches = sorted(anat.glob("*_space-MNI152NLin6Asym*_desc-preproc_T1w.nii.gz"))
    preferred = [path for path in matches if "_res-2_" in path.name]
    selected = preferred or matches
    if len(selected) != 1:
        raise ValueError(f"{anat}: expected one MNI152NLin6Asym T1w image, found {len(selected)}")
    return selected[0]


def atlas_catalog(directory: Path) -> dict[str, Path]:
    """Use the original 13 atlas images and names shared with FC and SC."""
    files: dict[str, Path] = {}
    for path in sorted([*directory.glob("*.nii"), *directory.glob("*.nii.gz")]):
        stem = path.name.removesuffix(".gz").removesuffix(".nii").removesuffix("_2mm")
        if stem.startswith("Schaefer2018_100Parcels_7Networks_order_plusSubcort"):
            name = "Schaefer100PlusSubcort35"
        elif match := re.match(r"Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S([1-4])_", stem):
            name = "Schaefer100PlusSubcortTian" + {"1": "16", "2": "32", "3": "50", "4": "54"}[match.group(1)]
        elif match := re.match(r"Schaefer2018_(200|300|400)Parcels_", stem):
            name = "Schaefer" + match.group(1)
        elif stem.startswith("Power264_"):
            name = "Power264"
        else:
            name = next((prefix for prefix in ("AAL116", "AAL3v1", "Gordon333", "Shen268")
                         if stem == prefix or stem.startswith(prefix + "_")), stem)
        if name in files:
            raise ValueError(f"duplicate bundled atlas name: {name}")
        files[name] = path
    if not files:
        raise ValueError(f"no bundled MNI152NLin6Asym atlases in {directory}")
    return files


def run_ants(command: list[str]) -> None:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode:
        raise RuntimeError(f"{command[0]} failed: {result.stderr[-1000:]}")


def feature_rows(atlas: np.ndarray, jacobian: np.ndarray, gm: np.ndarray,
                 voxel_mm3: float, atlas_name: str,
                 expected_labels: list[int] | None = None) -> list[dict]:
    """Integrate Jacobian-weighted volume with measured GM probability."""
    if atlas.shape != jacobian.shape or atlas.shape != gm.shape:
        raise ValueError("atlas, Jacobian and GM map grids differ")
    if not np.isfinite(jacobian).all() or np.any(jacobian <= 0):
        raise ValueError("Jacobian map must be finite and positive")
    if not np.isfinite(gm).all() or np.any(gm < -1e-4) or np.any(gm > 1.0001):
        raise ValueError("GM probability map must be finite and within [0, 1]")
    if not np.isfinite(atlas).all() or np.any(atlas < 0) or not np.array_equal(atlas, np.rint(atlas)):
        raise ValueError("atlas must have nonnegative integer labels")
    rows = []
    present = {int(value) for value in np.unique(atlas) if value > 0}
    expected = set(expected_labels) if expected_labels is not None else present
    if not present.issubset(expected):
        raise ValueError(f"atlas {atlas_name} contains unexpected region labels")
    for label in sorted(expected):
        region = atlas == label
        rows.append({"atlas": atlas_name, "label": label, "mni_voxels": int(region.sum()),
                     "volume_total_mm3": round(float(jacobian[region].sum() * voxel_mm3), 4)
                     if label in present else "",
                     "volume_gm_mm3": round(float((jacobian[region] * gm[region]).sum() * voxel_mm3), 4)
                     if label in present else "", "missing_on_mni_grid": label not in present})
    if not present:
        raise ValueError(f"atlas {atlas_name} has no labeled voxels")
    return rows


def visit(anat: Path, atlas_dir: Path, destination: Path) -> dict:
    reference = standard_t1(anat)
    transform = unique(anat, "*_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5")
    gm_candidates = [path for path in anat.glob("*_label-GM_probseg.nii.gz")
                     if "_space-" not in path.name]
    if len(gm_candidates) != 1:
        raise ValueError(f"{anat}: expected one native GM probability map, found {len(gm_candidates)}")
    gm_native = gm_candidates[0]
    target = nib.load(reference)
    if len(target.shape) != 3:
        raise ValueError(f"standard-space T1w must be three-dimensional: {reference}")
    destination.mkdir(parents=True, exist_ok=True)
    displacement = destination / "mni_to_t1w_displacement.nii.gz"
    jacobian_file = destination / "mni_to_t1w_jacobian.nii.gz"
    gm_file = destination / "gm_probability_mni.nii.gz"
    run_ants(["antsApplyTransforms", "-d", "3", "-r", str(reference),
              "-t", str(transform), "-o", f"[{displacement},1]"])
    run_ants(["CreateJacobianDeterminantImage", "3", str(displacement), str(jacobian_file), "0", "0"])
    run_ants(["antsApplyTransforms", "-d", "3", "-i", str(gm_native), "-r", str(reference),
              "-o", str(gm_file), "-n", "Linear", "-t", str(transform)])
    jacobian_img, gm_img = nib.load(jacobian_file), nib.load(gm_file)
    for image, name in ((jacobian_img, "Jacobian"), (gm_img, "GM probability")):
        if image.shape != target.shape or not np.allclose(image.affine, target.affine, atol=1e-3):
            raise ValueError(f"{name} does not match standard-space T1w grid")
    jacobian = np.asarray(jacobian_img.dataobj, dtype=float)
    gm = np.asarray(gm_img.dataobj, dtype=float)
    voxel_mm3 = float(abs(np.linalg.det(target.affine[:3, :3])))
    atlases = atlas_catalog(atlas_dir)
    summaries = []
    for name, atlas_file in atlases.items():
        atlas_img = nib.load(atlas_file)
        aligned = resample_from_to(atlas_img, target, order=0)
        atlas_data = np.asarray(aligned.dataobj, dtype=float)
        labels = sorted(int(value) for value in np.unique(np.asarray(atlas_img.dataobj)) if value > 0)
        rows = feature_rows(atlas_data, jacobian, gm, voxel_mm3, name, labels)
        table = destination / f"atlas-{name}_roi_volumes.csv"
        with table.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        summaries.append({"atlas": name, "regions": len(rows), "table": str(table),
                          "missing_regions": [row["label"] for row in rows if row["missing_on_mni_grid"]],
                          "gm_over_total": round(sum(row["volume_gm_mm3"] for row in rows
                                                     if not row["missing_on_mni_grid"]) /
                                                 max(sum(row["volume_total_mm3"] for row in rows
                                                         if not row["missing_on_mni_grid"]), 1e-9), 5)})
    return {"reference": str(reference), "transform": str(transform), "gm_native": str(gm_native),
            "jacobian": str(jacobian_file), "gm_mni": str(gm_file), "voxel_mm3": voxel_mm3,
            "atlases": summaries}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--derivatives", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--session", default="", help="only this visit (one fMRIPrep visit run)")
    parser.add_argument("--atlas-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    name = f"{args.subject}_{args.session}" if args.session else args.subject
    root = args.derivatives / args.subject / args.session if args.session else args.derivatives / args.subject
    folders = sorted(path for path in root.rglob("anat") if path.is_dir())
    if not folders:
        raise ValueError(f"no fMRIPrep anatomy folders for {name}")
    products = []
    for anat in folders:
        if not list(anat.glob("*_space-MNI152NLin6Asym*_desc-preproc_T1w.nii.gz")):
            continue
        tag = args.subject + ("_" + anat.parent.name if anat.parent.name.startswith("ses-") else
                              "_" + args.session if args.session else "")
        products.append({"session": tag, **visit(anat, args.atlas_dir, args.out / tag)})
    if not products:
        raise ValueError(f"no MNI152NLin6Asym anatomical derivatives for {name}")
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / f"{name}_mni_features.json").write_text(
        json.dumps({"subject": args.subject, "session": args.session, "products": products}, indent=2) + "\n",
        encoding="utf-8")


if __name__ == "__main__":
    main()
