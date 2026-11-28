#!/usr/bin/env python3
"""Check a UnifiedNeuroPrep package against its checksums; Python standard library only (3.8 or newer).

Every package carries this file as verify.py, so it runs without UnifiedNeuroPrep installed:

    python3 verify.py                  # inside an unpacked package, or in the folder holding <name>.tar
    python3 verify.py <name>.tar       # the archive itself, read once as a stream, nothing extracted
    python3 verify.py <folder> --json  # machine-readable report

The per-file list is checksums.json inside the package (path, size in bytes, SHA-256 of every file, symbolic-link
targets). manifest.json beside the archive adds the SHA-256 of the whole archive and of checksums.json.

Exit codes: 0 every file matches; 1 mismatch (a changed or extra file, a changed link, or an archive /
checksums.json hash that differs from manifest.json); 2 incomplete (missing files, no checksums.json and no archive
hash to check, entries without a SHA-256 that could only be checked by size, or an unreadable target).
A mismatch takes precedence over incompleteness. Older packages without checksums.json are checked by the
whole-archive SHA-256 in manifest.json when the .tar is given (exit 0 when it matches, with a note).
"""
import argparse
import hashlib
import json
import os
import sys
import tarfile

CHECKSUMS = "checksums.json"
MANIFEST = "manifest.json"
FORMAT = "unifiedneuroprep-checksums"
BLOCK = 1024 * 1024
EXIT_MATCH, EXIT_MISMATCH, EXIT_INCOMPLETE = 0, 1, 2


class HashingReader(object):
    """File-like wrapper that hashes every byte read through it (the whole archive in one pass)."""

    def __init__(self, stream):
        self.stream = stream
        self.digest = hashlib.sha256()
        self.size = 0

    def read(self, size=-1):
        data = self.stream.read(size)
        self.digest.update(data)
        self.size += len(data)
        return data

    def drain(self):
        for block in iter(lambda: self.read(BLOCK), b""):
            pass
        return self.digest.hexdigest()


def sha256_stream(stream):
    """(SHA-256 hex, size) of a binary stream, read in 1 MiB blocks."""
    digest = hashlib.sha256()
    size = 0
    for block in iter(lambda: stream.read(BLOCK), b""):
        digest.update(block)
        size += len(block)
    return digest.hexdigest(), size


def sha256_file(path):
    with open(path, "rb") as stream:
        return sha256_stream(stream)


def _safe(path):
    """True for a relative path inside the package (no absolute path, no '..' part)."""
    parts = path.replace("\\", "/").split("/")
    return bool(path) and not path.startswith(("/", "\\")) and ":" not in parts[0] and ".." not in parts


def _report(target, kind):
    return {"target": target, "kind": kind, "status": None, "exit_code": None, "files": 0, "matched": 0,
            "missing": [], "extra": [], "changed": [], "size_only": [], "notes": [], "archive": None,
            "reproducibility": None}


def _finish(report):
    if report["changed"] or report["extra"] or (report["archive"] or {}).get("match") is False:
        report["status"], report["exit_code"] = "mismatch", EXIT_MISMATCH
    elif report["missing"] or report["size_only"] or report.get("incomplete"):
        report["status"], report["exit_code"] = "incomplete", EXIT_INCOMPLETE
    else:
        report["status"], report["exit_code"] = "match", EXIT_MATCH
    report.pop("incomplete", None)
    return report


def _incomplete(report, note):
    report["notes"].append(note)
    report["incomplete"] = True
    return _finish(report)


def _load_checksums(data, report):
    """Parsed checksums.json as ({path: entry}, {path: link target}, archive name); None (with a note) if unusable."""
    try:
        record = json.loads(data.decode("utf-8") if isinstance(data, bytes) else data)
    except (ValueError, UnicodeDecodeError) as exc:
        report["notes"].append("{} is not valid JSON: {}".format(CHECKSUMS, exc))
        return None
    if not isinstance(record, dict) or record.get("format") != FORMAT or not isinstance(record.get("files"), list):
        report["notes"].append("{} is not a UnifiedNeuroPrep checksum list".format(CHECKSUMS))
        return None
    files, links = {}, {}
    for entry in record["files"]:
        path = entry.get("path", "") if isinstance(entry, dict) else ""
        if not _safe(path):
            report["notes"].append("unsafe path in {}: {!r}".format(CHECKSUMS, path))
            return None
        files[path] = entry
    for entry in record.get("links") or []:
        path = entry.get("path", "") if isinstance(entry, dict) else ""
        if not _safe(path):
            report["notes"].append("unsafe path in {}: {!r}".format(CHECKSUMS, path))
            return None
        links[path] = entry.get("target", "")
    return files, links, record.get("package")


def _compare(report, files, links, found_files, found_links, found_other):
    """Fill missing / extra / changed from what was found: {path: (sha256 or None, size)}, {path: target}."""
    report["files"] = len(files) + len(links)
    for path, entry in sorted(files.items()):
        if path not in found_files:
            if path in found_links or path in found_other:
                report["changed"].append({"path": path, "reason": "not a regular file"})
            else:
                report["missing"].append(path)
            continue
        digest, size = found_files[path]
        expected_size, expected_sha = entry.get("size"), entry.get("sha256")
        if expected_size is not None and size != expected_size:
            report["changed"].append({"path": path, "reason": "size {} bytes, expected {}".format(size, expected_size)})
        elif not expected_sha:
            report["size_only"].append(path)
        elif digest is not None and digest != expected_sha:
            report["changed"].append({"path": path, "reason": "SHA-256 differs"})
        else:
            report["matched"] += 1
    for path, target in sorted(links.items()):
        if path in found_links:
            if found_links[path] == target:
                report["matched"] += 1
            else:
                report["changed"].append({"path": path, "reason": "link target {!r}, expected {!r}".format(
                    found_links[path], target)})
        elif path in found_files or path in found_other:
            report["changed"].append({"path": path, "reason": "not a symbolic link"})
        else:
            report["missing"].append(path)
    known = set(files) | set(links) | {CHECKSUMS}
    report["extra"] = sorted(path for path in set(found_files) | set(found_links) if path not in known)
    if report["size_only"]:
        report["notes"].append("{} file(s) without a SHA-256: size-only check".format(len(report["size_only"])))


def _read_manifest(folder, archive_name=None):
    """manifest.json in folder when it describes archive_name (or any archive when None); else None."""
    path = os.path.join(folder, MANIFEST)
    try:
        with open(path, "rb") as stream:
            manifest = json.loads(stream.read().decode("utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(manifest, dict) or not manifest.get("archive"):
        return None
    if archive_name is not None and manifest["archive"] != archive_name:
        return None
    return manifest


def verify_tar(path, use_manifest=True):
    """Read the archive once as a stream: hash each member and the whole file, then compare.

    use_manifest: also compare with manifest.json beside the archive (False while the package is being written).
    """
    path = os.path.abspath(path)
    report = _report(path, "archive")
    manifest = _read_manifest(os.path.dirname(path), os.path.basename(path)) if use_manifest else None
    if manifest:
        report["reproducibility"] = manifest.get("reproducibility")
    found_files, found_links, found_other, checksums = {}, {}, set(), None
    try:
        with open(path, "rb") as raw:
            reader = HashingReader(raw)
            with tarfile.open(fileobj=reader, mode="r|*") as bundle:
                for member in bundle:
                    name = member.name[2:] if member.name.startswith("./") else member.name
                    name = name.rstrip("/")
                    for table in (found_files, found_links):
                        table.pop(name, None)
                    found_other.discard(name)
                    if member.isfile():
                        stream = bundle.extractfile(member)
                        if name == CHECKSUMS:
                            checksums = stream.read()
                            found_files[name] = (hashlib.sha256(checksums).hexdigest(), len(checksums))
                        else:
                            found_files[name] = sha256_stream(stream)
                    elif member.issym():
                        found_links[name] = member.linkname
                    elif member.islnk():
                        target = member.linkname[2:] if member.linkname.startswith("./") else member.linkname
                        if target in found_files:
                            found_files[name] = found_files[target]
                        else:
                            found_other.add(name)
                    elif not member.isdir():
                        found_other.add(name)
            archive_sha = reader.drain()
    except (OSError, tarfile.TarError, EOFError) as exc:
        return _incomplete(report, "cannot read archive: {}".format(exc))
    if manifest and manifest.get("sha256"):
        report["archive"] = {"sha256": archive_sha, "expected": manifest["sha256"],
                             "match": archive_sha == manifest["sha256"]}
        if not report["archive"]["match"]:
            report["notes"].append("archive SHA-256 differs from {}".format(MANIFEST))
    else:
        report["archive"] = {"sha256": archive_sha, "expected": None, "match": None}
        if use_manifest:
            report["notes"].append("no {} for this archive beside it: whole-archive SHA-256 not compared".format(MANIFEST))
    if checksums is None:
        if report["archive"]["match"]:
            report["files"] = report["matched"] = len(found_files) + len(found_links)
            report["notes"].append("older package without {}: whole-archive SHA-256 matched, no per-file "
                                   "check".format(CHECKSUMS))
            return _finish(report)
        if report["archive"]["match"] is False:
            return _finish(report)
        return _incomplete(report, "no {} in the archive and no archive hash to compare".format(CHECKSUMS))
    expected_sha = ((manifest or {}).get("integrity") or {}).get("checksums_sha256")
    if expected_sha and found_files[CHECKSUMS][0] != expected_sha:
        report["changed"].append({"path": CHECKSUMS, "reason": "SHA-256 differs from {}".format(MANIFEST)})
    parsed = _load_checksums(checksums, report)
    if parsed is None:
        return _incomplete(report, "cannot use {}".format(CHECKSUMS))
    _compare(report, parsed[0], parsed[1], found_files, found_links, found_other)
    return _finish(report)


def verify_folder(folder):
    """Compare an unpacked package folder (with checksums.json at its top) file by file."""
    folder = os.path.abspath(folder)
    report = _report(folder, "folder")
    try:
        with open(os.path.join(folder, CHECKSUMS), "rb") as stream:
            data = stream.read()
    except OSError as exc:
        return _incomplete(report, "cannot read {}: {}".format(CHECKSUMS, exc))
    parsed = _load_checksums(data, report)
    if parsed is None:
        return _incomplete(report, "cannot use {}".format(CHECKSUMS))
    files, links, package = parsed
    found_files, found_links, found_other = {}, {}, set()
    for root, dirs, names in os.walk(folder):
        relative = os.path.relpath(root, folder)
        prefix = "" if relative == "." else relative.replace(os.sep, "/") + "/"
        for name in list(dirs):
            if os.path.islink(os.path.join(root, name)):
                dirs.remove(name)
                names.append(name)
        for name in names:
            path, full = prefix + name, os.path.join(root, name)
            if os.path.islink(full):
                found_links[path] = os.readlink(full)
            elif os.path.isfile(full):
                expected = files.get(path)
                size = os.path.getsize(full)
                if expected is None or not expected.get("sha256") or expected.get("size") not in (None, size):
                    found_files[path] = (None, size)  # extra, size-only or already changed: no need to hash
                    continue
                try:
                    found_files[path] = sha256_file(full)
                except OSError as exc:
                    report["changed"].append({"path": path, "reason": "unreadable: {}".format(exc)})
                    files.pop(path)
            else:
                found_other.add(path)
    _compare(report, files, links, found_files, found_links, found_other)
    beside = [name for name in (package, MANIFEST, "METHODS.md", "METHODS.txt") if name and name in report["extra"]]
    if package in beside:  # unpacked in the folder that also holds the archive and its manifest
        report["extra"] = [name for name in report["extra"] if name not in beside]
        report["notes"].append("ignored the archive, manifest and methods copies beside the unpacked files: " + ", ".join(beside))
    return _finish(report)


def _merge(target, reports):
    """One report over several packages (a packages/ folder with one subfolder per route)."""
    merged = {"target": target, "kind": "packages", "packages": reports, "status": None, "exit_code": None}
    codes = [item["exit_code"] for item in reports]
    merged["exit_code"] = EXIT_MISMATCH if EXIT_MISMATCH in codes else max(codes)
    merged["status"] = {EXIT_MATCH: "match", EXIT_MISMATCH: "mismatch", EXIT_INCOMPLETE: "incomplete"}[
        merged["exit_code"]]
    return merged


def verify(target):
    """Report for a .tar, an unpacked package, a folder holding <name>.tar + manifest.json, or a packages/ folder."""
    if os.path.isfile(target):
        return verify_tar(target)
    if not os.path.isdir(target):
        return _incomplete(_report(os.path.abspath(target), "missing"), "no such file or folder")
    if os.path.isfile(os.path.join(target, CHECKSUMS)):
        return verify_folder(target)
    manifest = _read_manifest(target)
    if manifest and os.path.isfile(os.path.join(target, manifest["archive"])):
        return verify_tar(os.path.join(target, manifest["archive"]))
    children = sorted(name for name in os.listdir(target) if _read_manifest(os.path.join(target, name)))
    if children:
        return _merge(os.path.abspath(target), [verify(os.path.join(target, name)) for name in children])
    return _incomplete(_report(os.path.abspath(target), "folder"),
                       "no {} (unpacked package) and no {} with its archive here".format(CHECKSUMS, MANIFEST))


def _text(report, limit=20):
    if report.get("kind") == "packages":
        lines = [_text(item, limit) for item in report["packages"]]
        return "\n".join(lines + ["{}: {} ({} package(s))".format(report["status"].upper(), report["target"],
                                                                 len(report["packages"]))])
    lines = ["{}: {}".format(report["status"].upper(), report["target"])]
    lines.append("  {} of {} file(s) and link(s) match".format(report["matched"], report["files"]))
    archive = report.get("archive") or {}
    if archive.get("match") is not None:
        lines.append("  archive SHA-256 " + ("matches manifest.json" if archive["match"] else "DIFFERS from manifest.json"))
    for key, label in (("changed", "changed"), ("missing", "missing"), ("extra", "extra"), ("size_only", "size only")):
        items = report[key]
        for item in items[:limit]:
            lines.append("  {:9} {}".format(label, item if isinstance(item, str) else
                                            "{} ({})".format(item["path"], item["reason"])))
        if len(items) > limit:
            lines.append("  {:9} ... {} more".format(label, len(items) - limit))
    lines.extend("  note: " + note for note in report["notes"])
    level = report.get("reproducibility") or {}
    if level.get("level") is not None:
        lines.append("  reproducibility {}/5 {} (recorded in manifest.json)".format(level["level"], level.get("label", "")))
    return "\n".join(lines)


def main(argv=None, prog=None):
    parser = argparse.ArgumentParser(
        prog=prog, description="Check a UnifiedNeuroPrep package against its SHA-256 checksums. "
        "Exit 0 all match, 1 mismatch, 2 incomplete (missing files or no checksums).")
    parser.add_argument("target", nargs="?",
                        help="package .tar, unpacked package folder, folder with <name>.tar and manifest.json, or a "
                             "packages/ folder (default: the folder holding verify.py)")
    parser.add_argument("--json", action="store_true", help="print the report as JSON")
    args = parser.parse_args(argv)
    # As verify.py the default is the folder holding the script; from the UnifiedNeuroPrep CLI the current folder.
    target = args.target or (os.getcwd() if prog else os.path.dirname(os.path.abspath(__file__)))
    report = verify(target)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(_text(report))
    return report["exit_code"]


if __name__ == "__main__":
    sys.exit(main())
