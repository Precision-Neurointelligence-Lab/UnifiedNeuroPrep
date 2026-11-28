"""Collect local processing evidence for researcher or coding-agent review."""
from __future__ import annotations

import csv
from collections import Counter
import json
import math
from pathlib import Path
import statistics

from .eeg_output import recording_sources
from .project import Project
from .reviews import read_reviews


def _fmri_motion(root: Path, skip: tuple[str, ...] = ()) -> list[dict]:
    """Summarize framewise displacement from native fMRIPrep confounds (skip: name prefixes of runs the duplicate
    check left out, which no table may count)."""
    summaries = []
    for path in sorted((root / "derivatives").rglob("*desc-confounds_timeseries.tsv")):
        if skip and path.name.startswith(skip):
            continue
        with path.open(newline="", encoding="utf-8") as stream:
            reader = csv.DictReader(stream, delimiter="\t")
            if not reader.fieldnames or "framewise_displacement" not in reader.fieldnames:
                summaries.append({"file": str(path), "error": "framewise_displacement column missing"})
                continue
            values = []
            for row in reader:
                try:
                    value = float(row["framewise_displacement"])
                    if math.isfinite(value):
                        values.append(value)
                except (TypeError, ValueError):
                    pass
        summaries.append({"file": str(path), "frames_with_fd": len(values),
                          "mean_fd_mm": round(sum(values) / len(values), 5) if values else None,
                          "frames_above_0_5_mm": sum(value > .5 for value in values)})
    return summaries


def _dwi_native_metrics(root: Path) -> list[dict]:
    """Expose QSIPrep image QC measures without applying cohort thresholds."""
    result = []
    keys = ("mean_fd", "max_fd", "t1_dice_distance", "raw_num_bad_slices",
            "t1_num_bad_slices", "raw_neighbor_corr", "t1_neighbor_corr",
            "CNR0_median", "CNR1_median", "raw_num_directions", "raw_max_b")
    for path in sorted((root / "derivatives").rglob("*desc-image_qc.tsv")):
        with path.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream, delimiter="\t"))
        metrics = {key: rows[0].get(key) for key in keys if rows and rows[0].get(key) not in (None, "")}
        result.append({"file": str(path), "metrics": metrics})
    return result


# SDC edge scores are judged against the runs with the same field-map method when there are at least this many of
# them, else against every run of the study. The score level depends on the method (study medians: PEPOLAR about
# 0.5-0.8, GRE phase-difference / B0 map about 0.3-0.4), so against a study-wide median a site with another method
# looked like one large outlier.
SDC_MIN_METHOD_RUNS = 50


def _edge_score(figure: dict) -> float | None:
    value = figure.get("edge_score")
    return float(value) if isinstance(value, (int, float)) and math.isfinite(value) else None


def _sdc_alignment_reviews(manifests: list[dict]) -> list[dict]:
    """Flag SDC edge-score outliers relative to a reference of this study's native figures.

    Reference of a run = the runs with the same field-map method (``sdc_method``, fMRIPrep's per-run summary, e.g.
    PEPOLAR vs GRE phase-difference) when there are at least SDC_MIN_METHOD_RUNS of them and the study also has other
    methods; otherwise (method unknown, small method groups, one method) every run of the study. Outlier = robust z AND
    ratio to the reference median; references with fewer than 20 runs: below 0.6 x the reference median."""
    figures = [{"subject": item.get("subject", "") + ("_" + item["session"] if item.get("session") else ""),
                **figure}
               for item in manifests for figure in item.get("sdc_figures", [])]
    scored = [figure for figure in figures if _edge_score(figure) is not None]
    if not scored:
        return [{**figure, "severity": "CHECK", "reason": figure["error"]}
                for figure in figures if figure.get("error")]

    def method(figure: dict) -> str:
        return str(figure.get("sdc_method") or "").strip()

    def reference(values: list[float], label: str) -> tuple[list[float], str, float, float]:
        median = statistics.median(values)
        return values, label, median, statistics.median(abs(value - median) for value in values) or 1e-12

    study = reference([_edge_score(figure) for figure in scored], "this study")
    references = {}
    for name, count in Counter(method(figure) for figure in scored).items():
        if name and SDC_MIN_METHOD_RUNS <= count < len(scored):
            references[name] = reference([_edge_score(figure) for figure in scored if method(figure) == name],
                                         f"the runs with the same field-map method ({name.split(' (')[0]}, "
                                         f"{count} runs)")
    result = []
    for figure in figures:
        value = _edge_score(figure)
        if value is None:
            if figure.get("error"):
                result.append({**figure, "severity": "CHECK", "reason": figure["error"]})
            continue
        values, label, median, spread = references.get(method(figure), study)
        ratio = value / median if median > 0 else 1.0
        z = .6745 * (value - median) / spread
        severity = None
        if len(values) >= 20:
            severe = (z < -6 and ratio < .65) or (z < -3 and ratio < .55)
            if severe:
                severity = "FAIL" if median >= .2 else "CHECK"
            elif z < -4 and ratio < .75:
                severity = "CHECK"
        elif len(values) > 1 and value < .6 * median:
            severity = "CHECK"
        if severity:
            result.append({**figure, "severity": severity, "reference": label, "reference_runs": len(values),
                           "reference_median": round(median, 4), "robust_z": round(z, 2),
                           "reason": f"SDC coregistration edge score is low relative to {label}"
                                     f" (median {median:.2f})"})
    return result


# sdc_ok per BOLD run (source pipeline rule of 2026-12-27): it combines whether SDC was applied with the SDC
# coregistration judgement above, so a field map applied in the wrong place no longer reads as a good correction.
SDC_OK_RULE = ("sdc_ok rule of 2026-12-27: False = no distortion correction although field maps are linked to the "
               "run, or SDC applied and the SDC coregistration edge-score rule gives FAIL; True = SDC applied without "
               "such a FAIL (a CHECK leaves True: the picture decides); empty = no linked field map and no SDC, or "
               "no SDC by decision (the per-site SDC plan, sdc_plan nosdc)")
SDC_LEAD = "Distortion correction (SDC):"
# pre-flight codes that mean "the visit has a BOLD field map, but fMRIPrep cannot or does not use it"
BOLD_FIELDMAP_CODES = frozenset({"fmap_not_linked", "fmap_same_pe_as_bold", "fmap_cross_session",
                                 "fmap_intendedfor_ignored"})


def _manifest_tag(manifest: dict) -> str:
    return str(manifest.get("subject", "")) + ("_" + manifest["session"] if manifest.get("session") else "")


def _apply_sdc_ok(manifests: list[dict], alignment: list[dict]) -> None:
    """Set sdc_ok and sdc_registration (FAIL / CHECK / "") on every run of the automatic-QC manifests (SDC_OK_RULE).

    An SDC figure names its run ("run", written by the automatic QC); a figure without one belongs to the run of a
    visit with a single run. Runs without a matched raw BOLD (no sdc_applied) get sdc_ok None."""
    runs_of = {_manifest_tag(item): [run.get("run", "") for run in item.get("runs", [])] for item in manifests}
    severity: dict[tuple[str, str], str] = {}
    for item in alignment:
        runs = runs_of.get(item.get("subject", ""), [])
        run = item.get("run") or (runs[0] if len(runs) == 1 else "")
        key = (item.get("subject", ""), run)
        if run and severity.get(key) != "FAIL":
            severity[key] = item.get("severity", "")
    for item in manifests:
        tag = _manifest_tag(item)
        for run in item.get("runs", []):
            if "sdc_applied" not in run:
                run["sdc_ok"] = None
                continue
            judged = severity.get((tag, run.get("run", "")), "")
            run["sdc_registration"] = judged
            if run["sdc_applied"]:
                run["sdc_ok"] = judged != "FAIL"
            elif run.get("sdc_plan") == "nosdc":
                run["sdc_ok"] = None  # no SDC by decision (per-site SDC plan): not a failure
            else:
                run["sdc_ok"] = False if run.get("sdc_sources") else None


def _sdc_coverage(manifests: list[dict], preflight: list[dict], excluded: set[str]) -> dict:
    """How many visits have no SDC in any run, and why (one paragraph for METHODS.md and qc_summary.json).

    Per visit (visits a researcher excluded are not counted): no SDC in any run, for one of these reasons, first
    match: without SDC by decision (the per-site SDC plan ran the visit with --ignore fieldmaps: sdc_plan nosdc on
    its runs); a BOLD field map that was unusable or not used (a run with a linked field map, or a pre-flight field-map
    finding of BOLD_FIELDMAP_CODES for the visit); no recorded reason (no run matched to its raw BOLD); else no BOLD
    field map in the source data (none, or field maps for another modality only). Visits with SDC in some runs only
    are counted too."""
    flagged = {(row.get("participant_id", ""), row.get("session_id", "")) for row in preflight
               if row.get("code") in BOLD_FIELDMAP_CODES}
    counts = {"sessions": 0, "no_sdc": 0, "no_fieldmap": 0, "unusable": 0, "decided": 0, "unknown": 0,
              "partial": 0}
    for item in manifests:
        tag, subject, session = _manifest_tag(item), str(item.get("subject", "")), str(item.get("session") or "")
        runs = item.get("runs", [])
        if not runs or tag in excluded or subject in excluded:
            continue
        counts["sessions"] += 1
        applied = sum(bool(run.get("sdc_applied")) for run in runs)
        if applied:
            counts["partial"] += applied < len(runs)
            continue
        counts["no_sdc"] += 1
        if any(run.get("sdc_plan") == "nosdc" for run in runs):
            counts["decided"] += 1
        elif any(run.get("sdc_sources") for run in runs) or (subject, session) in flagged:
            counts["unusable"] += 1
        elif not any("sdc_applied" in run for run in runs):
            counts["unknown"] += 1
        else:
            counts["no_fieldmap"] += 1
    total, part = counts["sessions"], counts["partial"]
    if not total:
        return {**counts, "text": ""}
    if not counts["no_sdc"]:
        text = (f"{SDC_LEAD} all {total} sessions have SDC"
                + (f"; {part} of them in some runs only." if part else " in all their runs."))
    else:
        why = [f"{counts['no_fieldmap']} without a BOLD field map in the source data" if counts["no_fieldmap"] else "",
               f"{counts['unusable']} with a BOLD field map that was unusable or not used" if counts["unusable"]
               else "",
               f"{counts['decided']} without SDC by decision (every visit of a subject, or of a site, processed the "
               "same way; sdc_plan.tsv)" if counts["decided"] else "",
               f"{counts['unknown']} with no recorded reason" if counts["unknown"] else ""]
        some = f"{part} session" + ("s have" if part != 1 else " has")
        text = (f"{SDC_LEAD} {counts['no_sdc']} of {total} sessions have no SDC in any run ("
                + "; ".join(item for item in why if item) + ")" + (f"; {some} SDC in some runs only" if part else "")
                + ".")
    text += (" Per run: sdc_applied, sdc_sources and sdc_ok in qc_summary.json (automatic_qc); per visit the "
             "field-map findings are in fmri/preflight.tsv.")
    return {**counts, "text": text}


def _fmri_numeric_outliers(manifests: list[dict]) -> list[dict]:
    """Rank unusually low BOLD/T1w alignment and T1w intensity for image review."""
    runs = [run for manifest in manifests for run in manifest.get("runs", [])]
    result = []
    for metric, label, limit in (("bold_t1_edge_correlation", "BOLD/T1w edge correlation", -3.0),
                                 ("t1_median_over_p999", "T1w median/upper intensity", -3.5)):
        by_id = {}
        for run in runs:
            value = run.get(metric)
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                continue
            run_id = run.get("run", "")
            identity = run_id if metric == "bold_t1_edge_correlation" else run_id.split("_task-", 1)[0]
            by_id.setdefault(identity, (value, run_id))
        if len(by_id) < 10:
            continue
        values = [item[0] for item in by_id.values()]
        median = statistics.median(values)
        if median <= 0:
            continue
        mad = statistics.median(abs(value - median) for value in values)
        for value, run_id in by_id.values():
            z = .6745 * (value - median) / mad if mad else float("-inf") if value < median else 0.0
            if z < limit and value < .8 * median:
                result.append({"run": run_id, "metric": metric, "value": value,
                               "study_median": round(median, 4), "robust_z": round(z, 2) if math.isfinite(z) else None,
                               "severity": "CHECK", "reason": f"low {label} relative to this study"})
    return result


def _wmh_group_reviews(summaries: list[dict]) -> list[dict]:
    """Apply reusable PL WMH volume and atlas coverage review triggers."""
    reviews = []
    volumes = [(item, float(item["lesion_volume_mm3"])) for item in summaries
               if isinstance(item.get("lesion_volume_mm3"), (int, float)) and
               math.isfinite(item["lesion_volume_mm3"])]
    mean = statistics.mean(value for _, value in volumes) if volumes else 0.0
    spread = statistics.stdev(value for _, value in volumes) if len(volumes) >= 3 else 0.0
    for item in summaries:
        flags = []
        if item.get("error"):
            reviews.append({"file": item["file"], "severity": "FAIL",
                            "flags": [f"WMH QC metrics unreadable: {item['error']}"]})
            continue
        if item.get("empty_mask"):
            flags.append("empty WMH mask; inspect FLAIR and the segmentation")
        if isinstance(item.get("lesion_volume_ml"), (int, float)) and item["lesion_volume_ml"] > 200:
            flags.append("WMH volume exceeds 200 ml; inspect the segmentation")
        for atlas, coverage in item.get("regional_coverage", {}).items():
            total = item.get("lesion_voxels") or 0
            uncovered = coverage.get("lesion_voxels_uncovered") or 0
            if total and uncovered / total > .05:
                flags.append(f"more than 5% of WMH is outside atlas {atlas}")
        if spread and isinstance(item.get("lesion_volume_mm3"), (int, float)):
            z = (item["lesion_volume_mm3"] - mean) / spread
            if abs(z) > 3:
                flags.append(f"WMH volume outlier within this study (z {z:+.2f})")
        if flags:
            reviews.append({"file": item["file"], "severity": "CHECK", "flags": flags})
    return reviews


def _flair_registration_outliers(records: list[dict]) -> list[str]:
    """Apply PL's within-study robust checks to available registration metrics."""
    messages = []
    for key, direction in (("t1_mni_brain_dice", -1),
                           ("t1_mni_jacobian_extreme_percent", 1)):
        values = [(item, float(item["metrics"][key])) for item in records
                  if isinstance(item.get("metrics", {}).get(key), (int, float)) and
                  math.isfinite(item["metrics"][key])]
        if len(values) < 10:
            continue
        median = statistics.median(value for _, value in values)
        mad = statistics.median(abs(value - median) for _, value in values)
        if not mad:
            continue
        for item, value in values:
            z = .67448975 * (value - median) / mad
            if direction * z > 3.5:
                messages.append(f"FLAIR {item['file']}: {key} is a study outlier (robust z {z:+.2f})")
    return messages


def _flair_regional_reviews(records: list[dict], bianca_check_percent: float | None = None) -> list[str]:
    """PL's per-session regional CHECKs: WMH outside the MNI lobar atlas, optional BIANCA-removed share."""
    messages = []
    for item in records:
        if item.get("error"):
            continue
        table = Path(item["file"]).parent.parent / "regional_stats" / "wmh_mni_lobar_stats.csv"
        if table.is_file():
            try:
                with table.open(newline="", encoding="utf-8") as stream:
                    rows = {row.get("structure"): row for row in csv.DictReader(stream)
                            if row.get("compartment") == "all"}
                total = float(rows["total"]["wmh_voxels"])
                outside = float(rows["unlabeled"]["wmh_voxels"])
                if total and 100.0 * outside / total > 5:
                    messages.append(f"FLAIR {item['file']}: {100.0 * outside / total:.1f}% of WMH outside "
                                    "the MNI lobar atlas (> 5%)")
            except (OSError, KeyError, TypeError, ValueError):
                messages.append(f"FLAIR {item['file']}: MNI lobar table unreadable: {table}")
        removed = item.get("metrics", {}).get("bianca_excluded_wmh_percent")
        if bianca_check_percent is not None and isinstance(removed, (int, float)) and \
                math.isfinite(removed) and removed > bianca_check_percent:
            messages.append(f"FLAIR {item['file']}: BIANCA mask removes {removed:.1f}% of WMH "
                            f"(> {bianca_check_percent:g}%, [flair].bianca_check_percent)")
    return messages


def _posterior_alpha(folder: Path) -> float | None:
    features = folder / "channel_power_features.csv"
    if not features.is_file():
        return None
    with features.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream))
    posterior = {"o1", "oz", "o2"}
    selected = [row for row in rows if row.get("channel", "").lower() in posterior]
    if not selected and sum(row.get("channel", "").startswith("E") for row in rows) >= 100:
        selected = [row for row in rows if row.get("channel") in {"E70", "E75", "E83"}]
    values = []
    for row in selected:
        try:
            value = float(row["alpha_power"])
            if math.isfinite(value):
                values.append(value)
        except (KeyError, TypeError, ValueError):
            pass
    return statistics.mean(values) if values else None


def _eeg_quality(folders: list[Path]) -> list[dict]:
    """Portable equivalents of PL's per-condition EEG review rules."""
    rows = []
    pairs: dict[Path, dict[str, float]] = {}
    for folder in folders:
        summary_file = folder / "recording_summary.json"
        try:
            summary = json.loads(summary_file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            summary = {"status": "missing"}
        artifact = summary.get("artifact_qc") or {}
        channel_count = summary.get("n_channels_input") or summary.get("n_channels") or 0
        n_components = artifact.get("n_components") or 0
        bad_ratio = len(artifact.get("bad_channels") or []) / channel_count if channel_count else None
        ic_ratio = len(artifact.get("excluded_components") or []) / n_components if n_components else None
        source = summary.get("source") or {}
        retained = (source.get("n_epochs") or 0) * 2
        duration = summary.get("duration_sec") or 0
        flags = []
        if bad_ratio is not None and bad_ratio > .2:
            flags.append("bad_channels")
        if ic_ratio is not None and ic_ratio > .6:
            flags.append("ics_removed")
        if source and duration and retained / duration < .75:
            flags.append("short_retained")
        if artifact.get("bad_channel_method") in ("fallback", "amplitude fallback"):
            flags.append("prep_fallback")
        if artifact.get("iclabel_warning"):
            flags.append("iclabel_warning")
        if summary.get("status") == "success" and artifact.get("electrode_geometry") == "none":
            flags.append("no_montage")
        if summary.get("warnings"):
            flags.append("warnings")
        if duration and duration < 60:
            flags.append("short_recording")
        if any(value > 0 for value in source.get("undefined_envelope_edges", {}).values()):
            flags.append("undefined_source_edges")
        alpha = _posterior_alpha(folder) if summary.get("status") == "success" else None
        if alpha is not None:
            pairs.setdefault(folder.parent, {})[folder.name] = alpha
        rows.append({"file": str(summary_file), "recording": str(folder.parent),
                     "condition": folder.name, "status": summary.get("status", "missing"),
                     "bad_channel_ratio": bad_ratio, "ic_removed_ratio": ic_ratio,
                     "retained_ratio": retained / duration if source and duration else None,
                     "posterior_alpha": alpha, "roi_log10_sd": source.get("roi_log10_sd"),
                     "reason": summary.get("reason") or summary.get("error") or "",
                     "flags": flags})
    for row in rows:
        pair = pairs.get(Path(row["recording"]), {})
        if "EO" in pair and "EC" in pair and pair["EO"] > 0:
            row["ec_eo_alpha_ratio"] = pair["EC"] / pair["EO"]
            if row["ec_eo_alpha_ratio"] <= 1 and row["condition"] in ("EO", "EC"):
                row["flags"].append("alpha_ec_lt_eo")
    valid = [float(row["roi_log10_sd"]) for row in rows
             if row["status"] == "success" and row["roi_log10_sd"] is not None]
    if len(valid) >= 10:
        median = statistics.median(valid)
        mad = statistics.median(abs(value - median) for value in valid) or 1e-12
        for row in rows:
            value = row["roi_log10_sd"]
            if value is not None and abs(.6745 * (value - median) / mad) > 3.5:
                row["flags"].append("source_scale_outlier")
    for row in rows:
        # skipped = below the per-condition minimum duration (by rule, nothing to rerun);
        # rejected (quality gate), failed and missing are FAIL.
        row["severity"] = ("SKIPPED" if row["status"] == "skipped" else "FAIL" if row["status"] != "success"
                           else "CHECK" if row["flags"] else "PASS")
    return rows


def _review_flag_counts(route: dict) -> dict[str, int]:
    """Count repeated automatic QC reasons before selecting images to inspect."""
    counts: Counter[str] = Counter()
    def visit(value) -> None:
        if isinstance(value, dict):
            flags = value.get("review_flags")
            if isinstance(flags, list):
                counts.update(str(flag) for flag in flags if flag)
            for key, child in value.items():
                if key != "review_flags":
                    visit(child)
        elif isinstance(value, list):
            for child in value:
                visit(child)
    for key in ("automatic_qc", "anatomical_qc", "regional_qc", "mrtrix_tracking_qc"):
        visit(route.get(key, []))
    for key in ("eeg_quality", "wmh_group_qc"):
        for item in route.get(key, []):
            counts.update(str(flag) for flag in item.get("flags", []) if flag)
    return dict(sorted(counts.items(), key=lambda item: (-item[1], item[0])))


def collect_qc(project: Project) -> dict:
    """Summarize existing records; never turn completion into a quality verdict."""
    routes = []
    review_events = read_reviews(project)
    for modality in project.modalities:
        root = project.output / modality
        records = []
        for path in sorted((root / "qc").glob("*.json")):
            if path.name == "structural_features.json":
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("expected a run record object")
                records.append({"file": str(path), "participant": data.get("participant", ""),
                                "status": data.get("status", "unknown"),
                                "log": data.get("log", ""),
                                "crash_files": data.get("crash_files", [])})
            except (OSError, ValueError) as exc:
                records.append({"file": str(path), "status": "unreadable", "error": str(exc)})
        reports = sorted((root / "derivatives").glob("*.html"))
        route = {"modality": modality, "run_records": records,
                 "native_html_reports": len(reports),
                 "native_report_files": [str(path) for path in reports],
                 "derivatives": str(root / "derivatives") if (root / "derivatives").is_dir() else ""}
        products = root / "products.csv"
        if products.is_file():
            with products.open(newline="", encoding="utf-8") as stream:
                indexed = list(csv.DictReader(stream))
            route["products_index"] = str(products)
            route["products_by_kind"] = {kind: sum(row["kind"] == kind for row in indexed)
                                         for kind in ("report", "image", "numeric", "qc_figure", "other")}
        left_out = root / "left_out.tsv"
        if left_out.is_file():
            with left_out.open(newline="", encoding="utf-8") as stream:
                listed = list(csv.DictReader(stream, delimiter="\t"))
            route["left_out"] = {"file": str(left_out), "visits": len(listed),
                                 "by_category": dict(Counter(row.get("category", "") for row in listed))}
        structural = root / "qc" / "structural_features.json"
        if structural.is_file():
            route["structural_features"] = str(structural)
            route["structural_feature_tables"] = len(json.loads(structural.read_text(encoding="utf-8")))
        if modality == "smri":
            route["mni_atlas_tables"] = len(list((root / "features" / "mni").rglob("atlas-*_roi_volumes.csv")))
            route["mni_feature_manifests"] = len(list((root / "features" / "mni").glob("sub-*_mni_features.json")))
            route["surface_atlas_tables"] = len(list((root / "features").glob("sub-*_Schaefer2018_*Parcels_7Networks_order.csv")))
            anatomy = []
            for path in sorted((root / "qc" / "auto").rglob("*_anatomical_qc.json")):
                try:
                    anatomy.append({"file": str(path), **json.loads(path.read_text(encoding="utf-8"))})
                except (OSError, ValueError) as exc:
                    anatomy.append({"file": str(path), "error": str(exc)})
            route["anatomical_qc"] = anatomy
        if modality == "fmri":
            from .duplicates import fmri_copy_prefixes
            route["motion_summaries"] = _fmri_motion(root, tuple(fmri_copy_prefixes(project)))
            auto = []
            for path in sorted((root / "qc" / "auto").rglob("*_auto_qc.json")):
                try:
                    auto.append({"file": str(path), **json.loads(path.read_text(encoding="utf-8"))})
                except (OSError, ValueError) as exc:
                    auto.append({"file": str(path), "error": str(exc)})
            route["automatic_qc"] = auto
            route["sdc_alignment_qc"] = _sdc_alignment_reviews(auto)
            route["numeric_outlier_qc"] = _fmri_numeric_outliers(auto)
            fc_records = [record for record in records if record["file"].endswith("_fmri_fc.json")]
            route["functional_connectivity"] = {
                "matrix_files": len(list((root / "connectivity").rglob("*_fc_*.csv"))),
                "qc_records": len(fc_records),
                "records": [record["file"] for record in fc_records],
            }
        if modality == "dwi":
            route["native_image_qc"] = _dwi_native_metrics(root)
            tracking = []
            for path in sorted((root / "qc").glob("*_mrtrix_tracking.json")):
                try:
                    tracking.append({"file": str(path), **json.loads(path.read_text(encoding="utf-8"))})
                except (OSError, ValueError) as exc:
                    tracking.append({"file": str(path), "error": str(exc)})
            route["mrtrix_tracking_qc"] = tracking
            auto = []
            for path in sorted((root / "qc" / "auto").rglob("*_auto_qc.json")):
                try:
                    auto.append({"file": str(path), **json.loads(path.read_text(encoding="utf-8"))})
                except (OSError, ValueError) as exc:
                    auto.append({"file": str(path), "error": str(exc)})
            route["automatic_qc"] = auto
            matrix_records = [record for record in records if "_sc.json" in record["file"]]
            route["structural_matrices"] = len(list((root / "connectivity").rglob("*_sc.csv"))) + len(
                list((root / "connectivity").rglob("*_sc.mat")))
            route["structural_matrix_qc_records"] = len(matrix_records)
        if modality == "flair":
            summaries = []
            for path in sorted((root / "derivatives").glob("*/qc_metrics.json")):
                try:
                    summaries.append({"file": str(path), **json.loads(path.read_text(encoding="utf-8"))})
                except (OSError, ValueError) as exc:
                    summaries.append({"file": str(path), "error": str(exc)})
            route["wmh_summaries"] = summaries
            route["wmh_visual_qc_figures"] = len(list((root / "derivatives").rglob("wmh_overlay.svg")))
            route["wmh_group_qc"] = _wmh_group_reviews(route["wmh_summaries"])
            regional = []
            for path in sorted((root / "derivatives").glob("*/qc/qc_metrics.json")):
                try:
                    regional.append({"file": str(path), **json.loads(path.read_text(encoding="utf-8"))})
                except (OSError, ValueError) as exc:
                    regional.append({"file": str(path), "error": str(exc)})
            route["regional_qc"] = regional
        if modality == "eeg":
            manifest = root / "processing_manifest.json"
            if manifest.is_file():
                try:
                    route["eeg_results"] = json.loads(manifest.read_text(encoding="utf-8")).get("results", {})
                    route["manifest"] = str(manifest)
                except (OSError, ValueError) as exc:
                    route["manifest_error"] = str(exc)
            index = root / "index.csv"
            if index.is_file():
                with index.open(newline="", encoding="utf-8") as stream:
                    rows = list(csv.DictReader(stream))
                flagged = []
                for row in rows:
                    try:
                        channels = json.loads(row.get("amplitude_qc_channels") or "[]")
                    except ValueError:
                        channels = []
                    if channels or row.get("status") not in ("success", "skipped"):
                        flagged.append({"subject": row.get("subject", ""),
                                        "recording": row.get("recording", ""),
                                        "status": row.get("status", ""), "amplitude_qc_channels": channels})
                route["eeg_flagged_recordings"] = flagged
                route["eeg_index"] = str(index)
            current_recordings = recording_sources(root)
            route["eeg_quality"] = _eeg_quality(current_recordings)
            route["eeg_skipped_conditions"] = [{"file": item["file"], "condition": item["condition"],
                                                "reason": item["reason"]}
                                               for item in route["eeg_quality"] if item["severity"] == "SKIPPED"]
            artifacts = []
            for artifact_path in (folder / "artifact_qc.json" for folder in current_recordings
                                  if (folder / "artifact_qc.json").is_file()):
                try:
                    artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
                    artifacts.append({"file": str(artifact_path),
                                      "bad_channels": artifact.get("bad_channels", []),
                                      "excluded_components": artifact.get("excluded_components", []),
                                      "iclabel_warning": artifact.get("iclabel_warning")})
                except (OSError, ValueError) as exc:
                    artifacts.append({"file": str(artifact_path), "error": str(exc)})
            route["eeg_artifact_qc"] = artifacts
            route["eeg_source_feature_files"] = sum((folder / "source_power_roi_features.csv").is_file()
                                                   for folder in current_recordings)
            route["eeg_visual_qc_figures"] = sum(len(list((folder / "qc_figures").glob("*.png")))
                                                 for folder in current_recordings)
            route["eeg_source_review"] = []
            for folder in current_recordings:
                summary = folder / "recording_summary.json"
                if summary.is_file():
                    try:
                        source = json.loads(summary.read_text(encoding="utf-8")).get("source") or {}
                        missing = source.get("undefined_envelope_edges", {})
                        if any(count > 0 for count in missing.values()):
                            route["eeg_source_review"].append({"file": str(summary), "undefined_edges": missing})
                    except (OSError, ValueError) as exc:
                        route["eeg_source_review"].append({"file": str(summary), "error": str(exc)})
        review_items = [f"run record needs review: {record['file']} ({record['status']})"
                        for record in records if record["status"] not in ("complete", "success")]
        if modality == "smri" and records and route.get("structural_feature_tables", 0) == 0:
            review_items.append("no FreeSurfer feature tables were indexed")
        if modality == "smri" and records and not route["mni_atlas_tables"]:
            review_items.append("no MNI2009c atlas volume tables were indexed")
        if modality == "smri":
            for item in route["anatomical_qc"]:
                if item.get("error"):
                    review_items.append(f"sMRI automatic QC unreadable: {item['file']}")
                for visit in item.get("visits", []):
                    if visit.get("review_flags"):
                        review_items.append(f"sMRI {visit.get('session', '')}: {', '.join(visit['review_flags'])}")
            if records and not route["anatomical_qc"]:
                review_items.append("no visit-level sMRI automatic QC was indexed")
        if modality == "fmri":
            review_items.extend(f"motion/confounds check: {item['file']} ({item['error']})"
                                for item in route["motion_summaries"] if item.get("error"))
            for item in route["automatic_qc"]:
                if item.get("error"):
                    review_items.append(f"fMRI automatic QC unreadable: {item['file']}")
                for run in item.get("runs", []):
                    reasons = list(run.get("review_flags") or [])
                    if run.get("mean_fd_mm") is None or run.get("tsnr_median") is None:
                        reasons.append("missing FD or tSNR")
                    if run.get("percent_above_0_5_mm") is not None and run["percent_above_0_5_mm"] > 20:
                        reasons.append("over 20% of frames above FD 0.5 mm")
                    if (run.get("bold_t1_mask_dice") is not None and run["bold_t1_mask_dice"] < .7
                            and not run.get("oversized_bold_mask")):
                        reasons.append("BOLD/T1 mask Dice below 0.7")
                    if reasons:
                        review_items.append(f"fMRI run {run.get('run', '')}: {', '.join(dict.fromkeys(reasons))}")
            if records and not route["automatic_qc"]:
                review_items.append("no run-level fMRI automatic QC was indexed")
            review_items.extend(f"fMRI SDC {item['severity']}: {item.get('subject', '')} "
                                f"{item.get('figure_id', '')}: {item['reason']}"
                                for item in route["sdc_alignment_qc"])
            review_items.extend(f"fMRI numeric {item['severity']}: {item['run']}: {item['reason']} "
                                f"({item['value']:.3f}; study median {item['study_median']:.3f})"
                                for item in route["numeric_outlier_qc"])
            if getattr(project, "fmri_atlas_dir", None) and records and not route["functional_connectivity"]["matrix_files"]:
                review_items.append("configured fMRI atlas route has no FC matrices")
        if modality == "dwi" and getattr(project, "dwi_connectomes", ()) and records and not route["structural_matrices"]:
            review_items.append("configured DWI atlas route has no SC matrices")
        if modality == "dwi":
            for item in route["mrtrix_tracking_qc"]:
                if item.get("error"):
                    review_items.append(f"MRtrix tracking QC unreadable: {item['file']}")
                elif item.get("review_flags"):
                    review_items.append(f"MRtrix {item.get('participant', '')}: " +
                                        ", ".join(item["review_flags"]))
            for item in route["automatic_qc"]:
                if item.get("error"):
                    review_items.append(f"DWI automatic QC unreadable: {item['file']}")
                for session in item.get("sessions", []):
                    if session.get("review_flags"):
                        review_items.append(f"DWI {session.get('session', '')}: {', '.join(session['review_flags'])}")
            if records and not route["automatic_qc"]:
                review_items.append("no session-level DWI automatic QC was indexed")
        if modality == "flair" and records and not route["wmh_summaries"]:
            review_items.append("no WMH metrics were indexed")
        if modality == "flair":
            review_items.extend(f"WMH {item['severity']}: {item['file']}: {', '.join(item['flags'])}"
                                for item in route["wmh_group_qc"])
            for item in route["regional_qc"]:
                if item.get("error"):
                    review_items.append(f"FLAIR regional QC unreadable: {item['file']}")
                for key, value in item.get("checks", {}).items():
                    if "FAIL" in str(value) or ("WARN" in str(value) and key != "bianca_excluded_fraction"):
                        review_items.append(f"FLAIR {item['file']}: {key}: {value}")
            review_items.extend(_flair_registration_outliers(route["regional_qc"]))
            review_items.extend(_flair_regional_reviews(
                route["regional_qc"], getattr(project, "flair_bianca_check_percent", None)))
        if modality == "eeg":
            review_items.extend(f"EEG {item['severity']}: {item['file']} ({', '.join(item['flags']) or item['status']})"
                                for item in route.get("eeg_quality", []) if item["severity"] not in ("PASS", "SKIPPED"))
            review_items.extend(f"EEG recording needs review: {item['subject']} {item['recording']}"
                                for item in route.get("eeg_flagged_recordings", []))
            review_items.extend(f"EEG artifact QC needs review: {item['file']}"
                                for item in route.get("eeg_artifact_qc", [])
                                if item.get("error") or item.get("iclabel_warning") or item.get("bad_channels"))
            review_items.extend(f"EEG source connectivity has undefined edges: {item['file']}"
                                for item in route.get("eeg_source_review", []))
            if getattr(project, "eeg_source", False) and route.get("eeg_results", {}).get("success") and not route["eeg_source_feature_files"]:
                review_items.append("configured EEG source route has no ROI feature files")
        route["review_flag_counts"] = _review_flag_counts(route)
        route["review_items"] = review_items
        route["attention"] = (f"{len(review_items)} item(s) need review" if review_items else
                              "Review native reports and derivatives" if records or route.get("eeg_results") else
                              "No local run records found")
        route["review_history"] = [event for event in review_events
                                   if event.get("modality") in (modality, "multiple")]
        decisions = [event for event in route["review_history"] if event.get("kind") == "human_decision"]
        route["latest_decisions"] = {event["target"]: event["decision"] for event in decisions}
        if modality in ("fmri", "dwi"):
            from .sdc_plan import qc_records
            plan = qc_records(project, modality)
            if plan:  # the per-site SDC plan: sites, per-site notes, every visit without SDC by decision
                route["sdc_plan"] = plan
        if modality == "fmri":
            from .leftout import read_preflight
            _apply_sdc_ok(route["automatic_qc"], route["sdc_alignment_qc"])
            route["sdc_ok_rule"] = SDC_OK_RULE
            route["sdc_coverage"] = _sdc_coverage(
                route["automatic_qc"], read_preflight(root / "preflight.tsv"),
                {target for target, decision in route["latest_decisions"].items() if decision == "exclude"})
        routes.append(route)
    review_path = project.output / "qc_reviews.json"
    return {"project": project.name, "output": str(project.output),
            "note": "Evidence index only; a researcher decides whether each derivative is usable.",
            "qc_reviews_file": str(review_path) if review_path.is_file() else None,
            "routes": routes}


def write_qc(project: Project) -> tuple[Path, dict]:
    from .organize import organize_route, organize_smri
    from .leftout import write_left_out
    from .locks import project_lock, temporary_path
    # One writer of the route tables and the QC summary at a time: a finish job, a second finish job, ./run.sh qc
    # or package and the web interface can collect at once (locks.py).
    with project_lock(project, "collect"):
        for modality in project.modalities:
            root = project.output / modality
            if root.is_dir():
                (organize_smri if modality == "smri" else organize_route)(root)
                if isinstance(project, Project) and project.bids.is_dir():
                    write_left_out(project, modality)
        summary = collect_qc(project)
        from .reproducibility import modality_provenance
        for route in summary["routes"]:
            try:  # level only; the full environment goes into provenance.json and the package manifest
                route["reproducibility"] = modality_provenance(project, route["modality"])["reproducibility"]
            except (OSError, ValueError) as exc:
                route["reproducibility"] = {"level": None, "error": str(exc)}
        path = project.output / "qc_summary.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = temporary_path(path)
        temporary.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
        return path, summary
