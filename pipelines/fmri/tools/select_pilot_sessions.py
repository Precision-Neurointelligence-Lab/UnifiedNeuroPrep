#!/usr/bin/env python3
"""
Choose the pilot sessions for run_all.sh PILOT=<n>: a few sessions that together cover what is most likely to break
or to need more resources, instead of the first n of the list.

Order of preference (each pick adds one session not chosen yet, until n are chosen):
  1. the session with the most T1w images (several T1w are averaged within the session)
  2. the session with the most BOLD volumes in total (longest runtime and memory)
  3. two sessions of one subject, if the list has subjects with several sessions (per-session separation)
  4. a session with field maps and one without, when the dataset has both kinds
  5. an anatomy-only session (no BOLD), if there is one
  6. the session with the median number of BOLD volumes (a typical case)
Input: the session list written by submit_fmriprep.sh ("<sub> <ses> <n_bold>" per line).
Output: the same format, plus one "# reason" comment per session on stdout.
Usage: select_pilot_sessions.py --bids <BIDS_DIR> --session-list <list> --n <n> --out <file>
"""
import argparse
import gzip
import struct
from collections import defaultdict
from pathlib import Path


def n_volumes(path):
    with gzip.open(path, "rb") as fh:
        h = fh.read(352)
    dim = struct.unpack("<8h", h[40:56])
    return dim[4] if dim[0] >= 4 else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bids", required=True)
    ap.add_argument("--session-list", required=True)
    ap.add_argument("--n", type=int, default=3)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    bids = Path(a.bids)
    rows = []
    for line in open(a.session_list):
        p = line.split()
        if len(p) < 3:
            continue
        sub, ses, nb = p[0], p[1], int(p[2])
        d = bids / f"sub-{sub}" / f"ses-{ses}"
        bolds = sorted((d / "func").glob("*_bold.nii.gz"))
        vols = 0
        for b in bolds:
            try:
                vols += n_volumes(b)
            except (OSError, EOFError, struct.error):
                pass
        rows.append(dict(sub=sub, ses=ses, n_bold=nb, n_t1=len(list((d / "anat").glob("*_T1w.nii.gz"))),
                         vols=vols, fmap=any((d / "fmap").glob("*.nii*")), line=line.rstrip("\n")))
    if not rows:
        raise SystemExit("empty session list")
    picks, why = [], {}

    def add(r, reason):
        k = (r["sub"], r["ses"])
        if k in why or len(picks) >= a.n:
            return False
        picks.append(r); why[k] = reason
        return True

    add(max(rows, key=lambda r: (r["n_t1"], r["vols"])), "most T1w images")
    add(max(rows, key=lambda r: (r["vols"], r["n_t1"])), "most BOLD volumes")
    by_sub = defaultdict(list)
    for r in rows:
        by_sub[r["sub"]].append(r)
    multi = [v for v in by_sub.values() if len(v) > 1]
    if multi:
        chosen = next((v for v in multi if any((r["sub"], r["ses"]) in why for r in v)), None)
        if chosen is None and a.n - len(picks) >= 2:
            chosen = max(multi, key=lambda v: sum(r["vols"] for r in v))
        if chosen is not None:
            for r in sorted(chosen, key=lambda r: r["ses"])[:2]:
                add(r, "second session of the same subject")
    kinds = {r["fmap"] for r in rows}
    if len(kinds) == 2:
        for want in (True, False):
            if not any(r["fmap"] == want for r in picks):
                add(next(r for r in rows if r["fmap"] == want), "with field maps" if want else "without field maps")
    anat = [r for r in rows if r["n_bold"] == 0]
    if anat:
        add(anat[0], "anatomy only")
    srt = sorted(rows, key=lambda r: r["vols"])
    for r in [srt[len(srt) // 2]] + rows:
        add(r, "typical session")
    with open(a.out, "w") as f:
        for r in picks:
            f.write(r["line"] + "\n")
    for r in picks:
        print(f"# pilot sub-{r['sub']} ses-{r['ses']}: {why[(r['sub'], r['ses'])]} "
              f"(T1w {r['n_t1']}, BOLD {r['n_bold']}, volumes {r['vols']}, fmap {'yes' if r['fmap'] else 'no'})")


if __name__ == "__main__":
    main()
