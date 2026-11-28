#!/usr/bin/env python3
"""Choose the pilot rows of a DWI dataset (run_all.sh PILOT=<n>), after the fMRI pipeline's select_pilot_sessions.py.
usage: select_pilot_rows.py <sessions.tsv> <preflight.tsv> <n> [rows=1,2,...]   -> prints comma-separated rows
One row of every kind the pre-flight found, so the pilot meets the dataset's difficult cases first: a multi-shell scan
(MSMT), a scan with a distortion-correction source (field map or reverse phase encoding), a session with several T1w,
a session with several DWI runs; the rest are spread evenly over the dataset (typical scans). Rows with pre-flight
ERRORs are never chosen. Sessions of one subject are allowed (they test --session-id).
"""
import csv
import sys

cfg, pf, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
allowed = [int(x) for x in (sys.argv[4] if len(sys.argv) > 4 else "").split(",") if x]
nrows = sum(1 for l in open(cfg) if l.strip()) - 1
rows = allowed or list(range(1, nrows + 1))
info = {}
try:
    for f in csv.DictReader(open(pf), delimiter="\t"):
        info.setdefault(int(f["row"]), []).append(f)
except FileNotFoundError:
    pass
bad = {r for r, fs in info.items() if any(f["level"] == "ERROR" for f in fs)}
rows = [r for r in rows if r not in bad]
kinds = [lambda fs: any(f["code"] == "shells" and not f["message"].startswith(("0 ", "1 ")) for f in fs),
         lambda fs: any(f["code"] == "sdc_source" and not f["message"].startswith("none") for f in fs),
         lambda fs: any(f["code"] == "multiple_t1w" for f in fs),
         lambda fs: any(f["code"] == "multiple_dwi" for f in fs)]
pick = []
for k in kinds:
    r = next((r for r in rows if r not in pick and k(info.get(r, []))), None)
    if r is not None and len(pick) < n:
        pick.append(r)
rest = [r for r in rows if r not in pick]
while len(pick) < n and rest:
    step = max(1, len(rest) // (n - len(pick) + 1))
    r = rest[min(len(rest) - 1, step - 1)]
    pick.append(r); rest.remove(r)
print(",".join(map(str, sorted(pick))))
