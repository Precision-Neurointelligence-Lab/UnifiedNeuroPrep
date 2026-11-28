#!/usr/bin/env python3
"""Pre-flight check of a BIDS EEG dataset BEFORE preprocessing (headers, sidecars and events only; no MNE needed).
Standard library only.

usage: check_eeg_bids.py <bids_dir> [--report findings.tsv] [--line-freq HZ]
                         [--event-column trial_type] [--open-labels EO "eyes open" ...]
                         [--closed-labels EC "eyes closed" ...] [--min-sec 60] [--edge-sec 2] [--min-block-sec 2]
                         [--dup-actions duplicates.tsv] [--dup-decisions duplicate_decisions.tsv]
                         [--dup-cache preflight_digest_cache.jsonl] [--no-dup-check]

Per recording (one data file per stem, preferred in the order .vhdr .set .edf .bdf .fif .cnt .gdf .mff):
  ERROR  no_line_frequency     no PowerLineFrequency in the inherited *_eeg.json and no --line-freq: the notch filter
                               would be skipped silently (0 is a valid explicit value = no notch)
  ERROR  truncated             EDF / BDF file shorter than its header promises
  ERROR  header_invalid        EDF / BDF header fields cannot be read
  ERROR  missing_part          BrainVision header names a data or marker file that is not there
  ERROR  events_invalid        an eye-state block has no numeric onset, overlaps another block, or ends after the
                               recording: the condition labels cannot be trusted; a person decides
  WARN   no_reference_info     EEGReference missing (the online reference cannot be restored)
  INFO   reference             EEGReference value; one channel name not among the channels = add it back after the
                               bad-channel search; average / mastoids = nothing to add
  INFO   conditions            how conditions were found (task name, event blocks, event cues, continuous) and the
                               usable seconds per condition after cutting --edge-sec at both block edges and dropping
                               blocks shorter than --min-block-sec
  WARN   condition_too_short   one condition below --min-sec usable: skip only that condition, process the others
  ERROR  no_usable_condition   every condition below --min-sec
  WARN   unmatched_markers     events.tsv has markers but none match an eye-state label: processed as one continuous
                               condition only after a person confirms (otherwise eye states get merged)
Per dataset:
  WARN   sampling_rate_differs / channel_count_differs   from the most common value
Duplicate recordings over the WHOLE dataset (duplicate_runs.py dataset_duplicates, by bytes of the data file:
BrainVision .eeg named by DataFile=, EEGLAB .fdt else the .set, MFF signal1.bin, else the file; extension + size, then
the first 4 MB after leading zeros, then every byte; digests cached in --dup-cache; every hit in --dup-actions):
  WARN   duplicate_run / duplicate_scan_session  a recording equal to an earlier recording of the visit / of an earlier
                               session of the subject: keep the earlier one, leave the copy out (process the others)
  WARN   duplicate_session     every recording of the visit is a copy: leave the visit out
  ERROR  duplicate_scan_subject the same data under several subjects in a file that is processed: which subject owns
                               it is never guessed; a person decides (--dup-decisions: file, decision exclude|keep,
                               reason, decided_by, date; a header or data file name), then runs again
  INFO   duplicate_not_read    a copy only in files that are not processed (another format of the same recording)

Exit code 1 when any ERROR was found, else 0.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True   # keep an installed skill folder free of __pycache__
sys.path.insert(0, str(Path(__file__).resolve().parent))
import duplicate_runs  # noqa: E402

EXTENSIONS = (".vhdr", ".set", ".edf", ".bdf", ".fif", ".cnt", ".gdf", ".mff")
OPEN_WORDS = re.compile(r"(?i)eyes?[ _-]*open|^eo$")
CLOSED_WORDS = re.compile(r"(?i)eyes?[ _-]*closed?|^ec$")


def entities(name: str) -> dict:
    return dict(part.split("-", 1) for part in name.split("_") if "-" in part)


def inherited_json(data_file: Path, bids: Path, suffix: str = "eeg") -> dict:
    stem = data_file.name.split(f"_{suffix}.")[0]
    ents = entities(stem)
    folders = [bids]
    rel = data_file.parent.relative_to(bids).parts
    for depth in range(1, len(rel) + 1):
        folders.append(bids.joinpath(*rel[:depth]))
    merged = {}
    for folder in folders:
        for sidecar in sorted(folder.glob(f"*{suffix}.json")):
            parts = sidecar.name[: -len(".json")].split("_")
            if parts[-1] != suffix:
                continue
            side = dict(p.split("-", 1) for p in parts[:-1] if "-" in p)
            if any(ents.get(k) != v for k, v in side.items()):
                continue
            try:
                data = json.loads(sidecar.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                merged.update(data)
    return merged


def edf_info(path: Path) -> tuple[float | None, str | None]:
    """(duration in s, problem) from an EDF / BDF header."""
    bytes_per_sample = 3 if path.suffix.lower() == ".bdf" else 2
    with path.open("rb") as stream:
        head = stream.read(256)
        if len(head) < 256:
            return None, "header shorter than 256 bytes"
        try:
            header_bytes = int(head[184:192].decode("ascii").strip())
            records = int(head[236:244].decode("ascii").strip())
            record_sec = float(head[244:252].decode("ascii").strip())
            signals = int(head[252:256].decode("ascii").strip())
        except ValueError:
            return None, "header fields are not numbers"
        stream.seek(256 + signals * 216)
        raw = stream.read(signals * 8)
    try:
        samples = sum(int(raw[i * 8:(i + 1) * 8].decode("ascii").strip()) for i in range(signals))
    except ValueError:
        return None, "samples-per-record fields are not numbers"
    if records < 0:
        return None, None
    expected = header_bytes + records * samples * bytes_per_sample
    size = path.stat().st_size
    if size < expected:
        return records * record_sec, f"{size} bytes, header promises {expected}"
    return records * record_sec, None


def brainvision_missing(path: Path) -> list[str]:
    missing = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        key, _, value = line.partition("=")
        if key.strip() in ("DataFile", "MarkerFile") and value.strip():
            if not (path.parent / value.strip()).exists():
                missing.append(value.strip())
    return missing


def read_events(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def number(value) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result else None


def label_of(value: str, open_labels: set, closed_labels: set) -> str | None:
    if value in open_labels:
        return "EO"
    if value in closed_labels:
        return "EC"
    return None


def conditions_from_events(rows: list[dict], column: str, open_labels: set, closed_labels: set,
                           end: float | None) -> tuple[str, dict, list[str]]:
    """(mode, {condition: [(start, stop)]}, problems)."""
    use = column if rows and column in rows[0] else "value" if rows and "value" in rows[0] else None
    if use is None:
        return "continuous", {}, []
    marked = []
    for row in rows:
        name = label_of(row.get(use, ""), open_labels, closed_labels)
        if name:
            marked.append((row, name))
    if not marked:  # fall back to values worded as eyes open / eyes closed
        for row in rows:
            value = row.get(use, "")
            name = "EO" if OPEN_WORDS.search(value) else "EC" if CLOSED_WORDS.search(value) else None
            if name:
                marked.append((row, name))
    if not marked:
        return ("unmatched" if any(r.get(use) not in (None, "", "n/a") for r in rows) else "continuous"), {}, []
    problems, items = [], []
    for row, name in marked:
        onset = number(row.get("onset"))
        if onset is None:
            problems.append(f"event without numeric onset: {row.get(use)}")
            continue
        items.append((onset, number(row.get("duration")), name))
    items.sort()
    blocks_mode = items and all(d is not None and d >= 4 for _, d, _ in items)
    blocks: dict[str, list[tuple[float, float]]] = collections.defaultdict(list)
    for index, (onset, duration, name) in enumerate(items):
        if blocks_mode:
            stop = onset + duration
        else:
            stop = items[index + 1][0] if index + 1 < len(items) else end
            if stop is None:
                problems.append("last cue has no end (recording length unknown)")
                continue
        blocks[name].append((onset, stop))
    spans = sorted(span for spans in blocks.values() for span in spans)
    for (a0, a1), (b0, _) in zip(spans, spans[1:]):
        if b0 < a1 - 0.5:   # 0.5 s tolerance: many events.tsv files round their onsets
            problems.append(f"blocks overlap at {b0:.1f} s")
            break
    if end is not None and spans and max(s1 for _, s1 in spans) > end + 0.5:
        problems.append(f"a block ends at {max(s1 for _, s1 in spans):.1f} s, after the recording end {end:.1f} s")
    return ("event blocks" if blocks_mode else "event cues"), dict(blocks), problems


def usable(spans: list[tuple[float, float]], edge: float, min_block: float) -> float:
    total = 0.0
    for start, stop in spans:
        length = (stop - start) - 2 * edge
        if length >= min_block:
            total += length
    return total


def recordings(bids: Path) -> list[Path]:
    found = {}
    for folder in sorted({*bids.glob("sub-*/eeg"), *bids.glob("sub-*/ses-*/eeg")}):
        for item in sorted(folder.iterdir()):
            if "_eeg." not in item.name:
                continue
            ext = "." + item.name.split("_eeg.", 1)[1].lower()
            if ext not in EXTENSIONS:
                continue
            stem = item.name.split("_eeg.", 1)[0]
            key = (folder, stem)
            if key not in found or EXTENSIONS.index(ext) < EXTENSIONS.index(found[key][0]):
                found[key] = (ext, item)
    return [item for _, item in found.values()]


def data_file(path: Path) -> Path:
    """The file that holds the samples of a recording file."""
    low = path.name.lower()
    if low.endswith(".vhdr"):
        try:
            for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
                found = re.match(r"\s*DataFile\s*=\s*(.+?)\s*$", line, re.I)
                if found and (path.parent / found.group(1)).is_file():
                    return path.parent / found.group(1)
        except OSError:
            pass
        return path.with_suffix(".eeg") if path.with_suffix(".eeg").is_file() else path
    if low.endswith(".set"):
        return path.with_suffix(".fdt") if path.with_suffix(".fdt").is_file() else path
    if low.endswith(".mff"):
        return path / "signal1.bin" if (path / "signal1.bin").is_file() else path
    return path


def duplicate_rows(bids: Path, args) -> list[tuple]:
    """Report rows of the dataset-wide duplicate check over every EEG file (read = the preferred file per stem)."""
    items, back, main, read = [], {}, {}, set()
    chosen = {str(data_file(path)) for path in recordings(bids)}
    for folder in sorted({*bids.glob("sub-*/eeg"), *bids.glob("sub-*/ses-*/eeg")}):
        for item in sorted(folder.iterdir()):
            if "_eeg." not in item.name or "." + item.name.split("_eeg.", 1)[1].lower() not in EXTENSIONS:
                continue
            parts = item.relative_to(bids).parts
            key = (parts[0], parts[1] if parts[1].startswith("ses-") else "")
            data = data_file(item)
            back[str(data)] = item
            items.append((data, key[0], key[1], "eeg"))
            if str(data) in chosen:
                main.setdefault(key, []).append(data)
                read.add(str(data))
    decisions = duplicate_runs.read_decisions(args.dup_decisions)
    names = {Path(header).name: Path(data).name for data, header in back.items()}
    decisions.update({names[k]: v for k, v in list(decisions.items()) if k in names})
    hits = duplicate_runs.dataset_duplicates(items, {"eeg"}, decisions, cache=args.dup_cache)
    out = duplicate_runs.route_rules(hits, items, "eeg", read, main)
    for h in hits:   # show the recording file a person knows, not the data file
        h["path"] = str(back.get(h["path"], h["path"]))
        h["keep"] = str(back.get(h["keep"], h["keep"])) if h["keep"] else ""
    if args.dup_actions:
        duplicate_runs.write_actions(args.dup_actions, hits, out)
    return [(h["level"], h["code"], Path(h["path"]).name.split("_eeg.", 1)[0], h["path"],
             h["detail"] + (f" [keep {Path(h['keep']).name}]" if h["keep"] else "")) for h in hits]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bids", type=Path)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--line-freq", type=float)
    parser.add_argument("--event-column", default="trial_type")
    parser.add_argument("--open-labels", nargs="*", default=["EO", "eyes_open", "eyes open"])
    parser.add_argument("--closed-labels", nargs="*", default=["EC", "eyes_closed", "eyes closed"])
    parser.add_argument("--min-sec", type=float, default=60.0)
    parser.add_argument("--edge-sec", type=float, default=2.0)
    parser.add_argument("--min-block-sec", type=float, default=2.0)
    parser.add_argument("--dup-actions", type=Path, help="write every duplicate-recording hit (action exclude / decide / note)")
    parser.add_argument("--dup-decisions", type=Path, help="a person's duplicate decisions (file, decision, reason, "
                        "decided_by, date)")
    parser.add_argument("--dup-cache", type=Path, help="digest cache (JSON lines) of the duplicate check")
    parser.add_argument("--no-dup-check", action="store_true", help="skip the dataset-wide duplicate check")
    args = parser.parse_args(argv)
    bids = args.bids.resolve()
    rows, rates, counts = [], {}, {}
    for data in recordings(bids):
        stem = data.name.split("_eeg.", 1)[0]
        add = lambda level, code, detail: rows.append((level, code, stem, str(data), detail))  # noqa: E731
        meta = inherited_json(data, bids)
        if meta.get("PowerLineFrequency") in (None, "", "n/a") and args.line_freq is None:
            add("ERROR", "no_line_frequency", "set PowerLineFrequency or an explicit line frequency")
        reference = meta.get("EEGReference")
        if reference in (None, "", "n/a"):
            add("WARN", "no_reference_info", "EEGReference missing")
        else:
            add("INFO", "reference", str(reference))
        if meta.get("SamplingFrequency"):
            rates[stem] = meta["SamplingFrequency"]
        channels = data.parent / f"{stem}_channels.tsv"
        if channels.is_file():
            with channels.open(newline="", encoding="utf-8") as stream:
                types = [r.get("type", "").upper() for r in csv.DictReader(stream, delimiter="\t")]
            counts[stem] = sum(t == "EEG" for t in types)
        end = number(meta.get("RecordingDuration"))
        suffix = data.suffix.lower()
        if suffix in (".edf", ".bdf"):
            duration, problem = edf_info(data)
            if problem:
                add("ERROR", "truncated" if "promises" in problem else "header_invalid", problem)
            end = duration if duration is not None else end
        elif suffix == ".vhdr":
            for name in brainvision_missing(data):
                add("ERROR", "missing_part", f"header names {name}")
        task = entities(stem).get("task", "")
        events_file = data.parent / f"{stem}_events.tsv"
        if OPEN_WORDS.search(task) or CLOSED_WORDS.search(task):
            name = "EO" if OPEN_WORDS.search(task) else "EC"
            mode, blocks, problems = "task name", ({name: [(0.0, end)]} if end else {}), []
        elif events_file.is_file():
            mode, blocks, problems = conditions_from_events(read_events(events_file), args.event_column,
                                                            set(args.open_labels), set(args.closed_labels), end)
        else:
            mode, blocks, problems = "continuous", {}, []
        for problem in problems:
            add("ERROR", "events_invalid", problem)
        if mode == "unmatched":
            add("WARN", "unmatched_markers", "markers match no eye-state label; confirm before treating as one "
                "continuous condition")
            mode = "continuous"
        if mode == "continuous" and end:
            blocks = {"continuous": [(0.0, end)]}
        seconds = {name: usable(spans, args.edge_sec, args.min_block_sec) for name, spans in blocks.items()}
        if mode in ("event blocks", "event cues"):
            for name in ("EO", "EC"):
                seconds.setdefault(name, 0.0)
        text = ", ".join(f"{k} {v:.0f} s" for k, v in sorted(seconds.items())) or "length unknown"
        add("INFO", "conditions", f"{mode}: {text}")
        short = [k for k, v in seconds.items() if v < args.min_sec]
        if seconds and len(short) == len(seconds):
            add("ERROR", "no_usable_condition", f"every condition below {args.min_sec:g} s")
        elif short:
            add("WARN", "condition_too_short", ", ".join(short) + f" below {args.min_sec:g} s (only that condition "
                "is skipped)")
    for values, code in ((rates, "sampling_rate_differs"), (counts, "channel_count_differs")):
        if len(set(values.values())) > 1:
            common = collections.Counter(values.values()).most_common(1)[0][0]
            for stem, value in values.items():
                if value != common:
                    rows.append(("WARN", code, stem, "", f"{value} vs most common {common}"))
    if not args.no_dup_check:
        rows += duplicate_rows(bids, args)
    if args.report:
        with args.report.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream, delimiter="\t")
            writer.writerow(("level", "code", "recording", "path", "detail"))
            writer.writerows(rows)
    tally = collections.Counter(row[0] for row in rows)
    for row in rows:
        if row[0] != "INFO":
            print("\t".join(row))
    print(f"{len(recordings(bids))} recordings; " + ", ".join(f"{k} {v}" for k, v in sorted(tally.items())),
          file=sys.stderr)
    return 1 if tally.get("ERROR") else 0


if __name__ == "__main__":
    sys.exit(main())
