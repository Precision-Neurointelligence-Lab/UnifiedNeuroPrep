#!/usr/bin/env python3
"""Pilot report of a WMH dataset: per pilot session the Slurm result, run time and memory of the session job, the
time of each part (from the job log time stamps: start, LST-AI end, FreeSurfer end, regional statistics, QC, done),
the QC severity and the WMH volume, and a suggestion for the full run's time limit and memory.

  pilot_report.py --config <sessions.tsv> --logdir <LOG_DIR> --qc <qc dir> --out <md> [--rows 1,2,3]

Source: $LOG_DIR/pipeline_jobs.tsv (newest wmh_<DS> submission of each row), sacct, the job logs, qc_flags.tsv,
qc_sessions.tsv. Python 3.6 compatible.
"""
import argparse
import csv
import datetime as dt
import os
import re
import subprocess


def sacct(task):
    try:
        out = subprocess.run(["sacct", "-j", task, "-n", "-P", "-o", "JobID,State,Elapsed,MaxRSS,NodeList,AllocCPUS"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, universal_newlines=True, timeout=60).stdout
    except Exception:
        return {}
    res = {}
    for line in out.splitlines():
        f = line.split("|")
        if len(f) < 6:
            continue
        if f[0] == task:
            res.update(state=f[1], elapsed=f[2], node=f[4], cpus=f[5])
        if f[3]:
            kb = rss_kb(f[3])
            res["maxrss_gb"] = max(res.get("maxrss_gb", 0), kb / 1048576)
    return res


def rss_kb(s):
    m = re.match(r"([\d.]+)([KMGT]?)", s)
    if not m:
        return 0
    return float(m.group(1)) * {"": 1 / 1024, "K": 1, "M": 1024, "G": 1048576, "T": 1073741824}[m.group(2)]


def stamps(log):
    t = {}
    pat = {"start": r"\] \S+ row \d+ ", "lstai": r"LST-AI exit", "freesurfer": r"FreeSurfer exit",
           "stats": r"regional statistics$", "qc": r"per-session QC$", "done": r"done: "}
    try:
        for line in open(log, errors="replace"):
            m = re.match(r"\[(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)\]", line)
            if not m:
                continue
            for k, p in pat.items():
                if re.search(p, line.strip()):
                    t[k] = dt.datetime.strptime(m.group(1), "%Y-%m-%d %H:%M:%S")
    except OSError:
        pass
    return t


def hours(a, b):
    return "" if a is None or b is None else f"{(b - a).total_seconds() / 3600:.2f}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--logdir", required=True)
    ap.add_argument("--qc", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--rows", default="")
    a = ap.parse_args()
    conf = os.path.realpath(a.config)
    ds = re.sub(r"_sessions\.tsv$", "", os.path.basename(conf))
    rows = list(csv.DictReader(open(conf), delimiter="\t"))
    want = [int(x) for x in a.rows.split(",") if x.strip()] or list(range(1, len(rows) + 1))
    last = {}
    jt = os.path.join(a.logdir, "pipeline_jobs.tsv")
    if os.path.isfile(jt):
        for line in open(jt):
            f = line.rstrip("\n").split("\t")
            if len(f) >= 5 and f[1] == f"wmh_{ds}" and os.path.realpath(f[4]) == conf and f[3].startswith("rows "):
                for r in f[3][5:].split():
                    last[int(r)] = f[2]
    sev, vol = {}, {}
    qf = os.path.join(a.qc, "qc_flags.tsv")
    if os.path.isfile(qf):
        for r in csv.DictReader(open(qf), delimiter="\t"):
            sev[r["session"]] = (r["severity"], r["flags"])
    qs = os.path.join(a.qc, "qc_sessions.tsv")
    if os.path.isfile(qs):
        for r in csv.DictReader(open(qs), delimiter="\t"):
            vol[r["session"]] = r.get("wmh_mm3", "")
    lines = [f"# WMH pilot: {ds}", "", f"{dt.datetime.now():%Y-%m-%d %H:%M}, config {conf}", "",
             "| row | session | state | node | elapsed | max RSS GB | LST-AI h | FreeSurfer h | stats h | QC h | QC | WMH mm3 |",
             "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |"]
    el, mem, notes = [], [], []
    for r in want:
        c = rows[r - 1]
        tag = f"sub-{c['sub']}_ses-{c['ses']}"
        jid = last.get(r, "")
        s = sacct(f"{jid}_{r}") if jid else {}
        t = stamps(os.path.join(a.logdir, f"wmh_{ds}_{jid}_{r}.out")) if jid else {}
        st = t.get("start")
        mid = max([x for x in (t.get("lstai"), t.get("freesurfer")) if x], default=None)
        q = sev.get(tag, ("", ""))
        lines.append(f"| {r} | {tag} | {s.get('state', 'not submitted')} | {s.get('node', '')} | {s.get('elapsed', '')} | "
                     f"{s.get('maxrss_gb', 0):.1f} | {hours(st, t.get('lstai'))} | {hours(st, t.get('freesurfer'))} | "
                     f"{hours(mid, t.get('qc'))} | {hours(t.get('qc'), t.get('done'))} | {q[0]} | {vol.get(tag, '')} |")
        if q[1]:
            notes.append(f"- {tag}: {q[1]}")
        if s.get("state") == "COMPLETED" and st and t.get("done"):
            el.append((t["done"] - st).total_seconds() / 3600)
            mem.append(s.get("maxrss_gb", 0))
    lines.append("")
    if el:
        lines.append(f"Finished pilot sessions: {len(el)}; longest {max(el):.1f} h, max memory {max(mem):.1f} GB. "
                     f"Suggested for the full run: TIME_LIMIT {int(max(el) * 1.5) + 2}:00:00, MEM {int(max(mem) * 1.5) + 4}G "
                     "(the array right-sizes itself later; set them as env for run_all.sh).")
    else:
        lines.append("No pilot session finished: read the logs / the failure review before the full run.")
    if notes:
        lines += ["", "QC flags:", *notes]
    lines += ["", "Next: look at the QC figures and qc_report.html / reg_qc.html; then run_all.sh without PILOT runs the rest."]
    with open(a.out, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
