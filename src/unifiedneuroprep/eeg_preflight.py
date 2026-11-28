"""EEG pre-flight before the generic EEG route runs (headers, sidecars and events only; no MNE).

Blocking: no recording has a line frequency (BIDS PowerLineFrequency or [eeg].line_freq), because
the notch filter must never be skipped silently. Review items (the route processes the other
recordings): unreadable or truncated EDF/BDF/BrainVision files, events the condition rules refuse,
conditions below the 60 s minimum (skipped by the route), event markers that match no eye-state
label, and sampling rates or channel counts that differ from most recordings.
"""
from __future__ import annotations

from collections import Counter
import importlib.util
import math
from pathlib import Path

_ROUTES: dict[Path, object] = {}


def _route(repo: Path):
    script = (repo / "pipelines/eeg/generic/preprocess.py").resolve()
    if script not in _ROUTES:
        spec = importlib.util.spec_from_file_location("unifiedneuroprep_eeg_route", script)
        if spec is None or spec.loader is None:
            raise ImportError(script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _ROUTES[script] = module
    return _ROUTES[script]


def edf_header(path: Path) -> dict:
    """EDF/BDF header: sampling rate, duration, EEG channel count and a size check."""
    try:
        with path.open("rb") as stream:
            fixed = stream.read(256)
            if len(fixed) < 256:
                return {"problem": "header shorter than 256 bytes"}
            count = int(fixed[252:256].decode("ascii").strip())
            signals = stream.read(256 * count)
        records = int(fixed[236:244].decode("ascii").strip())
        record_sec = float(fixed[244:252].decode("ascii").strip())
        if len(signals) < 256 * count or count < 1:
            return {"problem": "signal header truncated"}
        labels = [signals[i * 16:(i + 1) * 16].decode("latin-1").strip() for i in range(count)]
        offset = count * (16 + 80 + 8 * 5 + 80)  # label, transducer, 5 x 8-byte fields, prefilter
        samples = [int(signals[offset + i * 8: offset + (i + 1) * 8].decode("ascii").strip()) for i in range(count)]
    except (OSError, ValueError, UnicodeDecodeError) as exc:
        return {"problem": f"unreadable header ({exc})"}
    data = [(label, n) for label, n in zip(labels, samples) if "annotation" not in label.lower()]
    width = 3 if fixed[:1] == b"\xff" else 2
    result = {"n_channels": len(data)}
    if record_sec > 0 and data:
        result["sfreq"] = data[0][1] / record_sec
    if records >= 0 and record_sec > 0:
        result["duration"] = records * record_sec
        expected = 256 * (count + 1) + records * sum(samples) * width
        size = path.stat().st_size
        if size < expected:
            result["problem"] = f"data shorter than the header says ({size} of {expected} bytes)"
    return result


def brainvision_header(path: Path) -> dict:
    """BrainVision .vhdr: referenced files exist; binary size matches channels x samples x bytes."""
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return {"problem": f"unreadable header ({exc})"}
    values: dict[str, str] = {}
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith((";", "[")):
            key, value = line.split("=", 1)
            values.setdefault(key.strip().lower(), value.strip())
    result: dict = {}
    for key in ("datafile", "markerfile"):
        name = values.get(key)
        if name and not (path.parent / name).is_file():
            return {"problem": f"{key} {name} named in the header is missing"}
    try:
        channels = int(values["numberofchannels"])
        interval_us = float(values["samplinginterval"])
    except (KeyError, ValueError):
        return {"problem": "header lacks NumberOfChannels or SamplingInterval"}
    result.update(n_channels=channels, sfreq=1e6 / interval_us if interval_us > 0 else None)
    width = {"INT_16": 2, "INT_32": 4, "IEEE_FLOAT_32": 4}.get(values.get("binaryformat", "INT_16").upper())
    data = path.parent / values.get("datafile", path.with_suffix(".eeg").name)
    if width and data.is_file() and channels > 0 and result["sfreq"]:
        size = data.stat().st_size
        frame = channels * width
        points = values.get("datapoints")
        if points and points.isdigit() and size < int(points) * frame:
            result["problem"] = f"{data.name} shorter than the header says ({size} of {int(points) * frame} bytes)"
        elif size % frame:
            result["problem"] = f"{data.name} is not a whole number of samples (truncated?)"
        result["duration"] = (int(points) if points and points.isdigit() else size // frame) / result["sfreq"]
    return result


def read_header(path: Path) -> dict:
    suffix = path.suffix.lower()
    if suffix in (".edf", ".bdf"):
        return edf_header(path)
    if suffix == ".vhdr":
        return brainvision_header(path)
    if suffix == ".set" and not path.with_suffix(".fdt").is_file() and path.stat().st_size < 1024:
        return {"problem": "EEGLAB .set without data (.fdt missing)"}
    return {}


def _note(label: str, items: list[str]) -> str:
    more = f" (+{len(items) - 3} more)" if len(items) > 3 else ""
    return f"EEG {label}: {len(items)} recording(s): {'; '.join(items[:3])}{more}"


def check_eeg(project, repo: Path, advisories: list[str] | None = None) -> list[str]:
    """Return blocking issues; append per-recording review items to advisories."""
    if not (repo / "pipelines/eeg/generic/preprocess.py").is_file():
        return []  # the plan reports the missing backend itself
    route = _route(repo)
    bids = project.bids
    config = {"event_column": project.eeg_event_column, "open_labels": list(project.eeg_open_labels),
              "closed_labels": list(project.eeg_closed_labels)}
    setting = getattr(project, "eeg_line_freq", None)
    paths = route.recordings(bids)
    notes: dict[str, list[str]] = {key: [] for key in ("unreadable", "refused", "short", "none_usable",
                                                       "unmatched", "no_line")}
    rates: dict[str, float] = {}
    counts: dict[str, int] = {}
    for path in paths:
        name = path.name
        header = read_header(path)
        if header.get("problem"):
            notes["unreadable"].append(f"{name}: {header['problem']}")
        if header.get("sfreq"):
            rates[name] = round(float(header["sfreq"]), 3)
        if header.get("n_channels"):
            counts[name] = int(header["n_channels"])
        try:
            route.line_frequency(bids, path, setting)
        except ValueError:
            notes["no_line"].append(name)
        events = route.bids_sidecar(bids, path, "events.tsv")
        duration = header.get("duration") or math.inf
        try:
            plan = route.condition_plan(path, config, duration, events)
            if list(plan) == ["continuous"] and events is not None:
                _, others = route.eye_state_events(events, config["event_column"], config["open_labels"],
                                                   config["closed_labels"])
                if others:
                    notes["unmatched"].append(f"{name} ({', '.join(others[:4])})")
        except (OSError, ValueError) as exc:
            notes["refused"].append(f"{name}: {exc}")
            continue
        reasons = {condition: route.length_gate(condition, blocks) for condition, blocks in plan.items()}
        short = [f"{condition} {reason}" for condition, reason in reasons.items() if reason]
        if short and len(short) == len(reasons):
            notes["none_usable"].append(f"{name}: " + "; ".join(short))
        elif short:
            notes["short"].append(f"{name}: " + "; ".join(short))
    issues = []
    if paths and len(notes["no_line"]) == len(paths):
        issues.append(f"EEG line frequency: no PowerLineFrequency in *_eeg.json for {len(paths)} recording(s) "
                      f"(e.g. {notes['no_line'][0]}); set [eeg].line_freq in Hz (0 = no notch filter)")
    if advisories is None:
        return issues
    labels = {"unreadable": "file problem, the recording will fail",
              "refused": "events the condition rules refuse, the recording will fail",
              "no_line": "no PowerLineFrequency, the recording will fail (set [eeg].line_freq)",
              "none_usable": f"no condition reaches {route.MIN_CONDITION_SEC:g} s, the recording is skipped",
              "short": f"a condition below {route.MIN_CONDITION_SEC:g} s is skipped, the others are processed",
              "unmatched": "event markers match no eye-state label, the whole recording is one continuous "
                           "condition (set [eeg].open_labels / closed_labels if they mark eye state)"}
    for key, label in labels.items():
        if notes[key] and not (key == "no_line" and issues):
            advisories.append(_note(label, notes[key]))
    for values, what in ((rates, "sampling rate {} Hz (most recordings {})"),
                         (counts, "{} channels (most recordings {})")):
        if len(values) > 2:
            common = Counter(values.values()).most_common(1)[0][0]
            odd = [f"{name}: " + what.format(value, common) for name, value in values.items() if value != common]
            if odd:
                advisories.append(_note("differs from the dataset majority", odd))
    return issues
