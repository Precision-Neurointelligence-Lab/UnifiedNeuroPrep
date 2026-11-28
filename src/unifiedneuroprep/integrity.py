"""Per-file SHA-256 checksums, a standalone verify.py and a write-time check for every package archive.

``HashingTarFile`` hashes each regular member while it is written (one read of every source file, also for
members rewritten by --shareable), so no file is read twice to build the list. ``seal`` then adds ``verify.py``
(a copy of ``verify_package.py``, standard library only) and ``checksums.json`` to the archive; ``check_written``
reads the finished archive once, as ``verify.py`` would, and returns the whole-archive SHA-256 together with the
``integrity`` record for manifest.json.
"""
from __future__ import annotations

from datetime import datetime, timezone
import io
import json
from pathlib import Path
import tarfile
import time

from .verify_package import CHECKSUMS, FORMAT, HashingReader, verify_tar

VERIFY_SCRIPT = "verify.py"
_SOURCE = Path(__file__).with_name("verify_package.py")


class HashingTarFile(tarfile.TarFile):
    """TarFile that records size and SHA-256 of each regular member and the target of each link as it is added."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.recorded: dict[str, dict] = {}
        self.links: dict[str, str] = {}

    def addfile(self, tarinfo, fileobj=None, *args, **kwargs):
        name = tarinfo.name
        self.recorded.pop(name, None)
        self.links.pop(name, None)
        if tarinfo.isreg() and fileobj is not None:
            reader = HashingReader(fileobj)
            super().addfile(tarinfo, reader, *args, **kwargs)
            self.recorded[name] = {"path": name, "size": tarinfo.size, "sha256": reader.digest.hexdigest()}
            return
        super().addfile(tarinfo, fileobj, *args, **kwargs)
        if tarinfo.issym():
            self.links[name] = tarinfo.linkname
        elif tarinfo.islnk() and tarinfo.linkname in self.recorded:
            self.recorded[name] = {**self.recorded[tarinfo.linkname], "path": name}


def open_archive(path: Path) -> HashingTarFile:
    return HashingTarFile.open(path, "w")


def _add_bytes(bundle: tarfile.TarFile, name: str, data: bytes, mode: int) -> None:
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(data), mode, int(time.time())
    bundle.addfile(info, io.BytesIO(data))


def seal(bundle: HashingTarFile, package: str) -> dict:
    """Add verify.py, then checksums.json listing every member written so far (verify.py included)."""
    _add_bytes(bundle, VERIFY_SCRIPT, _SOURCE.read_bytes(), 0o755)
    files = [entry for name, entry in sorted(bundle.recorded.items()) if name != CHECKSUMS]
    record = {"format": FORMAT, "version": 1, "algorithm": "sha256", "package": package,
              "files": files, "links": [{"path": name, "target": target} for name, target in sorted(bundle.links.items())],
              "note": f"Run 'python3 {VERIFY_SCRIPT}' in the unpacked package or 'python3 {VERIFY_SCRIPT} "
                      f"{package}': exit 0 all files match, 1 mismatch, 2 incomplete. {CHECKSUMS} itself is "
                      "checked against checksums_sha256 in manifest.json."}
    data = (json.dumps(record, indent=1) + "\n").encode("utf-8")
    _add_bytes(bundle, CHECKSUMS, data, 0o644)
    return {"files": len(files), "links": len(record["links"]), "bytes": sum(entry["size"] for entry in files),
            "checksums_sha256": bundle.recorded[CHECKSUMS]["sha256"]}


def check_written(archive: Path, sealed: dict) -> tuple[str, dict]:
    """Read the finished archive once: (whole-archive SHA-256, integrity record); RuntimeError when it differs."""
    report = verify_tar(str(archive), use_manifest=False)
    found = (report.get("archive") or {}).get("sha256")
    if report["status"] != "match" or not found:
        problems = [item["path"] for item in report["changed"]] + report["missing"] + report["extra"]
        raise RuntimeError(f"package failed its integrity check: {archive} ({', '.join(problems[:5]) or report['notes']})")
    return found, {"verified": True, "algorithm": "sha256", "checksums": CHECKSUMS,
                   "checksums_sha256": sealed["checksums_sha256"], "verify_script": VERIFY_SCRIPT,
                   "files": sealed["files"], "links": sealed["links"], "bytes": sealed["bytes"],
                   "verified_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                   "note": f"Every file in the archive was re-read after writing and matched {CHECKSUMS}. "
                           f"Check a copy with 'python3 {VERIFY_SCRIPT}' (no UnifiedNeuroPrep needed) or "
                           "'./run.sh verify <package>'."}


def flag_level(level: dict | None, verified: dict) -> dict | None:
    """The 0-5 reproducibility record with ``integrity_verified`` added; the level number is unchanged."""
    if not isinstance(level, dict):
        return level
    return {**level, "integrity_verified": bool(verified.get("verified"))}


def write_script(destination: Path) -> Path:
    """verify.py beside the archive, so 'python3 verify.py <name>.tar' works before unpacking."""
    target = destination / VERIFY_SCRIPT
    partial = target.with_suffix(".py.part")
    partial.write_bytes(_SOURCE.read_bytes())
    partial.chmod(0o755)
    partial.replace(target)
    return target
