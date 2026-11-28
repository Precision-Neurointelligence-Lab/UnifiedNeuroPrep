#!/usr/bin/env python3
"""Dataset-neutral fMRIPrep BOLD motion, coverage and temporal-SNR QC."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re

import nibabel as nib
from nibabel.processing import resample_from_to
import numpy as np
from scipy import ndimage


def confound_metrics(path: Path, volumes: int) -> tuple[dict, list[float], list[float]]:
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        rows = list(reader)
        columns = reader.fieldnames or []
    if len(rows) != volumes:
        raise ValueError(f"confounds rows {len(rows)} differ from BOLD volumes {volumes}: {path}")
    if "framewise_displacement" not in columns:
        raise ValueError(f"missing framewise_displacement: {path}")
    nonsteady = [name for name in columns if name.startswith("non_steady_state_outlier")]
    def numeric(key: str) -> list[float]:
        values = []
        for row in rows:
            try:
                value = float(row.get(key, ""))
            except (TypeError, ValueError):
                value = float("nan")
            values.append(value)
        return values
    fd, dvars = numeric("framewise_displacement"), numeric("dvars")
    start = len(nonsteady)
    usable = np.asarray(fd[start:], dtype=float)
    usable = usable[np.isfinite(usable)]
    metrics = {"n_volumes": volumes, "nonsteady_volumes": start,
               "frames_with_fd": int(len(usable)),
               "mean_fd_mm": round(float(usable.mean()), 5) if len(usable) else None,
               "max_fd_mm": round(float(usable.max()), 5) if len(usable) else None,
               "frames_above_0_5_mm": int((usable > .5).sum()),
               "percent_above_0_5_mm": round(float((usable > .5).mean() * 100), 2) if len(usable) else None}
    valid_dvars = np.asarray(dvars[start:], dtype=float)
    valid_dvars = valid_dvars[np.isfinite(valid_dvars)]
    metrics["dvars_spikes_over_1_5x_median"] = int((valid_dvars > 1.5 * np.median(valid_dvars)).sum()) \
        if len(valid_dvars) else None
    return metrics, fd, dvars


def signal_metrics(bold_file: Path, mask_file: Path, start: int,
                   t1_mask_file: Path | None = None) -> dict:
    bold = nib.load(bold_file)
    if len(bold.shape) != 4 or bold.shape[3] < start + 4:
        raise ValueError(f"BOLD needs at least four steady-state volumes: {bold_file}")
    mask_img = nib.load(mask_file)
    if mask_img.shape != bold.shape[:3] or not np.allclose(mask_img.affine, bold.affine, atol=1e-3):
        raise ValueError(f"BOLD mask differs from BOLD grid: {mask_file}")
    mask = np.asarray(mask_img.dataobj) > 0
    if not mask.any():
        raise ValueError(f"empty BOLD brain mask: {mask_file}")
    data = bold.get_fdata(dtype=np.float32)[..., start:]
    if not np.isfinite(data[mask]).all():
        raise ValueError(f"nonfinite BOLD signal inside brain mask: {bold_file}")
    mean = data[mask].mean(axis=1)
    deviation = data[mask].std(axis=1)
    valid = deviation > 0
    result = {"brain_mask_voxels": int(mask.sum()),
              "tsnr_median": round(float(np.median(mean[valid] / deviation[valid])), 3) if valid.any() else None,
              "zero_variance_brain_voxels": int((~valid).sum())}
    if t1_mask_file is not None:
        anatomical = resample_from_to(nib.load(t1_mask_file), mask_img, order=0)
        t1_mask = np.asarray(anatomical.dataobj) > .5
        denominator = int(mask.sum() + t1_mask.sum())
        overlap = int((mask & t1_mask).sum())
        result["bold_t1_mask_dice"] = round(float(2 * overlap / denominator), 4) \
            if denominator else None
        result["bold_t1_brain_coverage"] = round(float(overlap / t1_mask.sum()), 4) \
            if t1_mask.any() else None
        result["bold_t1_mask_size_ratio"] = round(float(mask.sum() / t1_mask.sum()), 4) \
            if t1_mask.any() else None
        result["oversized_bold_mask"] = bool(result["bold_t1_mask_dice"] is not None and
                                             result["bold_t1_mask_dice"] < .7 and
                                             result["bold_t1_brain_coverage"] >= .97 and
                                             result["bold_t1_mask_size_ratio"] > 1.15)
    return result


def anatomical_intensity_metrics(t1_file: Path, mask_file: Path) -> dict:
    """Expose intensity outliers that can reveal failed T1w bias correction."""
    image = nib.load(t1_file)
    mask = nib.load(mask_file)
    if image.shape != mask.shape or not np.allclose(image.affine, mask.affine, atol=1e-3):
        return {}
    values = np.asarray(image.dataobj, dtype=np.float32)[np.asarray(mask.dataobj) > 0]
    values = values[np.isfinite(values)]
    if not len(values):
        return {}
    high = float(np.percentile(values, 99.9))
    if high <= 0:
        return {}
    return {"t1_median_over_p999": round(float(np.median(values) / high), 4),
            "t1_dark_fraction": round(float((values < .2 * high).mean()), 4)}


def bold_t1_edge_correlation(boldref_file: Path, t1_file: Path, mask_file: Path) -> float | None:
    """Compare BOLD reference and T1w edges in the same space and image grid."""
    reference = nib.load(boldref_file)
    t1 = resample_from_to(nib.load(t1_file), reference, order=1)
    mask = resample_from_to(nib.load(mask_file), reference, order=0)
    inside = np.asarray(mask.dataobj) > .5
    eroded = ndimage.binary_erosion(inside, iterations=2)
    inside = eroded if eroded.sum() >= 16 else inside
    if inside.sum() < 16:
        return None
    def edges(image):
        smoothed = ndimage.gaussian_filter(np.asarray(image.dataobj, dtype=np.float32), 1.0)
        return np.sqrt(sum(ndimage.sobel(smoothed, axis=axis) ** 2 for axis in range(3)))
    a, b = edges(reference)[inside], edges(t1)[inside]
    valid = np.isfinite(a) & np.isfinite(b)
    if valid.sum() < 16 or np.std(a[valid]) == 0 or np.std(b[valid]) == 0:
        return None
    return round(float(np.corrcoef(a[valid], b[valid])[0, 1]), 4)


def motion_svg(fd: list[float], dvars: list[float], destination: Path) -> None:
    width, height = 960, 270
    def trace(values: list[float], color: str, scale: float) -> str:
        points = []
        for index, value in enumerate(values):
            if np.isfinite(value):
                x = 35 + index / max(1, len(values) - 1) * (width - 55)
                y = 220 - min(max(value / scale, 0), 1) * 175
                points.append(f"{x:.1f},{y:.1f}")
        return f'<polyline points="{" ".join(points)}" fill="none" stroke="{color}" stroke-width="1.5"/>'
    finite_dvars = [v for v in dvars if np.isfinite(v)]
    dvars_scale = max(float(np.percentile(finite_dvars, 95)) * 1.5, 1) if finite_dvars else 1
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}">'
           '<rect width="100%" height="100%" fill="#0f172a"/>'
           '<text x="35" y="26" fill="white" font-size="16">Motion and DVARS</text>'
           '<line x1="35" y1="220" x2="940" y2="220" stroke="#94a3b8"/>'
           '<line x1="35" y1="132.5" x2="940" y2="132.5" stroke="#f87171" stroke-dasharray="5 4"/>'
           + trace(fd, "#38bdf8", 1.0) + trace(dvars, "#fbbf24", dvars_scale) +
           '<text x="35" y="254" fill="#38bdf8" font-size="12">FD (mm; dashed line 0.5)</text>'
           '<text x="270" y="254" fill="#fbbf24" font-size="12">DVARS (scaled)</text></svg>')
    destination.write_text(svg, encoding="utf-8")


def report_path(subject: Path, session: str = "") -> Path:
    """Native report of a subject run, or of one visit run (<tag>.html, or the split <tag>_func.html)."""
    if not session:
        return subject.parent / f"{subject.name}.html"
    tag = f"{subject.name}_{session}"
    candidates = [subject.parent / f"{tag}.html", subject.parent / f"{tag}_func.html"]
    return next((path for path in candidates if path.is_file()), candidates[0])


def native_report(subject: Path, session: str = "") -> str:
    """Use the native fMRIPrep report without treating a missing report as success."""
    report = report_path(subject, session)
    if not report.is_file():
        return "missing"
    content = report.read_text(encoding="utf-8", errors="replace")
    marker = content.find('id="errors"')
    if marker < 0:
        return "unconfirmed"
    return "clear" if "No errors to report" in content[marker:marker + 3000] else "errors listed"


SDC_SUMMARY = re.compile(r"Susceptibility distortion correction:\s*(.{0,60}?)\s*Registration:")
# Long entity names (report section ids) -> the short names of BIDS file names; entities that do not identify a run.
ENTITY_SHORT = {"subject": "sub", "session": "ses", "acquisition": "acq", "reconstruction": "rec",
                "direction": "dir", "ceagent": "ce"}
NOT_RUN_ENTITIES = {"sub", "desc", "datatype", "suffix", "extension", "space"}


def run_entities(name: str) -> dict[str, str]:
    """Entities that identify one BOLD run in a file name or report figure id (run-01 == run-1)."""
    result = {}
    for token in name.split("_"):
        key, dash, value = token.partition("-")
        key = ENTITY_SHORT.get(key, key)
        if dash and value and key not in NOT_RUN_ENTITIES:
            result[key] = str(int(value)) if value.isdigit() else value
    return result


def _same_run(a: dict[str, str], b: dict[str, str]) -> bool:
    # imported outputs may keep figure names without the session
    others = {key for key in (*a, *b) if key != "ses"}
    return all(a.get(key) == b.get(key) for key in others) and (
        "ses" not in a or "ses" not in b or a["ses"] == b["ses"])


def sdc_methods(subject: Path, session: str = "") -> list[tuple[dict[str, str], str]]:
    """(run entities, field-map method) from fMRIPrep's per-run summaries ("Susceptibility distortion correction:
    PEB/PEPOLAR (...)", "FMB (fieldmap-based) - phase-difference map", ...). The automatic QC judges each run's SDC
    edge score against the runs with the same method, because the score level differs by method."""
    visit = session.removeprefix("ses-")
    result = []
    for path in sorted((subject / "figures").glob("*_desc-summary_bold.html")):
        entities = run_entities(path.name.removesuffix("_desc-summary_bold.html"))
        if visit and entities.get("ses", visit) != visit:
            continue
        try:
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", path.read_text(encoding="utf-8", errors="replace")))
        except OSError:
            continue
        match = SDC_SUMMARY.search(text)
        if match and match.group(1).strip():
            result.append((entities, match.group(1).strip()))
    return result


def figure_sdc_method(figure_id: str, methods: list[tuple[dict[str, str], str]]) -> str:
    """Field-map method of the run of one SDC figure; the visit's only method when the run is not matched; "" else."""
    entities = run_entities(figure_id)
    found = {method for run, method in methods if _same_run(run, entities)}
    if len(found) == 1:
        return found.pop()
    distinct = {method for _, method in methods}
    return distinct.pop() if len(distinct) == 1 else ""


def sdc_figures(subject: Path, destination: Path, session: str = "") -> list[dict]:
    """Index native fMRIPrep SDC figures and create aligned-edge review views."""
    report = report_path(subject, session)
    if not report.is_file():
        return []
    if "desc-fmapCoreg" not in report.read_text(encoding="utf-8", errors="replace"):
        return []
    try:
        from sdc_check import edge_score, html_figures, review_png
    except ImportError as exc:
        return [{"figure_id": "SDC coregistration", "error": f"image QC dependency unavailable: {exc}"}]
    try:
        native_figures = list(html_figures(report))
    except (OSError, ValueError) as exc:
        return [{"figure_id": "SDC coregistration", "error": f"native report figure unreadable: {exc}"}]
    methods = sdc_methods(subject, session)
    results = []
    for index, (figure_id, svg) in enumerate(native_figures):
        item = {"figure_id": figure_id}
        method = figure_sdc_method(figure_id, methods)
        if method:
            item["sdc_method"] = method
        try:
            score, panels = edge_score(svg)
            item["edge_score"] = round(score, 4) if np.isfinite(score) else None
            item["panels"] = panels
            if panels:
                label = re.sub(r"[^A-Za-z0-9_-]", "_", figure_id)[-110:]
                image = destination / f"sdc_{index:03d}_{label}.png"
                if review_png(svg, image):
                    item["review_figure"] = str(image)
            else:
                item["error"] = "no usable SDC coregistration panels"
        except (OSError, ValueError, TypeError) as exc:
            item["error"] = str(exc)
        results.append(item)
    return results


def raw_run(bids: Path | None, stem: str) -> Path | None:
    if bids is None:
        return None
    subject = stem.split("_", 1)[0]
    folder = bids / subject
    session = re.search(r"(?:^|_)ses-([A-Za-z0-9]+)(?:_|$)", stem)
    if session:
        folder /= f"ses-{session.group(1)}"
    folder /= "func"
    matches = []
    for path in sorted(folder.glob("*_bold.nii*")):
        name = path.name.removesuffix(".nii.gz").removesuffix(".nii").removesuffix("_bold")
        if re.sub(r"_echo-[A-Za-z0-9]+", "", name) == stem:
            matches.append(path)
    return matches[0] if matches else None


def inherited_json(bids: Path, raw: Path) -> dict:
    """Read BIDS metadata from general to specific, including a run sidecar."""
    subject = raw.name.split("_", 1)[0]
    folders = [bids, bids / subject]
    if raw.parent.parent.name.startswith("ses-"):
        folders.append(raw.parent.parent)
    folders.append(raw.parent)
    metadata: dict = {}
    for folder in folders:
        for sidecar in sorted(folder.glob("*_bold.json"), key=lambda item: len(item.name)):
            prefix = sidecar.name.removesuffix("_bold.json")
            if all(token in raw.name for token in prefix.split("_") if token):
                metadata.update(json.loads(sidecar.read_text(encoding="utf-8")))
    return metadata


def sdc_sources(bids: Path, raw: Path, metadata: dict) -> tuple[list[str], list[str]]:
    """Identify BIDS field maps linked to one BOLD run and broken targets."""
    visit = raw.parent.parent
    subject = raw.relative_to(bids).parts[0]
    relative = raw.relative_to(bids / subject).as_posix()
    identifiers = metadata.get("B0FieldSource") or []
    identifiers = [identifiers] if isinstance(identifiers, str) else identifiers
    linked, problems = [], []
    fieldmaps = sorted(set((bids / subject / "fmap").glob("*.json")) |
                       set((visit / "fmap").glob("*.json")))
    for fmap in fieldmaps:
        info = json.loads(fmap.read_text(encoding="utf-8"))
        targets = info.get("IntendedFor") or []
        targets = [targets] if isinstance(targets, str) else targets
        for target in targets:
            name = target.split("::", 1)[-1].removeprefix("bids:").lstrip("/")
            if name in (relative, subject + "/" + relative):
                linked.append(fmap.name)
            elif "/func/" in "/" + name and not (
                    (bids / subject / name).is_file() or (bids / name).is_file()):
                problems.append(f"field-map target is missing: {fmap.name} -> {target}")
        fmap_ids = info.get("B0FieldIdentifier") or []
        fmap_ids = [fmap_ids] if isinstance(fmap_ids, str) else fmap_ids
        if set(identifiers) & set(fmap_ids):
            linked.append(fmap.name + " (B0FieldIdentifier)")
    return sorted(set(linked)), problems


def run_qc(subject: Path, task: str, destination: Path, bids: Path | None = None, session: str = "",
           no_sdc: bool = False) -> dict:
    """no_sdc: the per-site SDC plan runs this visit without SDC (--ignore fieldmaps): its runs get sdc_plan "nosdc"
    and no "linked field maps but no SDC" flag; SDC found anyway is flagged."""
    root = subject / session if session else subject
    confounds = sorted(root.rglob(f"*_task-{task}_*desc-confounds_timeseries.tsv"))
    if not confounds:
        raise ValueError(f"no fMRIPrep confounds for task {task} in {root}")
    destination.mkdir(parents=True, exist_ok=True)
    results = []
    report_status = native_report(subject, session)
    for confound in confounds:
        stem = confound.name.removesuffix("_desc-confounds_timeseries.tsv")
        candidates = sorted(confound.parent.glob(stem + "_space-MNI152NLin6Asym*desc-preproc_bold.nii.gz"))
        if not candidates:
            candidates = sorted(confound.parent.glob(stem + "_*desc-preproc_bold.nii.gz"))
        bold_candidates = [p for p in candidates if "_space-" in p.name]
        if len(bold_candidates) != 1:
            raise ValueError(f"expected one standard-space preprocessed BOLD for {stem}, found {len(bold_candidates)}")
        bold_file = bold_candidates[0]
        mask_file = Path(str(bold_file).replace("_desc-preproc_bold.nii.gz", "_desc-brain_mask.nii.gz"))
        if not mask_file.is_file():
            raise ValueError(f"missing BOLD brain mask: {mask_file}")
        anat_folder = confound.parent.parent / "anat"
        space = bold_file.name.split("_space-", 1)[1].split("_", 1)[0]
        t1_candidates = sorted(anat_folder.glob(f"*_space-{space}*desc-brain_mask.nii.gz"))
        t1_mask = t1_candidates[0] if len(t1_candidates) == 1 else None
        volume_count = nib.load(bold_file).shape[3]
        metrics, fd, dvars = confound_metrics(confound, volume_count)
        metrics.update(signal_metrics(bold_file, mask_file, metrics["nonsteady_volumes"], t1_mask))
        t1_images = sorted(anat_folder.glob(f"*_space-{space}*desc-preproc_T1w.nii.gz"))
        boldref = bold_file.with_name(bold_file.name.split("_desc-preproc_bold", 1)[0] + "_boldref.nii.gz")
        if len(t1_images) == 1 and t1_mask is not None and boldref.is_file():
            metrics["bold_t1_edge_correlation"] = bold_t1_edge_correlation(boldref, t1_images[0], t1_mask)
        native_t1 = [p for p in anat_folder.glob("*_desc-preproc_T1w.nii.gz") if "_space-" not in p.name]
        if len(native_t1) == 1:
            native_mask = native_t1[0].with_name(native_t1[0].name.replace("_desc-preproc_T1w", "_desc-brain_mask"))
            if native_mask.is_file():
                metrics.update(anatomical_intensity_metrics(native_t1[0], native_mask))
        raw = raw_run(bids, stem)
        flags = []
        if raw is not None:
            source = nib.load(raw)
            raw_volumes = source.shape[3] if len(source.shape) == 4 else 1
            metrics["raw_volumes"] = raw_volumes
            if raw_volumes != volume_count:
                flags.append("raw and preprocessed BOLD volume counts differ")
            metadata = inherited_json(bids, raw)
            sidecar = Path(str(bold_file).removesuffix(".nii.gz") + ".json")
            output_metadata = json.loads(sidecar.read_text(encoding="utf-8")) if sidecar.is_file() else {}
            linked, link_problems = sdc_sources(bids, raw, metadata)
            sources = output_metadata.get("Sources") or []
            sources = [sources] if isinstance(sources, str) else sources
            applied = any(re.search(r"_from-boldref_to-(?!T1w(?:_|$))[A-Za-z0-9]+", str(item))
                          for item in sources)
            if not applied:
                session_derivatives = confound.parent.parent
                applied = any(session_derivatives.rglob("*fmapid-*_desc-preproc_fieldmap.nii.gz"))
            metrics.update(sdc_sources=linked, sdc_applied=applied)
            flags.extend(link_problems)
            if no_sdc:
                metrics["sdc_plan"] = "nosdc"  # no SDC by decision (sdc_plan.tsv), not a failure
                if applied:
                    flags.append("SDC found in fMRIPrep outputs although the SDC plan runs this visit without SDC")
            elif linked and not applied:
                flags.append("raw BOLD has linked field maps but no SDC was found in fMRIPrep outputs")
            elif applied and not linked:
                flags.append("fMRIPrep reports SDC without a matched raw BIDS field-map source")
            raw_tr = metadata.get("RepetitionTime")
            output_tr = output_metadata.get("RepetitionTime")
            header_zooms = nib.load(bold_file).header.get_zooms()
            header_tr = float(header_zooms[3]) if len(header_zooms) > 3 else None
            if output_tr is None:
                output_tr = header_tr
            metrics.update(raw_bold=str(raw), raw_tr=raw_tr, output_tr=output_tr,
                           output_header_tr=header_tr)
            if (output_metadata.get("RepetitionTime") is not None and header_tr is not None and
                    abs(float(output_metadata["RepetitionTime"]) - header_tr) > 1e-3):
                flags.append("preprocessed BOLD sidecar TR differs from image header")
            if raw_tr is not None and output_tr is not None and abs(float(raw_tr) - float(output_tr)) > 1e-3:
                flags.append("raw and preprocessed BOLD TR differ")
            if "SliceTimingCorrected" in output_metadata and bool(output_metadata["SliceTimingCorrected"]) != bool(metadata.get("SliceTiming")):
                flags.append("slice timing correction differs from BIDS metadata")
        elif bids is not None:
            flags.append("raw BOLD run was not matched for QC")
        if report_status != "clear":
            flags.append(f"native fMRIPrep report: {report_status}")
        if metrics["mean_fd_mm"] is not None and metrics["mean_fd_mm"] > .5:
            flags.append("mean FD above 0.5 mm")
        if metrics["percent_above_0_5_mm"] is not None and metrics["percent_above_0_5_mm"] > 20:
            flags.append("over 20% of frames above FD 0.5 mm")
        if (metrics.get("bold_t1_mask_dice") is not None and metrics["bold_t1_mask_dice"] < .7
                and not metrics.get("oversized_bold_mask")):
            flags.append("BOLD/T1 mask Dice below 0.7")
        if metrics["tsnr_median"] is None:
            flags.append("no finite tSNR estimate")
        metrics["review_flags"] = flags
        metrics.update({"run": stem, "bold": str(bold_file), "mask": str(mask_file),
                        "confounds": str(confound)})
        plot = destination / f"{stem}_motion.svg"
        motion_svg(fd, dvars, plot)
        metrics["motion_figure"] = str(plot)
        results.append(metrics)
    name = f"{subject.name}_{session}" if session else subject.name
    figures = sdc_figures(subject, destination, session)
    for figure in figures:
        # the run of each SDC figure (qc.py combines its edge-score judgement with sdc_applied into sdc_ok)
        matched = [run["run"] for run in results if _same_run(run_entities(run["run"]),
                                                              run_entities(figure.get("figure_id", "")))]
        if len(matched) == 1:
            figure["run"] = matched[0]
    manifest = {"subject": subject.name, "session": session, "task": task, "report_status": report_status,
                "report": str(report_path(subject, session)),
                "runs": results, "sdc_figures": figures}
    (destination / f"{name}_task-{task}_auto_qc.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--derivatives", type=Path, required=True)
    parser.add_argument("--subject", required=True)
    parser.add_argument("--task", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--bids", type=Path)
    parser.add_argument("--session", default="", help="only this visit (one fMRIPrep visit run)")
    parser.add_argument("--no-sdc", action="store_true", help="the per-site SDC plan runs this visit without SDC")
    args = parser.parse_args()
    run_qc(args.derivatives / args.subject, args.task, args.out, args.bids, args.session, args.no_sdc)


if __name__ == "__main__":
    main()
