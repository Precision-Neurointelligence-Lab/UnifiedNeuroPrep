#!/usr/bin/env python3
"""Review fMRIPrep/FreeSurfer anatomy masks and MNI Jacobians per visit."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import nibabel as nib
from nibabel.processing import resample_from_to
import numpy as np


def _one(folder: Path, pattern: str) -> Path:
    matches = sorted(folder.glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"expected one {pattern} in {folder}, found {len(matches)}")
    return matches[0]


def _image(path: Path) -> nib.spatialimages.SpatialImage:
    image = nib.load(path)
    if len(image.shape) != 3:
        raise ValueError(f"expected a three-dimensional anatomical image: {path}")
    return image


def _mask(image: nib.spatialimages.SpatialImage) -> np.ndarray:
    data = np.asarray(image.dataobj, dtype=float)
    if not np.isfinite(data).all() or not (data > 0).any():
        raise ValueError("anatomical brain mask is empty or nonfinite")
    return data > 0


def _overlay(t1: np.ndarray, native: np.ndarray, fs: np.ndarray, target: Path) -> None:
    axis = 2
    center = int(np.rint(np.argwhere(native).mean(axis=0)[axis]))
    image = t1[:, :, center].T[::-1]
    nmask = native[:, :, center].T[::-1]
    fmask = fs[:, :, center].T[::-1]
    sample = [np.linspace(0, size - 1, min(192, size)).round().astype(int) for size in image.shape]
    image, nmask, fmask = (value[np.ix_(*sample)] for value in (image, nmask, fmask))
    lo, hi = np.percentile(image[np.isfinite(image)], (1, 99))
    gray = np.clip((image - lo) / max(hi - lo, 1e-6) * 255, 0, 255).astype(np.uint8)
    def border(mask):
        return mask & (~np.roll(mask, 1, 0) | ~np.roll(mask, -1, 0) |
                       ~np.roll(mask, 1, 1) | ~np.roll(mask, -1, 1))
    nb, fb = border(nmask), border(fmask)
    height, width = image.shape
    pixels = []
    for y in range(height):
        for x in range(width):
            value = int(gray[y, x])
            color = "#f59e0b" if nb[y, x] and fb[y, x] else (
                "#22d3ee" if nb[y, x] else "#f472b6" if fb[y, x] else
                f"#{value:02x}{value:02x}{value:02x}")
            pixels.append(f'<rect x="{x}" y="{y}" width="1" height="1" fill="{color}"/>')
    target.write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * 3}" height="{height * 3 + 48}" '
        f'viewBox="0 0 {width} {height + 16}"><rect width="100%" height="100%" fill="#111827"/>'
        '<text x="2" y="10" fill="white" font-size="8">Native mask cyan · FreeSurfer pink · overlap amber</text>'
        f'<g transform="translate(0,16)">{"".join(pixels)}</g></svg>', encoding="utf-8")


def visit_report(derivatives: Path, subject: str, session: str = "") -> Path:
    """Native report of a subject run, or of one visit run (<tag>.html, or the split <tag>_anat.html)."""
    if not session:
        return derivatives / f"{subject}.html"
    tag = f"{subject}_{session}"
    candidates = [derivatives / f"{tag}.html", derivatives / f"{tag}_anat.html"]
    return next((path for path in candidates if path.is_file()), candidates[0])


def run_qc(derivatives: Path, bids: Path, features: Path, subject: str, out: Path, session: str = "") -> dict:
    name = f"{subject}_{session}" if session else subject
    report = visit_report(derivatives, subject, session)
    report_status = "missing"
    if report.is_file():
        content = report.read_text(encoding="utf-8", errors="replace")
        marker = content.find('id="errors"')
        report_status = "unconfirmed" if marker < 0 else (
            "clear" if "No errors to report" in content[marker:marker + 3000] else "errors listed")
    manifest = features / "mni" / f"{name}_mni_features.json"
    products = {item["session"]: item for item in json.loads(manifest.read_text())["products"]}
    out.mkdir(parents=True, exist_ok=True)
    visits = []
    root = derivatives / subject / session if session else derivatives / subject
    only = session
    for anat in sorted(path for path in root.rglob("anat") if path.is_dir()):
        session = anat.parent.name if anat.parent.name.startswith("ses-") else only
        tag = subject + ("_" + session if session else "")
        raw_anat = bids / subject / session / "anat"
        native_candidates = [path for path in anat.glob("*_desc-preproc_T1w.nii.gz")
                             if "_space-" not in path.name]
        if len(native_candidates) != 1:
            raise ValueError(f"expected one native preprocessed T1w in {anat}")
        native_t1 = native_candidates[0]
        native_mask = _one(anat, native_t1.name.replace("_desc-preproc_T1w.nii.gz",
                                                         "_desc-brain_mask.nii.gz"))
        fs_dir = derivatives / "sourcedata" / "freesurfer" / tag
        if not fs_dir.is_dir():
            fs_dir = derivatives / "sourcedata" / "freesurfer" / subject
        fs_brain = fs_dir / "mri" / "brain.mgz"
        native_image = _image(native_t1)
        native_mask_image = _image(native_mask)
        if native_mask_image.shape != native_image.shape or not np.allclose(
                native_mask_image.affine, native_image.affine, atol=1e-3):
            raise ValueError(f"native T1w and brain mask grids differ for {tag}")
        native = _mask(native_mask_image)
        fs = _mask(resample_from_to(_image(fs_brain), native_image, order=0))
        denominator = int(native.sum() + fs.sum())
        dice = float(2 * (native & fs).sum() / denominator) if denominator else 0.0
        ratio = float(fs.sum() / native.sum())
        figure = out / f"{tag}_smri_mask_overlay.svg"
        _overlay(np.asarray(native_image.dataobj, dtype=float), native, fs, figure)
        mni = products.get(tag)
        if mni is None:
            raise ValueError(f"missing MNI feature manifest for {tag}")
        jacobian_image = _image(Path(mni["jacobian"]))
        jacobian = np.asarray(jacobian_image.dataobj, dtype=float)
        mni_mask_files = sorted(anat.glob("*_space-MNI152NLin6Asym*_desc-brain_mask.nii.gz"))
        if not mni_mask_files:
            raise ValueError(f"missing MNI brain mask in {anat}")
        matching = [path for path in mni_mask_files if (image := _image(path)).shape == jacobian_image.shape
                    and np.allclose(image.affine, jacobian_image.affine, atol=1e-3)]
        mask_image = _image(matching[0]) if matching else resample_from_to(
            _image(mni_mask_files[0]), jacobian_image, order=0)
        mni_mask = _mask(mask_image)
        if jacobian.shape != mni_mask.shape or not np.isfinite(jacobian[mni_mask]).all():
            raise ValueError(f"MNI Jacobian and brain mask are incompatible for {tag}")
        inside = jacobian[mni_mask]
        extreme_percent = float(100 * np.mean((inside < .2) | (inside > 5)))
        raw_t1_count = len([*raw_anat.glob("*_T1w.nii"), *raw_anat.glob("*_T1w.nii.gz")])
        flags = []
        if report_status != "clear":
            flags.append(f"native fMRIPrep report: {report_status}")
        if raw_t1_count < 1:
            flags.append("no raw T1w matched this anatomical visit")
        if ratio < .85 or ratio > 1.15:
            flags.append("FreeSurfer/fMRIPrep brain-mask volume ratio outside 0.85–1.15")
        if dice < .88:
            flags.append("FreeSurfer/fMRIPrep brain-mask Dice below 0.88")
        if np.any(inside <= 0):
            flags.append("nonpositive MNI Jacobian inside the brain")
        if extreme_percent > 1:
            flags.append("more than 1% of brain voxels have MNI Jacobian outside 0.2–5")
        if float(inside.max()) > 15:
            flags.append("MNI Jacobian maximum exceeds 15")
        visits.append({"session": tag, "raw_t1_count": raw_t1_count, "brain_mask_dice": round(dice, 4),
                       "brain_mask_volume_ratio": round(ratio, 4),
                       "mni_jacobian_extreme_percent": round(extreme_percent, 4),
                       "mni_jacobian_max": round(float(inside.max()), 4),
                       "review_flags": flags, "figure": str(figure)})
    if not visits:
        raise ValueError(f"no anatomical derivatives for {name}")
    result = {"subject": subject, "session": only, "report": str(report), "report_status": report_status,
              "visits": visits}
    (out / f"{name}_anatomical_qc.json").write_text(json.dumps(result, indent=2) + "\n")
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--derivatives", required=True, type=Path)
    parser.add_argument("--bids", required=True, type=Path)
    parser.add_argument("--features", required=True, type=Path)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--session", default="", help="only this visit (one fMRIPrep visit run)")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    run_qc(args.derivatives, args.bids, args.features, args.subject, args.out, args.session)


if __name__ == "__main__":
    main()
