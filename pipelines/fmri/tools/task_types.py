#!/usr/bin/env python3
"""Resting state or task? One decision per BIDS task label of a dataset (lab rule 2026-11-03: the pre-flight infers
it, and asks a person when it cannot).

$DATA_ROOT/task_types.tsv, one row per task label:
  task_label  type  source  reason  n_runs  task_names  example
  type   rest     processed by the resting-state pipeline (rest_ in the Box version)
         task     task fMRI: left out of the resting-state pipeline, kept for the task pipeline (task_ prefix)
         exclude  not used at all (e.g. a resting run during which a movie was playing by mistake)
         unclear  the pre-flight could not decide: a person must write rest / task / exclude and set source=person
  source auto (written by the pre-flight; re-inferred every run) or person (a decision; never overwritten)
Who reads it: tools/check_raw_bids.py (writes it; ERROR task_type_unclear while any row is unclear, so run_all stops),
01_fmriprep/fmriprep_array.sbatch (BIDS filter: bold and sbref only with the rest labels), finish_sessions.py and
check_pilot.py (count only rest runs), make_box_package.py (refuses non-rest runs in the rest_ files).
Without the file every BOLD run is processed (datasets started before 2026-11-03).

Inference (label = BIDS task entity, names = TaskName values of its JSON sidecars):
  rest     label rest / resting / restingstate, optionally followed by a phase-encoding or eye condition
           (AP PA LR RL, eyesopen eyesclosed EO EC) or a number, and no TaskName that says something else
  task     a label that is clearly not rest (nback, mid, sst, faces, motor, ...) and no TaskName that mentions rest;
           also movie / film / naturalistic viewing (not rest)
  unclear  everything else, e.g. restfilm, restpre, rs, rsfmri, bold, func, task01, a rest label whose TaskName is a
           task, a task label whose TaskName mentions rest, or several different TaskNames for one label

  python3 task_types.py <task_types.tsv>      print the table and the labels the resting-state pipeline uses
"""
import csv
import re
import sys
from pathlib import Path

COLS = ["task_label", "type", "source", "reason", "n_runs", "task_names", "example"]
TYPES = ("rest", "task", "exclude", "unclear")
REST = re.compile(r"^rest(ing)?(state)?(ap|pa|lr|rl|eyesopen|eyesclosed|eo|ec)?\d*$")
MOVIE = re.compile(r"(movie|film|naturalistic|inscapes|video|tv)")
GENERIC = re.compile(r"^(rs|rsfmri|rsfc|rsbold|bold|func|fmri|scan|run|task|unknown|na|\d+|task\d+|t\d+|epi)$")


def _norm(x):
    return re.sub(r"[^a-z0-9]", "", str(x).lower())


def infer(label, names):
    """(type, reason) for one task label and the set of TaskName values of its runs."""
    lab, nn = _norm(label), {_norm(n) for n in names if n}
    rest_names = {n for n in nn if "rest" in n}
    if len(nn) > 1:
        return "unclear", f"several TaskName values {sorted(names)}"
    if REST.match(lab):
        if nn and not rest_names:
            return "unclear", f"rest label but TaskName {sorted(names)}"
        return "rest", "rest label" + (f", TaskName {sorted(names)}" if nn else "")
    if lab.startswith("rest"):
        return "unclear", f"rest label with an unknown suffix ({label}): read the dataset README"
    if GENERIC.match(lab):
        return "unclear", f"generic label {label!r}" + (f", TaskName {sorted(names)}" if nn else ", no TaskName")
    if rest_names:
        return "unclear", f"task label {label!r} but TaskName {sorted(names)}"
    if MOVIE.search(lab) or any(MOVIE.search(n) for n in nn):
        return "task", "movie / naturalistic viewing (not rest)"
    return "task", f"task label {label!r}" + (f", TaskName {sorted(names)}" if nn else "")


def read(path):
    """label -> row dict ({} when the file does not exist)."""
    p = Path(path)
    if not p.is_file():
        return {}
    with open(p) as fh:
        return {r["task_label"]: r for r in csv.DictReader(fh, delimiter="\t")}


def update(path, seen):
    """seen: label -> {"names": set, "n": int, "example": str}. Person rows are kept, auto rows re-inferred.
    Returns the rows written."""
    old = read(path)
    rows = {}
    for lab, v in sorted(seen.items()):
        o = old.get(lab)
        if o and o.get("source") == "person" and o.get("type") in TYPES[:3]:
            rows[lab] = {**o, "n_runs": str(v["n"]), "task_names": ";".join(sorted(v["names"])), "example": v["example"]}
        else:
            t, why = infer(lab, v["names"])
            rows[lab] = {"task_label": lab, "type": t, "source": "auto", "reason": why, "n_runs": str(v["n"]),
                         "task_names": ";".join(sorted(v["names"])), "example": v["example"]}
    for lab, o in old.items():       # decisions about labels no longer in the data stay on record
        rows.setdefault(lab, o)
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".part")
    with open(tmp, "w", newline="") as fh:
        w = csv.DictWriter(fh, COLS, delimiter="\t", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows[k] for k in sorted(rows))
    tmp.replace(p)
    return rows


def rest_labels(path):
    """Task labels the resting-state pipeline uses, or None when there is no decision file (= every BOLD run)."""
    rows = read(path)
    if not rows:
        return None
    return sorted(k for k, r in rows.items() if r.get("type") == "rest")


def label_of(name):
    m = re.search(r"(?:^|_)task-([A-Za-z0-9]+)", name)
    return m.group(1) if m else ""


def is_rest(name, path=None):
    """Does this BOLD file / run id belong to the resting-state pipeline? With a decision file: its type is rest;
    without: the task label starts with rest (rule before 2026-11-03)."""
    lab = label_of(name)
    labs = rest_labels(path) if path else None
    if labs is None:
        return lab.lower().startswith("rest")
    return lab in labs


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    for r in read(sys.argv[1]).values():
        print("\t".join(r.get(c, "") for c in COLS))
    print("resting-state pipeline uses:", rest_labels(sys.argv[1]))
