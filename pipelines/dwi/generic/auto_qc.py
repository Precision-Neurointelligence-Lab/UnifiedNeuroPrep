#!/usr/bin/env python3
"""Collect QSIPrep session metrics and a native DWI brain-mask review figure.

Per session: QSIPrep image QC numbers, report errors, T1w count, distortion correction in the report vs the raw
field-map sources (for sessions run with field-map-less SyN, --syn-sdc: a reported correction is expected, none is
FAIL, SyN done is CHECK for the figure; for sessions the per-site SDC plan runs without SDC, --no-sdc: none is
expected, a reported correction is FAIL, and "sources but no correction" is no flag), and raw_dw_b0_ratio (raw DWI diffusion contrast; FAIL above
DW_B0_RATIO_FAIL = no diffusion weighting). severity: FAIL (unusable or not done as requested), CHECK (look at it),
PASS.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re

import nibabel as nib
from nibabel.processing import resample_from_to
import numpy as np


KEYS = ("mean_fd", "max_fd", "max_rel_translation", "t1_dice_distance", "raw_num_bad_slices",
        "t1_num_bad_slices", "raw_neighbor_corr", "t1_neighbor_corr",
        "CNR0_median", "CNR1_median", "raw_num_directions", "raw_max_b")
# Raw DWI: median brain ratio mean(b > 500) / mean(b < 50) above this = no diffusion weighting (every volume at the
# b0 signal; normal b = 1000 scans give ~0.3-0.6). FAIL: unusable data, not fixed by a rerun (lab pipeline QC).
DW_B0_RATIO_FAIL = 0.90
B0_MAX, DW_MIN = 50, 500


def metrics(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    if len(rows) != 1:
        raise ValueError(f"expected one QSIPrep image QC row: {path}")
    result = {}
    for key in KEYS:
        value = rows[0].get(key)
        if value in (None, "", "n/a"):
            continue
        try:
            number = float(value)
        except ValueError as exc:
            raise ValueError(f"non-numeric {key} in {path}: {value}") from exc
        if not np.isfinite(number):
            raise ValueError(f"nonfinite {key} in {path}")
        result[key] = number
    if not result:
        raise ValueError(f"no usable QSIPrep image QC metrics: {path}")
    return result


def image_figure(reference_path: Path, mask_path: Path, out: Path,
                 t1_mask_path: Path | None = None) -> None:
    reference, mask_img = nib.load(reference_path), nib.load(mask_path)
    if reference.shape[:3] != mask_img.shape[:3] or not np.allclose(reference.affine, mask_img.affine, atol=1e-3):
        raise ValueError("DWI reference and brain mask are on different grids")
    data = np.asarray(reference.dataobj, dtype=float)
    if data.ndim != 3:
        raise ValueError("DWI reference must be three-dimensional")
    mask = np.asarray(mask_img.dataobj) > 0
    if not mask.any():
        raise ValueError("empty DWI brain mask")
    outline = mask
    if t1_mask_path is not None:
        t1 = resample_from_to(nib.load(t1_mask_path), reference, order=0)
        outline = np.asarray(t1.dataobj) > .5
        if not outline.any():
            raise ValueError("T1 brain mask has no overlap with the DWI reference")
    center = np.rint(np.argwhere(mask).mean(axis=0)).astype(int)
    panels = []
    for axis, title in ((0, "Sagittal"), (1, "Coronal"), (2, "Axial")):
        image = np.take(data, int(center[axis]), axis=axis)
        labels = np.take(outline, int(center[axis]), axis=axis)
        sample = [np.linspace(0, n - 1, min(96, n)).round().astype(int) for n in image.shape]
        image = image[np.ix_(*sample)].T[::-1]
        labels = labels[np.ix_(*sample)].T[::-1]
        if not np.isfinite(image).all():
            raise ValueError("nonfinite DWI reference voxels")
        low, high = np.percentile(image, (1, 99))
        gray = np.clip((image - low) / max(high - low, 1e-6) * 255, 0, 255).astype(np.uint8)
        border = labels & (~np.roll(labels, 1, 0) | ~np.roll(labels, -1, 0) |
                           ~np.roll(labels, 1, 1) | ~np.roll(labels, -1, 1))
        pixels = []
        for y in range(image.shape[0]):
            for x in range(image.shape[1]):
                value = int(gray[y, x])
                color = "#f472b6" if border[y, x] else f"#{value:02x}{value:02x}{value:02x}"
                pixels.append(f'<rect x="{x}" y="{y}" width="1" height="1" fill="{color}"/>')
        panels.append((title, image.shape[1], image.shape[0], "".join(pixels)))
    width = sum(item[1] for item in panels) + 40
    height = max(item[2] for item in panels) + 22
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{width * 4}" height="{height * 4}" '
           f'viewBox="0 0 {width} {height}"><rect width="100%" height="100%" fill="#0f172a"/>']
    offset = 0
    for title, panel_width, _, pixels in panels:
        svg.append(f'<text x="{offset}" y="12" fill="white" font-size="10">{title}</text>')
        svg.append(f'<g transform="translate({offset},20)">{pixels}</g>')
        offset += panel_width + 20
    svg.append("</svg>")
    out.write_text("".join(svg), encoding="utf-8")


def native_report(subject: Path, session: str | None = None) -> tuple[str, int | None, str]:
    """QSIPrep report: one per session with one anatomical space per session, else one per subject."""
    report = subject / session / f"{subject.name}_{session}.html" if session else None
    if report is None or not report.is_file():
        report = subject.parent / f"{subject.name}.html"
    if not report.is_file():
        return "missing", None, ""
    content = report.read_text(encoding="utf-8", errors="replace")
    marker = content.find('id="errors"')
    status = "unconfirmed" if marker < 0 else (
        "clear" if "No errors to report" in content[marker:marker + 3000] else "errors listed")
    count = re.search(r"Input T1w images:\s*(\d+)", content)
    correction = re.search(r"Susceptibility distortion correction:\s*(?:<[^>]+>\s*)*([^<\n]+)", content)
    return status, int(count.group(1)) if count else None, correction.group(1).strip() if correction else ""


def dw_b0_ratio(bids: Path, subject: str, session: str | None) -> float | None:
    """Largest over the visit's raw DWI runs of the median brain ratio mean(b > 500) / mean(b < 50).

    ~0.3-0.6 for b = 1000, ~1 without diffusion weighting. Brain = voxels above the 60th percentile of the positive
    mean b0. One volume in memory at a time (in file order, so a .gz file is decompressed once). None when no run has
    both b0 and b > 500 volumes or a run cannot be read (a QC number never stops the QC)."""
    visit = bids / subject / session if session else bids / subject
    ratios = []
    for image_path in sorted((visit / "dwi").glob("*_dwi.nii*")):
        bval = image_path.with_name(re.sub(r"\.nii(\.gz)?$", ".bval", image_path.name))
        try:
            b = np.loadtxt(bval, ndmin=1).ravel()
            image = nib.load(str(image_path), keep_file_open=True)
            if image.ndim != 4 or image.shape[3] != len(b) or not ((b < B0_MAX).any() and (b > DW_MIN).any()):
                continue
            s0, sd = np.zeros(image.shape[:3]), np.zeros(image.shape[:3])
            for index, value in enumerate(b):
                if value < B0_MAX or value > DW_MIN:
                    volume = np.asarray(image.dataobj[..., index], dtype=np.float64)
                    if value < B0_MAX:
                        s0 += volume
                    else:
                        sd += volume
            s0 /= (b < B0_MAX).sum()
            sd /= (b > DW_MIN).sum()
            positive = s0[s0 > 0]
            if positive.size:
                brain = s0 > np.percentile(positive, 60)
                if brain.any():
                    ratios.append(float(np.median(sd[brain] / s0[brain])))
        except Exception as exc:  # noqa: BLE001 - a QC number, never a crash of the QC
            print(f"QC: diffusion contrast of {image_path.name} not computed ({exc})", flush=True)
    return max(ratios) if ratios else None


def _entities(name: str) -> dict[str, str]:
    return dict(re.findall(r"(?:^|_)([A-Za-z]+)-([A-Za-z0-9]+)", name))


def _metadata(bids: Path, image: Path) -> dict:
    """Apply BIDS DWI metadata inheritance, from dataset to run."""
    entities = _entities(image.name)
    folders = [bids, bids / image.relative_to(bids).parts[0]]
    if image.parent.parent.name.startswith("ses-"):
        folders.append(image.parent.parent)
    folders.append(image.parent)
    result = {}
    for folder in folders:
        for sidecar in sorted(folder.glob("*_dwi.json"), key=lambda p: (len(_entities(p.name)), p.name)):
            if all(entities.get(key) == value for key, value in _entities(sidecar.name).items()):
                result.update(json.loads(sidecar.read_text(encoding="utf-8")))
    return result


def sdc_evidence(bids: Path, stem: str) -> tuple[list[str], list[str]]:
    """Find the field maps (IntendedFor) or reverse-encoded DWI runs QSIPrep 1.1.1 uses for this BIDS run."""
    raw_stem = stem.split("_space-", 1)[0]
    subject = raw_stem.split("_", 1)[0]
    session = re.search(r"(?:^|_)(ses-[A-Za-z0-9]+)(?:_|$)", raw_stem)
    visit = bids / subject / (session.group(1) if session else "")
    image = visit / "dwi" / (raw_stem + "_dwi.nii.gz")
    if not image.is_file():
        image = image.with_suffix("")
    if not image.is_file():
        return [], ["raw DWI run was not matched for SDC review"]
    metadata = _metadata(bids, image)
    sources, problems = [], []
    fieldmaps = sorted(set((bids / subject / "fmap").glob("*.json")) |
                       set((visit / "fmap").glob("*.json")))
    any_dwi_target = False
    raw_rel = image.relative_to(bids / subject).as_posix()
    for sidecar in fieldmaps:
        fmap = json.loads(sidecar.read_text(encoding="utf-8"))
        targets = fmap.get("IntendedFor") or []
        targets = [targets] if isinstance(targets, str) else targets
        for target in targets:
            relative = target.split("::", 1)[-1].removeprefix("bids:").lstrip("/")
            if "/dwi/" in "/" + relative:
                any_dwi_target = True
            if relative in (raw_rel, subject + "/" + raw_rel):
                sources.append(f"fieldmap {sidecar.name}")
            elif "/dwi/" in "/" + relative and not (
                    (bids / subject / relative).is_file() or (bids / relative).is_file()):
                problems.append(f"field-map target missing: {sidecar.name} -> {target}")
        # B0FieldIdentifier = the run's B0FieldSource is not a source: QSIPrep 1.1.1 finds field maps by IntendedFor
        # only (pybids get_fieldmap), so a run linked only this way gets no distortion correction and none is
        # expected (pre-flight WARN dwi_b0field_only_link)
    direction = metadata.get("PhaseEncodingDirection", "")
    for other in sorted((visit / "dwi").glob("*_dwi.nii*")):
        if other == image:
            continue
        opposite = _metadata(bids, other).get("PhaseEncodingDirection", "")
        if direction and opposite and direction.rstrip("-") == opposite.rstrip("-") and direction != opposite:
            sources.append(f"reverse phase-encoded DWI {other.name}")
    if fieldmaps and any_dwi_target and not sources:
        problems.append("field maps name DWI files but none link to this run")
    return sorted(set(sources)), problems


def run_qc(subject: Path, out: Path, bids: Path | None = None, syn_sdc: set[str] | frozenset = frozenset(),
           no_sdc: set[str] | frozenset = frozenset()) -> dict:
    """syn_sdc: sub-X / sub-X_ses-Y labels run with field-map-less SyN (--force-syn, [dwi].syn_sdc_sessions);
    no_sdc: labels the per-site SDC plan runs without SDC (--ignore fieldmaps)."""
    qc_files = sorted(subject.rglob("*_desc-image_qc.tsv"))
    if not qc_files:
        raise ValueError(f"no QSIPrep image QC files under {subject}")
    out.mkdir(parents=True, exist_ok=True)
    sessions = []
    subject_report = native_report(subject)
    contrast: dict[str | None, float | None] = {}
    for path in qc_files:
        stem = path.name.removesuffix("_desc-image_qc.tsv")
        visit = re.search(r"(?:^|_)(ses-[A-Za-z0-9]+)(?:_|$)", stem)
        report_status, t1_used, sdc_report = native_report(subject, visit.group(1) if visit else None)
        reference = path.parent / f"{stem}_dwiref.nii.gz"
        mask = path.parent / f"{stem}_desc-brain_mask.nii.gz"
        if not reference.is_file() or not mask.is_file():
            raise ValueError(f"missing DWI reference or mask for {stem}")
        values = metrics(path)
        flags, fail = [], []
        session_id = visit.group(1) if visit else None
        if bids is not None:
            if session_id not in contrast:
                contrast[session_id] = dw_b0_ratio(bids, subject.name, session_id)
            if contrast[session_id] is not None:
                values["raw_dw_b0_ratio"] = round(contrast[session_id], 4)
                if contrast[session_id] > DW_B0_RATIO_FAIL:
                    fail.append(f"FAIL: raw DWI without diffusion weighting: mean(b>{DW_MIN}) / mean(b0) in the brain "
                                f"{contrast[session_id]:.2f} > {DW_B0_RATIO_FAIL} (b = 1000 gives ~0.3-0.6); "
                                "unusable data, leave the session out (a rerun cannot fix it)")
        if report_status != "clear":
            flags.append(f"native QSIPrep report: {report_status}")
        if bids is not None and t1_used is not None:
            session = re.search(r"(?:^|_)ses-([A-Za-z0-9]+)(?:_|$)", stem)
            anat = bids / subject.name
            if session:
                anat /= f"ses-{session.group(1)}"
            raw_t1 = len(list((anat / "anat").glob("*_T1w.nii*")))
            if raw_t1 != t1_used:
                flags.append(f"QSIPrep used {t1_used} T1w image(s); BIDS has {raw_t1}")
        sdc_sources, sdc_problems = sdc_evidence(bids, stem) if bids is not None else ([], [])
        flags.extend(sdc_problems)
        syn = subject.name in syn_sdc or (session_id is not None and f"{subject.name}_{session_id}" in syn_sdc)
        planned_none = subject.name in no_sdc or (session_id is not None and f"{subject.name}_{session_id}" in no_sdc)
        if sdc_report:
            corrected = sdc_report.lower() not in ("none", "")
            if planned_none:
                if corrected:
                    fail.append(f"FAIL: distortion correction '{sdc_report}' although the SDC plan runs this session "
                                "without SDC (sdc_plan.tsv: one subject / site processed one way)")
            elif syn and not corrected:
                fail.append("FAIL: SyN distortion correction was requested ([dwi].syn_sdc_sessions, --force-syn) "
                            "but the QSIPrep report says none")
            elif sdc_sources and not corrected:
                flags.append("raw DWI has SDC sources but QSIPrep reported no correction")
            elif corrected and not sdc_sources and not syn:
                flags.append("QSIPrep reported SDC without a matched raw-data source")
            elif corrected and syn:
                flags.append(f"CHECK: distortion correction '{sdc_report}' (field-map-less SyN): look at the "
                             "frontal and temporal edges in the figure")
        if values.get("max_fd", 0) > 3:
            flags.append("maximum FD above 3 mm")
        if values.get("mean_fd", 0) > .5:
            flags.append("mean FD above 0.5 mm")
        if values.get("t1_dice_distance", 0) > .2:
            flags.append("DWI/T1 registration needs review: Dice distance above 0.2")
        elif values.get("t1_dice_distance", 0) > .1:
            flags.append("DWI/T1 mask Dice distance above 0.1")
        if values.get("t1_num_bad_slices", 0) > 0:
            flags.append("signal dropout slices after correction")
        if values.get("raw_num_bad_slices", 0) > 5:
            flags.append("more than five raw dropout slices")
        figure = out / f"{stem}_dwi_mask.svg"
        t1_masks = sorted((subject / visit.group(1) / "anat").glob("*_space-ACPC_desc-brain_mask.nii.gz")) \
            if visit else []
        t1_masks = t1_masks or sorted((subject / "anat").glob("*_space-ACPC_desc-brain_mask.nii.gz"))
        t1_mask = t1_masks[0] if len(t1_masks) == 1 else None
        image_figure(reference, mask, figure, t1_mask)
        flags = fail + flags
        sessions.append({"session": stem, "metrics": values, "review_flags": flags,
                         "severity": "FAIL" if fail else "CHECK" if flags else "PASS",
                         "figure": str(figure), "image_qc": str(path),
                         "sdc_sources": sdc_sources,
                         "sdc_expected": ("none (SDC plan: no SDC by decision; raw sources " +
                                          ("; ".join(sdc_sources) or "none") + ")") if planned_none else
                         "; ".join(sdc_sources) or ("SyN (field-map-less, listed)" if syn else "none"),
                         **({"sdc_plan": "nosdc"} if planned_none else {}),
                         "report_status": report_status,
                         "t1w_used": t1_used, "sdc_report": sdc_report,
                         "outline": "T1 brain mask" if t1_mask else "DWI brain mask"})
    report_status, t1_used, sdc_report = subject_report if subject_report[0] != "missing" else \
        (sessions[0]["report_status"], sessions[0]["t1w_used"], sessions[0]["sdc_report"])
    manifest = {"subject": subject.name, "report_status": report_status,
                "t1w_used": t1_used, "sdc_report": sdc_report, "sessions": sessions}
    (out / f"{subject.name}_auto_qc.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--derivatives", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bids", type=Path)
    parser.add_argument("--syn-sdc", default="",
                        help="comma-separated sub-X / sub-X_ses-Y labels run with field-map-less SyN (--force-syn)")
    parser.add_argument("--no-sdc", default="",
                        help="comma-separated sub-X / sub-X_ses-Y labels the per-site SDC plan runs without SDC")
    args = parser.parse_args()
    run_qc(args.derivatives / args.subject, args.out, args.bids,
           {label for label in args.syn_sdc.split(",") if label},
           {label for label in args.no_sdc.split(",") if label})


if __name__ == "__main__":
    main()
