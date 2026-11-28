"""One fMRIPrep run per visit for the sMRI and fMRI routes.

A subject with session folders is processed once per (subject, session): a BIDS filter file selects that session,
the run writes into its own output folder (with its own FreeSurfer SUBJECTS_DIR), and the finished visit is then
merged into the shared derivatives tree:

    <route>/derivatives/sub-X/ses-Y/...                        anatomy, BOLD, confounds, field maps
    <route>/derivatives/sub-X/figures/                         report figures (names carry the session)
    <route>/derivatives/sourcedata/freesurfer/sub-X_ses-Y/     this visit's own FreeSurfer subject
    <route>/derivatives/sub-X_ses-Y.html                       this visit's report, written last (done marker)

So every visit gets its own anatomy and FreeSurfer reconstruction: fMRIPrep never averages T1w images across visits,
and a T2w/FLAIR present at some visits only cannot change the surfaces (see DEFAULT_FMRIPREP_ARGS). This works with
every fMRIPrep version, including 25.1.x, which has no ``--subject-anatomical-reference``. Subjects without session
folders have one visit and keep one run per subject written directly into the derivatives tree.

Each visit has its own work directory, run folder, filter file, log and run record, so a later scheduler can run
one visit per job.
"""
from __future__ import annotations

import gzip
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .fmriprep_patches import image_version
from .runtimes import engine_command

FILTER_KEYS = ("t1w", "t2w", "flair", "bold", "sbref", "fmap")


def visit_tag(subject: str, session: str) -> str:
    return f"{subject}_{session}" if session else subject


def version_tuple(version: str | None) -> tuple[int, ...] | None:
    if not version:
        return None
    found = re.match(r"(\d+)\.(\d+)(?:\.(\d+))?", version)
    return tuple(int(part) for part in found.groups(default="0")) if found else None


def visit_filter(session: str, version: str | None) -> dict[str, dict[str, str]]:
    """BIDS filter that limits one fMRIPrep run to one session (filter values must be strings).

    fMRIPrep 25.2 and later pass the session list to sdcflows themselves and stop with "Filters include session,
    but session is already defined" when the fmap filter also names it; 25.1.x needs the key to keep field maps of
    other sessions out. An unknown version keeps the key (25.1 behaviour).
    """
    label = session.removeprefix("ses-")
    selected = {key: {"session": label} for key in FILTER_KEYS}
    parsed = version_tuple(version)
    if parsed is not None and parsed >= (25, 2):
        selected["fmap"].pop("session")
    return selected


_VERSIONS: dict[tuple[str, str], str | None] = {}


def fmriprep_version(engine: str, image: str) -> str | None:
    """fMRIPrep version from the image name, else asked once from the image itself; None when unknown."""
    named = image_version(image)
    if named:
        return named
    key = (engine, image)
    if key not in _VERSIONS:
        probe = "import fmriprep; print(fmriprep.__version__)"
        local = str(Path(image).expanduser().resolve()) if image.endswith((".sif", ".simg")) else image
        command = (["docker", "run", "--rm", "--entrypoint", "python", local, "-c", probe] if engine == "docker"
                   else [engine_command("apptainer"), "exec", "--cleanenv", local, "python", "-c", probe])
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=900)
            found = re.search(r"\d+\.\d+\.\d+", result.stdout) if result.returncode == 0 else None
            _VERSIONS[key] = found.group(0) if found else None
        except (OSError, subprocess.TimeoutExpired):
            _VERSIONS[key] = None
    return _VERSIONS[key]


def write_filter(path: Path, selected: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".part")
    temporary.write_text(json.dumps(selected, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(path)


def run_report(run_out: Path, subject: str, session: str) -> Path | None:
    """The report of a finished per-visit run: sub-X.html, sub-X_ses-Y.html or the split sub-X_anat.html."""
    for name in (f"{subject}.html", f"{visit_tag(subject, session)}.html", f"{subject}_anat.html"):
        if (run_out / name).is_file():
            return run_out / name
    return None


def visit_reports(derivatives: Path, subject: str, session: str, kind: str = "anat") -> list[Path]:
    """Report candidates of one visit in the derivatives tree, most complete first.

    fMRIPrep writes one report, or splits it into an anatomical and a functional report for subjects with many
    sessions; per-visit runs are renamed to <tag>.html, <tag>_anat.html and <tag>_func.html when merged.
    """
    tag = visit_tag(subject, session)
    if not session:
        return [derivatives / f"{subject}.html"]
    names = [f"{tag}.html", f"{tag}_{'func' if kind == 'func' else 'anat'}.html"]
    return [derivatives / name for name in names]


def freesurfer_dir(root: Path, subject: str, session: str) -> Path | None:
    """FreeSurfer subject of one run: sub-X, or sub-X_ses-Y when fMRIPrep tracks sessions itself."""
    fs = root / "sourcedata" / "freesurfer"
    for name in ((visit_tag(subject, session), subject) if session else (subject,)):
        if (fs / name).is_dir():
            return fs / name
    return None


def _gzip_ok(path: Path) -> bool:
    try:
        with gzip.open(path, "rb") as stream:
            while stream.read(1 << 20):
                pass
        return True
    except (OSError, EOFError):
        return False


def partial_files_checker():
    """The shared standard-library checker of files cut short while being written (pipelines/common)."""
    from importlib.util import module_from_spec, spec_from_file_location
    checker_path = Path(__file__).resolve().parents[2] / "pipelines/common/check_partial_files.py"
    spec = spec_from_file_location("unifiedneuroprep_check_partial_files", checker_path)
    assert spec and spec.loader
    checker = module_from_spec(spec)
    spec.loader.exec_module(checker)
    return checker


def remove_partial_outputs(run_root: Path, subject: str, *, shared: bool = False) -> list[str]:
    """Delete fMRIPrep outputs of an earlier attempt that a kill cut short, so fMRIPrep writes them again.

    fMRIPrep >= 24 reuses the anatomical and BOLD "fit" outputs it finds in its output folder (transforms, surfaces,
    references), so a transform .h5 or surface .gii cut short by a preemption is trusted and a later step fails, or
    the broken file is delivered. Checks .h5, .gz / .mgz, .nii, .gii and .json; sourcedata/ (FreeSurfer, checked in
    prepare_resume) and logs/ are skipped. A shared run folder (subjects without sessions write straight into the
    derivatives) is checked only inside this subject's folder.
    """
    if not (run_root / subject).is_dir():
        return []
    checker = partial_files_checker()
    removed = []
    for name in checker.files_under([str(run_root / subject if shared else run_root)], {"sourcedata", "logs"}):
        if checker.kind(name) is None:
            continue
        problem = checker.check(name)
        if problem:
            os.remove(name)
            removed.append(f"{name} ({problem})")
    return removed


def prepare_resume(run_root: Path, subject: str, session: str, *, shared: bool = False) -> list[str]:
    """Remove what an interrupted run leaves behind and a resumed recon-all or fMRIPrep would trust or refuse.

    Touches only this visit's FreeSurfer subject and this visit's fMRIPrep outputs (files cut short).
    Returns one line per removed item for the run log.
    """
    removed: list[str] = remove_partial_outputs(run_root, subject, shared=shared)
    fs = run_root / "sourcedata" / "freesurfer"
    names = (visit_tag(subject, session), subject) if session else (subject,)
    for subject_dir in (fs / name for name in names):
        if not subject_dir.is_dir():
            continue
        # recon-all refuses to start while scripts/IsRunning.* exists; the run that wrote it is gone.
        for path in (subject_dir / "scripts").glob("IsRunning*"):
            path.unlink()
            removed.append(str(path))
        # A kill while FreeSurfer writes a volume leaves an empty or cut .mgz that a resumed recon-all trusts.
        mri = subject_dir / "mri"
        for path in sorted([*mri.glob("*.mgz"), *mri.glob("*/*.mgz")]):
            if path.is_file() and not _gzip_ok(path):
                path.unlink()
                removed.append(str(path))
        # Surfaces, labels and transforms are never empty when complete.
        for folder in ("surf", "label", "mri/transforms"):
            for path in (subject_dir / folder).glob("*"):
                if path.is_file() and not path.is_symlink() and path.stat().st_size == 0:
                    path.unlink()
                    removed.append(str(path))
        # A stats table cut short would otherwise go into the feature tables.
        from importlib.util import module_from_spec, spec_from_file_location
        checker_path = Path(__file__).resolve().parents[2] / "pipelines/fmri/tools/fs_status.py"
        spec = spec_from_file_location("unifiedneuroprep_fs_status_resume", checker_path)
        assert spec and spec.loader
        checker = module_from_spec(spec)
        spec.loader.exec_module(checker)
        for path in sorted((subject_dir / "stats").glob("*.stats")):
            if checker.damaged_stats(path):
                path.unlink()
                removed.append(str(path))
        # Interrupted during the first import: no input volume, so recon-all cannot resume this folder.
        if not (mri / "orig" / "001.mgz").exists() and not (mri / "orig.mgz").exists():
            shutil.rmtree(subject_dir)
            removed.append(str(subject_dir))
    # fMRIPrep copies fsaverage on first use and later only checks that the folder exists; an interrupted copy
    # stays partial. A private run folder drops it so the next attempt copies it again.
    fsaverage = fs / "fsaverage"
    if not shared and fsaverage.is_dir():
        shutil.rmtree(fsaverage)
        removed.append(str(fsaverage))
    return removed


def _replace_dir(source: Path, target: Path) -> None:
    """Move a folder over an existing one without leaving a mixed state."""
    target.parent.mkdir(parents=True, exist_ok=True)
    old = target.with_name(f".{target.name}.replaced")
    if old.exists():
        shutil.rmtree(old)
    if target.exists():
        os.replace(target, old)
    os.replace(source, target)
    if old.exists():
        shutil.rmtree(old)


def merge_visit(run_out: Path, derivatives: Path, subject: str, session: str) -> dict[str, str]:
    """Move one finished per-visit run into the shared derivatives tree; the visit report is written last."""
    tag = visit_tag(subject, session)
    source = run_out / subject
    target = derivatives / subject
    moved: dict[str, str] = {}
    staged = target / f".{session}.merge"
    if staged.exists():
        shutil.rmtree(staged)
    staged.parent.mkdir(parents=True, exist_ok=True)
    # Nothing left to move means an interrupted merge already moved the visit folder: keep it.
    if (source / session).is_dir() or (source / "anat").is_dir():
        if (source / session).is_dir():
            os.replace(source / session, staged)
        else:
            staged.mkdir()
        # A single visit's anatomy may be written at subject level; it belongs to this visit.
        if (source / "anat").is_dir() and not (staged / "anat").exists():
            os.replace(source / "anat", staged / "anat")
        _replace_dir(staged, target / session)
        moved["visit"] = str(target / session)
    for folder in ("figures", "log"):
        if not (source / folder).is_dir():
            continue
        destination = target / folder
        destination.mkdir(parents=True, exist_ok=True)
        for item in sorted((source / folder).iterdir()):
            if item.is_dir():
                _replace_dir(item, destination / item.name)
            else:
                os.replace(item, destination / item.name)
    fs = freesurfer_dir(run_out, subject, session)
    if fs is not None:
        _replace_dir(fs, derivatives / "sourcedata" / "freesurfer" / tag)
        moved["freesurfer"] = str(derivatives / "sourcedata" / "freesurfer" / tag)
    description = run_out / "dataset_description.json"
    if description.is_file() and not (derivatives / "dataset_description.json").exists():
        shutil.copy2(description, derivatives / "dataset_description.json")
    # fMRIPrep's citation boilerplate (logs/CITATION.*): the first visit's copy is kept for METHODS.md.
    for citation in sorted((run_out / "logs").glob("CITATION.*")):
        kept = derivatives / "logs" / citation.name
        if citation.is_file() and not kept.exists():
            kept.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(citation, kept)
            moved[citation.name] = str(kept)
    # Reports of other sessions (empty when fMRIPrep splits reports) are never taken.
    reports = ((f"{tag}_func.html", f"{tag}_func.html"), (f"{subject}_anat.html", f"{tag}_anat.html"),
               (f"{tag}.html", f"{tag}.html"), (f"{subject}.html", f"{tag}.html"))
    if any((run_out / name).is_file() for name, _ in reports):
        for stale in {renamed for _, renamed in reports}:  # an earlier run of this visit may have split its report
            (derivatives / stale).unlink(missing_ok=True)
    for name, renamed in reports:
        if (run_out / name).is_file():
            os.replace(run_out / name, derivatives / renamed)
            moved[name] = str(derivatives / renamed)
    return moved
