#!/usr/bin/env python3
"""Dataset-neutral BIDS EEG preprocessing and QC.

This backend reads BIDS EEG recordings directly. Explicit EO/EC event intervals
are honored when present; otherwise the full recording is named continuous.
It does not infer eye state or invent electrode positions. ICA and source
modeling are available when the required recording geometry is supplied.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import sys
import time
import traceback
from typing import Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from advanced import bids_geometry_files, clean_artifacts, montage_from_bids, source_features, visual_qc

FORMATS = (".edf", ".bdf", ".vhdr", ".set", ".fif")
BANDS = {"delta": (1, 4), "theta": (4, 8), "alpha": (8, 13),
         "beta": (13, 30), "gamma": (30, 45)}
CODE_SHA256 = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
               for name in ("preprocess.py", "advanced.py")}


def recordings(bids: Path) -> list[Path]:
    files = [*bids.glob("sub-*/eeg/*_eeg.*"), *bids.glob("sub-*/ses-*/eeg/*_eeg.*")]
    return sorted(p for p in files if p.suffix.lower() in FORMATS and p.is_file())


def sidecar(path: Path, suffix: str) -> Path:
    return path.with_name(path.name[: -len(path.suffix) - 4] + suffix)


def event_intervals(path: Path, event_column: str, open_labels: Sequence[str],
                    closed_labels: Sequence[str], recording_end: float | None = None
                    ) -> dict[str, list[tuple[float, float]]]:
    """Return half-open intervals; no recognized eye-state rows means continuous data."""
    event_file = sidecar(path, "_events.tsv")
    if not event_file.is_file():
        return {"continuous": []}
    labels = {v.strip().casefold(): "EO" for v in open_labels}
    for value in closed_labels:
        key = value.strip().casefold()
        if key in labels:
            raise ValueError(f"ambiguous eye-state label: {value}")
        labels[key] = "EC"
    found: list[tuple[float, float | None, str]] = []
    with event_file.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        if not reader.fieldnames or event_column not in reader.fieldnames:
            return {"continuous": []}
        for row in reader:
            condition = labels.get((row.get(event_column) or "").strip().casefold())
            if not condition:
                continue
            try:
                start = float(row["onset"])
                raw_duration = (row.get("duration") or "").strip()
                duration = None if raw_duration.casefold() in ("", "n/a") else float(raw_duration)
            except (KeyError, TypeError, ValueError) as exc:
                raise ValueError(f"{event_file}: {condition} needs a numeric onset and a numeric or n/a duration") from exc
            if not (start >= 0 and start < float("inf")) or \
                    (duration is not None and not (duration > 0 and start + duration < float("inf"))):
                raise ValueError(f"{event_file}: invalid {condition} interval")
            found.append((start, start + duration if duration is not None else None, condition))
    if not found:
        return {"continuous": []}
    found.sort(key=lambda item: item[0])
    result: dict[str, list[tuple[float, float]]] = {}
    for index, (start, stop, condition) in enumerate(found):
        next_start = found[index + 1][0] if index + 1 < len(found) else recording_end
        if stop is None:
            if next_start is None:
                raise ValueError(f"{event_file}: final {condition} event has n/a duration and no recording end")
            stop = next_start
        if not (stop > start and (recording_end is None or stop <= recording_end + 1e-6)):
            raise ValueError(f"{event_file}: invalid {condition} interval")
        if next_start is not None and index + 1 < len(found) and next_start < stop - 1e-6:
            raise ValueError(f"{event_file}: overlapping eye-state intervals")
        result.setdefault(condition, []).append((start, stop))
    return result


def _save_json(path: Path, payload: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.part")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def _read(path: Path):
    import mne
    readers = {".edf": mne.io.read_raw_edf, ".bdf": mne.io.read_raw_bdf,
               ".vhdr": mne.io.read_raw_brainvision, ".set": mne.io.read_raw_eeglab,
               ".fif": mne.io.read_raw_fif}
    raw = readers[path.suffix.lower()](path, preload=True, verbose=False)
    channels = sidecar(path, "_channels.tsv")
    if channels.is_file():
        with channels.open(newline="", encoding="utf-8-sig") as stream:
            types = {row["name"]: row["type"].lower()
                     for row in csv.DictReader(stream, delimiter="\t")
                     if row.get("name") in raw.ch_names and row.get("type", "").lower() in
                     {"eeg", "eog", "ecg", "emg", "misc", "stim"}}
        if types:
            raw.set_channel_types(types, on_unit_change="ignore", verbose=False)
    raw.pick_types(eeg=True, exclude="bads")
    if len(raw.ch_names) < 2:
        raise ValueError(f"{path}: fewer than two usable EEG channels")
    if raw.info["sfreq"] < 100:
        raise ValueError(f"{path}: sampling rate below 100 Hz; 45 Hz spectrum would be invalid")
    return raw


def _condition(raw, intervals: list[tuple[float, float]]):
    import mne
    if not intervals:
        return raw.copy()
    pieces = []
    end = (raw.n_times - 1) / raw.info["sfreq"]
    for start, stop in intervals:
        if stop > end + 1 / raw.info["sfreq"]:
            raise ValueError("event interval extends beyond the recording")
        last = min(stop - 1 / raw.info["sfreq"], end)
        if last - start < 2:
            continue
        pieces.append(raw.copy().crop(tmin=start, tmax=last))
    if not pieces:
        raise ValueError("no eye-state interval at least two seconds long")
    return pieces[0] if len(pieces) == 1 else mne.concatenate_raws(pieces, verbose=False)


def _features(clean, out: Path) -> int:
    import numpy as np
    sfreq = float(clean.info["sfreq"])
    fmax = min(45.0, sfreq / 2 - 1)
    spectrum = clean.compute_psd(method="welch", fmin=1, fmax=fmax,
                                 reject_by_annotation=True, verbose=False)
    power, freqs = spectrum.get_data(return_freqs=True)
    rows = []
    for channel, curve in zip(spectrum.ch_names, power):
        row = {"channel": channel}
        for band, (low, high) in BANDS.items():
            idx = (freqs >= low) & (freqs < min(high, fmax + 1e-9))
            row[f"{band}_power"] = float(np.trapezoid(curve[idx], freqs[idx])) if idx.sum() >= 2 else ""
        rows.append(row)
    with (out / "channel_power_features.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=["channel", *(f"{band}_power" for band in BANDS)])
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def process(path: Path, bids: Path, output: Path, config: dict) -> list[dict]:
    raw = _read(path)
    geometry = montage_from_bids(raw, path, standard=config["montage"])
    intervals = event_intervals(path, config["event_column"], config["open_labels"],
                                config["closed_labels"], (raw.n_times - 1) / raw.info["sfreq"])
    relative = path.relative_to(bids)
    base = output / relative.parent.parent / path.stem
    results = []
    for condition, windows in intervals.items():
        started = time.monotonic()
        out = base / condition
        out.mkdir(parents=True, exist_ok=True)
        summary_file = out / "recording_summary.json"
        companions = [path, sidecar(path, "_events.tsv"), sidecar(path, "_channels.tsv"),
                      *bids_geometry_files(path)]
        if path.suffix.lower() == ".vhdr":
            companions += [path.with_suffix(".eeg"), path.with_suffix(".vmrk")]
        elif path.suffix.lower() == ".set":
            companions.append(path.with_suffix(".fdt"))
        provenance = {"input": str(relative), "files": {
            str(p.relative_to(bids)): [p.stat().st_size, p.stat().st_mtime_ns]
            for p in companions if p.is_file()}, "config": config, "code_sha256": CODE_SHA256}
        if summary_file.is_file():
            try:
                prior = json.loads(summary_file.read_text())
                if prior.get("status") == "success" and prior.get("provenance") == provenance and \
                        (out / "preprocessed_eeg_raw.fif").is_file() and \
                        (out / "channel_power_features.csv").is_file() and \
                        (out / "artifact_qc.json").is_file() and \
                        (not config["source"] or ((out / "source_connectivity_roi_metrics.npz").is_file()
                                                   and (out / "roi_timeseries.npz").is_file())):
                    session = relative.parts[1] if relative.parts[1].startswith("ses-") else ""
                    prior["session"] = session
                    prior["session_id"] = f"{relative.parts[0]}_{session}" if session else ""
                    results.append(prior)
                    continue
            except (OSError, ValueError):
                pass
        session = relative.parts[1] if relative.parts[1].startswith("ses-") else ""
        summary = {"subject": relative.parts[0], "session": session,
                   "session_id": f"{relative.parts[0]}_{session}" if session else "",
                   "recording": path.stem,
                   "condition": condition, "provenance": provenance, "status": "running"}
        try:
            clean = _condition(raw, windows)
            before = clean.copy()
            high = min(45.0, float(clean.info["sfreq"]) / 2 - 1)
            clean.filter(l_freq=1.0, h_freq=high, n_jobs=1, verbose=False)
            clean, artifact, ica, pre_ica = clean_artifacts(clean, out, use_ica=config["ica"])
            artifact["electrode_geometry"] = geometry
            _save_json(out / "artifact_qc.json", artifact)
            sample = clean.get_data(stop=min(clean.n_times, round(clean.info["sfreq"] * 60)))
            import numpy as np
            span = np.ptp(sample, axis=1)
            flags = [name for name, value in zip(clean.ch_names, span) if value < 0.5e-6 or value > 500e-6]
            n_channels = _features(clean, out)
            clean.save(out / "preprocessed_eeg_raw.fif", overwrite=True, verbose=False)
            figures = visual_qc(before, clean, pre_ica, ica, out)
            source = None
            if config["source"]:
                source = source_features(clean, out, output / "assets", atlas=config["source_atlas"])
            summary.update(status="success", duration_sec=clean.n_times / clean.info["sfreq"],
                           n_channels=n_channels, n_channels_input=len(before.ch_names),
                           amplitude_qc_channels=flags,
                           artifact_qc=artifact, qc_figures=figures, source=source,
                           processing={"highpass_hz": 1.0, "lowpass_hz": high,
                                       "reference": "average", "source_model": bool(source),
                                       "artifact_removal": artifact["ica"]})
        except Exception as exc:
            summary.update(status="failed", error=str(exc), traceback=traceback.format_exc())
        summary["runtime_sec"] = round(time.monotonic() - started, 3)
        _save_json(summary_file, summary)
        results.append(summary)
    return results


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bids", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--event-column", default="trial_type")
    ap.add_argument("--open-labels", default="EO,eyes_open,eyes open")
    ap.add_argument("--closed-labels", default="EC,eyes_closed,eyes closed")
    ap.add_argument("--montage", default="", help="Explicit MNE standard montage name when BIDS coordinates are absent")
    ap.add_argument("--no-ica", action="store_true")
    ap.add_argument("--source", action="store_true", help="Build fsaverage source power and connectivity")
    ap.add_argument("--source-atlas", default="Schaefer2018_100Parcels_7Networks_order",
                    help="fsaverage annotation name")
    args = ap.parse_args()
    bids, output = args.bids.resolve(), args.output.resolve()
    config = {"event_column": args.event_column,
              "open_labels": [x.strip() for x in args.open_labels.split(",") if x.strip()],
              "closed_labels": [x.strip() for x in args.closed_labels.split(",") if x.strip()],
              "montage": args.montage, "ica": not args.no_ica, "source": args.source,
              "source_atlas": args.source_atlas}
    paths = recordings(bids)
    if not paths:
        raise ValueError(f"no BIDS EEG recordings in {bids}")
    output.mkdir(parents=True, exist_ok=True)
    results = []
    for path in paths:
        try:
            results.extend(process(path, bids, output, config))
        except Exception as exc:
            relative = path.relative_to(bids)
            session = relative.parts[1] if relative.parts[1].startswith("ses-") else ""
            results.append({"subject": relative.parts[0], "session": session,
                            "session_id": f"{relative.parts[0]}_{session}" if session else "",
                            "recording": path.stem, "condition": "", "status": "failed", "input": str(relative),
                            "error": str(exc)})
            print(f"[EEG] {path}: {exc}", flush=True)
    with (output / "index.csv").open("w", newline="") as stream:
        fields = ("subject", "session", "session_id", "recording", "condition", "status", "duration_sec",
                  "n_channels", "amplitude_qc_channels", "error")
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        for result in results:
            writer.writerow({k: json.dumps(result[k]) if k == "amplitude_qc_channels" and k in result else
                             result.get(k, "") for k in fields})
    _save_json(output / "eeg_settings.json", {
        "unit": "session" if any(path.parent.parent.name.startswith("ses-") for path in paths) else "subject",
        "config": config,
        "recordings": [{"subject": result["subject"], "session_id": result.get("session_id", ""),
                        "recording": result["recording"], "condition": result.get("condition", "")}
                       for result in results],
    })
    packages = {}
    for package in ("mne", "numpy", "pyprep", "mne-icalabel", "mne-connectivity"):
        try:
            packages[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            packages[package] = "unavailable"
    _save_json(output / "processing_manifest.json", {
        "backend": "generic_bids_eeg", "config": config, "recordings": len(paths),
        "packages": packages,
        "results": {"success": sum(r["status"] == "success" for r in results),
                    "failed": sum(r["status"] == "failed" for r in results)}})
    return int(any(r["status"] != "success" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
