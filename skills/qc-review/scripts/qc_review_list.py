#!/usr/bin/env python3
"""Review worksheet for a finished dataset's QC: what to look at, what to judge from numbers, what to record.

build  reads <output>/qc_summary.json (written by ./run.sh qc) and writes one worksheet per modality,
       <output>/<modality>/qc/review_worksheet.tsv (packaged with the modality's qc/ folder). Every flag of
       routes[].review_items becomes one row with
         severity  FAIL (explicit FAIL, or a validity flag: failed run record, missing / unreadable output, missing
                   distortion correction, impossible values) or CHECK;
         kind      validity | picture (a figure settles it: registration, masks, normalization, field maps,
                   segmentation, artifact components) | threshold (motion, tSNR, eTIV, short data: a number the
                   researcher decides on; nobody views pictures for it) | unknown (read the flag and classify it);
         queue     picture       FAIL or picture-type CHECK, inside the picture budget (--cap, default 40 per
                                 modality): judge from the numbers first, view the figure only if they do not settle it
                   numbers       over the budget: judge from the numbers (alignment score, Dice, Jacobian, ...)
                   shared-cause  the rule flags most units of the dataset: find the common cause from the numbers
                                 (a misfiring rule or input table), fix it, rerun ./run.sh qc, build again; a few
                                 examples per such rule stay in the picture queue
                   threshold     counted only; the researcher sets the analysis threshold
                   resolved      the flag is gone since the last build (kept, never deleted)
       and the columns the reviewer fills: verdict (ok | check | fail), note (starts with "[picture reviewed]" or
       "[picture not viewed]"), suggested_decision (accept | rerun | exclude, or empty = the researcher decides),
       evidence (paths relative to the output, ";"-separated). A rebuild keeps what was filled in (matched on
       modality + target + rule). Flag counts per rule are printed with their share of the dataset's units.
check  validates filled worksheets: every FAIL / picture / unknown row has a verdict and a prefixed note, evidence
       files exist inside <output>/<modality>/, the number of viewed pictures stays within --cap, and every visit
       in <output>/<modality>/left_out.tsv has a reason. --commands PROJECT prints draft `./run.sh review` commands
       for the rows with a suggested decision; the researcher runs them (the agent never records decisions).

  python3 qc_review_list.py build <output>/qc_summary.json [--modality fmri] [--cap 40]
  python3 qc_review_list.py check <output>/fmri/qc/review_worksheet.tsv [...] [--cap 40] [--commands project.toml]
Exit code 1 when check finds an incomplete worksheet. Standard library only.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import shlex
import sys

FIELDS = ("modality", "target", "visit", "severity", "kind", "rule", "item", "figure", "queue",
          "verdict", "note", "suggested_decision", "evidence")
FILLED = ("verdict", "note", "suggested_decision", "evidence")
VERDICTS = {"ok", "check", "fail"}
DECISIONS = {"accept", "rerun", "exclude"}
PREFIXES = ("[picture reviewed]", "[picture not viewed]")
NAME = "review_worksheet.tsv"
SHARED_SHARE, SHARED_MIN_UNITS, SHARED_EXAMPLES, RECALIBRATE_SHARE = .5, 10, 3, .1

# Flag wording of src/unifiedneuroprep/qc.py and pipelines/*/generic/auto_qc.py (case-insensitive, first match wins).
VALIDITY = re.compile(
    r"run record needs review|unreadable|was indexed|were indexed|configured .* has no|missing|not matched|"
    r"counts differ|TR differ|no SDC was found|without a matched|reported no correction|slice timing correction "
    r"differs|native \S+ report|nonpositive|no finite|undefined edges|failed|empty WMH|no raw T1w|"
    r"used \d+ T1w", re.I)
THRESHOLD = re.compile(
    r"\bFD\b|motion|tSNR|eTIV|no.signal|dropout slices|short_retained|short_recording|^warnings$|frames above", re.I)
PICTURE = re.compile(
    r"registration|Dice|Jacobian|mask.volume ratio|mask ratio|topology|Euler|SDC|field.?map|edge correlation|"
    r"alignment|CNR|intensity|gr[ae]y volume|white volume|phantom|coverage|outside|WMH|segmentation|bad_channels|"
    r"ics_removed|iclabel|alpha_ec_lt_eo|source_scale|prep_fallback|no_montage|SC density|mu outlier|holes", re.I)
SPLIT_ITEMS = (
    re.compile(r"^(?:fMRI run|sMRI|DWI|MRtrix) (?P<target>\S*): (?P<flags>.+)$"),
    re.compile(r"^EEG (?P<sev>FAIL|CHECK): (?P<target>\S+) \((?P<flags>.*)\)$"),
    re.compile(r"^WMH (?P<sev>FAIL|CHECK): (?P<target>\S+): (?P<flags>.+)$"),
)
PATH = re.compile(r"(?<![\w.])(?:/[^\s:()]+)+")
TARGET = re.compile(r"sub-[A-Za-z0-9]+(?:_ses-[A-Za-z0-9]+)?(?:_(?!desc-|space-)[a-z]+-[A-Za-z0-9]+)*")


def _target(text: str) -> tuple[str, str]:
    """(target label, visit label) of a flag: the longest BIDS-like label in the text."""
    labels = sorted(TARGET.findall(text), key=len, reverse=True)
    if not labels:
        return "all", "all"
    label = labels[0]
    visit = re.match(r"sub-[A-Za-z0-9]+(?:_ses-[A-Za-z0-9]+)?", label).group(0)
    return label, visit


def _rule(flag: str) -> str:
    """The flag without labels, paths and numbers, so equal flags of different units count together."""
    text = PATH.sub("<path>", flag)
    text = TARGET.sub("<unit>", text)
    text = re.sub(r"\([^)]*\d[^)]*\)", "", text)
    text = re.sub(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?", "#", text)
    return re.sub(r"\s+", " ", text).strip(" :;,")


def classify(flag: str, explicit: str = "") -> tuple[str, str]:
    """(severity, kind) of one flag."""
    kind = ("validity" if VALIDITY.search(flag) else "threshold" if THRESHOLD.search(flag)
            else "picture" if PICTURE.search(flag) else "unknown")
    severity = explicit or ("FAIL" if kind == "validity" else "CHECK")
    if explicit == "FAIL" and kind == "threshold":
        kind = "validity"  # a FAIL is always reviewed, whatever its wording
    return severity, kind


def split_item(item: str) -> list[tuple[str, str, str]]:
    """(flag text, explicit severity, target source) for every flag of one review item."""
    for pattern in SPLIT_ITEMS:
        match = pattern.match(item)
        if match:
            flags = [part.strip() for part in match.group("flags").split(", ") if part.strip()] or [item]
            head = item[:match.start("flags")]
            return [(f"{head}{flag}" if pattern is SPLIT_ITEMS[0] else flag, match.groupdict().get("sev") or "",
                     match.group("target")) for flag in flags]
    explicit = re.search(r"\b(FAIL|CHECK)\b", item)
    return [(item, explicit.group(1) if explicit else "", item)]


def _figures(value, found: list[str]) -> None:
    if isinstance(value, dict):
        for key, child in value.items():
            if isinstance(child, str) and key.endswith("figure") and child:
                found.append(child)
            else:
                _figures(child, found)
    elif isinstance(value, list):
        for child in value:
            _figures(child, found)


def _figure(target: str, visit: str, figures: list[str], item: str) -> str:
    for label in (target, visit):
        if label != "all":
            matches = [path for path in figures if label in Path(path).name]
            if matches:
                return sorted(matches, key=len)[0]
    for path in PATH.findall(item):
        folder = Path(path).parent
        if folder.is_dir():
            for pattern in ("*.png", "*.svg", "qc_figures/*.png"):
                hits = sorted(folder.glob(pattern))
                if hits:
                    return str(hits[0])
    return ""


def _units(route: dict) -> int:
    labels = {record.get("participant") for record in route.get("run_records", []) if record.get("participant")}
    if not labels:
        labels = {item.get("recording", "") + "/" + item.get("condition", "")
                  for item in route.get("eeg_quality", [])}
    return len({label for label in labels if label})


def _relative(path: str, output: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(output.resolve())) if path else ""
    except ValueError:
        return path


def route_rows(route: dict, output: Path) -> tuple[list[dict], dict]:
    """Worksheet rows (without queue) and the rule statistics of one modality."""
    modality = route["modality"]
    figures: list[str] = []
    _figures({key: value for key, value in route.items() if key != "review_history"}, figures)
    rows, seen = [], set()
    for item in route.get("review_items", []):
        for flag, explicit, source in split_item(item):
            target, visit = _target(source)
            severity, kind = classify(flag, explicit)
            rule = _rule(flag)
            key = (target, rule)
            if key in seen:
                continue
            seen.add(key)
            rows.append({"modality": modality, "target": target, "visit": visit, "severity": severity,
                         "kind": kind, "rule": rule, "item": flag,
                         "figure": _relative(_figure(target, visit, figures, item), output)})
    units = _units(route)
    per_rule = defaultdict(set)
    for row in rows:
        per_rule[row["rule"]].add(row["visit"])
    stats = {rule: {"units_flagged": len(visits), "share": min(1.0, len(visits) / units) if units else None}
             for rule, visits in per_rule.items()}
    return rows, {"units": units, "rules": stats}


def assign_queues(rows: list[dict], stats: dict, cap: int) -> None:
    shared = {rule for rule, item in stats["rules"].items()
              if item["share"] is not None and item["share"] >= SHARED_SHARE and stats["units"] >= SHARED_MIN_UNITS}
    examples: Counter[str] = Counter()
    candidates = []
    for row in rows:
        if row["severity"] != "FAIL" and row["kind"] == "threshold":
            row["queue"] = "threshold"
        elif row["rule"] in shared:
            row["queue"] = "shared-cause"
            if examples[row["rule"]] < SHARED_EXAMPLES:
                examples[row["rule"]] += 1
                candidates.append(row)
        else:
            candidates.append(row)
    rarity = Counter(row["rule"] for row in candidates)
    candidates.sort(key=lambda row: (row["severity"] != "FAIL", row.get("queue") == "shared-cause",
                                     rarity[row["rule"]], row["target"]))
    for index, row in enumerate(candidates):
        if row.get("queue") == "shared-cause" and index >= cap:
            continue
        row["queue"] = "picture" if index < cap else "numbers"


def read_tsv(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def write_tsv(path: Path, rows: list[dict], fields=FIELDS) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n",
                                extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)


def merge_previous(rows: list[dict], previous: list[dict]) -> list[dict]:
    """Keep every filled field; flags that disappeared stay as resolved rows."""
    old = {(row.get("modality"), row.get("target"), row.get("rule")): row for row in previous}
    current = set()
    for row in rows:
        key = (row["modality"], row["target"], row["rule"])
        current.add(key)
        for field in FILLED:
            row[field] = (old.get(key) or {}).get(field, "")
    for key, row in old.items():
        if key not in current:
            rows.append({**row, "queue": "resolved"})
    return rows


def build(summary_path: Path, modalities: list[str], cap: int, out=None) -> list[Path]:
    out = out or sys.stdout
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    output = Path(summary.get("output") or summary_path.parent)
    written = []
    for route in summary.get("routes", []):
        if modalities and route.get("modality") not in modalities:
            continue
        rows, stats = route_rows(route, output)
        assign_queues(rows, stats, cap)
        destination = output / route["modality"] / "qc" / NAME
        if destination.is_file():
            rows = merge_previous(rows, read_tsv(destination))
        write_tsv(destination, rows)
        written.append(destination)
        queues = Counter(row["queue"] for row in rows)
        units = stats["units"]
        print(f"{route['modality']}: {units or 'unknown number of'} units, {len(rows)} flag rows "
              f"({', '.join(f'{name} {count}' for name, count in sorted(queues.items()))}) -> {destination}", file=out)
        ranked = sorted(stats["rules"].items(), key=lambda item: -item[1]["units_flagged"])
        for rule, item in ranked[:15]:
            share = item["share"]
            note = ""
            if share is not None and share >= SHARED_SHARE and units >= SHARED_MIN_UNITS:
                note = "  <- most of the dataset: find the shared cause from the numbers first"
            elif share is not None and share > RECALIBRATE_SHARE:
                note = "  <- over 10%: look at the distribution before trusting this rule"
            share_text = f"{share:.0%}" if share is not None else "?"
            print(f"  {item['units_flagged']:5d} ({share_text:>4}) {rule[:110]}{note}", file=out)
        if len(ranked) > 15:
            print(f"  ... {len(ranked) - 15} more rules in the worksheet", file=out)
    if not written:
        print("no matching routes in the QC summary", file=out)
    return written


def needs_review(row: dict) -> bool:
    return row.get("queue") != "resolved" and (row.get("severity") == "FAIL" or
                                               row.get("kind") in ("picture", "unknown"))


def check(paths: list[Path], cap: int, project: str = "", out=None) -> int:
    out = out or sys.stdout
    problems, commands, viewed = [], [], 0
    for path in paths:
        modality_root = path.resolve().parent.parent
        output = modality_root.parent
        modality = modality_root.name
        for number, row in enumerate(read_tsv(path), start=2):
            where = f"{path.name}:{number} {row.get('target')} [{row.get('rule', '')[:60]}]"
            verdict, note = row.get("verdict", "").strip(), row.get("note", "").strip()
            decision = row.get("suggested_decision", "").strip()
            if note.startswith(PREFIXES[0]):
                viewed += 1
            if needs_review(row):
                if verdict not in VERDICTS:
                    problems.append(f"{where}: verdict must be ok, check or fail")
                if not note.startswith(PREFIXES):
                    problems.append(f"{where}: note must start with '[picture reviewed]' or '[picture not viewed]'")
            elif verdict and verdict not in VERDICTS:
                problems.append(f"{where}: unknown verdict {verdict!r}")
            if decision and decision not in DECISIONS:
                problems.append(f"{where}: suggested_decision must be accept, rerun, exclude or empty")
            evidence = [item.strip() for item in row.get("evidence", "").split(";") if item.strip()]
            for item in evidence:
                if not item.startswith(modality + "/") or not (output / item).is_file():
                    problems.append(f"{where}: evidence {item} is not an existing file under {modality}/")
            if decision in DECISIONS and project and len(row["target"]) > 80:
                commands.append(f"# {row['target']}: target longer than 80 characters; record it by hand with a "
                                "shorter unique run label (never the visit label, which would cover every run)")
            elif decision in DECISIONS and project:
                parts = ["./run.sh", "review", project, "--modality", modality, "--target", row["target"],
                         "--decision", decision, "--note", note]
                for item in evidence:
                    parts += ["--evidence", item]
                commands.append(" ".join(shlex.quote(part) for part in parts))
        left_out = modality_root / "left_out.tsv"
        if left_out.is_file():
            for row in read_tsv(left_out):
                if not row.get("reason", "").strip():
                    problems.append(f"{left_out}: {row.get('participant_id')} {row.get('session_id')} has no reason")
    if viewed > cap:
        problems.append(f"{viewed} pictures viewed, over the budget of {cap}: judge the rest from the numbers")
    for problem in problems:
        print(f"PROBLEM {problem}", file=out)
    print(f"{len(problems)} problem(s); {viewed} picture(s) viewed (budget {cap})", file=out)
    if commands:
        print("# draft decisions for the researcher to confirm and run:", file=out)
        for command in commands:
            print(command, file=out)
    return 1 if problems else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    sub = parser.add_subparsers(dest="command", required=True)
    one = sub.add_parser("build", help="write the review worksheets from qc_summary.json")
    one.add_argument("summary", type=Path)
    one.add_argument("--modality", action="append", default=[])
    one.add_argument("--cap", type=int, default=40, help="picture budget per modality (default 40)")
    two = sub.add_parser("check", help="validate filled worksheets and print draft review commands")
    two.add_argument("worksheets", type=Path, nargs="+")
    two.add_argument("--cap", type=int, default=40)
    two.add_argument("--commands", metavar="PROJECT_TOML", default="",
                     help="print draft ./run.sh review commands with this project file")
    args = parser.parse_args(argv)
    if args.command == "build":
        return 0 if build(args.summary, args.modality, args.cap) else 1
    return check(args.worksheets, args.cap, args.commands)


if __name__ == "__main__":
    sys.exit(main())
