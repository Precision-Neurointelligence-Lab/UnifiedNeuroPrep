#!/usr/bin/env python3
"""Dataset-neutral BIDS EEG preprocessing and QC.

Follows the lab pipeline's generic BIDS adapter. Conditions come from eye-state task names
(task-eyesopen / task-eyesclosed), from eye-state events (blocks with durations, else cues that end at
the next cue), or the whole recording is one condition named continuous. Every block loses 2 s at
each edge. A condition with less than 60 s usable is skipped with its usable duration and reason;
the other conditions of the recording are still processed. Each condition is resampled to 250 Hz,
notch filtered at the BIDS PowerLineFrequency, band-passed 1-50 Hz, cleaned (noisy channels, the
online reference restored, average reference, ICA with ICLabel) and summarized.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import math
import os
from pathlib import Path
import re
import sys
import time
import traceback
from typing import Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
from advanced import (Rejected, apply_montage, band_rows, bids_geometry_files, clean_artifacts,  # noqa: E402
                      source_features, visual_qc)

FORMATS = (".vhdr", ".set", ".edf", ".bdf", ".fif", ".cnt", ".gdf", ".mff")  # preference order for one stem
TARGET_SFREQ = 250.0
L_FREQ, H_FREQ = 1.0, 50.0
EDGE_SEC = 2.0             # removed at both edges of every block
MIN_BLOCK_SEC = 2.0        # shortest usable block after the edge cut
MIN_CONDITION_SEC = 60.0   # shortest usable condition (per condition, the others continue)
DURATION_BLOCK_SEC = 4.0   # events with durations shorter than this are treated as cues
INTERVAL_TOL_SEC = 0.5     # overlap / recording-end tolerance: many events.tsv files round their onsets
BANDS = {"theta": (4.0, 7.0), "alpha": (8.0, 12.0), "beta": (13.0, 30.0), "gamma": (31.0, 50.0)}
EO_RE = re.compile(r"eyes?[\s_-]*open|open[\s_-]*eyes?|^eo$|^open$", re.I)
EC_RE = re.compile(r"eyes?[\s_-]*clos|clos(e|ed|ing)?[\s_-]*eyes?|^ec$|^closed?$", re.I)
# BIDS channels.tsv type -> MNE channel type (unknown types -> misc; only EEG channels are processed)
BIDS_TYPES = {"eeg": "eeg", "eog": "eog", "veog": "eog", "heog": "eog", "ecg": "ecg", "emg": "emg", "trig": "stim",
              "stim": "stim", "misc": "misc", "resp": "resp", "gsr": "gsr", "temp": "temperature",
              "eyegaze": "eyegaze", "pupil": "pupil", "ppg": "bio", "audio": "misc", "pd": "misc", "ref": "misc",
              "sysclock": "syst"}
FLAT_REFERENCE = 1e-12
CODE_SHA256 = {name: hashlib.sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
               for name in ("preprocess.py", "advanced.py")}


def recordings(bids: Path) -> list[Path]:
    """Every sub-*/[ses-*/]eeg/*_eeg.<ext>; one data file per stem (FORMATS order)."""
    found: dict[Path, Path] = {}
    for pattern in ("sub-*/eeg/*_eeg.*", "sub-*/ses-*/eeg/*_eeg.*"):
        for path in bids.glob(pattern):
            extension = path.suffix.lower()
            if extension not in FORMATS or not (path.is_file() or (extension == ".mff" and path.is_dir())):
                continue
            stem = path.with_suffix("")
            prior = found.get(stem)
            if prior is None or FORMATS.index(extension) < FORMATS.index(prior.suffix.lower()):
                found[stem] = path
    return sorted(found.values())


def duplicate_copies(output: Path) -> set[str]:
    """File names of the recordings the plan's duplicate check left out as copies of another recording
    (<output>/duplicates.tsv, action exclude): they are never processed and get no row."""
    try:
        with (output / "duplicates.tsv").open(newline="") as stream:
            return {os.path.basename(row.get("file") or "") for row in csv.DictReader(stream, delimiter="\t")
                    if row.get("action") == "exclude" and row.get("kind") == "eeg"}
    except OSError:
        return set()


def sidecar(path: Path, suffix: str) -> Path:
    return path.with_name(path.name[: -len(path.suffix) - 4] + suffix)


def _entities(name: str) -> dict[str, str]:
    stem = os.path.basename(name).split(".")[0]
    return dict(part.split("-", 1) for part in stem.split("_") if "-" in part)


def sidecar_chain(bids: Path, path: Path, name: str) -> list[Path]:
    """BIDS inheritance: every <...>_<name> that applies to a data file, least specific first."""
    root = os.path.abspath(bids)
    folder = os.path.dirname(os.path.abspath(path))
    wanted = _entities(path.name)
    folders = []
    while True:
        folders.append(folder)
        if folder == root or len(folder) <= len(root):
            break
        folder = os.path.dirname(folder)
    hits = []
    for level, directory in enumerate(reversed(folders)):
        try:
            names = sorted(os.listdir(directory))
        except OSError:
            continue
        for base in names:
            if base != name and not base.endswith("_" + name):
                continue
            entities = _entities(base)
            if all(wanted.get(key) == value for key, value in entities.items()):
                hits.append((level, len(entities), os.path.join(directory, base)))
    return [Path(file) for _, _, file in sorted(hits)]


def bids_sidecar(bids: Path, path: Path, name: str, *, merge: bool = False):
    """The most specific inherited sidecar; merge=True merges JSON objects (root first) into a dict."""
    chain = sidecar_chain(bids, path, name)
    if not merge:
        return chain[-1] if chain else None
    data: dict = {}
    for file in chain:
        try:
            value = json.loads(file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(value, dict):
            data.update(value)
    return data


def line_frequency(bids: Path, path: Path, setting: float | None = None) -> float:
    """Notch frequency: [eeg].line_freq, else PowerLineFrequency of *_eeg.json (0 = no notch)."""
    value = setting if setting is not None else \
        bids_sidecar(bids, path, "eeg.json", merge=True).get("PowerLineFrequency")
    try:
        frequency = float(value)
    except (TypeError, ValueError):
        frequency = float("nan")
    if not (math.isfinite(frequency) and frequency >= 0):
        raise ValueError(f"{path.name}: PowerLineFrequency of *_eeg.json is {value!r}; "
                         "set [eeg].line_freq (0 = no notch filter)")
    return frequency


def online_reference(metadata: dict, names: Sequence[str], setting: str = "auto") -> tuple[str | None, str, str]:
    """-> (channel, recorded, how). recorded: absent (added back after the bad-channel search),
    zero? (in the data: dropped and added back only when stored flat) or empty (nothing added)."""
    setting = (setting or "auto").strip()
    if setting.lower() == "none":
        return None, "", "[eeg].reference none"
    if setting.lower() == "auto":
        value = str(metadata.get("EEGReference", "")).strip()
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9]*", value) or \
                value.lower() in ("average", "avg", "car", "none", "na"):
            return None, "", f"EEGReference {value or 'missing'!r}: no single reference channel, none added"
        channel, how = value, "EEGReference"
    else:
        channel, how = setting, "[eeg].reference"
    if channel in names:
        return channel, "zero?", f"{how}, recorded: added back only when stored flat"
    return channel, "absent", f"{how}, not recorded: added back"


def eye_state_events(events_file: Path | None, event_column: str, open_labels: Sequence[str],
                    closed_labels: Sequence[str]) -> tuple[list[tuple[float, float | None, str]], list[str]]:
    """-> ([(onset, duration or None, EO|EC)], other event values). Configured labels first; when none
    match, eyes open / closed wording (the lab pipeline's automatic choice)."""
    if events_file is None or not events_file.is_file():
        return [], []
    labels = {v.strip().casefold(): "EO" for v in open_labels}
    for value in closed_labels:
        key = value.strip().casefold()
        if key in labels:
            raise ValueError(f"ambiguous eye-state label: {value}")
        labels[key] = "EC"
    with events_file.open(newline="", encoding="utf-8-sig") as stream:
        reader = csv.DictReader(stream, delimiter="\t")
        fields = reader.fieldnames or []
        column = event_column if event_column in fields else "value" if "value" in fields else ""
        if not column:
            return [], []
        rows = list(reader)

    def automatic(text: str) -> str:
        eo, ec = bool(EO_RE.search(text)), bool(EC_RE.search(text))
        return "EO" if eo and not ec else "EC" if ec and not eo else ""

    values = [(row.get(column) or "").strip() for row in rows]
    explicit = any(value.casefold() in labels for value in values)
    found, others = [], []
    for row, value in zip(rows, values):
        condition = labels.get(value.casefold()) if explicit else automatic(value)
        if not condition:
            if value and value.casefold() != "n/a":
                others.append(value)
            continue
        try:
            start = float(row["onset"])
            raw_duration = (row.get("duration") or "").strip()
            duration = None if raw_duration.casefold() in ("", "n/a") else float(raw_duration)
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"{events_file}: {condition} needs a numeric onset and a numeric or n/a duration") from exc
        if not (0 <= start < float("inf")) or (duration is not None and not (0 <= duration < float("inf"))):
            raise ValueError(f"{events_file}: invalid {condition} interval")
        found.append((start, duration, condition))
    return found, sorted(set(others))


def event_intervals(path: Path, event_column: str, open_labels: Sequence[str],
                    closed_labels: Sequence[str], recording_end: float | None = None,
                    events_file: Path | None = None) -> dict[str, list[tuple[float, float]]]:
    """Eye-state intervals {EO: [...], EC: [...]} (both keys, possibly empty), else {continuous: whole file}.

    Events whose durations are all at least 4 s are blocks; otherwise every event is a cue whose block
    ends at the next eye-state cue or the recording end. Blocks that overlap or end more than 0.5 s after the
    recording raise ValueError (the labels cannot be trusted); smaller excesses are clipped to the recording end.
    """
    found, _ = eye_state_events(events_file if events_file is not None else sidecar(path, "_events.tsv"),
                               event_column, open_labels, closed_labels)
    if not found:
        return {"continuous": [(0.0, recording_end)] if recording_end is not None else []}
    found.sort(key=lambda item: item[0])
    blocks = all(duration is not None and duration >= DURATION_BLOCK_SEC for _, duration, _ in found)
    result: dict[str, list[tuple[float, float]]] = {"EO": [], "EC": []}
    for index, (start, duration, condition) in enumerate(found):
        next_start = found[index + 1][0] if index + 1 < len(found) else recording_end
        if blocks:
            stop = start + duration
            # Overlapping blocks or a block past the recording end: the labels cannot be trusted, a person decides.
            if index + 1 < len(found) and found[index + 1][0] < stop - INTERVAL_TOL_SEC:
                raise ValueError(f"{path.name}: overlapping eye-state intervals")
            if recording_end is not None and stop > recording_end + INTERVAL_TOL_SEC:
                raise ValueError(f"{path.name}: {condition} block at {start:g} s ends at {stop:g} s, after the "
                                 f"recording end {recording_end:g} s")
        else:
            if next_start is None:
                raise ValueError(f"{path.name}: final {condition} cue has no duration and no recording end")
            stop = next_start
        if recording_end is not None:
            stop = min(stop, recording_end)
        if stop > start:
            result[condition].append((start, stop))
    return result


def task_condition(path: Path) -> str:
    """EO / EC when the task label names one eye state (each whole file is one condition)."""
    task = _entities(path.name).get("task", "")
    eo, ec = bool(EO_RE.search(task)), bool(EC_RE.search(task))
    return "EO" if eo and not ec else "EC" if ec and not eo else ""


def cut_block(onset: float, offset: float) -> dict:
    start, stop = onset + EDGE_SEC, offset - EDGE_SEC
    included = stop - start >= MIN_BLOCK_SEC
    return {"onset": onset, "offset": offset, "usable_onset": start, "usable_offset": stop, "included": included,
            "exclusion_reason": "" if included else
            f"less than {MIN_BLOCK_SEC:g} s after the {EDGE_SEC:g} s margins"}


def condition_plan(path: Path, config: dict, recording_end: float,
                   events_file: Path | None = None) -> dict[str, list[dict]]:
    """{condition: [block rows with the edge cut]} of one recording."""
    condition = task_condition(path)
    if condition:
        intervals = {condition: [(0.0, recording_end)]}
    else:
        intervals = event_intervals(path, config["event_column"], config["open_labels"],
                                    config["closed_labels"], recording_end, events_file)
    return {name: [{"block": i + 1, **cut_block(a, b)} for i, (a, b) in enumerate(windows)]
            for name, windows in intervals.items()}


def usable_seconds(blocks: list[dict]) -> float:
    return float(sum(b["usable_offset"] - b["usable_onset"] for b in blocks if b["included"]))


def length_gate(condition: str, blocks: list[dict]) -> str:
    """'' when the condition is long enough, else the reason it is skipped."""
    if not blocks:
        return f"no {condition} interval in the events"
    usable = usable_seconds(blocks)
    if usable < MIN_CONDITION_SEC:
        return (f"{usable:.1f} s usable after the {EDGE_SEC:g} s block-edge cuts, below the "
                f"{MIN_CONDITION_SEC:g} s minimum")
    return ""


def _plain(value):
    """NumPy scalars and arrays (e.g. numpy.bool_ from a QC rule) as plain JSON values."""
    if hasattr(value, "tolist"):
        return value.tolist()
    if hasattr(value, "item"):
        return value.item()
    if isinstance(value, (set, tuple)):
        return list(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _save_json(path: Path, payload: dict) -> None:
    tmp = path.with_name(f".{path.name}.{os.getpid()}.part")
    tmp.write_text(json.dumps(payload, indent=2, sort_keys=True, default=_plain) + "\n")
    os.replace(tmp, path)


def _open(path: Path):
    import mne
    return mne.io.read_raw(path, preload=False, verbose=False)


def _prepare(raw, path: Path, bids: Path, config: dict) -> tuple[object, dict]:
    """Load EEG channels with types, online reference, montage and BAD annotations; resample to 250 Hz."""
    import mne
    import numpy as np

    raw.load_data(verbose=False)
    channels = bids_sidecar(bids, path, "channels.tsv")
    if channels is not None:
        with channels.open(newline="", encoding="utf-8-sig") as stream:
            types = {row["name"]: BIDS_TYPES.get((row.get("type") or "").lower(), "misc")
                     for row in csv.DictReader(stream, delimiter="\t") if row.get("name") in raw.ch_names}
        if types:
            raw.set_channel_types(types, on_unit_change="ignore", verbose=False)
    raw.pick("eeg")
    if len(raw.ch_names) < 2:
        raise ValueError(f"{path}: fewer than two usable EEG channels")
    if raw.info["sfreq"] < 100:
        raise ValueError(f"{path}: sampling rate below 100 Hz; the 1-50 Hz band would be invalid")
    line = line_frequency(bids, path, config.get("line_freq"))
    metadata = bids_sidecar(bids, path, "eeg.json", merge=True)
    reference, recorded, how = online_reference(metadata, raw.ch_names, config.get("reference", "auto"))
    if reference and recorded == "zero?":
        if np.max(np.abs(raw.get_data(picks=[reference]))) <= FLAT_REFERENCE:
            raw.drop_channels([reference])
            recorded = "zero"
        else:  # a channel with signal: the data were re-referenced, nothing is added back
            recorded, how = "recorded", how.split(",")[0] + ", recorded with signal: none added"
    add_back = reference if recorded in ("absent", "zero") else None
    geometry = apply_montage(raw, path, standard=config["montage"], reference=add_back)
    bad = [(float(a["onset"]), float(a["duration"])) for a in raw.annotations
           if a["description"].lower().startswith("bad") or a["description"].lower() == "boundary"]
    raw.set_annotations(mne.Annotations([a for a, _ in bad], [d for _, d in bad], ["BAD boundary"] * len(bad),
                                        orig_time=raw.annotations.orig_time))
    sfreq = float(raw.info["sfreq"])
    raw.resample(TARGET_SFREQ, npad="auto", verbose=False)
    info = {"line_freq": line, "sfreq_input": sfreq, "reference_channel": geometry["reference"],
            "reference": recorded or "none", "reference_from": how, "electrode_geometry": geometry["geometry"],
            "montage": geometry["montage"], "channel_renames": geometry["renames"], "notes": geometry["notes"]}
    return raw, info


def _condition(raw, blocks: list[dict]):
    import mne
    sfreq = raw.info["sfreq"]
    pieces = []
    for block in blocks:
        if not block["included"]:
            continue
        start = int(math.ceil(block["usable_onset"] * sfreq))
        stop = int(math.floor(block["usable_offset"] * sfreq))
        if stop > raw.n_times:
            raise ValueError("condition interval extends beyond the recording")
        pieces.append(raw.copy().crop(tmin=start / sfreq, tmax=(stop - 1) / sfreq))
    if len({tuple(piece.ch_names) for piece in pieces}) > 1:
        raise ValueError("blocks of this condition have different EEG channels")
    return pieces[0] if len(pieces) == 1 else mne.concatenate_raws(pieces, verbose=False)


def band_power_rows(psd, freqs, names) -> list[dict]:
    """Channel band power (band mean PSD) and relative power (band / 4-50 Hz mean PSD)."""
    return band_rows(psd, freqs, names, "channel", BANDS, total=(4.0, 50.0), guard=1e-15, additive=True)


def _features(clean, out: Path) -> int:
    raw = clean.copy()
    raw.apply_proj(verbose=False)
    spectrum = raw.compute_psd(method="welch", fmin=4.0, fmax=50.0, n_jobs=1, verbose=False)
    power, freqs = spectrum.get_data(return_freqs=True)
    rows = band_power_rows(power, freqs, spectrum.ch_names)
    with (out / "channel_power_features.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    return len(rows)


def _ids(relative: Path) -> tuple[str, str]:
    session = relative.parts[1] if relative.parts[1].startswith("ses-") else ""
    return session, f"{relative.parts[0]}_{session}" if session else ""


def _reusable(prior: dict, provenance: dict, out: Path, config: dict) -> bool:
    if prior.get("provenance") != provenance:
        return False
    if prior.get("status") in ("skipped", "rejected"):
        return True
    return prior.get("status") == "success" and (out / "preprocessed_eeg_raw.fif").is_file() and \
        (out / "channel_power_features.csv").is_file() and (out / "artifact_qc.json").is_file() and \
        (not config["source"] or ((out / "source_connectivity_roi_metrics.npz").is_file()
                                  and (out / "roi_timeseries.npz").is_file()))


def process(path: Path, bids: Path, output: Path, config: dict) -> list[dict]:
    relative = path.relative_to(bids)
    session, session_id = _ids(relative)
    base = output / relative.parent.parent / path.stem
    events_file = bids_sidecar(bids, path, "events.tsv")
    # Every inherited eeg.json may carry PowerLineFrequency / EEGReference, so all are tracked.
    companions = [path, events_file, bids_sidecar(bids, path, "channels.tsv"), *bids_geometry_files(path),
                  *sidecar_chain(bids, path, "eeg.json")]
    if path.suffix.lower() == ".vhdr":
        companions += [path.with_suffix(".eeg"), path.with_suffix(".vmrk")]
    elif path.suffix.lower() == ".set":
        companions.append(path.with_suffix(".fdt"))
    provenance = {"input": str(relative), "files": {
        str(p.relative_to(bids)): [p.stat().st_size, p.stat().st_mtime_ns]
        for p in sorted(set(c for c in companions if c is not None)) if p.exists()},
        "config": config, "code_sha256": CODE_SHA256}
    header = _open(path)
    duration = header.n_times / header.info["sfreq"]
    plan = condition_plan(path, config, duration, events_file)
    results, pending = [], []
    for condition, blocks in plan.items():
        out = base / condition
        out.mkdir(parents=True, exist_ok=True)
        summary_file = out / "recording_summary.json"
        if summary_file.is_file():
            try:
                prior = json.loads(summary_file.read_text())
                if _reusable(prior, provenance, out, config):
                    prior.update(session=session, session_id=session_id)
                    results.append(prior)
                    continue
            except (OSError, ValueError):
                pass
        summary = {"subject": relative.parts[0], "session": session, "session_id": session_id,
                   "recording": path.stem, "condition": condition, "provenance": provenance,
                   "blocks": blocks, "usable_sec": usable_seconds(blocks), "status": "running"}
        reason = length_gate(condition, blocks)
        if reason:
            summary.update(status="skipped", reason=reason, duration_sec=summary["usable_sec"],
                           runtime_sec=0.0)
            _save_json(summary_file, summary)
            results.append(summary)
            continue
        pending.append((condition, blocks, out, summary))
    if not pending:
        return results
    try:
        raw, recording = _prepare(header, path, bids, config)
    except Exception as exc:
        for _, _, out, summary in pending:
            summary.update(status="failed", error=str(exc), traceback=traceback.format_exc())
            _save_json(out / "recording_summary.json", summary)
            results.append(summary)
        return results
    for condition, blocks, out, summary in pending:
        started = time.monotonic()
        summary["recording_info"] = recording
        try:
            clean = _condition(raw, blocks)
            before = clean.copy()
            sfreq = float(clean.info["sfreq"])
            notch = recording["line_freq"] if 0 < recording["line_freq"] < sfreq / 2 else None
            if notch:
                clean.notch_filter(freqs=[notch], n_jobs=1, verbose=False)
            high = min(H_FREQ, sfreq / 2 - 1)
            clean.filter(l_freq=L_FREQ, h_freq=high, n_jobs=1, verbose=False)
            clean, artifact, ica, pre_ica = clean_artifacts(
                clean, out, use_ica=config["ica"], reference=recording["reference_channel"],
                montage=recording["montage"])
            artifact["electrode_geometry"] = recording["electrode_geometry"]
            _save_json(out / "artifact_qc.json", artifact)
            # MNE inverse modeling needs an explicit average-reference projector; the data are already
            # average referenced, so this records the same reference in the form MNE expects.
            clean.set_eeg_reference("average", projection=True, verbose=False)
            clean.apply_proj(verbose=False)
            sample = clean.get_data(stop=min(clean.n_times, round(sfreq * 60)))
            import numpy as np
            span = np.ptp(sample, axis=1)
            flags = [name for name, value in zip(clean.ch_names, span) if value < 0.5e-6 or value > 500e-6]
            n_channels = _features(clean, out)
            clean.save(out / "preprocessed_eeg_raw.fif", overwrite=True, verbose=False)
            figures = visual_qc(before, clean, pre_ica, ica, out)
            source = None
            if config["source"]:
                source = source_features(clean, out, output / "assets", atlas=config["source_atlas"])
            summary.update(status="success", duration_sec=clean.n_times / sfreq,
                           retained_sec=source["n_epochs"] * 2.0 if source else None,
                           n_channels=n_channels, n_channels_input=len(before.ch_names),
                           amplitude_qc_channels=flags, warnings=artifact.pop("warnings", []) + recording["notes"],
                           artifact_qc=artifact, qc_figures=figures, source=source,
                           processing={"resample_hz": sfreq, "notch_hz": notch, "highpass_hz": L_FREQ,
                                       "lowpass_hz": high, "edge_sec": EDGE_SEC,
                                       "min_condition_sec": MIN_CONDITION_SEC, "reference": "average",
                                       "online_reference": recording["reference_channel"],
                                       "source_model": bool(source), "artifact_removal": artifact["ica"]})
        except Rejected as exc:
            summary.update(status="rejected", reason=str(exc), artifact_qc=exc.meta,
                           duration_sec=summary["usable_sec"])
        except Exception as exc:
            summary.update(status="failed", error=str(exc), traceback=traceback.format_exc())
        summary["runtime_sec"] = round(time.monotonic() - started, 3)
        _save_json(out / "recording_summary.json", summary)
        results.append(summary)
    return results


INDEX_FIELDS = ("subject", "session", "session_id", "recording", "condition", "status", "duration_sec",
                "n_channels", "amplitude_qc_channels", "reason", "error")
UNITS_FOLDER = ".units"  # per-subject results of --participants runs (Slurm array tasks), read by --collect
PACKAGES = ("mne", "numpy", "pyprep", "mne-icalabel", "mne-connectivity")


def _packages() -> dict[str, str]:
    packages = {}
    for package in PACKAGES:
        try:
            packages[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            packages[package] = "unavailable"
    return packages


def _failed_row(bids: Path, path: Path, error: str) -> dict:
    relative = path.relative_to(bids)
    session, session_id = _ids(relative)
    return {"subject": relative.parts[0], "session": session, "session_id": session_id,
            "recording": path.stem, "condition": "", "status": "failed", "input": str(relative), "error": error}


def _process_all(paths: list[Path], bids: Path, output: Path, config: dict) -> dict[Path, list[dict]]:
    """{recording: result rows}; a recording that raises gets one failed row and the others continue."""
    found = {}
    for path in paths:
        try:
            found[path] = process(path, bids, output, config)
        except Exception as exc:
            found[path] = [_failed_row(bids, path, str(exc))]
            print(f"[EEG] {path}: {exc}", flush=True)
    return found


def write_outputs(output: Path, paths: list[Path], results: list[dict], config: dict,
                  packages: dict[str, str]) -> None:
    """index.csv, eeg_settings.json and processing_manifest.json of the whole route."""
    with (output / "index.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=INDEX_FIELDS)
        writer.writeheader()
        for result in results:
            writer.writerow({k: json.dumps(result[k], default=_plain) if k == "amplitude_qc_channels" and k in result else
                             result.get(k, "") for k in INDEX_FIELDS})
    _save_json(output / "eeg_settings.json", {
        "unit": "session" if any(path.parent.parent.name.startswith("ses-") for path in paths) else "subject",
        "config": config,
        "recordings": [{"subject": result["subject"], "session_id": result.get("session_id", ""),
                        "recording": result["recording"], "condition": result.get("condition", "")}
                       for result in results],
    })
    counts = {status: sum(r["status"] == status for r in results)
              for status in ("success", "skipped", "rejected", "failed")}
    _save_json(output / "processing_manifest.json", {
        "backend": "generic_bids_eeg", "config": config, "recordings": len(paths),
        "packages": packages, "results": counts,
        "method": {"edge_sec": EDGE_SEC, "min_block_sec": MIN_BLOCK_SEC, "min_condition_sec": MIN_CONDITION_SEC,
                   "resample_hz": TARGET_SFREQ, "bandpass_hz": [L_FREQ, H_FREQ], "bands_hz": BANDS}})


def _unit_row(result: dict) -> dict:
    """The fields of one result that the route outputs need (index, settings, counts)."""
    return {key: result[key] for key in (*INDEX_FIELDS, "input") if key in result}


def write_units(output: Path, bids: Path, found: dict[Path, list[dict]], config: dict, subjects: list[str]) -> None:
    """One <output>/.units/<subject>.json per processed subject: its recordings' result rows for --collect."""
    folder = output / UNITS_FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    packages = _packages()
    for subject in subjects:
        rows = {str(path.relative_to(bids)): [_unit_row(result) for result in results]
                for path, results in found.items() if path.relative_to(bids).parts[0] == subject}
        if rows:
            _save_json(folder / f"{subject}.json", {"subject": subject, "config": config, "packages": packages,
                                                    "code_sha256": CODE_SHA256, "recordings": rows})


def _previous_index(output: Path, config: dict) -> dict[tuple[str, str, str], list[dict]]:
    """Rows of the current index.csv by (subject, session, recording) when it was written with these settings:
    subjects finished by an earlier whole-route run have no per-subject file and keep these rows."""
    index, settings = output / "index.csv", output / "eeg_settings.json"
    try:
        if json.loads(settings.read_text()).get("config") != config:
            return {}
        with index.open(newline="") as stream:
            rows = list(csv.DictReader(stream))
    except (OSError, ValueError, AttributeError):
        return {}
    found: dict[tuple[str, str, str], list[dict]] = {}
    for row in rows:
        row = dict(row)
        if row.get("amplitude_qc_channels"):
            try:
                row["amplitude_qc_channels"] = json.loads(row["amplitude_qc_channels"])
            except ValueError:
                pass
        else:
            row.pop("amplitude_qc_channels", None)
        found.setdefault((row.get("subject", ""), row.get("session", ""), row.get("recording", "")), []).append(row)
    return found


def collect_units(output: Path, bids: Path, paths: list[Path], config: dict) -> tuple[list[dict], dict[str, str]]:
    """Result rows of every recording from the per-subject files, in the order a whole-route run writes them.

    A subject without a file keeps its rows of the current index (an earlier whole-route run with the same
    settings). A recording without any row (its subject's task did not finish, or ran with other settings) gets
    one failed row, as a whole-route run gives a recording it could not process."""
    loaded: dict[str, dict] = {}
    results: list[dict] = []
    packages: dict[str, str] = {}
    previous = _previous_index(output, config)
    for path in paths:
        relative = path.relative_to(bids)
        subject = relative.parts[0]
        if subject not in loaded:
            try:
                data = json.loads((output / UNITS_FOLDER / f"{subject}.json").read_text())
            except (OSError, ValueError):
                data = {}
            if not isinstance(data, dict) or data.get("config") != config:
                data = {}
            loaded[subject] = data
            if data.get("packages") and not packages:
                packages = data["packages"]
        rows = loaded[subject].get("recordings", {}).get(str(relative))
        if rows is None and not loaded[subject]:
            rows = previous.get((subject, _ids(relative)[0], path.stem))
        if rows is None:
            reason = ("not processed with the current settings" if (output / UNITS_FOLDER / f"{subject}.json").is_file()
                      else "not processed: no EEG task result for this subject")
            rows = [_failed_row(bids, path, reason)]
        results.extend(rows)
    return results, packages or _packages()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--bids", type=Path, required=True)
    ap.add_argument("--output", type=Path, required=True)
    ap.add_argument("--event-column", default="trial_type")
    ap.add_argument("--open-labels", default="EO,eyes_open,eyes open")
    ap.add_argument("--closed-labels", default="EC,eyes_closed,eyes closed")
    ap.add_argument("--montage", default="", help="MNE montage name; empty = first template with every channel")
    ap.add_argument("--line-freq", default="", help="notch frequency in Hz; empty = BIDS PowerLineFrequency")
    ap.add_argument("--reference", default="auto", help="online reference: auto (EEGReference), none or a channel")
    ap.add_argument("--no-ica", action="store_true")
    ap.add_argument("--source", action="store_true", help="Build fsaverage source power and connectivity")
    ap.add_argument("--source-atlas", default="Schaefer2018_100Parcels_7Networks_order",
                    help="fsaverage annotation name")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--participants", default="",
                      help="comma-separated sub-<label> list: process only their recordings and write per-subject "
                           "results (one Slurm array task); the route outputs come from --collect")
    mode.add_argument("--collect", action="store_true",
                      help="process nothing: write index.csv, eeg_settings.json and processing_manifest.json from "
                           "the per-subject results of --participants runs")
    args = ap.parse_args()
    bids, output = args.bids.resolve(), args.output.resolve()
    config = {"event_column": args.event_column,
              "open_labels": [x.strip() for x in args.open_labels.split(",") if x.strip()],
              "closed_labels": [x.strip() for x in args.closed_labels.split(",") if x.strip()],
              "montage": args.montage, "ica": not args.no_ica, "source": args.source,
              "source_atlas": args.source_atlas,
              "line_freq": float(args.line_freq) if args.line_freq.strip() else None,
              "reference": args.reference or "auto"}
    paths = recordings(bids)
    if not paths:
        raise ValueError(f"no BIDS EEG recordings in {bids}")
    copies = duplicate_copies(output)
    if copies & {path.name for path in paths}:
        print(f"[EEG] {len(copies & {path.name for path in paths})} recording(s) left out as duplicate copies "
              f"(see {output / 'duplicates.tsv'})", flush=True)
        paths = [path for path in paths if path.name not in copies]
    output.mkdir(parents=True, exist_ok=True)
    if args.collect:
        results, packages = collect_units(output, bids, paths, config)
        write_outputs(output, paths, results, config, packages)
        return int(any(r["status"] == "failed" for r in results))
    if args.participants:
        subjects = [x.strip() for x in args.participants.split(",") if x.strip()]
        if any(not re.fullmatch(r"sub-[A-Za-z0-9]+", subject) for subject in subjects):
            raise ValueError(f"--participants must list sub-<label> names: {args.participants}")
        selected = [path for path in paths if path.relative_to(bids).parts[0] in subjects]
        if not selected:
            raise ValueError(f"no BIDS EEG recordings of {', '.join(subjects)} in {bids}")
        found = _process_all(selected, bids, output, config)
        write_units(output, bids, found, config, subjects)
        return int(any(r["status"] == "failed" for results in found.values() for r in results))
    found = _process_all(paths, bids, output, config)
    results = [result for path in paths for result in found[path]]
    write_outputs(output, paths, results, config, _packages())
    # Skipped (too short) and rejected (quality gate) conditions are data outcomes, not processing errors.
    return int(any(r["status"] == "failed" for r in results))


if __name__ == "__main__":
    raise SystemExit(main())
