"""Create local, self-contained modality archives; no network destination."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import io
import tarfile
import tempfile
import time

from .project import Project
from .qc import write_qc
from .eeg_output import recording_sources
from .methods import FolderSource, METHODS_NAMES, methods_for
from . import integrity
from .provenance import write_provenance
from .reproducibility import reproducibility_line, scrub, share_tokens


PHENOTYPE_ARCHIVE = "metadata/phenotype"
# Text records rewritten by --shareable; every other member (images, matrices, archives) is copied byte for byte.
SHAREABLE_SUFFIXES = (".json", ".txt", ".log", ".tsv", ".csv", ".md", ".html", ".toml")


class ShareableWriter:
    """Adds members to a tar with local roots, home folder, user and host name replaced in text records.

    Uses the provenance ``scrub`` with tokens from ``share_tokens``: the input BIDS root becomes ``<bids>``, the
    output root ``<output>``, the work folder ``<work>``, the home folder ``~``, the user name ``<user>`` and the
    host name ``<host>``. Text is rewritten line by line (none of these spans a line), so large tables stream.
    A file that is not UTF-8 is copied unchanged. Owner names in the tar headers are dropped and symbolic link
    targets are scrubbed too. ``rewritten`` maps each changed member to the SHA-256 of its new content.
    """

    def __init__(self, project: Project):
        roots = {"<bids>": getattr(project, "bids", None), "<output>": project.output}
        work = getattr(project, "work_dir", None)
        if work:
            roots["<work>"] = work
        try:
            from .local import auto_work_root
            roots["<work-auto>"] = auto_work_root(project)
        except (ImportError, AttributeError, TypeError):
            pass
        self.tokens = [(text, "<work>" if label == "<work-auto>" else label)
                       for text, label in share_tokens(roots)]
        self.rewritten: dict[str, str] = {}

    def _header(self, info: tarfile.TarInfo) -> tarfile.TarInfo:
        info.uname = info.gname = ""
        info.uid = info.gid = 0
        if info.issym() or info.islnk():
            info.linkname = scrub(info.linkname, self.tokens)
        return info

    def _rewrite(self, path: Path, spool) -> bool:
        """Write the rewritten text of path to spool; False (spool unused) when nothing changed or not UTF-8."""
        changed = False
        try:
            with path.open("rb") as stream:
                for raw in stream:
                    line = raw.decode("utf-8")
                    new = scrub(line, self.tokens)
                    changed = changed or new != line
                    spool.write(new.encode("utf-8"))
        except UnicodeDecodeError:
            return False
        return changed

    def add_file(self, bundle: tarfile.TarFile, path: Path, arcname: str, *, text: bool = True) -> None:
        info = bundle.gettarinfo(str(path), arcname=arcname)
        if info is None:  # sockets and other special files; TarFile.add skips them too
            return
        info = self._header(info)
        if not info.isreg():
            bundle.addfile(info)
            return
        if text and path.name.lower().endswith(SHAREABLE_SUFFIXES):
            with tempfile.SpooledTemporaryFile(max_size=64 * 1024 * 1024) as spool:
                if self._rewrite(path, spool):
                    info.size = spool.tell()
                    spool.seek(0)
                    digest = hashlib.sha256()
                    for block in iter(lambda: spool.read(1024 * 1024), b""):
                        digest.update(block)
                    spool.seek(0)
                    bundle.addfile(info, spool)
                    self.rewritten[arcname] = digest.hexdigest()
                    return
        with path.open("rb") as stream:
            bundle.addfile(info, stream)

    def add(self, bundle: tarfile.TarFile, source: Path, arcname: str) -> None:
        """Like TarFile.add(recursive=True): directories first, entries in sorted order, links kept as links."""
        if source.is_dir() and not source.is_symlink():
            bundle.addfile(self._header(bundle.gettarinfo(str(source), arcname=arcname)))
            for child in sorted(os.listdir(source)):
                self.add(bundle, source / child, f"{arcname}/{child}")
        else:
            self.add_file(bundle, source, arcname)


def add_generated(bundle: tarfile.TarFile, arcname: str, text: str) -> None:
    """Add a text file made while packaging (it is not in the project output)."""
    data = text.encode("utf-8")
    info = tarfile.TarInfo(arcname)
    info.size, info.mode, info.mtime = len(data), 0o644, int(time.time())
    bundle.addfile(info, io.BytesIO(data))


def phenotype_sources(bids: Path | None, extra: Path | None = None) -> list[tuple[Path, str]]:
    """Source phenotype files as delivered: [(file, name inside the package)].

    The BIDS participants.tsv / .json, phenotype/, sessions.json and every sub-*/sub-*_sessions.tsv / .json, from the
    BIDS folder and, when that is a view of symlinks, from the raw folder behind it (joined by name, the view first),
    plus the configured [phenotype].file. Per-subject session tables go together into sessions/.
    """
    found: dict[str, Path] = {}
    if bids is not None and bids.is_dir():
        roots = [bids]
        for name in ("participants.tsv", "dataset_description.json"):
            if (bids / name).is_symlink():
                roots.append(Path(os.path.realpath(bids / name)).parent)
        for root in roots:
            top = [root / name for name in ("participants.tsv", "participants.json", "phenotype", "sessions.json")
                   if (root / name).exists()]
            sessions = sorted(root.glob("sub-*/sub-*_sessions.tsv")) + sorted(root.glob("sub-*/sub-*_sessions.json"))
            for path in top + sessions:
                found.setdefault(path.name, path)
    result: list[tuple[Path, str]] = []
    for name, path in found.items():
        if path.is_dir():
            result.extend((item, f"{PHENOTYPE_ARCHIVE}/{name}/{item.relative_to(path).as_posix()}")
                          for item in sorted(path.rglob("*")) if item.is_file())
        elif name.endswith(("_sessions.tsv", "_sessions.json")):
            result.append((path, f"{PHENOTYPE_ARCHIVE}/sessions/{name}"))
        else:
            result.append((path, f"{PHENOTYPE_ARCHIVE}/{name}"))
    if extra is not None and extra.is_file():
        name = extra.name if extra.name not in found else f"configured_{extra.name}"
        result.append((extra, f"{PHENOTYPE_ARCHIVE}/{name}"))
    return result


def package_project(project: Project, shareable: bool = False) -> list[Path]:
    """Bundle existing products, reports, QC and logs for each processed route.

    shareable: rewrite local roots, home folder, user and host names in the text records (ShareableWriter);
    the manifest then records "shareable": true and the SHA-256 of every rewritten member.
    Each archive also gets <route>/METHODS.md and METHODS.txt (methods.py: steps with complete run records,
    recorded versions and settings, references), written beside manifest.json too.
    """
    _, summary = write_qc(project)
    provenance = write_provenance(project) if isinstance(project, Project) else None
    recorded = json.loads(provenance.read_text(encoding="utf-8")) if provenance else {}
    levels = {route["modality"]: route.get("reproducibility") for route in summary.get("routes", [])}
    archives = []
    phenotype = phenotype_sources(getattr(project, "bids", None), getattr(project, "phenotype", None))
    if not phenotype:
        print("Warning: no phenotype files found (participants.tsv, phenotype/, sessions tables or "
              "[phenotype].file); the packages carry no source phenotype", flush=True)
    for modality in project.modalities:
        root = project.output / modality
        if not root.is_dir():
            continue
        sources = [root / name for name in ("derivatives", "features", "reconstruction", "registered_atlases",
                                            "connectivity", "qc", "logs", "products.csv", "index.csv",
                                            "processing_manifest.json", "eeg_settings.json", "left_out.tsv",
                                            "preflight.tsv")]
        if modality == "eeg":
            sources.extend(recording_sources(root, strict=True))
        sources = [path for path in sources if path.exists()]
        if not sources:
            continue
        destination = project.output / "packages" / modality
        destination.mkdir(parents=True, exist_ok=True)
        archive = destination / f"{project.name}_{modality}.tar"
        temporary = archive.with_suffix(".tar.part")
        writer = ShareableWriter(project) if shareable else None

        def add(bundle: tarfile.TarFile, source: Path, arcname: str) -> None:
            if writer:
                writer.add(bundle, source, arcname)
            else:
                bundle.add(source, arcname=arcname, recursive=True)

        with integrity.open_archive(temporary) as bundle:
            for source in sources:
                add(bundle, source, source.relative_to(project.output).as_posix())
            summary = project.output / "qc_summary.json"
            add(bundle, summary, "qc_summary.json")
            if provenance:
                add(bundle, provenance, "provenance.json")
            reviews = project.output / "qc_reviews.json"
            if reviews.is_file():
                add(bundle, reviews, "qc_reviews.json")
            inventory = project.output / "metadata" / "sessions.csv"
            if inventory.is_file():
                add(bundle, inventory, "metadata/sessions.csv")
            for source, name in phenotype:  # file contents, also behind symlinks of a BIDS view
                real = source.resolve()
                if writer:  # source phenotype data as delivered: never rewritten
                    writer.add_file(bundle, real, name, text=False)
                    continue
                with real.open("rb") as stream:
                    bundle.addfile(bundle.gettarinfo(str(real), arcname=name), stream)
            try:
                methods = methods_for(FolderSource(project.output), modality, getattr(project, "name", None))
            except Exception as exc:  # noqa: BLE001 - the methods text never stops packaging
                methods = ()
                print(f"Warning: {modality}: METHODS.md not written ({exc}); "
                      "rerun ./run.sh methods <package> --regenerate", flush=True)
            if writer:
                methods = tuple(scrub(text, writer.tokens) for text in methods)
            for file_name, text in zip(METHODS_NAMES, methods):
                add_generated(bundle, f"{modality}/{file_name}", text)
            sealed = integrity.seal(bundle, archive.name)
        with tarfile.open(temporary, "r") as check:
            members = check.getmembers()
            if not members or not any(member.name == "qc_summary.json" for member in members):
                raise RuntimeError(f"incomplete package: {temporary}")
        archive_sha256, verified = integrity.check_written(temporary, sealed)
        temporary.replace(archive)
        for file_name, text in zip(METHODS_NAMES, methods):
            (destination / file_name).write_text(text, encoding="utf-8")
        manifest = {"modality": modality, "archive": archive.name, "sha256": archive_sha256,
                    "members": len(members), "phenotype_files": [name for _, name in phenotype],
                    "methods": [f"{modality}/{file_name}" for file_name, _ in zip(METHODS_NAMES, methods)],
                    "note": "Local package; QC requires review."}
        if writer:
            manifest["shareable"] = True
            manifest["rewritten_members"] = len(writer.rewritten)
            manifest["rewritten_sha256"] = dict(sorted(writer.rewritten.items()))
            manifest["note"] += (" Shareable: local roots, home folder, user and host names in text records are "
                                 "replaced by <bids>, <output>, <work>, ~, <user> and <host>; "
                                 "rewritten_sha256 lists the SHA-256 of each rewritten member.")
            print(f"{modality}: shareable package, {len(writer.rewritten)} text member(s) rewritten", flush=True)
        section = (recorded.get("modalities") or {}).get(modality)
        manifest["reproducibility"] = integrity.flag_level(
            (section or {}).get("reproducibility") or levels.get(modality), verified)
        manifest["integrity"] = verified
        if section:
            manifest["provenance"] = {"environment": recorded.get("environment"),
                                      **{key: value for key, value in section.items() if key != "reproducibility"}}
        print(reproducibility_line(modality, manifest["reproducibility"]), flush=True)
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        integrity.write_script(destination)
        archives.append(archive)
    return archives
