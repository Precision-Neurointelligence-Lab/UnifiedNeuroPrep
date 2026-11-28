#!/usr/bin/env python3
"""Pre-flight of the raw T1w + FLAIR of a sessions config, before anything is submitted (run_all.sh).

  check_raw_flair.py <sessions.tsv> --report <tsv> [--rows 1,2,3] [--selection <DS>_input_selection.tsv]
                     [--bids <BIDS_DIR>] [--validator-json <bids-validator --json output>]

Is it valid BIDS: run_all.sh runs the official bids-validator (1.14, from the lab's fMRIPrep image, --ignoreNiftiHeaders:
file names, sidecars and dataset files; the headers are checked here) and this script sorts its findings:
    bids_error_image  (ERROR) a validator ERROR names the session's chosen T1w or FLAIR (or its sidecar)
    bids_error_other  (INFO, once per dataset) validator ERRORs about other files (func, dwi, top-level extras):
                      they do not affect this pipeline, but the dataset is not valid BIDS (listed, never blocking)
    bids_warning      (INFO, once per dataset) validator warnings, counted by code
plus its own BIDS checks of the chosen images:
    bids_name_mismatch (ERROR) the sub- / ses- in the file name differ from its folders
    bids_bad_name      (WARN)  the file name does not follow sub-<label>[_ses-<label>][_<key>-<value>...]_<suffix>
    bad_sidecar        (WARN)  the image's JSON sidecar is not valid JSON
    no_dataset_description (WARN) <BIDS_DIR>/dataset_description.json missing or not valid JSON
Then reads NIfTI headers and, for .nii.gz, the 4-byte gzip trailer (uncompressed size), never the image data, so it is
cheap enough for a login node. One line per finding in the report: row, sub, ses, image, severity, code, detail.
  ERROR (the session is left out of the submission and listed as not processed):
    unreadable        the header cannot be read
    truncated         the file is shorter than its header says (.nii) or the gzip trailer says too few bytes (.nii.gz;
                      a cut .nii.gz often has a random trailer, so this misses many: see gzip)
    gzip              (--gzip-test, as the fMRI / DWI pre-flights) the file does not decompress completely; without it
                      the session job tests its own two images first (01_wmh/wmh_session.sbatch) and stops there
    no_orientation    qform and sform codes are both 0 (LST-AI, FLIRT and FreeSurfer would guess the orientation)
    not_3d            more than one volume
  WARN (processed; listed in the known issues):
    flair_2d          FLAIR slices thicker than 2 mm: LST-AI was trained on 3D FLAIR, WMH of 2D FLAIR are less reliable
    t1_low_res        T1w voxels above 1.5 mm (FreeSurfer surfaces and the bullseye layers are less reliable)
  INFO:
    several_candidates  the session had several T1w or FLAIR images; the one chosen is in the input selection table
Prints the summary, and as its last line ERROR_ROWS=<comma list> (empty when none).
Needs nibabel (the lab's shared venv).
"""
import argparse
import csv
import gzip
import json
import os
import re
import struct
import sys

BIDS_NAME = re.compile(r"^sub-(?P<sub>[A-Za-z0-9]+)(_ses-(?P<ses>[A-Za-z0-9]+))?(_[a-z]+-[A-Za-z0-9]+)*_(T1w|FLAIR)\.nii(\.gz)?$")


def bids_checks(path, sub, ses):
    """Own checks of a chosen image: name, folders, sidecar."""
    out = []
    name = os.path.basename(path)
    m = BIDS_NAME.match(name)
    if not m:
        out.append(("WARN", "bids_bad_name", name))
    else:
        parts = path.split(os.sep)
        if m.group("sub") != sub or f"sub-{m.group('sub')}" not in parts:
            out.append(("ERROR", "bids_name_mismatch", f"sub-{m.group('sub')} in the name, row sub-{sub}"))
        if m.group("ses") and (m.group("ses") != ses or f"ses-{m.group('ses')}" not in parts):
            out.append(("ERROR", "bids_name_mismatch", f"ses-{m.group('ses')} in the name, row ses-{ses}"))
    side = re.sub(r"\.nii(\.gz)?$", ".json", path)
    if os.path.isfile(side):
        try:
            json.load(open(side))
        except Exception as e:
            out.append(("WARN", "bad_sidecar", f"{os.path.basename(side)}: {str(e)[:120]}"))
    return out


def validator_issues(path):
    """(errors {relative path: [code key]}, other error summary list, warning summary list) of bids-validator --json."""
    try:
        d = json.load(open(path))
    except Exception as e:
        return None, [f"bids-validator output unreadable ({str(e)[:100]})"], []
    per_file, other, warn = {}, [], []
    for i in d.get("issues", {}).get("errors", []):
        files = [((f or {}).get("file") or {}).get("relativePath") for f in (i.get("files") or [])]
        files = [f for f in files if f]
        for f in files:
            per_file.setdefault(f.lstrip("/"), []).append(i.get("key", str(i.get("code"))))
        other.append((i.get("key", str(i.get("code"))), len(files), files[0] if files else ""))
    for i in d.get("issues", {}).get("warnings", []):
        warn.append((i.get("key", str(i.get("code"))), len(i.get("files") or [])))
    return per_file, other, warn


def gzip_ok(path):
    try:
        with gzip.open(path, "rb") as f:
            while f.read(1 << 24):
                pass
        return True
    except Exception:
        return False


def check(path, gzip_test=False):
    """[(severity, code, detail)] and the header (or None)."""
    import nibabel as nib
    out = []
    try:
        img = nib.load(path)
        h = img.header
    except Exception as e:
        return [("ERROR", "unreadable", str(e)[:200])], None
    shp = h.get_data_shape()
    try:
        nvox = 1
        for s_ in shp:
            nvox *= int(s_)
        # some writers leave vox_offset at 0 in single-file NIfTI: the data still start after the header (+ 4-byte
        # extension flag), e.g. 352 bytes for NIfTI-1 (ExampleStudy 2026-11-10)
        off = max(int(h.get_data_offset()), int(h["sizeof_hdr"]) + 4)
        need = off + int(h.get_data_dtype().itemsize) * nvox
    except Exception:
        need = 0
    try:
        if path.endswith(".gz"):
            with open(path, "rb") as fh:
                magic = fh.read(2)
                fh.seek(-4, os.SEEK_END)
                isize = struct.unpack("<I", fh.read(4))[0]
            if magic != b"\x1f\x8b":
                out.append(("ERROR", "truncated", "not a gzip file"))
            elif need and need < (1 << 32) and isize < need:
                out.append(("ERROR", "truncated", f"gzip holds {isize} bytes, header needs {need}"))
        elif need and os.path.getsize(path) < need:
            out.append(("ERROR", "truncated", f"{os.path.getsize(path)} bytes, header needs {need}"))
    except OSError as e:
        out.append(("ERROR", "unreadable", str(e)[:200]))
    if gzip_test and path.endswith(".gz") and not any(c == "truncated" for _, c, _ in out) and not gzip_ok(path):
        out.append(("ERROR", "gzip", "does not decompress completely (truncated)"))
    q, s = int(h["qform_code"]), int(h["sform_code"])
    if q == 0 and s == 0:
        out.append(("ERROR", "no_orientation", "qform_code = sform_code = 0"))
    if len(shp) > 3 and int(shp[3]) > 1:
        out.append(("ERROR", "not_3d", f"shape {tuple(int(x) for x in shp)}"))
    return out, h


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--report", required=True)
    ap.add_argument("--rows", default="")
    ap.add_argument("--selection", default="")
    ap.add_argument("--bids", default="")
    ap.add_argument("--validator-json", default="")
    ap.add_argument("--gzip-test", action="store_true", help="decompress every chosen .nii.gz completely")
    a = ap.parse_args()
    try:   # run_all.sh passes a comma list (lib/common.sh normalize_rows turns ROWS=<file> into one)
        want = set(int(x) for x in a.rows.split(",") if x.strip())
    except ValueError:
        ap.error(f"--rows must be config rows like 1,3,7 (got {a.rows[:80]!r}); for a file use ROWS=<file> in run_all.sh")
    rows = list(csv.DictReader(open(a.config), delimiter="\t"))
    multi = set()
    if a.selection and os.path.isfile(a.selection):
        for r in csv.DictReader(open(a.selection), delimiter="\t"):
            if int(r["n_t1w"] or 0) > 1 or int(r["n_flair"] or 0) > 1:
                multi.add((r["sub"], r["ses"]))
    found, err_rows = [], []
    bids = os.path.realpath(a.bids) if a.bids else ""
    if bids:
        try:
            json.load(open(os.path.join(bids, "dataset_description.json")))
        except Exception as e:
            found.append(["", "", "", os.path.join(bids, "dataset_description.json"), "WARN", "no_dataset_description", str(e)[:120]])
    per_file, used, val_other = {}, set(), []
    if a.validator_json:
        per_file, val_other, val_warn = validator_issues(a.validator_json)
        if per_file is None:
            found.append(["", "", "", a.validator_json, "INFO", "bids_validator_not_run", val_other[0]])
            per_file, val_other = {}, []
        else:
            for key, n in val_warn:
                found.append(["", "", "", "", "INFO", "bids_warning", f"{key}: {n} files"])
    for i, r in enumerate(rows, 1):
        if want and i not in want:
            continue
        bad = False
        for kind in ("t1", "flair"):
            res = bids_checks(r[kind], r["sub"], r["ses"])
            if bids and per_file:
                # config paths = <resolved BIDS dir>/sub-X/... (make_config.py); image links of a view are not followed
                rel = os.path.relpath(r[kind], bids)
                side = re.sub(r"\.nii(\.gz)?$", ".json", rel)
                for f in (rel, side):
                    if f in per_file:
                        used.add(f)
                        res.append(("ERROR", "bids_error_image", f"{f}: {', '.join(per_file[f])}"))
            res2, h = check(r[kind], a.gzip_test)
            res += res2
            if h is not None:
                z = [float(x) for x in h.get_zooms()[:3]]
                if kind == "flair" and max(z) > 2.0:
                    res.append(("WARN", "flair_2d", "voxel %s mm" % "x".join(f"{x:.2f}" for x in z)))
                if kind == "t1" and max(z) > 1.5:
                    res.append(("WARN", "t1_low_res", "voxel %s mm" % "x".join(f"{x:.2f}" for x in z)))
            for sev, code, det in res:
                found.append([i, r["sub"], r["ses"], r[kind], sev, code, det])
                bad = bad or sev == "ERROR"
        if (r["sub"], r["ses"]) in multi:
            found.append([i, r["sub"], r["ses"], "", "INFO", "several_candidates", "see the input selection table"])
        if bad:
            err_rows.append(i)
    for key, n, example in val_other:
        found.append(["", "", "", example, "INFO", "bids_error_other",
                      f"{key}: {n} files (dataset not valid BIDS; files of this pipeline are listed as bids_error_image)"])
    os.makedirs(os.path.dirname(os.path.abspath(a.report)), exist_ok=True)
    with open(a.report, "w", newline="") as fh:
        w = csv.writer(fh, delimiter="\t", lineterminator="\n")
        w.writerow(["row", "sub", "ses", "image", "severity", "code", "detail"])
        w.writerows(found)
    n = len(want) if want else len(rows)
    by = {}
    for f in found:
        by[(f[4], f[5])] = by.get((f[4], f[5]), 0) + 1
    print(f"pre-flight: {n} sessions checked; " + (", ".join(f"{k[0]} {k[1]} {v}" for k, v in sorted(by.items())) or "nothing found")
          + f" -> {a.report}")
    print("ERROR_ROWS=" + ",".join(str(x) for x in err_rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
