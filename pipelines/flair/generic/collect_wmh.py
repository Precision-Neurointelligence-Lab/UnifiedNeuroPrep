#!/usr/bin/env python3
"""Validate LST-AI native FLAIR products and write portable WMH measures."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re
import shutil

import nibabel as nib
import numpy as np


def write_overlay(reference: np.ndarray, lesion: np.ndarray, out: Path) -> None:
    """Write three native-grid lesion overlays as standalone SVG QC evidence."""
    center = np.rint(np.argwhere(lesion > 0).mean(axis=0)).astype(int) if (lesion > 0).any() \
        else np.asarray(reference.shape[:3]) // 2
    panels = []
    for axis, title in ((0, "Sagittal"), (1, "Coronal"), (2, "Axial")):
        image = np.take(reference, int(center[axis]), axis=axis)
        mask = np.take(lesion > 0, int(center[axis]), axis=axis)
        if image.ndim != 2 or not np.isfinite(image).all():
            raise ValueError("FLAIR overlay reference must be finite three-dimensional data")
        sample = [np.linspace(0, n - 1, min(96, n)).round().astype(int) for n in image.shape]
        image = image[np.ix_(*sample)].T[::-1]
        mask = mask[np.ix_(*sample)].T[::-1]
        high = float(np.percentile(image, 99))
        low = float(np.percentile(image, 1))
        if high <= low:
            high = low + 1
        gray = np.clip((image - low) / (high - low) * 255, 0, 255).astype(np.uint8)
        pixels = []
        for y in range(image.shape[0]):
            for x in range(image.shape[1]):
                value = int(gray[y, x])
                color = "#f24b83" if mask[y, x] else f"#{value:02x}{value:02x}{value:02x}"
                pixels.append(f'<rect x="{x}" y="{y}" width="1" height="1" fill="{color}"/>')
        panels.append((title, image.shape[1], image.shape[0], "".join(pixels)))
    width = sum(panel[1] for panel in panels) + 20 * (len(panels) - 1)
    height = max(panel[2] for panel in panels) + 22
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * 4}" height="{height * 4}" '
             f'viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#111827"/>']
    offset = 0
    for title, panel_width, _, pixels in panels:
        parts.extend((f'<text x="{offset}" y="12" fill="white" font-size="10">{title}</text>',
                      f'<g transform="translate({offset},20)">{pixels}</g>'))
        offset += panel_width + 20
    parts.append("</svg>")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(parts), encoding="utf-8")


def one(root: Path, pattern: str) -> Path:
    files = sorted(root.rglob(pattern))
    if len(files) != 1:
        raise ValueError(f"expected one {pattern} under {root}, found {len(files)}")
    return files[0]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-out", type=Path, required=True)
    parser.add_argument("--temp", type=Path, required=True)
    parser.add_argument("--flair", type=Path, required=True)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--participant", required=True)
    parser.add_argument("--atlas-dir", type=Path)
    args = parser.parse_args()
    binary = one(args.raw_out, "*space-flair_seg-lst.nii.gz")
    probability = one(args.temp, "*space-FLAIR_seg-lst_prob.nii.gz")
    reference = nib.load(args.flair)
    mask = nib.load(binary)
    prob = nib.load(probability)
    for image, name in ((mask, "mask"), (prob, "probability")):
        if image.shape[:3] != reference.shape[:3] or not np.allclose(image.affine, reference.affine, atol=1e-3):
            raise ValueError(f"LST-AI {name} is not on the native FLAIR grid")
    lesion = np.asanyarray(mask.dataobj)
    chance = np.asanyarray(prob.dataobj)
    if not np.isfinite(lesion).all() or not np.isfinite(chance).all():
        raise ValueError("LST-AI output contains non-finite voxels")
    if (chance < 0).any() or (chance > 1.00001).any():
        raise ValueError("LST-AI probability map is outside [0, 1]")
    voxel_mm3 = float(abs(np.linalg.det(reference.affine[:3, :3])))
    count = int(np.count_nonzero(lesion > 0))
    metrics = {"lesion_voxels": count, "lesion_volume_mm3": round(count * voxel_mm3, 3),
               "lesion_volume_ml": round(count * voxel_mm3 / 1000, 6),
               "voxel_volume_mm3": round(voxel_mm3, 6),
               "maximum_probability": float(np.max(chance)),
               "empty_mask": count == 0}
    args.destination.mkdir(parents=True, exist_ok=True)
    figure = args.destination / "qc_figures" / "wmh_overlay.svg"
    write_overlay(np.asanyarray(reference.dataobj), lesion, figure)
    metrics["qc_figure"] = str(figure.relative_to(args.destination))
    for source, name in ((binary, "wmh_mask.nii.gz"), (probability, "wmh_prob.nii.gz")):
        target = args.destination / name
        pending = target.with_name(target.name + ".part")
        shutil.copyfile(source, pending)
        pending.replace(target)
    with (args.destination / "wmh_summary.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=metrics)
        writer.writeheader()
        writer.writerow(metrics)
    (args.destination / "qc_metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    if args.atlas_dir:
        prefix = re.escape(args.participant)
        name_pattern = re.compile(prefix + r"_atlas-([A-Za-z][A-Za-z0-9_-]*)_space-FLAIR_dseg\.nii(?:\.gz)?")
        atlases = []
        for atlas_file in sorted(args.atlas_dir.glob(f"{args.participant}_atlas-*_space-FLAIR_dseg.nii*")):
            match = name_pattern.fullmatch(atlas_file.name)
            if match:
                atlases.append((match.group(1), atlas_file))
        if not atlases or len({name for name, _ in atlases}) != len(atlases):
            raise ValueError(f"expected uniquely named native-FLAIR atlases for {args.participant}")
        regional = args.destination / "regional_stats"
        regional.mkdir(exist_ok=True)
        for name, atlas_file in atlases:
            atlas = nib.load(atlas_file)
            if atlas.shape[:3] != reference.shape[:3] or not np.allclose(atlas.affine, reference.affine, atol=1e-3):
                raise ValueError(f"atlas {name} is not on the native FLAIR grid")
            labels = np.asanyarray(atlas.dataobj)
            if not np.isfinite(labels).all() or not np.array_equal(labels, np.rint(labels)) or (labels < 0).any():
                raise ValueError(f"atlas {name} has invalid region labels")
            rows = []
            covered_lesions = int(np.count_nonzero((labels > 0) & (lesion > 0)))
            for label in sorted(int(value) for value in np.unique(labels) if value > 0):
                region = labels == label
                lesion_count = int(np.count_nonzero(region & (lesion > 0)))
                rows.append({"atlas": name, "label": label, "region_voxels": int(np.count_nonzero(region)),
                             "lesion_voxels": lesion_count,
                             "lesion_volume_mm3": round(lesion_count * voxel_mm3, 3)})
            with (regional / f"atlas-{name}_wmh.csv").open("w", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=("atlas", "label", "region_voxels",
                                                            "lesion_voxels", "lesion_volume_mm3"))
                writer.writeheader()
                writer.writerows(rows)
            metrics.setdefault("regional_coverage", {})[name] = {
                "lesion_voxels_covered": covered_lesions,
                "lesion_voxels_uncovered": count - covered_lesions,
                "lesion_volume_mm3_uncovered": round((count - covered_lesions) * voxel_mm3, 3),
            }
        metrics["regional_atlases"] = [name for name, _ in atlases]
        (args.destination / "qc_metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    print(json.dumps(metrics))


if __name__ == "__main__":
    main()
