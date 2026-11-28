"""Create local, self-contained modality archives; no network destination."""
from __future__ import annotations

import csv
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
from .locks import project_lock, temporary_path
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

    def __init__(self, project: Project, share: bool = True, visits: "VisitFilter | None" = None):
        self.visits = visits
        self.rewritten: dict[str, str] = {}
        if not share:   # only the visit filter (excluded visits), no rewriting of local names
            self.tokens = []
            return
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
        if self.visits and self.visits.is_table(arcname):
            data = self.visits.table(path)
            if data is not None:   # rows of excluded visits dropped
                text_data = data.decode("utf-8")
                if self.tokens:
                    text_data = "".join(scrub(line, self.tokens) for line in text_data.splitlines(keepends=True))
                data = text_data.encode("utf-8")
                info.size = len(data)
                bundle.addfile(info, io.BytesIO(data))
                if self.tokens:
                    self.rewritten[arcname] = hashlib.sha256(data).hexdigest()
                return
        if text and self.tokens and path.name.lower().endswith(SHAREABLE_SUFFIXES):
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
        if self.visits and self.visits.skip(arcname) and not (source.is_dir() and not source.is_symlink()):
            return
        if source.is_dir() and not source.is_symlink():
            bundle.addfile(self._header(bundle.gettarinfo(str(source), arcname=arcname)))
            for child in sorted(os.listdir(source)):
                self.add(bundle, source / child, f"{arcname}/{child}")
        else:
            self.add_file(bundle, source, arcname)


DATA_FOLDERS = ("derivatives", "features", "reconstruction", "registered_atlases", "connectivity")
DATA_TABLES = ("products.csv", "index.csv")
SUBJECT_COLUMNS = ("participant_id", "subject_id", "subject", "sub")
SESSION_COLUMNS = ("session_id", "session", "ses")


class VisitFilter:
    """Visits a researcher excluded (``./run.sh review`` decision "exclude") leave the data products of a package,
    also when they were processed before the decision: their files under the data folders (and the EEG recording
    folders <sub>/<ses>/... at the route root) and their rows in the data tables. ``left_out.tsv`` keeps them with the reason, ``qc/`` and ``logs/`` keep the records. Without this the
    package listed a visit as EXCLUDED and still delivered its outputs (lab pipeline lesson 174)."""

    def __init__(self, modality: str, visits: set[tuple[str, str]]):
        self.modality = modality
        self.visits = {(subject, session or "") for subject, session in visits}
        self.tags = {f"{subject}_{session}" if session else subject for subject, session in self.visits}

    def _in_data(self, arcname: str) -> bool:
        parts = arcname.split("/")
        return len(parts) > 1 and parts[0] == self.modality and (parts[1] in DATA_FOLDERS or parts[1].startswith("sub-")
                                                                  or (len(parts) == 2 and parts[1] in DATA_TABLES))

    def _below(self, arcname: str) -> list[str]:
        """the path below the data folder; per-recording folders at the route root (EEG <sub>/<ses>/<recording>/...)
        are data themselves, so their subject folder is part of it"""
        parts = arcname.split("/")
        if not self._in_data(arcname) or len(parts) < 2:
            return []
        return parts[1:] if parts[1].startswith("sub-") else parts[2:]

    def _names_visit(self, parts: list[str]) -> bool:
        """parts = path below the data folder: <sub>/<ses>/... folders, a folder named <sub>_<ses>, or a file whose
        name starts with <sub>_<ses>_ (or <sub>_ for a study without sessions)."""
        folders, name = parts[:-1], parts[-1]
        for subject, session in self.visits:
            for index, part in enumerate(folders):
                if part == subject and (not session or (index + 1 < len(parts) - 1 and parts[index + 1] == session)):
                    return True
        return (any(part == tag for part in folders for tag in self.tags) or
                any(name == tag or name.startswith((tag + "_", tag + ".")) for tag in self.tags))

    def skip(self, arcname: str) -> bool:
        """True for a file of an excluded visit inside the data folders (also the EEG recording folders)."""
        below = self._below(arcname)
        return bool(below) and self._names_visit(below)

    def is_table(self, arcname: str) -> bool:
        return self._in_data(arcname) and arcname.lower().endswith((".csv", ".tsv"))

    def _row_visit(self, row: dict) -> bool:
        lower = {str(key).lower(): (value or "").strip() for key, value in row.items() if key is not None}
        path = lower.get("path", "").split("/")
        if len(path) > 1 and path[0] in DATA_FOLDERS:   # products.csv: one row per file of the route
            return self._names_visit(path[1:])
        if len(path) > 1 and path[0].startswith("sub-"):   # EEG recording folders at the route root
            return self._names_visit(path)
        subject = next((lower[c] for c in SUBJECT_COLUMNS if lower.get(c)), "")
        if subject:
            subject = subject if subject.startswith("sub-") else "sub-" + subject
            session = next((lower[c] for c in SESSION_COLUMNS if lower.get(c)), "")
            if session and not session.startswith("ses-") and "_ses-" not in session:
                session = "ses-" + session
            session = session.split("_")[-1] if "_ses-" in session else session
            return (subject, session) in self.visits or (subject, "") in self.visits
        return any(value == tag or value.startswith(tag + "_") for value in lower.values() for tag in self.tags)

    def table(self, path: Path) -> bytes | None:
        """The table without the rows of excluded visits; None when it has none (or is not a readable table)."""
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        delimiter = "\t" if path.name.lower().endswith(".tsv") else ","
        rows = list(csv.DictReader(io.StringIO(text), delimiter=delimiter))
        if not rows or not any(self._row_visit(row) for row in rows):
            return None
        stream = io.StringIO()
        writer = csv.DictWriter(stream, fieldnames=list(rows[0].keys()), delimiter=delimiter, lineterminator="\n")
        writer.writeheader()
        writer.writerows(row for row in rows if not self._row_visit(row))
        return stream.getvalue().encode("utf-8")


def excluded_visits(project: Project, modality: str) -> set[tuple[str, str]]:
    """(participant_id, session_id) of the visits a researcher excluded for this route and of the visits the plan's
    duplicate check left out as copies (empty without a BIDS root)."""
    bids = getattr(project, "bids", None)
    if not bids or not Path(bids).is_dir() or not isinstance(project, Project):
        return set()
    from .duplicates import left_out_visits
    from .inventory import discover
    from .leftout import review_exclusions
    return set(review_exclusions(project, modality, discover(Path(bids)))) | set(left_out_visits(project, modality))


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
    """Bundle existing products, reports, QC and logs for each processed route (one packaging run of a project at a
    time: a second waits for the "package" lock, locks.py, and then packages what is on disk).

    shareable: rewrite local roots, home folder, user and host names in the text records (ShareableWriter);
    the manifest then records "shareable": true and the SHA-256 of every rewritten member.
    Each archive also gets <route>/METHODS.md and METHODS.txt (methods.py: steps with complete run records,
    recorded versions and settings, references), written beside manifest.json too.
    """
    with project_lock(project, "package"):
        return _package_project(project, shareable)


def _package_project(project: Project, shareable: bool) -> list[Path]:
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
                                            "preflight.tsv", "duplicates.tsv", "sdc_plan.tsv", "sdc_plan_notice.md")]
        if modality == "eeg":
            sources.extend(recording_sources(root, strict=True))
        sources = [path for path in sources if path.exists()]
        if not sources:
            continue
        destination = project.output / "packages" / modality
        destination.mkdir(parents=True, exist_ok=True)
        archive = destination / f"{project.name}_{modality}.tar"
        temporary = temporary_path(archive)  # one name per packaging run
        excluded = excluded_visits(project, modality)
        visits = VisitFilter(modality, excluded) if excluded else None
        writer = ShareableWriter(project, share=shareable, visits=visits) if shareable or visits else None
        if visits:
            print(f"{modality}: {len(excluded)} excluded or duplicate visit(s) left out of the data products "
                  f"(kept in left_out.tsv): {', '.join(sorted(visits.tags)[:5])}", flush=True)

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
        if visits:
            manifest["excluded_visits"] = sorted(visits.tags)
        if writer and shareable:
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
