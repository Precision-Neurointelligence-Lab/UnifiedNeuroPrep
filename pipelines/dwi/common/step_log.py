#!/usr/bin/env python3
"""Plain-language processing log of a dataset run, and the step notes it is built from (common/README.md rule 12).

The notes (common/step_notes.txt) say for every processing step why it is there, what it does (numbered sub-steps),
what it produces, what it changes in the images or numbers and, where it matters, its main limitation, in words a
clinician or an imaging physicist can follow. They are
used in three places: the processing log (this script, called by every pipeline while it runs), the pipeline guide
(docs/README.html, section "What each step does to the signal") and the talk page (docs/showcase.html).

  step_log.py log --pipeline fmri --log <DS>_processing_log.md --dataset <DS> --step <key> [--event done]
                  [--detail "text"]...
      Appends one entry: time, step, event, the details given. The first time a step appears in a log file, its
      notes follow, so the log explains itself once and stays short afterwards. Never fails the caller: every error is printed as a warning and the exit code is 0. Safe when
      several jobs write to the same log (file lock).
  step_log.py html --pipeline fmri         the table of the pipeline guide (HTML, printed)
  step_log.py readme <README.html>         rewrites every <!-- step-notes:<pipeline> --> ... <!-- /step-notes:<pipeline> -->
                                           block of the guide with that table (only the marked blocks change)
  step_log.py json                         all notes as JSON (build_showcase.py)
  step_log.py check                        parse the notes and report problems (exit 1 on any)
Events: planned, submitted, started, done, warning, stopped, info. Python 3.6+, standard library only.
"""
import argparse
import datetime
import html
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
NOTES = os.environ.get("STEP_NOTES", os.path.join(HERE, "step_notes.txt"))
FIELDS = ["step", "title", "part_of", "why", "does", "output", "signal", "limit", "short_signal", "short_limit", "guide"]
PIPELINES = {"all": "all pipelines", "fmri": "resting-state fMRI + sMRI", "dwi": "DWI", "flair": "FLAIR / WMH"}
EVENTS = ["planned", "submitted", "started", "done", "warning", "stopped", "info"]
LABELS = [("output", "Output"), ("signal", "Signal"), ("limit", "Limitation")]


def load(path=NOTES):
    """-> ordered list of note dicts (keys: id, pipeline, key + FIELDS)."""
    notes, cur, last = [], None, None
    with open(path, encoding="utf-8") as fh:
        for n, raw in enumerate(fh, 1):
            line = raw.rstrip("\n")
            if not line.strip() or line.startswith("#"):
                continue
            m = re.match(r"^\[([a-z]+):([a-z0-9_]+)\]\s*$", line)
            if m:
                cur = {"id": "%s:%s" % m.groups(), "pipeline": m.group(1), "key": m.group(2)}
                cur.update({f: "" for f in FIELDS})
                cur["does"] = []
                notes.append(cur)
                last = None
                continue
            if cur is None:
                raise ValueError("%s line %d: text before the first [pipeline:key] block" % (path, n))
            if last == "does" and line.startswith("  - "):
                cur["does"].append(line[4:].strip())
                continue
            if line.startswith("  ") and last:
                if last == "does":
                    if not cur["does"]:
                        raise ValueError("%s line %d: 'does:' items start with '  - '" % (path, n))
                    cur["does"][-1] = (cur["does"][-1] + " " + line.strip()).strip()
                else:
                    cur[last] = (cur[last] + " " + line.strip()).strip()
                continue
            m = re.match(r"^([a-z_]+):\s?(.*)$", line)
            if not m or m.group(1) not in FIELDS:
                raise ValueError("%s line %d: expected '<field>: text' with a field of %s" % (path, n, FIELDS))
            last = m.group(1)
            if last == "does":
                if m.group(2).strip():
                    raise ValueError("%s line %d: write the 'does:' items on their own '  - ' lines" % (path, n))
            else:
                cur[last] = m.group(2).strip()
    return notes


def problems(notes):
    out, ids = [], {}
    for x in notes:
        if x["id"] in ids:
            out.append("duplicate block " + x["id"])
        ids[x["id"]] = x
        if x["pipeline"] not in PIPELINES:
            out.append("%s: unknown pipeline (known: %s)" % (x["id"], ", ".join(PIPELINES)))
        if not x["title"]:
            out.append(x["id"] + ": no title")
    for x in notes:
        kids = parts(notes, x)
        if x["part_of"] and "%s:%s" % (x["pipeline"], x["part_of"]) not in ids:
            out.append("%s: part_of %s does not exist" % (x["id"], x["part_of"]))
        need = ("why", "does", "output", "signal") + (() if x["part_of"] else ("short_signal",))
        if kids:
            need = ("short_signal",)
        miss = [f for f in need if not x[f]]
        if miss:
            out.append("%s: missing %s" % (x["id"], ", ".join(miss)))
        if bool(x["limit"]) != bool(x["short_limit"]) and not x["part_of"] and not kids:
            out.append("%s: limit and short_limit go together (both or neither)" % x["id"])
    return out


def parts(notes, x):
    return [y for y in notes if y["pipeline"] == x["pipeline"] and y["part_of"] == x["key"]]


def find(notes, pipeline, key):
    for p in (pipeline, "all"):
        for x in notes:
            if x["pipeline"] == p and x["key"] == key:
                return x
    return None


def explained(notes, x):
    """The notes printed for step x: its parts when it has any, else itself."""
    return parts(notes, x) or [x]


# ---------------------------------------------------------------- the processing log

def log_header(dataset, pipeline):
    return ("# %s: processing log (%s)\n\n"
            "Written by the pipeline while it runs, in plain words: what was done to this dataset, when, and how many "
            "sessions it reached. The first time a step appears, its notes follow: what it does, what changes in the "
            "data, why it matters, and its limitation. The detailed records stay in the pipeline's reports and QC "
            "tables (named in the entries). Notes: common/step_notes.txt of the pipeline; the same text is in the "
            "pipeline guide, section \"What each step does to the signal\".\n"
            % (dataset or "dataset", PIPELINES.get(pipeline, pipeline)))


def note_md(x):
    head = "%s %s" % (x["step"], x["title"]) if x["step"] and x["step"] != "-" else x["title"]
    lines = ["> **%s.** %s" % (head, x["why"]), ">"]
    lines += ["> %d. %s" % (i, d) for i, d in enumerate(x["does"], 1)]
    lines.append(">")
    lines += ["> **%s:** %s  " % (lab, x[f]) for f, lab in LABELS if x[f]]
    lines[-1] = lines[-1].rstrip()
    return "\n".join(lines)


def write_log(a):
    notes = load()
    x = find(notes, a.pipeline, a.step)
    title = ("%s %s" % (x["step"], x["title"]) if x["step"] and x["step"] != "-" else x["title"]) if x else a.step
    if x is None:
        print("step_log: WARNING no notes for %s:%s in %s (entry written without them)" % (a.pipeline, a.step, NOTES),
              file=sys.stderr)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    host = os.environ.get("SLURM_JOB_ID")
    entry = ["", "## %s · %s: %s%s" % (stamp, title, a.event, " (job %s)" % host if host else "")]
    entry += ["- " + d.strip() for d in (a.detail or []) if d and d.strip()]
    d = os.path.dirname(os.path.abspath(a.log))
    os.makedirs(d, exist_ok=True)
    import fcntl
    with open(a.log, "a+", encoding="utf-8") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0)
        old = fh.read()
        marker = "<!-- explained: %s -->" % (x["id"] if x else a.step)
        out = []
        if not old.strip():
            out.append(log_header(a.dataset, a.pipeline))
        out += entry
        if x is not None and marker not in old:
            out.append("")
            out += [note_md(y) + "\n>" for y in explained(notes, x)]
            out[-1] = out[-1][:-2]
            out.append(marker)
        fh.seek(0, 2)
        fh.write("\n".join(out) + "\n")
        fh.flush()
        fcntl.flock(fh, fcntl.LOCK_UN)


# ---------------------------------------------------------------- the pipeline guide table

def rows_for(notes, pipeline):
    """Main steps of the pipeline (+ shared steps), parts in place of a main step that has parts."""
    order = [x for x in notes if x["pipeline"] == pipeline and not x["part_of"] and x["guide"] != "no"]
    shared = {x["key"]: x for x in notes if x["pipeline"] == "all"}
    out = [shared["dicom"]] if "dicom" in shared else []
    for x in order:
        out += explained(notes, x)
    if "deliver" in shared:
        out.append(shared["deliver"])
    return out


def table_html(pipeline):
    notes = load()
    e = html.escape
    rows = ['<table class="signal-notes">',
            "<tr><th>Step</th><th>What it does</th><th>Output</th><th>Signal</th><th>Limitation</th></tr>"]
    for x in rows_for(notes, pipeline):
        num = "" if x["step"] in ("", "-") else '<span class="muted">%s</span> ' % e(x["step"])
        does = "<ol>%s</ol>" % "".join("<li>%s</li>" % e(d) for d in x["does"])
        rows.append('<tr><td><b>%s%s</b><br><span class="muted">%s</span></td><td>%s</td><td>%s</td><td>%s</td><td>%s</td></tr>'
                    % (num, e(x["title"]), e(x["why"]), does, e(x["output"]), e(x["signal"]),
                       e(x["limit"]) if x["limit"] else '<span class="muted">-</span>'))
    rows.append("</table>")
    return "\n".join(rows)


def update_readme(path):
    with open(path, encoding="utf-8") as fh:
        text = fh.read()
    pat = re.compile(r"(<!-- step-notes:([a-z]+)[^>]*-->\n)(.*?)(<!-- /step-notes:\2 -->)", re.S)
    found = []

    def rep(m):
        found.append(m.group(2))
        return m.group(1) + table_html(m.group(2)) + "\n" + m.group(4)
    new = pat.sub(rep, text)
    if not found:
        print("step_log: no <!-- step-notes:<pipeline> --> blocks in %s" % path, file=sys.stderr)
        return 1
    if new != text:
        tmp = path + ".part"
        with open(tmp, "w", encoding="utf-8") as fh:
            fh.write(new)
        os.chmod(tmp, os.stat(path).st_mode & 0o777)
        os.replace(tmp, path)
    print("step_log: %s blocks %s in %s" % ("rewrote" if new != text else "unchanged:", ", ".join(found), path))
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    lg = sub.add_parser("log")
    lg.add_argument("--pipeline", required=True, choices=sorted(PIPELINES))
    lg.add_argument("--log", required=True)
    lg.add_argument("--dataset", default="")
    lg.add_argument("--step", required=True)
    lg.add_argument("--event", default="done", choices=EVENTS)
    lg.add_argument("--detail", action="append")
    h = sub.add_parser("html")
    h.add_argument("--pipeline", required=True, choices=sorted(PIPELINES))
    r = sub.add_parser("readme")
    r.add_argument("path")
    sub.add_parser("json")
    sub.add_parser("check")
    a = ap.parse_args()
    if a.cmd == "log":
        try:
            write_log(a)
        except Exception as exc:   # the log must never stop a pipeline
            print("step_log: WARNING processing log not written (%s: %s)" % (type(exc).__name__, exc), file=sys.stderr)
        return 0
    if a.cmd == "html":
        print(table_html(a.pipeline))
        return 0
    if a.cmd == "readme":
        return update_readme(a.path)
    if a.cmd == "json":
        notes = load()
        print(json.dumps({x["id"]: dict(x, parts=[y["id"] for y in parts(notes, x)]) for x in notes}, indent=1))
        return 0
    if a.cmd == "check":
        notes = load()
        p = problems(notes)
        for s in p:
            print("PROBLEM " + s)
        print("%d notes, %d problems (%s)" % (len(notes), len(p), NOTES))
        return 1 if p else 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
