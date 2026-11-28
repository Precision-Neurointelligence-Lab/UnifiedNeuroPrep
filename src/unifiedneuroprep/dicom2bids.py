#!/usr/bin/env python3
"""Generic, reviewable DICOM/PAR-REC to BIDS conversion.

Steps: scan source series, probe headers, convert selected modalities, review
mapping.tsv, and assemble a new BIDS directory. Requires dcm2niix and nibabel.
Use a private work directory; staging retains source metadata.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import zlib
from collections import defaultdict
from pathlib import Path

MIN_BOLD_VOLS = 34
SIDE_KEYS = ["Modality", "SeriesDescription", "ProtocolName", "SeriesNumber", "ImageType", "MRAcquisitionType",
             "ScanningSequence", "SequenceVariant", "SequenceName", "Manufacturer", "ManufacturersModelName",
             "MagneticFieldStrength", "RepetitionTime", "EchoTime", "InversionTime", "EchoNumber", "FlipAngle",
             "SliceThickness", "PhaseEncodingDirection", "TotalReadoutTime", "AcquisitionTime", "AcquisitionDateTime",
             "ContrastBolusAgent"]
PHI_KEYS = ["PatientName", "PatientID", "PatientBirthDate", "PatientWeight", "PatientSex", "AccessionNumber",
            "ReferringPhysicianName", "InstitutionAddress", "InstitutionalDepartmentName", "StationName"]
PRIVATE_SIDE_KEY = re.compile(
    r"patient|person|birth|accession|physician|operator|institution|address|phone|email|"
    r"subject|participant|serialnumber|station|date|timeofbirth|imagecomments|sourcefile|"
    r"studyinstanceuid|seriesinstanceuid", re.I)
LOCALIZER = re.compile(r"(localizer|localiser|scout|survey|\bloc\b|aahead|3.?plane|calibration|asset.?cal|\bcal\b|"
                       r"pos.?display|smartbrain)", re.I)
DO_NOT_USE = re.compile(r"do.?not.?use", re.I)
DERIVED = {"MPR", "PROJECTION IMAGE", "MIP", "MNIP", "MAXIMUM", "MINIMUM", "REFORMATTED", "MOCO", "ADC", "FA",
           "TRACEW", "TRACE", "COLFA", "TENSOR", "EXP"}
REST = re.compile(r"(^|[^a-z])(rest|resting|rs|rsfmri|rs.?fmri|restingstate)([^a-z]|$)", re.I)
BOLDISH = re.compile(r"(bold|fmri|rest|epi|ep2d|\brs)", re.I)
T1 = re.compile(r"(t1|mprage|mp.rage|spgr|bravo|tfe|ir.?fspgr|mp2rage)", re.I)
T2 = re.compile(r"(t2(?!\*|star)|tse|space|cube|frfse)", re.I)
FLAIR = re.compile(r"flair", re.I)
OTHER = re.compile(r"((^|[^a-z])mt([^a-z]|$)|gre.?mt|neuromel|(^|[^a-z])nm([^a-z]|$)|swi|swan|t2\*|t2star|"
                   r"(^|[^a-z])p?c?asl([^a-z]|$)|perfusion|(^|[^a-z])tof([^a-z]|$)|angio|(^|[^a-z])mra([^a-z]|$))", re.I)
FMAPDESC = re.compile(r"(field.?map|fieldmap|b0.?map|gre_field|grefield)", re.I)
TAR_SUFFIXES = (".tgz", ".tar.gz", ".tar")
csv.field_size_limit(sys.maxsize)


# ---------------------------------------------------------------- helpers
def stable_id(text):
    return "s" + hashlib.sha1(text.encode()).hexdigest()[:12]


def read_sidecar(p):
    """A dcm2niix sidecar as a dict; bare inf / -inf / nan values (not JSON, written for some GE series) are dropped."""
    bad = object()
    s = re.sub(r":\s*-?(inf|nan)\s*([,}\n])", r": NaN\2", Path(p).read_text())
    return json.loads(s, parse_constant=lambda c: bad, object_pairs_hook=lambda kv: {k: v for k, v in kv if v is not bad})


def is_tar(p):
    return str(p).lower().endswith(TAR_SUFFIXES)


def read_tsv(p):
    if not Path(p).exists():
        return []
    with open(p, newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def write_tsv(p, rows, cols):
    p = Path(p)
    tmp = p.with_name(p.name + ".part")
    with open(tmp, "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=cols, delimiter="\t", extrasaction="ignore", lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, p)


def zip_entries(path):
    """[(name, method, crc, csize, usize, offset)] from the zip's central directory (ZIP64 aware, nothing unpacked)."""
    size = os.path.getsize(path)
    with open(path, "rb") as f:
        f.seek(max(0, size - (1 << 20)))
        tail = f.read()
        e = tail.rfind(b"PK\x05\x06")
        if e < 0:
            raise RuntimeError(f"{path}: no end-of-central-directory record")
        n_ent, cd_size, cd_off = struct.unpack("<HII", tail[e + 10:e + 20])
        # the ZIP64 locator sits directly before the end record; searching the whole tail found a "PK\x06\x07" inside
        # the compressed data of small zips -> seek to a bogus offset
        loc = e - 20 if e >= 20 and tail[e - 20:e - 16] == b"PK\x06\x07" else -1
        if loc >= 0:
            f.seek(struct.unpack("<Q", tail[loc + 8:loc + 16])[0])
            rec = f.read(56)
            n_ent, cd_size, cd_off = struct.unpack("<QQQ", rec[32:56])
        f.seek(cd_off)
        cd = f.read(cd_size)
    out, i = [], 0
    while i + 46 <= len(cd) and cd[i:i + 4] == b"PK\x01\x02":
        method = struct.unpack("<H", cd[i + 10:i + 12])[0]
        crc, csize, usize = struct.unpack("<III", cd[i + 16:i + 28])
        nlen, elen, clen = struct.unpack("<HHH", cd[i + 28:i + 34])
        off = struct.unpack("<I", cd[i + 42:i + 46])[0]
        name = cd[i + 46:i + 46 + nlen].decode("utf-8", "replace")
        extra = cd[i + 46 + nlen:i + 46 + nlen + elen]
        j = 0
        while j + 4 <= len(extra):
            hid, hl = struct.unpack("<HH", extra[j:j + 4])
            if hid == 1:
                vals = list(struct.unpack("<" + "Q" * (hl // 8), extra[j + 4:j + 4 + (hl // 8) * 8]))
                if usize == 0xFFFFFFFF:
                    usize = vals.pop(0)
                if csize == 0xFFFFFFFF:
                    csize = vals.pop(0)
                if off == 0xFFFFFFFF:
                    off = vals.pop(0)
            j += 4 + hl
        if not name.endswith("/"):
            out.append((name, method, crc, csize, usize, off))
        i += 46 + nlen + elen + clen
    if len(out) > n_ent:
        raise RuntimeError(f"{path}: central directory parse error")
    return out


def zip_extract(path, entries, dst):
    with open(path, "rb") as f:
        for k, (name, method, crc, csize, usize, off) in enumerate(entries):
            f.seek(off)
            lh = f.read(30)
            if lh[:4] != b"PK\x03\x04":
                raise RuntimeError(f"bad local header {name}")
            nlen, elen = struct.unpack("<HH", lh[26:30])
            f.seek(off + 30 + nlen + elen)
            raw = f.read(csize)
            data = zlib.decompress(raw, -15) if method == 8 else raw if method == 0 else None
            if data is None:
                raise RuntimeError(f"compression {method} not supported ({name})")
            if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
                raise RuntimeError(f"CRC / size mismatch {name}")
            base = name.rsplit("/", 1)[-1]
            # Philips PAR/REC: dcm2niix pairs <x>.par with <x>.rec, so these keep their own names
            (dst / (base if base.lower().endswith((".par", ".rec", ".xml")) else f"{k:06d}.dcm")).write_bytes(data)


# ---------------------------------------------------------------- 1. scan
def series_prefix(name, depth):
    """The series a zip member belongs to: its first `depth` path parts, or (depth 0) its folder; None = no series."""
    parts = name.split("/")
    if depth > 0:
        return "/".join(parts[:depth]) if len(parts) > depth else None
    return "/".join(parts[:-1])


def scan(a):
    work = Path(a.work)
    work.mkdir(mode=0o700, parents=True, exist_ok=True)
    series = {}
    for src in a.source:
        src = Path(src).resolve()
        if work.resolve() == src or src in work.resolve().parents:
            raise ValueError("DICOM work directory must be outside the source tree")
        if src.is_file() and src.suffix.lower() == ".zip":
            if a.zip_is_series:
                ents = zip_entries(src)
                key = src.name
                series[key] = dict(source=str(src), container="zip", prefix="", depth=-1, n_files=len(ents),
                                   bytes=sum(e[4] for e in ents))
                continue
            for name, _m, _c, _cs, usize, _off in zip_entries(src):
                prefix = series_prefix(name, a.series_depth)
                if prefix is None:
                    continue
                key = f"{src.name}:{prefix}"
                s = series.setdefault(key, dict(source=str(src), container="zip", prefix=prefix, depth=a.series_depth,
                                                n_files=0, bytes=0))
                s["n_files"] += 1
                s["bytes"] += usize
        elif src.is_file() and is_tar(src):
            series[str(src)] = dict(source=str(src), container="tgz", prefix="", depth=0, n_files=0,
                                    bytes=src.stat().st_size)
        elif src.is_dir():
            for d, _dirs, files in os.walk(src):
                files = [f for f in files if not f.startswith(".")]
                tars = [f for f in files if is_tar(f)]
                for f in tars:        # one .tgz / .tar.gz / .tar = one series
                    key = str((Path(d) / f).resolve())
                    series[key] = dict(source=key, container="tgz", prefix="", depth=0, n_files=0,
                                       bytes=(Path(d) / f).stat().st_size)
                files = [f for f in files if not is_tar(f)]
                if not files or _dirs:
                    continue          # a series = a leaf folder with files
                key = str(Path(d).resolve())
                series[key] = dict(source=key, container="dir", prefix="", depth=0, n_files=len(files),
                                   bytes=sum((Path(d) / f).stat().st_size for f in files))
        else:
            raise ValueError(f"source {src}: not a folder, a .zip or a .tgz / .tar.gz / .tar")
    table = {}
    for r in read_tsv(a.id_table) if a.id_table else []:
        table[r["series_key"]] = (r.get("sub", ""), r.get("ses", ""))
    rx = re.compile(a.id_regex) if a.id_regex else None
    only = set(open(a.only_subjects).read().split()) if a.only_subjects else None
    rows = []
    for key, s in sorted(series.items()):
        sub, ses = table.get(key, ("", ""))
        if not sub and rx:
            m = rx.search(s["prefix"] if s["container"] == "zip" and s["prefix"] else key)
            if m:
                sub = m.groupdict().get("sub") or ""
                ses = ses or (m.groupdict().get("ses") or "")
        sub = re.sub(r"[^A-Za-z0-9]", "", sub)
        if only is not None and sub not in only:
            continue
        rows.append(dict(series_id=stable_id(key), series_key=key, **s, sub=sub, ses=re.sub(r"[^A-Za-z0-9]", "", ses)))
    write_tsv(work / "series.tsv", rows, ["series_id", "series_key", "source", "container", "prefix", "depth",
                                          "n_files", "bytes", "sub", "ses"])
    no_sub = sum(1 for r in rows if not r["sub"])
    print(f"{len(rows)} series ({sum(int(r['bytes']) for r in rows) / 1e9:.1f} GB) -> {work / 'series.tsv'}"
          + (f"; {no_sub} without a subject label (fix --id-regex / --id-table before assemble)" if no_sub else ""))


# ---------------------------------------------------------------- 2. convert
def fill_parrec(js, dcm):
    """Philips PAR/REC (a .par file among the series' inputs `dcm`): dcm2niix writes no acquisition date / time, a generic
    SeriesDescription ("ImageMRSERIES") and no MRAcquisitionType / ImageType / ScanningSequence. Fill them in the sidecar
    `js` from the .par header (Examination date/time, Protocol name, Scan mode, EPI factor), so classification and the
    internal visit ordering work as for DICOM. Not in PAR: slice timing, phase-encoding polarity, readout time (no
    slice-timing correction, no SDC for these runs). SourceFormat = PARREC marks them."""
    pars = sorted(Path(dcm).glob("*.[pP][aA][rR]"))
    if not pars or not Path(js).exists():
        return
    h = {}
    for line in open(pars[0], errors="replace"):
        m = re.match(r"^\.\s+(.+?)\s*:\s*(.*?)\s*$", line)
        if m:
            h[m.group(1).strip()] = m.group(2)
    side = read_sidecar(js)
    when = re.match(r"(\d{4})\.(\d{2})\.(\d{2})\s*/\s*(\d{2}):(\d{2}):(\d{2})", h.get("Examination date/time", ""))
    if when:
        y, mo, d, hh, mi, ss = when.groups()
        side.setdefault("AcquisitionDateTime", f"{y}-{mo}-{d}T{hh}:{mi}:{ss}")
        side.setdefault("AcquisitionTime", f"{hh}:{mi}:{ss}")
    if h.get("Protocol name"):
        side["SeriesDescription"] = h["Protocol name"]
    mode = h.get("Scan mode", "").upper()
    if mode:
        side.setdefault("MRAcquisitionType", "3D" if "3D" in mode else "2D")
    side.setdefault("ImageType", ["ORIGINAL", "PRIMARY"])
    try:
        if int(float(next((v for k, v in h.items() if k.startswith("EPI factor")), "0").split()[0])) > 1:
            side.setdefault("ScanningSequence", "EP")
    except (ValueError, IndexError):
        pass
    side["SourceFormat"] = "PARREC"
    side["Technique"] = h.get("Technique", "")
    json.dump(side, open(js, "w"), indent=1)


def describe(nii, js):
    import nibabel as nib
    img = nib.load(str(nii))
    side = read_sidecar(js) if js.exists() else {}
    bval = nii.with_name(nii.name[:-7] + ".bval")
    d = dict(file=nii.name, shape=[int(x) for x in img.shape], zooms=[round(float(z), 4) for z in img.header.get_zooms()],
             has_slicetiming=int("SliceTiming" in side), has_bval=int(bval.exists()))
    if bval.exists():
        b = [float(x) for x in bval.read_text().split()]
        d["n_dwi"] = sum(1 for x in b if x > 50)
    d.update({k: side.get(k) for k in SIDE_KEYS})
    return d


# What each preprocessing needs. Probe classes come from one sidecar per series;
# `unknown` is always converted, so a series the
# probe cannot place is never lost. Skipped series stay listed (mapping.tsv, manifest) and can be converted later.
NEEDS = {
    "fmri":  dict(probe={"t1", "epi", "fmap", "unknown"}, organize={"anat/T1w", "func/*", "fmap/*"}),
    "dwi":   dict(probe={"t1", "dwi", "epi", "fmap", "unknown"}, organize={"anat/T1w", "dwi/*", "fmap/epi"}),
    "flair": dict(probe={"t1", "flair", "unknown"}, organize={"anat/T1w", "anat/FLAIR"}),
    "pet":   dict(probe={"t1", "pet", "unknown"}, organize={"anat/T1w", "pet/*"}),
    "all":   dict(probe={"*"}, organize={"*"}),
}
DWIDESC = re.compile(r"(dti|dwi|diff|dsi|hardi|noddi|tensor)", re.I)


def needs(for_list, key):
    out = set()
    for f in (for_list or "all").replace("+", ",").split(","):
        if f not in NEEDS:
            raise ValueError(f"--for {f}: choose from {','.join(NEEDS)}")
        out |= NEEDS[f][key]
    return out


def wanted(sets, cls):
    return "*" in sets or cls in sets


def organized(sets, datatype, suffix):
    return "*" in sets or f"{datatype}/{suffix}" in sets or f"{datatype}/*" in sets


def probe_class(side):
    """Preliminary class of a series from one dcm2niix sidecar (before conversion)."""
    desc = text(side)
    itype = [str(x).upper() for x in (side.get("ImageType") or [])]
    seq = str(side.get("ScanningSequence") or "").upper()
    sname = str(side.get("SequenceName") or "")
    if str(side.get("Modality") or "").upper() == "PT":
        return "pet"
    if DO_NOT_USE.search(desc) or LOCALIZER.search(desc) or (itype and itype[0] == "DERIVED") or DERIVED & set(itype):
        return "skip"
    if "DIFFUSION" in itype or re.search(r"ep_b|epse2d.*b", sname) or DWIDESC.search(desc):
        return "dwi"
    if "EP" in seq or BOLDISH.search(desc):
        return "epi"
    if FMAPDESC.search(desc):
        return "fmap"
    if OTHER.search(desc):
        return "other"
    ti, tr, te = (float(side.get(k) or 0) for k in ("InversionTime", "RepetitionTime", "EchoTime"))
    if FLAIR.search(desc) or (ti > 1.2 and tr > 4):
        return "flair"
    if T1.search(desc) or (te < 0.01 and tr < 3 and 0.3 <= ti <= 1.3):
        return "t1"
    if T2.search(desc) or (te > 0.06 and tr > 2 and ti == 0):
        return "t2"
    return "unknown"


def my_share(rows, task, n_tasks):
    load, mine = [0] * n_tasks, []
    for r in sorted(rows, key=lambda r: (-int(r["bytes"]), r["series_id"])):   # balanced by bytes, same in every task
        t = load.index(min(load))
        load[t] += int(r["bytes"])
        if t == task:
            mine.append(r)
    return mine


def index_zips(todo):
    """zip -> {prefix: entries} of the given series, one pass over each zip's central directory."""
    buckets = {}
    for src in sorted({r["source"] for r in todo if r["container"] == "zip"}):
        want = {r["prefix"]: int(r.get("depth") or 0) for r in todo if r["source"] == src}
        b = buckets[src] = defaultdict(list)
        depths = set(want.values())
        for e in zip_entries(src):
            for dp in depths:
                pre = "" if dp < 0 else series_prefix(e[0], dp)
                if pre in want and want[pre] == dp:
                    b[pre].append(e)
        print(f"zip {Path(src).name}: {sum(len(v) for v in b.values())} files of {len(want)} series indexed", flush=True)
    return buckets


def materialize(r, buckets, dcm, limit=0):
    """The series' DICOM files in `dcm` (extracted from the zip / tar, or links); limit = first / middle / last only
    (tar: the first `limit` files of the stream)."""
    if r["container"] == "zip":
        ents = sorted(buckets[r["source"]].get(r["prefix"], []))
        if not ents:
            raise RuntimeError("series not found in the zip (zip changed after scan?)")
        if limit and len(ents) > limit:
            ents = [ents[0], ents[len(ents) // 2], ents[-1]][:limit]
        zip_extract(r["source"], ents, dcm)
    elif r["container"] == "tgz":
        # Flatten regular files into a private temporary folder. Never let archive
        # paths or links choose an extraction destination.
        with tarfile.open(r["source"], "r|*") as archive:
            count = 0
            for member in archive:
                if not member.isfile():
                    continue
                stream = archive.extractfile(member)
                if stream is None:
                    continue
                suffix = Path(member.name).suffix.lower()
                filename = Path(member.name).name if suffix in (".par", ".rec") else f"{count:06d}.dcm"
                if (dcm / filename).exists():
                    filename = f"{count:06d}_{filename}"
                with (dcm / filename).open("wb") as target:
                    shutil.copyfileobj(stream, target)
                count += 1
                if limit and count >= limit:
                    break
        if not count:
            raise RuntimeError("archive holds no files")
    else:
        files = sorted(p for p in Path(r["source"]).iterdir() if p.is_file())
        if limit and len(files) > limit:
            files = [files[0], files[len(files) // 2], files[-1]][:limit]
        for k, f in enumerate(files):
            os.symlink(f, dcm / f"{k:06d}_{f.name}")


def probe(a):
    """One sidecar per series from 3 of its files (dcm2niix -b o: no image): the preliminary class for --for."""
    if not (Path(a.dcm2niix).is_file() or shutil.which(a.dcm2niix)):
        raise ValueError(f"dcm2niix is unavailable: {a.dcm2niix}")
    work = Path(a.work)
    rows = read_tsv(work / "series.tsv")
    mine = my_share(rows, a.task, a.n_tasks)
    stage = work / "staging"
    todo = [r for r in mine if a.redo or not (stage / r["series_id"] / "probe.json").exists()]
    print(f"probe task {a.task}/{a.n_tasks}: {len(mine)} series, {len(todo)} to probe", flush=True)
    buckets = index_zips(todo)
    tmp_root = Path(os.environ.get("L_SCRATCH_JOB") or os.environ.get("TMPDIR") or tempfile.gettempdir())
    for r in todo:
        out = stage / r["series_id"]
        out.mkdir(parents=True, exist_ok=True)
        tmp = Path(tempfile.mkdtemp(prefix=f"d2bp_{r['series_id']}_", dir=tmp_root))
        try:
            dcm, js = tmp / "dcm", tmp / "js"
            dcm.mkdir()
            js.mkdir()
            materialize(r, buckets, dcm, limit=3)
            subprocess.run([a.dcm2niix, "-b", "o", "-ba", "n", "-f", "p", "-o", str(js), str(dcm)],
                           capture_output=True, text=True)
            sides = sorted(js.glob("*.json"))
            if sides:
                fill_parrec(sides[0], dcm)
            side = read_sidecar(sides[0]) if sides else {}
            cls = probe_class(side) if side else "unknown"
            json.dump(dict(series_id=r["series_id"], probe_class=cls, n_files=int(r["n_files"]),
                           **{k: side.get(k) for k in SIDE_KEYS}), open(out / "probe.json", "w"), indent=1)
        except Exception as e:
            json.dump(dict(series_id=r["series_id"], probe_class="unknown", error=str(e)[:300]), open(out / "probe.json", "w"))
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    probe_summary(work)


def probe_summary(work):
    """<WORK>/probe.tsv + counts per class (series, subjects): the basis of the question which preprocessing runs."""
    rows, c, subs = [], defaultdict(int), defaultdict(set)
    for r in read_tsv(work / "series.tsv"):
        pj = work / "staging" / r["series_id"] / "probe.json"
        if not pj.exists():
            continue
        p = json.load(open(pj))
        rows.append(dict(series_id=r["series_id"], sub=r["sub"], ses=r["ses"], probe_class=p.get("probe_class", ""),
                         description=text(p), n_files=r["n_files"], series_key=r["series_key"]))
        c[p.get("probe_class")] += 1
        subs[p.get("probe_class")].add(r["sub"])
    write_tsv(work / "probe.tsv", rows, ["series_id", "sub", "ses", "probe_class", "description", "n_files", "series_key"])
    print(f"probed {len(rows)} series -> {work / 'probe.tsv'}")
    for k, v in sorted(c.items(), key=lambda kv: -kv[1]):
        print(f"  {k:8s} {v:6d} series  {len(subs[k]):5d} subjects")
    print("needed per preprocessing (--for): " + "; ".join(f"{k} = {','.join(sorted(v['probe']))}" for k, v in NEEDS.items()))


def convert(a):
    if not (Path(a.dcm2niix).is_file() or shutil.which(a.dcm2niix)):
        raise ValueError(f"dcm2niix is unavailable: {a.dcm2niix}")
    try:
        import nibabel  # noqa: F401
    except ImportError as exc:
        raise ValueError("nibabel is required for DICOM conversion") from exc
    work = Path(a.work)
    rows = read_tsv(work / "series.tsv")
    mine = my_share(rows, a.task, a.n_tasks)
    stage = work / "staging"
    need = needs(a.for_, "probe")
    todo, skipped = [], 0
    for r in mine:
        if not a.redo and (stage / r["series_id"] / "DONE").exists():
            continue
        pj = stage / r["series_id"] / "probe.json"
        if pj.exists() and not wanted(need, json.load(open(pj)).get("probe_class", "unknown")):
            skipped += 1
            continue
        todo.append(r)
    print(f"task {a.task}/{a.n_tasks}: {len(mine)} series, {len(todo)} to convert, {skipped} not needed for "
          f"--for {a.for_ or 'all'}", flush=True)
    buckets = index_zips(todo)
    tmp_root = Path(os.environ.get("L_SCRATCH_JOB") or os.environ.get("TMPDIR") or tempfile.gettempdir())
    for r in todo:
        out = stage / r["series_id"]
        tmp = Path(tempfile.mkdtemp(prefix=f"d2b_{r['series_id']}_", dir=tmp_root))
        try:
            dcm, nii = tmp / "dcm", tmp / "nii"
            dcm.mkdir()
            nii.mkdir()
            materialize(r, buckets, dcm)
            p = subprocess.run([a.dcm2niix, "-z", "y", "-b", "y", "-ba", "y", *a.dcm2niix_extra.split(),
                                "-f", "s%s", "-o", str(nii), str(dcm)], capture_output=True, text=True)
            niis = sorted(nii.glob("*.nii.gz"))
            if not niis:
                raise RuntimeError(f"dcm2niix rc={p.returncode}, no NIfTI: {p.stdout[-300:]} {p.stderr[-300:]}")
            out.mkdir(parents=True, exist_ok=True)
            for f in out.iterdir():               # an earlier attempt; the probe stays
                if f.name != "probe.json":
                    f.unlink()
            info = dict(series_id=r["series_id"], series_key=r["series_key"], dcm2niix_rc=p.returncode,
                        dcm2niix_warnings=[l for l in p.stdout.splitlines() if "Warning" in l or "Error" in l][:20],
                        outputs=[])
            for f in niis:
                stem = f.name[:-7]
                js = nii / f"{stem}.json"
                fill_parrec(js, dcm)
                info["outputs"].append(describe(f, js))
                for ext in (".nii.gz", ".json", ".bval", ".bvec"):
                    if (nii / f"{stem}{ext}").exists():
                        shutil.move(str(nii / f"{stem}{ext}"), out / f"{stem}{ext}")
            json.dump(info, open(out / "info.json", "w"), indent=1)
            (out / "DONE").touch()
            print(f"OK {r['series_id']} {r['n_files']} files -> {len(niis)} NIfTI", flush=True)
        except Exception as e:
            out.mkdir(parents=True, exist_ok=True)
            (out / "ERR").write_text(str(e)[:2000] + "\n")
            print(f"ERR {r['series_id']} ({r['series_key']}): {str(e)[:300]}", flush=True)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------- 3. classify
def text(o):
    return f"{o.get('SeriesDescription') or ''} {o.get('ProtocolName') or ''}".strip()


def classify_one(o, n_out):
    """(datatype, suffix, task, reason) for one dcm2niix output; datatype '' = not organized."""
    desc = text(o)
    itype = [str(x).upper() for x in (o.get("ImageType") or [])]
    shape, zooms = o["shape"], o["zooms"]
    nvol = shape[3] if len(shape) > 3 else 1
    seq = str(o.get("ScanningSequence") or "").upper()
    tr, te, ti = (float(o.get(k) or 0) for k in ("RepetitionTime", "EchoTime", "InversionTime"))
    epi = "EP" in seq or bool(BOLDISH.search(desc))
    if str(o.get("Modality") or "").upper() == "PT":
        return "pet", "pet", "", "Modality PT"
    if DO_NOT_USE.search(desc):
        return "", "", "", "excluded: 'do not use' in the description"
    if LOCALIZER.search(desc):
        return "", "", "", "excluded: localizer / scout / calibration"
    if (itype and itype[0] == "DERIVED") or DERIVED & set(itype):
        bad = sorted(DERIVED & set(itype)) or ["DERIVED"]
        return "", "", "", f"excluded: derived image ({','.join(bad)})"
    if o.get("has_bval"):
        if (o.get("n_dwi") or 0) >= 6:
            return "dwi", "dwi", "", f"{o.get('n_dwi')} diffusion-weighted volumes"
        if o.get("PhaseEncodingDirection"):
            return "fmap", "epi", "dwi", "b0-only DWI with a phase-encoding direction (reverse-PE candidate)"
    if epi and nvol >= MIN_BOLD_VOLS:
        if REST.search(desc):
            return "func", "bold", "rest", "EPI >= 34 volumes, rest in the description"
        lab = re.sub(r"[^a-z0-9]", "", desc.lower())[:20] or "unknown"
        return "func", "bold", lab, "EPI >= 34 volumes; task_from_description: check it"
    if epi and nvol < MIN_BOLD_VOLS and o.get("PhaseEncodingDirection") and "EP" in seq:
        return "fmap", "epi", "bold", f"short EPI ({nvol} volumes) with a phase-encoding direction (reverse-PE candidate)"
    if FMAPDESC.search(desc) or ("P" in itype or "PHASE" in itype) and "GR" in seq and n_out > 1:
        if "P" in itype or "PHASE" in itype:
            return "fmap", "phasediff", "", "field-map phase image"
        echo = int(o.get("EchoNumber") or 1)
        return "fmap", f"magnitude{1 if echo == 1 else 2}", "", f"field-map magnitude, echo {echo}"
    if OTHER.search(desc):
        return "", "", "", "unmapped: other contrast (MT / neuromelanin / SWI / T2* / ASL / angiography; no lab pipeline)"
    three_d = o.get("MRAcquisitionType") == "3D"
    small = max(zooms[:3]) <= 1.5 and min(shape[:3]) >= 100
    if FLAIR.search(desc) or (ti > 1.2 and tr > 4):
        return "anat", "FLAIR", "", ("FLAIR" if FLAIR.search(desc) else "inversion > 1.2 s, TR > 4 s") + \
            ("" if three_d else " (2D)")
    if T1.search(desc) or (te < 0.01 and tr < 3 and 0.3 <= ti <= 1.3):
        if not (three_d and itype[:1] == ["ORIGINAL"] and small) or nvol > 1:
            return "", "", "", "excluded: t1_2d_or_low_res (lab rule: only 3D ORIGINAL T1w with voxels <= 1.5 mm)"
        return "anat", "T1w", "", "T1w (3D, ORIGINAL, <= 1.5 mm)"
    if T2.search(desc) or (te > 0.06 and tr > 2 and ti == 0):
        return "anat", "T2w", "", "T2w" + ("" if three_d else " (2D)")
    return "", "", "", "unmapped (give an override to organize it)"


def pair_two_echo_gre(rows):
    """GE-style two-echo GRE field map: one series per echo, each with ONE magnitude and ONE phase
    image (dcm2niix <x>.nii.gz + <x>_ph.nii.gz). classify_one labels each phase "phasediff" (without EchoTime1/2) and
    leaves the magnitudes out, which sdcflows cannot use. When a session has exactly two such series with different echo
    times, the shorter TE becomes phase1 + magnitude1 and the longer phase2 + magnitude2 (BIDS "two phase images").
    Siemens field maps (phase difference as its own series, magnitudes in another) do not match and stay as they are.
    The phase-encoding sign that goes with such maps is NOT decided here: test it (pilot, pos / neg / none)."""
    by_series = defaultdict(list)
    for r in rows:
        if r.get("file"):
            by_series[r["series_id"]].append(r)
    cand = defaultdict(list)
    for sid, rs in by_series.items():
        ph = [r for r in rs if r.get("suffix") == "phasediff" and r.get("reason") == "field-map phase image"]
        mag = [r for r in rs if r not in ph and r.get("datatype") in ("", "fmap")]
        if len(rs) == 2 and len(ph) == 1 and len(mag) == 1:
            try:
                te = float(ph[0].get("te") or "nan")
            except ValueError:
                continue
            cand[(rs[0]["sub"], rs[0]["ses"])].append((te, ph[0], mag[0]))
    for _key, c in cand.items():
        if len(c) != 2 or c[0][0] == c[1][0] or any(x != x for x, _p, _m in c):
            continue
        for k, (_te, ph, mag) in enumerate(sorted(c, key=lambda x: x[0]), 1):
            why = f"two-echo GRE field map (one magnitude + one phase series per echo): echo {k}"
            ph.update(datatype="fmap", suffix=f"phase{k}", reason=why)
            mag.update(datatype="fmap", suffix=f"magnitude{k}", reason=why)


def classify(a):
    work = Path(a.work)
    series = {r["series_id"]: r for r in read_tsv(work / "series.tsv")}
    old = {(r["series_id"], r["file"]): r.get("override", "") for r in read_tsv(work / "mapping.tsv")}
    rows = []
    for sid, s in series.items():
        sd = work / "staging" / sid
        base = dict(series_id=sid, series_key=s["series_key"], sub=s["sub"], ses=s["ses"])
        if (sd / "ERR").exists():
            rows.append(dict(base, file="", reason="conversion failed: " + (sd / "ERR").read_text().splitlines()[0][:150]))
            continue
        if not (sd / "DONE").exists():
            pj = sd / "probe.json"
            pc = json.load(open(pj)).get("probe_class", "") if pj.exists() else ""
            rows.append(dict(base, file="", description=text(json.load(open(pj))) if pj.exists() else "",
                             reason=f"not converted (probe: {pc}; not needed for the chosen preprocessing, or not run yet)"
                             if pc else "not converted yet"))
            continue
        info = json.load(open(sd / "info.json"))
        outs = info["outputs"]
        # dcm2niix split one series into many 3D files (e.g. a 4D series with missing slices): >= 4 files of one
        # series number and echo, all 3D (several echoes or several series in one folder are not a split)
        grp = defaultdict(list)
        for o in outs:
            grp[(o.get("SeriesNumber"), o.get("EchoNumber"))].append(o)
        split = {id(o) for g in grp.values() if len(g) >= 4 and all(len(x["shape"]) == 3 for x in g) for o in g}
        for o in outs:
            if id(o) in split:
                dtyp, suf, task, why = "", "", "", f"excluded: dcm2niix split the series into many 3D files " \
                                                    "(convert again with --dcm2niix-extra '-m y')"
            else:
                dtyp, suf, task, why = classify_one(o, len(outs))
            ad = (o.get("AcquisitionDateTime") or "")[:10].replace("-", "")
            rows.append(dict(base, file=o["file"], datatype=dtyp, suffix=suf, task=task, reason=why,
                             override=old.get((sid, o["file"]), ""), description=text(o),
                             shape="x".join(map(str, o["shape"])), zooms="x".join(map(str, o["zooms"][:3])),
                             tr=o.get("RepetitionTime"), te=o.get("EchoTime"), ti=o.get("InversionTime"),
                             pe=o.get("PhaseEncodingDirection") or "", mr=o.get("MRAcquisitionType") or "",
                             modality=o.get("Modality") or "", vendor=o.get("Manufacturer") or "",
                             acq_date=ad, acq_time=o.get("AcquisitionTime") or "",
                             series_number=o.get("SeriesNumber") or ""))
    pair_two_echo_gre(rows)
    cols = ["series_id", "file", "sub", "ses", "datatype", "suffix", "task", "override", "reason", "description", "shape",
            "zooms", "tr", "te", "ti", "pe", "mr", "modality", "vendor", "acq_date", "acq_time", "series_number",
            "series_key"]
    write_tsv(work / "mapping.tsv", rows, cols)
    c = defaultdict(int)
    for r in rows:
        ov = r.get("override", "")
        k = ov if ov else (f"{r.get('datatype')}/{r.get('suffix')}" if r.get("datatype") else r["reason"].split(":")[0].split(" (")[0])
        c[k] += 1
    print(f"{len(rows)} images -> {work / 'mapping.tsv'}")
    for k, v in sorted(c.items(), key=lambda kv: -kv[1]):
        print(f"  {v:6d}  {k}")


# ---------------------------------------------------------------- 4. assemble
def seconds(t):
    m = re.match(r"(\d+):(\d+):(\d+(?:\.\d+)?)", str(t or ""))
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else 1e9


def dir_label(desc, pe):
    m = re.search(r"(?<![A-Za-z])(AP|PA|LR|RL|SI|IS)(?![A-Za-z])", desc.replace("_", " ").replace(">", " "))
    return m.group(1) if m else {"j": "j", "j-": "jneg", "i": "i", "i-": "ineg", "k": "k", "k-": "kneg"}.get(pe, "unk")


def assemble(a):
    work, out = Path(a.work), Path(a.out)
    if out.resolve() == work.resolve() or work.resolve() in out.resolve().parents:
        raise ValueError("BIDS output must be outside the private DICOM work directory")
    if out.exists():
        raise ValueError(f"BIDS output already exists: {out}; choose a new output directory")
    rows = read_tsv(work / "mapping.tsv")
    dates_by_subject = defaultdict(set)
    for row in rows:
        if row.get("sub") and not row.get("ses") and row.get("acq_date"):
            dates_by_subject[row["sub"]].add(row["acq_date"])
    date_sessions = {(sub, date): f"{index:02d}" for sub, dates in dates_by_subject.items()
                     for index, date in enumerate(sorted(dates), 1)}
    org = needs(a.for_, "organize")
    items, manifest = [], []
    for r in rows:
        ov = (r.get("override") or "").strip()
        if ov.lower() == "exclude":
            manifest.append(dict(r, decision="excluded", why="override: exclude"))
            continue
        if ov:
            dt_, _, rest = ov.partition("/")
            suf, _, task = rest.partition(":")
            r = dict(r, datatype=dt_, suffix=suf, task=task or r.get("task", ""), reason=f"override {ov}")
        if not r.get("datatype"):
            manifest.append(dict(r, decision="not organized", why=r.get("reason", "")))
            continue
        if not r.get("sub"):
            manifest.append(dict(r, decision="not organized", why="no subject label (scan --id-regex / --id-table)"))
            continue
        if not organized(org, r["datatype"], r["suffix"]):
            manifest.append(dict(r, decision="not organized", why=f"not needed for --for {a.for_}"))
            continue
        r["ses"] = r.get("ses") or date_sessions.get((r["sub"], r.get("acq_date")), "01")
        items.append(r)
    by_ses = defaultdict(list)
    for r in items:
        by_ses[(r["sub"], r["ses"])].append(r)
    tmp = out.with_name(out.name + ".building")
    if tmp.exists():
        raise ValueError(f"unfinished BIDS build exists: {tmp}; review it before retrying")
    tmp.mkdir(parents=True)
    done = []
    for (sub, ses), its in sorted(by_ses.items()):
        its.sort(key=lambda r: (seconds(r["acq_time"]), int(float(r["series_number"] or 0)), r["series_id"]))
        names = {}
        groups = defaultdict(list)
        for r in its:
            if r["datatype"] == "fmap":
                continue
            key = (r["datatype"], r["suffix"], r["task"] if r["datatype"] == "func" else "")
            groups[key].append(r)
        for (dtyp, suf, task), rs in groups.items():
            for k, r in enumerate(rs, 1):
                ent = f"_task-{task}" if task else ""
                run = f"_run-{k:02d}" if len(rs) > 1 else ""
                names[id(r)] = (dtyp, f"sub-{sub}_ses-{ses}{ent}{run}_{suf}")
        # field maps: reverse-PE EPI with a target of the opposite direction and the same in-plane matrix; GRE all bold
        targets = defaultdict(list)
        fm_cnt = defaultdict(int)
        for r in its:
            if r["datatype"] != "fmap":
                continue
            if r["suffix"] == "epi":
                kind = r["task"] or "bold"
                pe = r["pe"]
                opp = pe[:-1] if pe.endswith("-") else pe + "-"
                tg = [x for x in its if x["datatype"] == ("dwi" if kind == "dwi" else "func") and x["pe"] == opp
                      and x["shape"].split("x")[:2] == r["shape"].split("x")[:2]]
                if not tg:
                    manifest.append(dict(r, decision="not organized",
                                         why=f"reverse-PE EPI without a {kind} run of opposite direction and matrix"))
                    continue
                lab = dir_label(r["description"], pe)
                fm_cnt[(kind, lab)] += 1
                names[id(r)] = ("fmap", f"sub-{sub}_ses-{ses}_acq-{kind}_dir-{lab}_run-{fm_cnt[(kind, lab)]:02d}_epi")
                targets[id(r)] = tg
            else:
                fm_cnt[r["suffix"]] += 1
                n = fm_cnt[r["suffix"]]
                names[id(r)] = ("fmap", f"sub-{sub}_ses-{ses}_run-{n:02d}_{r['suffix']}")
                targets[id(r)] = [x for x in its if x["datatype"] == "func"]
        for r in its:
            if id(r) not in names:
                continue
            folder, stem = names[id(r)]
            d = tmp / f"sub-{sub}" / f"ses-{ses}" / folder
            d.mkdir(parents=True, exist_ok=True)
            src = work / "staging" / r["series_id"] / r["file"]
            try:
                os.link(src, d / f"{stem}.nii.gz")
            except OSError:
                shutil.copy2(src, d / f"{stem}.nii.gz")
            side_p = src.with_name(r["file"][:-7] + ".json")
            side = read_sidecar(side_p) if side_p.exists() else {}
            side = {k: v for k, v in side.items() if k not in PHI_KEYS and not PRIVATE_SIDE_KEY.search(k)}
            if r["datatype"] == "func":
                side["TaskName"] = r["task"]
            if id(r) in targets:
                side["IntendedFor"] = [f"ses-{ses}/{names[id(x)][0]}/{names[id(x)][1]}.nii.gz"
                                       for x in targets[id(r)] if id(x) in names]
            (d / f"{stem}.json").write_text(json.dumps(side, indent=1) + "\n")
            for ext in (".bval", ".bvec"):
                b = src.with_name(r["file"][:-7] + ext)
                if b.exists() and folder == "dwi":
                    shutil.copy2(b, d / f"{stem}{ext}")
            done.append(dict(r, decision="organized", bids_path=f"sub-{sub}/ses-{ses}/{folder}/{stem}.nii.gz"))
    subs = sorted({r["sub"] for r in done})
    with open(tmp / "participants.tsv", "w") as fh:
        fh.write("participant_id\tn_sessions\n")
        for s in subs:
            fh.write(f"sub-{s}\t{len({r['ses'] for r in done if r['sub'] == s})}\n")
    for s in subs:
        ses_dates = sorted({r["ses"] for r in done if r["sub"] == s})
        with open(tmp / f"sub-{s}" / f"sub-{s}_sessions.tsv", "w") as fh:
            fh.write("session_id\n")
            for ses in ses_dates:
                fh.write(f"ses-{ses}\n")
    with open(tmp / "dataset_description.json", "w") as stream:
        json.dump({"Name": a.name or out.name, "BIDSVersion": "1.8.0", "DatasetType": "raw",
                   "GeneratedBy": [{"Name": "UnifiedNeuroPrep DICOM conversion", "Description": "dcm2niix per series; see manifest"}]},
                  stream, indent=1)
    tmp.rename(out)
    rep = Path(a.report_dir or work)
    rep.mkdir(parents=True, exist_ok=True)
    cols = ["decision", "why", "bids_path", "sub", "ses", "datatype", "suffix", "task", "override", "reason",
            "description", "shape", "zooms", "pe", "vendor", "acq_date", "series_id", "file", "series_key"]
    write_tsv(rep / "dicom2bids_manifest.tsv", done + manifest, cols)
    c = defaultdict(int)
    for r in done:
        c[f"{r['datatype']}/{r['suffix']}"] += 1
    print(f"BIDS {out}: {len(subs)} subjects, {len(by_ses)} sessions; " + ", ".join(f"{k} {v}" for k, v in sorted(c.items()))
          + f"; not organized {len(manifest)}; manifest {rep / 'dicom2bids_manifest.tsv'}")
    print(f"next: set project.bids to {out}, then run ./run.sh inventory project.toml")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="unifiedneuroprep dicom", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--source", nargs="+", required=True)
    s.add_argument("--work", required=True)
    s.add_argument("--series-depth", type=int, default=0, help="zip: number of leading path parts that name a series (default: the member's folder)")
    s.add_argument("--zip-is-series", action="store_true", help="every zip holds one series")
    s.add_argument("--id-regex", default="")
    s.add_argument("--id-table", default="")
    s.add_argument("--only-subjects", default="", help="file with subject labels to keep (test runs)")
    for name in ("probe", "convert"):
        c = sub.add_parser(name)
        c.add_argument("--work", required=True)
        c.add_argument("--task", type=int, default=0)
        c.add_argument("--n-tasks", type=int, default=1)
        c.add_argument("--redo", action="store_true")
        c.add_argument("--dcm2niix", default=os.environ.get("DCM2NIIX", "dcm2niix"))
        c.add_argument("--dcm2niix-extra", default="")
        c.add_argument("--for", dest="for_", default="", help="preprocessing(s): " + ",".join(NEEDS) + " (default all)")
    k = sub.add_parser("classify")
    k.add_argument("--work", required=True)
    m = sub.add_parser("assemble")
    m.add_argument("--work", required=True)
    m.add_argument("--out", required=True)
    m.add_argument("--report-dir", default="")
    m.add_argument("--name", default="")
    m.add_argument("--for", dest="for_", default="", help="organize only what these preprocessing(s) need")
    a = ap.parse_args(argv)
    {"scan": scan, "probe": probe, "convert": convert, "classify": classify, "assemble": assemble}[a.cmd](a)


if __name__ == "__main__":
    main()
