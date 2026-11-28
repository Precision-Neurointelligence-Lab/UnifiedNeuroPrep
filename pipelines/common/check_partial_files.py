#!/usr/bin/env python3
"""Find files that were cut short while being written (a preemption, a time limit or a node failure killed the writer).

A requeued or resumed task that finds such a file in its output folder trusts it (fMRIPrep >= 24 reuses anatomical and
BOLD "fit" outputs it finds there; QSIPrep / recon-all skip steps whose outputs exist) and then crashes when a later
step reads it, or packages it without noticing (seen in practice: visits preempted 2-5 times had a transform .h5 cut
at 60-84 of 90 MB and an MSM sphere .gii that was not valid XML).

Checks by file type (standard library only, Python >= 3.6, so it runs under the bare host python3 as well):
  .h5 / .hdf5             HDF5 superblock: the file must be at least as long as its stored end-of-file address (the
                          check the HDF5 library makes when it opens a file: "truncated file: eof = ..., stored_eof = ...")
  .gz (.nii.gz, .mgz ...) the whole gzip stream decompresses and its CRC / length trailer matches (as gzip -t)
  .mgz                    as .gz (FreeSurfer volumes are gzip streams)
  .nii                    the file holds the header's vox_offset + the image data (dim x bitpix)
  .gii                    the XML parses to the end
  .json                   parses
Empty files of these types are broken too. Other files (.tsv, .txt, .html, .svg, FreeSurfer surfaces) are not judged.

  check_partial_files.py [--remove] [--exclude-dir NAME ...] [--quiet] PATH [PATH ...]
PATH = files or folders (searched recursively). Prints "BROKEN <path>: <reason>" per broken file; --remove deletes them
(the task then writes them again). Exit code 0 = nothing broken, 3 = broken files found (removed with --remove),
2 = usage error.
"""
import argparse
import gzip
import json
import os
import struct
import sys
import xml.etree.ElementTree as ET

HDF5_SIG = b"\x89HDF\r\n\x1a\n"
CHUNK = 1 << 22


def kind(path):
    n = path.lower()
    if n.endswith((".h5", ".hdf5")):
        return "h5"
    if n.endswith((".gz", ".mgz")):
        return "gz"
    if n.endswith(".nii"):
        return "nii"
    if n.endswith(".gii"):
        return "gii"
    if n.endswith(".json"):
        return "json"
    return None


def check_h5(path, size):
    with open(path, "rb") as fh:
        off = 0
        while True:                       # the superblock sits at 0, 512, 1024, 2048, ... (user block before it)
            fh.seek(off)
            if fh.read(8) == HDF5_SIG:
                break
            off = 512 if off == 0 else off * 2
            if off >= size:
                return "no HDF5 signature"
        head = fh.read(64)
    if len(head) < 4:
        return "superblock cut short"
    ver = head[0]
    if ver in (0, 1):
        so = head[5]                      # size of offsets
        # after the signature: 8 bytes of versions / sizes, 4 bytes of K values, 4 bytes of flags (+4 in version 1),
        # then base address, free-space address, end-of-file address (relative to the base address)
        pos = 8 + 4 + 4 + (4 if ver == 1 else 0)
        fmt = {4: "<I", 8: "<Q"}.get(so)
        if not fmt or len(head) < pos + 3 * so:
            return "unsupported HDF5 superblock (version %d, offsets %d)" % (ver, so)
        base = struct.unpack(fmt, head[pos:pos + so])[0]
        eof = struct.unpack(fmt, head[pos + 2 * so:pos + 3 * so])[0]
    elif ver in (2, 3):
        so = head[1]
        fmt = {4: "<I", 8: "<Q"}.get(so)
        if not fmt or len(head) < 4 + 3 * so:
            return "unsupported HDF5 superblock (version %d, offsets %d)" % (ver, so)
        base = struct.unpack(fmt, head[4:4 + so])[0]
        eof = struct.unpack(fmt, head[4 + 2 * so:4 + 3 * so])[0]
    else:
        return "unknown HDF5 superblock version %d" % ver
    need = base + eof   # the end-of-file address counts from the base address (the superblock, after any user block)
    if size < need:
        return "truncated HDF5: %d bytes, stored end of file %d" % (size, need)
    return None


def check_gz(path):
    try:
        with gzip.open(path, "rb") as fh:
            while fh.read(CHUNK):
                pass
    except (OSError, EOFError, ValueError) as ex:   # BadGzipFile is an OSError subclass
        return "gzip stream broken (%s)" % (str(ex) or type(ex).__name__)
    return None


def check_nii(path, size):
    with open(path, "rb") as fh:
        hdr = fh.read(352)
    if len(hdr) < 348:
        return "NIfTI header cut short"
    for end in ("<", ">"):
        if struct.unpack(end + "i", hdr[:4])[0] == 348:
            break
    else:
        if struct.unpack("<i", hdr[:4])[0] == 540 or struct.unpack(">i", hdr[:4])[0] == 540:
            return None                   # NIfTI-2: not judged
        return "not a NIfTI-1 header"
    dim = struct.unpack(end + "8h", hdr[40:56])
    bitpix = struct.unpack(end + "h", hdr[72:74])[0]
    vox_offset = struct.unpack(end + "f", hdr[108:112])[0]
    nd = dim[0] if 1 <= dim[0] <= 7 else 0
    n = 1
    for d in dim[1:1 + nd]:
        n *= max(int(d), 1)
    need = int(vox_offset) + n * max(int(bitpix), 0) // 8
    if size < need:
        return "truncated NIfTI: %d bytes, header needs %d" % (size, need)
    return None


def check_gii(path):
    try:
        ET.parse(path)
    except ET.ParseError as ex:
        return "GIfTI XML does not parse (%s)" % ex
    return None


def check_json(path):
    try:
        with open(path, "rb") as fh:
            json.loads(fh.read().decode("utf-8"))
    except (ValueError, UnicodeDecodeError) as ex:
        return "JSON does not parse (%s)" % ex
    return None


def check(path):
    """-> None when the file looks complete, else the reason it is broken."""
    k = kind(path)
    if k is None:
        return None
    try:
        size = os.path.getsize(path)
        if size == 0:
            return "empty file"
        if k == "h5":
            return check_h5(path, size)
        if k == "gz":
            return check_gz(path)
        if k == "nii":
            return check_nii(path, size)
        if k == "gii":
            return check_gii(path)
        return check_json(path)
    except OSError as ex:
        return "cannot read (%s)" % ex


def files_under(paths, exclude):
    for p in paths:
        if os.path.isfile(p):
            yield p
            continue
        for root, dirs, files in os.walk(p):
            dirs[:] = sorted(d for d in dirs if d not in exclude)
            for f in sorted(files):
                fp = os.path.join(root, f)
                if os.path.isfile(fp) and not os.path.islink(fp):
                    yield fp


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--remove", action="store_true", help="delete broken files")
    ap.add_argument("--exclude-dir", action="append", default=[], help="folder name to skip (repeatable)")
    ap.add_argument("--quiet", action="store_true", help="print only broken files")
    a = ap.parse_args(argv)
    n = bad = 0
    for f in files_under(a.paths, set(a.exclude_dir)):
        if kind(f) is None:
            continue
        n += 1
        why = check(f)
        if why:
            bad += 1
            print("BROKEN %s: %s%s" % (f, why, " -> removed" if a.remove else ""), flush=True)
            if a.remove:
                try:
                    os.remove(f)
                except OSError as ex:
                    print("  could not remove %s: %s" % (f, ex), flush=True)
    if not a.quiet or bad:
        print("check_partial_files: %d files checked, %d broken" % (n, bad), flush=True)
    return 3 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
