#!/usr/bin/env python3
"""Row lists of a sessions config (common/, used by the DWI and FLAIR pipelines' lib/common.sh: ROWS=<file> and the
exclusion file; any config whose first two columns are sub and ses). System python3, no container. Prints one comma list.

  row_lists.py rows <file>                 ROWS=<file>: the config rows listed in a file
  row_lists.py excluded <config> <file> [<step>]
                                           the rows of <config> listed in its exclusion file: without <step> the
                                           rows excluded as a whole session; with <step> also the rows excluded
                                           from that step only

ROWS file (2026-11-10): one row number per line, or a table with a header and a "row" column (else its first column);
tab, comma or space separated; blank lines and lines starting with # are skipped. Without a header, a tab-separated
line gives its first column and a plain list ("1,2,3" or "1 2 3") gives all its numbers.

Exclusion file (default <config without .tsv>_excluded.tsv, e.g. config/ExampleStudy_sessions_excluded.tsv; env
EXCLUDED_SESSIONS=<file> overrides): sessions that get no new job from any step (run_all.sh, the retries of earlier
rounds, the relay, every submit script), e.g. data held for a person's decision. Results that already exist are kept
and still reported, aggregated and packaged (only unprocessable data are left out, never processed data).
Tab-separated with a header; a session is named by "row" (config row) or by "sub" + "ses" (with or without the sub- /
ses- prefix; also subject / subject_id / participant_id and session / session_id); every other column (e.g. reason)
is kept for the reader. Without a header, a line is "<row>" or "<sub> <ses> [reason]". An entry that matches no row
of the config is reported on stderr; a malformed file stops with exit status 2.
One step only (2026-11-12, ExampleStudy DWI row 1133: MRtrix failed every time, its DSI Studio results were fine, and leaving
out the whole session would have lost them): an optional "step" column (header form only) names the one step the row
gets no new job from; empty or "all" = the whole session as before. Step names are the pipeline's own (DWI: qsiprep,
freesurfer, dsi, mrtrix, sc; see its README). Several steps of one row: one line per step.
"""
import csv
import re
import sys

SUB_COLS = ("sub", "subject", "subject_id", "participant_id")
SES_COLS = ("ses", "session", "session_id")


def die(msg):
    sys.stderr.write("row_lists.py: " + msg + "\n")
    sys.exit(2)


def data_lines(path):
    try:
        with open(path, errors="replace") as fh:
            return [l.rstrip("\n\r") for l in fh if l.strip() and not l.lstrip().startswith("#")]
    except OSError as e:
        die("cannot read %s: %s" % (path, e))


def split(line):
    return [x.strip() for x in (line.split("\t") if "\t" in line else re.split(r"[,\s]+", line.strip())) if x.strip()]


def rows_file(path):
    lines = data_lines(path)
    if not lines:
        die("%s lists no rows" % path)
    head = [h.lower() for h in split(lines[0])]
    col, table, out = 0, False, []
    if "row" in head:
        col, table, lines = head.index("row"), True, lines[1:]
    elif not head[0].isdigit():
        table, lines = True, lines[1:]          # a header without a "row" column: first column
    for n, l in enumerate(lines, 1):
        f = split(l)
        if not table and "\t" not in l and all(x.isdigit() for x in f):
            out += f                            # a plain list: "1,2,3" or "1 2 3"
        elif len(f) > col and f[col].isdigit():
            out.append(f[col])
        else:
            die("%s line %d: no row number in column %d (%r)" % (path, n, col + 1, l[:80]))
    if not out:
        die("%s lists no rows" % path)
    return [str(int(x)) for x in out if int(x) > 0]


def strip(x, pre):
    return x[len(pre):] if x.startswith(pre) else x


def excluded(config, path, step=""):
    with open(config) as fh:
        cfg = [l.rstrip("\n").split("\t") for l in fh if l.strip()][1:]
    by_key = {}
    for i, f in enumerate(cfg, 1):
        by_key.setdefault((f[0], f[1]), []).append(str(i))
    lines = data_lines(path)
    if not lines:
        return []
    head = [h.strip().lower() for h in lines[0].split("\t")]
    entries = []                                # (description, row or None, sub, ses, step or "")
    if "row" in head or (set(head) & set(SUB_COLS) and set(head) & set(SES_COLS)):
        rd = csv.DictReader(lines, delimiter="\t")
        rd.fieldnames = [h.strip().lower() for h in rd.fieldnames]
        sc = next((c for c in SUB_COLS if c in rd.fieldnames), None)
        ec = next((c for c in SES_COLS if c in rd.fieldnames), None)
        for n, d in enumerate(rd, 2):
            r = (d.get("row") or "").strip()
            s, e = (d.get(sc) or "").strip() if sc else "", (d.get(ec) or "").strip() if ec else ""
            if not r and not (s and e):
                die("%s line %d: needs a row or sub + ses" % (path, n))
            if r and not r.isdigit():
                die("%s line %d: row %r is not a number" % (path, n, r))
            st = (d.get("step") or "").strip().lower()
            if st == "all":
                st = ""
            if st and not re.fullmatch(r"[a-z0-9_]+", st):
                die("%s line %d: step %r is not a step name" % (path, n, st))
            entries.append(("line %d" % n, r or None, s, e, st))
    else:
        for n, l in enumerate(lines, 1):
            f = split(l)
            if n == 1 and f[0].lower() in ("row",) + SUB_COLS:
                continue                        # a header that is not tab-separated
            if len(f) == 1 and f[0].isdigit():
                entries.append(("line %d" % n, f[0], "", "", ""))
            elif len(f) >= 2:
                entries.append(("line %d" % n, None, f[0], f[1], ""))
            else:
                die("%s line %d: expected <row> or <sub> <ses> [reason] (%r)" % (path, n, l[:80]))
    out = []
    step = (step or "").strip().lower()
    for desc, r, s, e, st in entries:
        if st and st != step:
            continue                            # excluded from another step only
        if r:
            if int(r) < 1 or int(r) > len(cfg):
                sys.stderr.write("row_lists.py: %s %s: row %s is not in %s (%d rows)\n" % (path, desc, r, config, len(cfg)))
                continue
            if s and e and (strip(s, "sub-"), strip(e, "ses-")) != tuple(cfg[int(r) - 1][:2]):
                die("%s %s: row %s is sub-%s ses-%s in %s, not %s %s" % (path, desc, r, cfg[int(r) - 1][0],
                                                                         cfg[int(r) - 1][1], config, s, e))
            out.append(str(int(r)))
        else:
            m = by_key.get((strip(s, "sub-"), strip(e, "ses-")))
            if m:
                out += m
            else:
                sys.stderr.write("row_lists.py: %s %s: sub-%s ses-%s is not in %s\n"
                                 % (path, desc, strip(s, "sub-"), strip(e, "ses-"), config))
    return out


def main():
    if len(sys.argv) == 3 and sys.argv[1] == "rows":
        out = rows_file(sys.argv[2])
    elif len(sys.argv) in (4, 5) and sys.argv[1] == "excluded":
        out = excluded(sys.argv[2], sys.argv[3], sys.argv[4] if len(sys.argv) == 5 else "")
    else:
        die("usage: row_lists.py rows <file> | row_lists.py excluded <config> <file> [<step>]")
    print(",".join(sorted(set(out), key=int)))


if __name__ == "__main__":
    main()
