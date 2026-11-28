"""Sequential workstation execution through pinned external tool containers."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from .anat_view import prepare_anat_view
from .inventory import Session
from .organize import organize_route, organize_smri
from .project import Project

MIN_MEMORY_GB = {"smri": 8, "fmri": 8, "dwi": 8, "eeg": 2, "flair": 8}
IMAGE_KEY = {"smri": "fmriprep", "fmri": "fmriprep", "dwi": "qsiprep", "flair": "lstai"}
# FreeSurfer 7.3.2 mris_expand succeeded at 210 characters and crashed at 220
# with the same surfaces in the source pipeline. Leave margin for version and
# workflow-name differences when estimating the nested midthickness path.
MAX_MIDTHICKNESS_PATH = 204
MIN_AUTO_WORK_FREE_GB = 16


def _midthickness_path_length(work: Path, rows: list[Session]) -> int:
    longest = 0
    for row in rows:
        subject = row.participant_id
        label = subject.removeprefix("sub-")
        session_label = f"{subject}_{row.session_id}" if row.session_id else subject
        candidates = (
            work / subject / "fmriprep_23_1_wf" / f"single_subject_{label}_wf" /
            "anat_preproc_wf/surface_recon_wf/gifti_surface_wf/midthickness/mapflow" /
            "_midthickness1/rh.midthickness",
            work / session_label / "fmriprep_25_1_wf" / f"sub_{session_label}_wf" /
            "anat_fit_wf/surface_recon_wf/midthickness/mapflow" /
            "_midthickness1/rh.midthickness",
        )
        longest = max(longest, *(len(str(path)) for path in candidates))
    return longest


def work_directory(project: Project, modality: str,
                   rows: list[Session]) -> tuple[Path, str | None]:
    """Choose a safe work path; use temporary storage only when needed."""
    work = (project.work_dir / modality) if project.work_dir else project.output / modality / "work"
    if modality not in ("smri", "fmri") or not rows:
        return work, None
    length = _midthickness_path_length(work, rows)
    if length <= MAX_MIDTHICKNESS_PATH:
        return work, None
    issue = (f"estimated FreeSurfer mris_expand midthickness path is {length} characters; "
             f"keep it under {MAX_MIDTHICKNESS_PATH + 1} by setting [execution].work_dir "
             "to a shorter writable path outside the BIDS input tree")
    if project.work_dir:
        return work, issue
    temp_root = Path(tempfile.gettempdir())
    digest = hashlib.sha256(str(project.output).encode()).hexdigest()[:12]
    uid = os.getuid() if hasattr(os, "getuid") else 0
    short_work = temp_root / f"unp-{uid}-{digest}" / modality
    if (temp_root.resolve() == project.bids or project.bids in temp_root.resolve().parents or
            _midthickness_path_length(short_work, rows) > MAX_MIDTHICKNESS_PATH):
        return work, issue + "; the system temporary directory is not a safe short alternative"
    try:
        if shutil.disk_usage(temp_root).free < MIN_AUTO_WORK_FREE_GB * 1024**3:
            return work, issue + f"; temporary storage has less than {MIN_AUTO_WORK_FREE_GB} GiB free"
    except OSError as exc:
        return work, issue + f"; temporary storage is unavailable ({exc})"
    return short_work, None


def freesurfer_work_path_issues(project: Project, modality: str,
                                rows: list[Session]) -> list[str]:
    """Report unresolved long paths for planning and direct execution."""
    _, issue = work_directory(project, modality, rows)
    return [issue] if issue else []


def _prepare_auto_work_root(work: Path) -> None:
    """Keep automatically selected temporary work private to this user."""
    root = work.parent
    try:
        root.mkdir(mode=0o700)
    except FileExistsError:
        pass
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or (hasattr(os, "getuid") and info.st_uid != os.getuid()):
        raise ValueError(f"automatic work directory is not owned by this user: {root}")
    root.chmod(0o700)


def _available_memory_gb() -> float | None:
    candidates: list[int] = []
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                candidates.append(int(line.split()[1]) * 1024)
                break
    cgroup = Path("/sys/fs/cgroup/memory.max")
    if cgroup.is_file():
        value = cgroup.read_text().strip()
        if value.isdigit():
            current = Path("/sys/fs/cgroup/memory.current")
            used = int(current.read_text().strip()) if current.is_file() else 0
            candidates.append(max(0, int(value) - used))
    if sys.platform == "darwin":
        try:
            report = subprocess.check_output(["vm_stat"], text=True)
            page_size = int(report.split("page size of ", 1)[1].split(" bytes", 1)[0])
            counts = {}
            for line in report.splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    if value.strip().rstrip(".").isdigit():
                        counts[key.strip()] = int(value.strip().rstrip("."))
            pages = sum(counts.get(key, 0) for key in ("Pages free", "Pages inactive", "Pages speculative"))
            if pages:
                candidates.append(pages * page_size)
        except (OSError, subprocess.CalledProcessError, ValueError, IndexError):
            pass
    return min(candidates) / 1024**3 if candidates else None


def resources(project: Project) -> tuple[int, int | None]:
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    threads = max(1, min(cores, project.max_threads or 8))
    detected = _available_memory_gb()
    memory = min(project.memory_gb, detected) if project.memory_gb is not None and detected is not None else (project.memory_gb or detected)
    # Reserve some memory for the OS and for the launcher itself.
    usable_mb = max(0, int(memory * 1024 * 0.8)) if memory is not None else None
    return threads, usable_mb


def runtime(project: Project, image: str | None = None) -> str | None:
    preferred = (project.container_runtime,) if project.container_runtime != "auto" else (
        ("apptainer", "docker") if image and (image.endswith((".sif", ".simg")) or image.startswith("docker://"))
        else ("docker", "apptainer"))
    return next((name for name in preferred if shutil.which(name)), None)


def _docker_issue() -> str | None:
    try:
        probe = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5)
        return "Docker daemon is unavailable or this user cannot access it" if probe.returncode else None
    except (OSError, subprocess.TimeoutExpired):
        return "Docker daemon did not respond"


def eeg_engine(project: Project) -> str | None:
    if project.eeg_runtime != "auto":
        return project.eeg_runtime
    return runtime(project, project.eeg_image)


def requirements(project: Project, modality: str) -> tuple[list[str], str]:
    missing: list[str] = []
    if sys.platform == "win32":
        missing.append("native Windows execution is unavailable; use WSL2 with Docker or Apptainer")
    if modality == "eeg":
        engine = eeg_engine(project)
        binary = project.eeg_python if engine == "python" else engine
        if not binary or not (Path(binary).is_file() if "/" in binary else shutil.which(binary)):
            missing.append(f"EEG runtime {binary or 'Docker or Apptainer'}")
        elif engine == "docker":
            issue = _docker_issue()
            if issue:
                missing.append(issue)
        if engine == "docker" and (project.eeg_image.endswith((".sif", ".simg")) or project.eeg_image.startswith("docker://")):
            missing.append("Docker needs an image tag, not a SIF path or docker:// URI")
        if engine == "apptainer" and not (project.eeg_image.endswith((".sif", ".simg")) or project.eeg_image.startswith("docker://")):
            missing.append("Apptainer needs a SIF path or docker:// image URI")
        if engine == "apptainer" and project.eeg_image.endswith((".sif", ".simg")) and not Path(project.eeg_image).expanduser().is_file():
            missing.append(f"EEG image file {project.eeg_image}")
        threads, memory_mb = resources(project)
        required_gb = 8 if project.eeg_source else MIN_MEMORY_GB[modality]
        if memory_mb is None or memory_mb < required_gb * 1024:
            missing.append(f"at least {required_gb} GiB usable memory or [execution].memory_gb")
        return missing, f"{engine or 'container runtime'}; {threads} CPU thread(s); {memory_mb or '?'} MiB memory; sequential"
    image = project.images.get(IMAGE_KEY[modality])
    engine = runtime(project, image)
    if not engine:
        missing.append("Docker or Apptainer")
    elif engine == "docker":
        issue = _docker_issue()
        if issue:
            missing.append(issue)
    if not image:
        missing.append(f"[images].{IMAGE_KEY[modality]}")
    elif image.endswith((".sif", ".simg")) and not Path(image).expanduser().is_file():
        missing.append(f"image file {image}")
    elif engine == "docker" and image.endswith((".sif", ".simg")):
        missing.append("Docker cannot run a SIF image; select Apptainer")
    elif engine == "docker" and image.startswith("docker://"):
        missing.append("Docker needs an image tag without docker://; select Apptainer for this URI")
    elif engine == "apptainer" and not (image.endswith((".sif", ".simg")) or image.startswith("docker://")):
        missing.append("Apptainer needs a SIF path or docker:// image URI")
    if modality == "dwi" and project.recon_spec:
        recon_image = project.images.get("qsirecon")
        recon_engine = runtime(project, recon_image)
        if not recon_image:
            missing.append("[images].qsirecon for the requested reconstruction")
        elif not recon_engine:
            missing.append("Docker or Apptainer for the requested QSIRecon image")
        elif recon_image.endswith((".sif", ".simg")) and not Path(recon_image).expanduser().is_file():
            missing.append(f"image file {recon_image}")
        elif recon_engine == "docker" and recon_image.endswith((".sif", ".simg")):
            missing.append("Docker cannot run a SIF reconstruction image")
        elif recon_engine == "docker" and recon_image.startswith("docker://"):
            missing.append("Docker needs a reconstruction image tag without docker://")
        elif recon_engine == "apptainer" and not (recon_image.endswith((".sif", ".simg")) or recon_image.startswith("docker://")):
            missing.append("Apptainer needs a SIF path or docker:// reconstruction image URI")
        if recon_engine == "docker" and engine != "docker":
            issue = _docker_issue()
            if issue:
                missing.append(issue)
        if project.recon_spec.endswith(".json") and not Path(project.recon_spec).is_file():
            missing.append(f"reconstruction spec file {project.recon_spec}")
    if modality == "dwi" and project.dwi_connectomes:
        if not project.recon_spec:
            missing.append("[dwi].recon_spec for structural connectivity")
        elif not project.recon_spec.endswith(".json"):
            if "mrtrix" in project.dwi_connectomes and not project.recon_spec.startswith("mrtrix_"):
                missing.append("a MRtrix QSIRecon spec for the selected MRtrix connectome")
            if "dsi_studio" in project.dwi_connectomes and project.recon_spec != "dsi_studio_gqi":
                missing.append("dsi_studio_gqi or a custom spec for the selected DSI Studio connectome")
        if not project.dwi_atlas_dir or not project.dwi_atlas_dir.is_dir():
            missing.append(f"DWI-space atlas directory {project.dwi_atlas_dir}")
    if modality == "fmri" and project.fmri_atlas_dir:
        if not project.fmri_atlas_dir.is_dir():
            missing.append(f"fMRI atlas directory {project.fmri_atlas_dir}")
        shared_image = project.images.get("unifiedneuroprep", "unifiedneuroprep:0.1")
        shared_engine = runtime(project, shared_image)
        if not shared_engine:
            missing.append("Docker or Apptainer for the shared fMRI FC environment")
        elif shared_engine == "docker" and (shared_image.endswith((".sif", ".simg")) or shared_image.startswith("docker://")):
            missing.append("Docker needs an image tag for [images].unifiedneuroprep")
        elif shared_engine == "apptainer" and not (shared_image.endswith((".sif", ".simg")) or shared_image.startswith("docker://")):
            missing.append("Apptainer needs a SIF path or docker:// URI for [images].unifiedneuroprep")
    if modality == "flair" and project.flair_atlas_dir and not project.flair_atlas_dir.is_dir():
        missing.append(f"native-FLAIR atlas directory {project.flair_atlas_dir}")
    if modality == "flair" and project.flair_regional:
        regional_image = project.images.get("flair_regional")
        regional_engine = runtime(project, regional_image)
        if not regional_image:
            missing.append("[images].flair_regional (FSL and FreeSurfer environment)")
        elif not regional_engine:
            missing.append("Docker or Apptainer for the FLAIR regional environment")
        elif regional_image.endswith((".sif", ".simg")) and not Path(regional_image).expanduser().is_file():
            missing.append(f"FLAIR regional image file {regional_image}")
        elif regional_engine == "docker" and regional_image.endswith((".sif", ".simg")):
            missing.append("Docker cannot run a SIF FLAIR regional image")
        elif regional_engine == "docker" and regional_image.startswith("docker://"):
            missing.append("Docker needs a FLAIR regional image tag without docker://")
        elif regional_engine == "apptainer" and not (regional_image.endswith((".sif", ".simg")) or
                                                   regional_image.startswith("docker://")):
            missing.append("Apptainer needs a SIF path or docker:// FLAIR regional image URI")
        if not project.tools.get("fs_license") or not project.tools["fs_license"].is_file():
            missing.append("[tools].fs_license for FLAIR regional analysis")
        if regional_engine == "docker" and engine != "docker":
            issue = _docker_issue()
            if issue:
                missing.append(issue)
    if modality in ("smri", "fmri", "dwi"):
        license_file = project.tools.get("fs_license")
        if not license_file or not license_file.is_file():
            missing.append("[tools].fs_license")
    threads, memory_mb = resources(project)
    minimum_mb = MIN_MEMORY_GB[modality] * 1024
    if memory_mb is not None and memory_mb < minimum_mb:
        missing.append(f"at least {MIN_MEMORY_GB[modality]} GiB usable memory")
    if memory_mb is None and project.memory_gb is None:
        missing.append("detectable memory or [execution].memory_gb")
    detail = f"{engine or 'container runtime'}; {threads} CPU thread(s); {memory_mb or '?'} MiB memory; sequential"
    return missing, detail


def _container_command(engine: str, image: str, bids: Path, output: Path,
                       license_file: Path | None, arguments: list[str], *, entry: str | None = None,
                       threads: int = 1, memory_mb: int | None = None,
                       extra_mounts: tuple[Path, ...] = ()) -> list[str]:
    image = str(Path(image).expanduser().resolve()) if image.endswith((".sif", ".simg")) else image
    mounts = [(bids, True), (output, False)]
    if license_file:
        mounts.append((license_file, True))
    mounts.extend((path, True) for path in extra_mounts)
    if engine == "docker":
        cmd = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
               "--cpus", str(threads), "--env", "HOME=/tmp"]
        if entry:
            cmd.extend(["--entrypoint", entry])
        if memory_mb is not None:
            cmd.extend(["--memory", f"{memory_mb}m"])
        for path, read_only in mounts:
            cmd.extend(["--mount", f"type=bind,src={path},dst={path}" + (",readonly" if read_only else "")])
        return [*cmd, image, *arguments]
    cmd = ["apptainer", "run" if entry is None else "exec", "--cleanenv"]
    for path, read_only in mounts:
        cmd.extend(["--bind", f"{path}:{path}" + (":ro" if read_only else "")])
    return [*cmd, image, *([entry] if entry else []), *arguments]


def _subjects(rows: list[Session], modality: str) -> list[str]:
    return sorted({row.participant_id for row in rows if getattr(row, modality)})


def _one_image(folder: Path, suffix: str) -> Path:
    files = sorted([*folder.glob(f"*_{suffix}.nii"), *folder.glob(f"*_{suffix}.nii.gz")])
    if len(files) != 1:
        raise ValueError(f"expected one {suffix} image in {folder}, found {len(files)}")
    return files[0].resolve()


def _subject_fingerprint(project: Project, subject: str, modality: str,
                         sessions: tuple[str, ...], image: str) -> list[list[object]]:
    import hashlib
    folders = {"smri": ("anat",), "fmri": ("anat", "func", "fmap"),
               "dwi": ("anat", "dwi", "fmap")}[modality]
    sources = []
    for session in sessions:
        visit = project.bids / subject / session
        sources.extend(path for path in visit.glob("*.json") if path.is_file())
        for name in folders:
            folder = visit / name
            if folder.is_dir():
                sources.extend(path for path in folder.rglob("*") if path.is_file())
    if any(sessions):
        for name in folders:
            folder = project.bids / subject / name
            if folder.is_dir():
                sources.extend(path for path in folder.rglob("*") if path.is_file())
    sources.extend(path for path in project.bids.glob("*.json") if path.is_file())
    sources.extend(path for path in (project.bids / subject).glob("*.json") if path.is_file())
    result: list[list[object]] = []
    for path in sorted(set(sources)):
        stat = path.stat()
        row: list[object] = [str(path.resolve()), stat.st_size, stat.st_mtime_ns]
        if path.suffix.lower() in {".json", ".tsv", ".bval", ".bvec"}:
            row.append(hashlib.sha256(path.read_bytes()).hexdigest())
        result.append(row)
    result.extend([["image", image], ["modality", modality]])
    if modality == "fmri":
        result.extend([["task", project.fmri_task], ["atlas_space", project.fmri_atlas_space]])
    return result


def _native_products(modality: str, derivatives: Path, subject: str, task: str,
                     sessions: tuple[str, ...] = ()) -> list[str]:
    """Return missing native outputs; tool exit status alone does not prove completion."""
    subject_dir = derivatives / subject
    if modality == "smri":
        required = {"preprocessed T1w": "*_desc-preproc_T1w.nii.gz",
                    "MNI152NLin6Asym T1w": "*_space-MNI152NLin6Asym*_desc-preproc_T1w.nii.gz"}
    elif modality == "fmri":
        required = {"preprocessed BOLD": f"*_task-{task}_*desc-preproc_bold.nii.gz",
                    "confounds": f"*_task-{task}_*desc-confounds_timeseries.tsv"}
    else:
        required = {"preprocessed DWI": "*_desc-preproc_dwi.nii.gz"}
    missing = []
    for session in sessions or ("",):
        folder = subject_dir / session if session else subject_dir
        for label, pattern in required.items():
            if not any(folder.rglob(pattern)):
                missing.append(f"{session or subject}: {label}")
    if not (derivatives / f"{subject}.html").is_file():
        missing.append("native HTML report")
    if modality == "smri":
        from importlib.util import module_from_spec, spec_from_file_location
        checker_path = Path(__file__).resolve().parents[2] / "pipelines/fmri/tools/fs_status.py"
        spec = spec_from_file_location("unifiedneuroprep_fs_status_gate", checker_path)
        assert spec and spec.loader
        checker = module_from_spec(spec)
        spec.loader.exec_module(checker)
        fs = derivatives / "sourcedata" / "freesurfer"
        subjects = [path for path in fs.glob(subject + "*") if path.is_dir() and
                    (path.name == subject or path.name.startswith(subject + "_ses-"))]
        if not subjects:
            missing.append("FreeSurfer subject")
        else:
            if len(sessions) > 1:
                present = {path.name for path in subjects}
                for session in sessions:
                    if f"{subject}_{session}" not in present:
                        missing.append(f"FreeSurfer {subject}_{session}")
            for path in subjects:
                problem = checker.problem(path)
                if problem:
                    missing.append(f"FreeSurfer {path.name}: {problem}")
    return missing


def _crash_inventory(root: Path) -> dict[str, tuple[int, int]]:
    """Record native Nipype crash files without relying on host clock agreement."""
    return {str(path): (path.stat().st_mtime_ns, path.stat().st_size)
            for path in root.rglob("crash-*") if path.is_file() and path.parent.name == "log"}


def _run(command: list[str], log_path: Path, status_path: Path, detail: dict[str, object],
         crash_root: Path | None = None) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    detail["command"] = command
    detail["log"] = str(log_path)
    detail["status"] = "running"
    status_path.write_text(json.dumps(detail, indent=2) + "\n")
    print(f"Running {detail['modality']} for {detail['participant']} (log: {log_path})", flush=True)
    old_crashes = _crash_inventory(crash_root) if crash_root else {}
    try:
        with log_path.open("a") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    except subprocess.CalledProcessError as exc:
        detail["status"] = "failed"
        detail["exit_code"] = exc.returncode
        status_path.write_text(json.dumps(detail, indent=2) + "\n")
        raise RuntimeError(f"{detail['modality']} failed for {detail['participant']}; see {log_path}") from exc
    crashes = sorted(path for path, stamp in _crash_inventory(crash_root).items()
                     if old_crashes.get(path) != stamp) if crash_root else []
    if crashes:
        detail["status"] = "failed"
        detail["crash_files"] = crashes
        status_path.write_text(json.dumps(detail, indent=2) + "\n")
        raise RuntimeError(f"{detail['modality']} wrote {len(crashes)} Nipype crash file(s) despite exit code 0; see {status_path}")
    detail["status"] = "complete"
    status_path.write_text(json.dumps(detail, indent=2) + "\n")


def _run_flair_regional(project: Project, row: Session, output: Path, t1: Path, flair: Path,
                        target: Path, threads: int, memory_mb: int | None) -> None:
    if not project.flair_regional:
        return
    image = project.images["flair_regional"]
    engine = runtime(project, image)
    if not engine:
        raise ValueError("FLAIR regional image needs Docker or Apptainer")
    repo = Path(__file__).resolve().parents[2]
    pipeline = repo / "pipelines/flair"
    script = pipeline / "generic/run_regional.sh"
    methods = [script, pipeline / "01_wmh/session_env.sh", pipeline / "01_wmh/freesurfer.sh",
               pipeline / "01_wmh/regional_stats.sh", pipeline / "01_wmh/qc_session.sh",
               pipeline / "01_wmh/bullseye_wmh.py", pipeline / "01_wmh/mni_lobar_wmh.py"]
    tag = target.name
    fs_root = project.output / "smri/derivatives/sourcedata/freesurfer"
    local_fs = target / "freesurfer" / tag
    visits = list((project.bids / row.participant_id).glob("ses-*"))
    fs_candidates = (fs_root / tag,) if len(visits) > 1 else (fs_root / tag, fs_root / row.participant_id)
    fs_source = None if local_fs.is_dir() and not local_fs.is_symlink() else next(
        (path for path in fs_candidates
         if (path / "mri/wmparc.mgz").is_file()), None)
    fs_required = ("mri/brain.mgz", "mri/wmparc.mgz", "mri/aseg.mgz", "mri/ribbon.mgz",
                   "label/lh.aparc.annot", "label/rh.aparc.annot",
                   "surf/lh.white", "surf/rh.white", "surf/lh.pial", "surf/rh.pial")
    fs_inputs = [fs_source / name for name in fs_required if (fs_source / name).is_file()] if fs_source else []
    sources = [t1, flair, target / "wmh_mask.nii.gz", target / "wmh_prob.nii.gz",
               *methods, *fs_inputs]
    fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                   for path in sources]
    fingerprint.append(["image", image])
    record = output / "qc" / f"{tag}_flair_regions.json"
    expected = [target / "regional_stats" / name for name in
                ("wmh_summary.csv", "wmh_bullseye_stats.csv", "wmh_jhu_stats.csv",
                 "wmh_mni_lobar_stats.csv")]
    expected.append(target / "qc/qc_metrics.json")
    if record.is_file():
        previous = json.loads(record.read_text(encoding="utf-8"))
        if previous.get("status") == "complete" and previous.get("inputs") == fingerprint and all(
                path.is_file() and path.stat().st_size for path in expected):
            return
    license_file = project.tools["fs_license"]
    work = output / "work" / tag / "regional"
    work.mkdir(parents=True, exist_ok=True)
    args = [str(script), str(t1), str(flair), tag, row.session_id, str(target),
            project.name, str(work), str(output), str(fs_source) if fs_source else "",
            str(license_file), str(threads)]
    cmd = _container_command(engine, image, project.bids, project.output, license_file, args,
                             entry="bash", threads=threads, memory_mb=memory_mb,
                             extra_mounts=(repo,))
    record.parent.mkdir(parents=True, exist_ok=True)
    _run(cmd, output / "logs" / f"{tag}_flair_regions.log", record,
         {"modality": "flair_regions", "participant": tag, "inputs": fingerprint})
    missing = [str(path) for path in expected if not path.is_file() or not path.stat().st_size]
    if missing:
        detail = json.loads(record.read_text(encoding="utf-8"))
        detail["status"] = "failed"
        detail["missing_products"] = missing
        record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"FLAIR regional analysis omitted outputs for {tag}: {', '.join(missing)}")


def run_stage(project: Project, modality: str, rows: list[Session], output: Path) -> None:
    missing, _ = requirements(project, modality)
    if missing:
        raise ValueError("local requirements missing: " + ", ".join(missing))
    if modality == "fmri":
        rows = [row for row in rows if row.fmri and row.smri and any(
            (project.bids / row.participant_id / row.session_id / "func").glob(
                f"*_task-{project.fmri_task}_*bold.nii*"))]
    elif modality == "dwi":
        rows = [row for row in rows if row.dwi and row.smri]
    elif modality == "smri":
        rows = [row for row in rows if row.smri]
    work, work_issue = work_directory(project, modality, rows)
    if work_issue:
        raise ValueError("local requirements missing: " + work_issue)
    engine = runtime(project, project.images.get(IMAGE_KEY[modality]))
    assert engine is not None
    threads, memory_mb = resources(project)
    auto_work = project.work_dir is None and work != output / "work"
    derivatives = output / "derivatives"
    if auto_work:
        _prepare_auto_work_root(work)
    work.mkdir(parents=True, exist_ok=True)
    derivatives.mkdir(parents=True, exist_ok=True)
    license_file = project.tools.get("fs_license")
    if modality in ("smri", "fmri", "dwi"):
        input_bids = project.bids
        if modality == "smri":
            input_bids = output / "anat_bids"
            prepare_anat_view(project.bids, input_bids)
        image = project.images[IMAGE_KEY[modality]]
        for subject in _subjects(rows, modality):
            subject_sessions = tuple(sorted({row.session_id for row in rows if row.participant_id == subject
                                             and getattr(row, modality)}))
            input_fingerprint = _subject_fingerprint(project, subject, modality, subject_sessions, image)
            tag = subject.removeprefix("sub-")
            args = [str(input_bids), str(derivatives), "participant", "--participant-label", tag]
            if modality in ("smri", "fmri"):
                args += ["--fs-license-file", str(license_file), "-w", str(work / subject),
                         "--nthreads", str(threads), "--omp-nthreads", str(min(threads, 4)),
                         "--mem-mb", str(memory_mb), "--skip-bids-validation"]
                if modality == "smri":
                    args.extend(["--anat-only", "--output-spaces", "MNI152NLin6Asym:res-2"])
                else:
                    args.extend(["--task-id", project.fmri_task])
                    if project.fmri_atlas_dir:
                        args.extend(["--output-spaces", f"{project.fmri_atlas_space}:res-2"])
                if len([r for r in rows if r.participant_id == subject and getattr(r, modality)]) > 1:
                    args.extend(["--subject-anatomical-reference", "sessionwise"])
                if memory_mb is not None and memory_mb < 16 * 1024:
                    args.append("--low-mem")
            else:
                args += ["--fs-license-file", str(license_file), "-w", str(work / subject),
                         "--nprocs", str(threads), "--omp-nthreads", str(min(threads, 4)),
                         "--mem", str(memory_mb), "--skip-bids-validation",
                         "--output-resolution", str(project.dwi_output_resolution)]
                if memory_mb is not None and memory_mb < 16 * 1024:
                    args.append("--low-mem")
            cmd = _container_command(engine, image, project.bids, output, license_file, args,
                                     threads=threads, memory_mb=memory_mb,
                                     extra_mounts=(work,) if work != output / "work" else ())
            status = output / "qc" / f"{subject}_{modality}.json"
            previous = json.loads(status.read_text(encoding="utf-8")) if status.is_file() else {}
            complete = previous.get("status") == "complete" and previous.get("inputs") == input_fingerprint
            if not (complete and not _native_products(modality, derivatives, subject, project.fmri_task,
                                                      subject_sessions)):
                status.parent.mkdir(parents=True, exist_ok=True)
                _run(cmd, output / "logs" / f"{subject}_{modality}.log", status,
                     {"modality": modality, "participant": subject, "threads": threads,
                      "memory_mb": memory_mb, "qc_reports": str(derivatives),
                      "inputs": input_fingerprint}, derivatives)
            missing_products = _native_products(modality, derivatives, subject, project.fmri_task,
                                                subject_sessions)
            if missing_products:
                detail = json.loads(status.read_text(encoding="utf-8"))
                detail["status"] = "failed"
                detail["missing_products"] = missing_products
                status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
                raise ValueError(f"{modality} did not produce required outputs for {subject}: " +
                                 ", ".join(missing_products))
            if modality == "smri":
                script = Path(__file__).resolve().parents[2] / "pipelines/smri/export_images.py"
                fs = derivatives / "sourcedata" / "freesurfer"
                brains = sorted(path for path in fs.glob(subject + "*/mri/brain.mgz")
                                if path.parent.parent.name == subject or
                                path.parent.parent.name.startswith(subject + "_ses-"))
                images = output / "features" / "images"
                image_record = output / "qc" / f"{subject}_smri_images.json"
                sources = [script, *brains]
                fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                               for path in sources]
                image_manifest = images / f"{subject}_smri_images.json"
                image_complete = (image_record.is_file() and image_manifest.is_file() and
                                  json.loads(image_record.read_text(encoding="utf-8")).get("status") == "complete" and
                                  json.loads(image_record.read_text(encoding="utf-8")).get("inputs") == fingerprint)
                if image_complete:
                    products = json.loads(image_manifest.read_text(encoding="utf-8")).get("products", [])
                    image_complete = bool(products) and all(Path(item["image"]).is_file() for item in products)
                if not image_complete:
                    image_cmd = _container_command(engine, image, project.bids, output, None,
                                                   [str(script), "--derivatives", str(derivatives),
                                                    "--subject", subject, "--out", str(images)],
                                                   entry="python", threads=threads, memory_mb=memory_mb,
                                                   extra_mounts=(script,))
                    _run(image_cmd, output / "logs" / f"{subject}_smri_images.log", image_record,
                         {"modality": "smri_images", "participant": subject, "inputs": fingerprint})
                    if not image_manifest.is_file():
                        raise ValueError(f"sMRI image export did not produce a manifest for {subject}")
                mni_script = Path(__file__).resolve().parents[2] / "pipelines/smri/mni_features.py"
                atlas_dir = Path(__file__).resolve().parents[2] / \
                    "assets/Parcellation"
                atlas_dir = atlas_dir.resolve()
                mni_out = output / "features" / "mni"
                mni_manifest = mni_out / f"{subject}_mni_features.json"
                mni_record = output / "qc" / f"{subject}_smri_mni.json"
                native_inputs = [path for pattern in (
                    "*_space-MNI152NLin6Asym*_desc-preproc_T1w.nii.gz",
                    "*_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5",
                    "*_label-GM_probseg.nii.gz")
                    for path in (derivatives / subject).rglob(pattern)]
                sources = [mni_script, *native_inputs,
                           *atlas_dir.glob("*.nii*")]
                mni_fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                                   for path in sorted(sources)]
                mni_complete = mni_manifest.is_file() and mni_record.is_file() and \
                    json.loads(mni_record.read_text(encoding="utf-8")).get("status") == "complete" and \
                    json.loads(mni_record.read_text(encoding="utf-8")).get("inputs") == mni_fingerprint
                if mni_complete:
                    products = json.loads(mni_manifest.read_text(encoding="utf-8")).get("products", [])
                    mni_complete = bool(products) and all(
                        Path(atlas["table"]).is_file() for product in products
                        for atlas in product.get("atlases", []))
                if not mni_complete:
                    mni_cmd = _container_command(engine, image, project.bids, output, None,
                                                 [str(mni_script), "--derivatives", str(derivatives),
                                                  "--subject", subject, "--atlas-dir", str(atlas_dir),
                                                  "--out", str(mni_out)],
                                                 entry="python", threads=threads, memory_mb=memory_mb,
                                                 extra_mounts=(mni_script, atlas_dir))
                    _run(mni_cmd, output / "logs" / f"{subject}_smri_mni.log", mni_record,
                         {"modality": "smri_mni", "participant": subject,
                          "inputs": mni_fingerprint})
                    if not mni_manifest.is_file():
                        raise ValueError(f"sMRI atlas volumes did not produce a manifest for {subject}")
                surface_script = Path(__file__).resolve().parents[2] / "pipelines/smri/generic/surface_stats.py"
                annotations = Path(__file__).resolve().parents[2] / \
                    "pipelines/fmri/08_smri_mni/fsaverage_annots"
                surface_out = output / "features" / "surface"
                surface_manifest = surface_out / f"{subject}_surface_stats.json"
                surface_record = output / "qc" / f"{subject}_smri_surface.json"
                surface_sources = [surface_script, *sorted(annotations.glob("*.annot")),
                                   *sorted(path for path in fs.glob(subject + "*/surf/*")
                                           if path.is_file() and path.name.endswith(
                                               (".white", ".sphere.reg", ".thickness"))),
                                   *sorted(path for path in fs.glob(subject + "*/label/*cortex.label")
                                           if path.is_file())]
                surface_fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                                       for path in surface_sources]
                surface_complete = surface_manifest.is_file() and surface_record.is_file() and \
                    json.loads(surface_record.read_text(encoding="utf-8")).get("status") == "complete" and \
                    json.loads(surface_record.read_text(encoding="utf-8")).get("inputs") == surface_fingerprint
                if surface_complete:
                    visits = json.loads(surface_manifest.read_text(encoding="utf-8")).get("visits", [])
                    surface_complete = bool(visits) and all(
                        Path(product["stats"]).is_file() for visit in visits
                        for product in visit.get("products", [])) and all(
                            len(visit.get("products", [])) == 8 for visit in visits)
                if not surface_complete:
                    surface_cmd = _container_command(engine, image, project.bids, output, license_file,
                                                     [str(surface_script), "--freesurfer", str(fs),
                                                      "--subject", subject, "--annotations", str(annotations),
                                                      "--license", str(license_file), "--out", str(surface_out)],
                                                     entry="python", threads=threads, memory_mb=memory_mb,
                                                     extra_mounts=(surface_script, annotations))
                    _run(surface_cmd, output / "logs" / f"{subject}_smri_surface.log", surface_record,
                         {"modality": "smri_surface", "participant": subject,
                          "inputs": surface_fingerprint})
                    if not surface_manifest.is_file():
                        raise ValueError(f"sMRI surface statistics did not produce a manifest for {subject}")
                qc_script = Path(__file__).resolve().parents[2] / "pipelines/smri/generic/auto_qc.py"
                qc_output = output / "qc" / "auto" / subject
                qc_manifest = qc_output / f"{subject}_anatomical_qc.json"
                qc_record = output / "qc" / f"{subject}_smri_auto.json"
                qc_sources = [qc_script, mni_manifest, derivatives / f"{subject}.html",
                              *sorted(path for path in (derivatives / subject).rglob("*")
                                      if path.is_file() and path.name.endswith(("_T1w.nii.gz", "_brain_mask.nii.gz"))),
                              *sorted(path for path in fs.glob(subject + "*/mri/brain.mgz") if path.is_file()),
                              *sorted(path for path in mni_out.glob(subject + "*/mni_to_t1w_jacobian.nii.gz")
                                      if path.is_file()),
                              *sorted(path for path in (project.bids / subject).rglob("*_T1w.nii*") if path.is_file())]
                qc_sources = [path for path in qc_sources if path.is_file()]
                qc_fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                                  for path in qc_sources]
                qc_complete = qc_record.is_file() and qc_manifest.is_file() and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("status") == "complete" and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("inputs") == qc_fingerprint
                if not qc_complete:
                    qc_cmd = _container_command(engine, image, project.bids, output, None,
                                                [str(qc_script), "--derivatives", str(derivatives),
                                                 "--bids", str(project.bids), "--features", str(output / "features"),
                                                 "--subject", subject, "--out", str(qc_output)],
                                                entry="python", threads=threads, memory_mb=memory_mb,
                                                extra_mounts=(qc_script,))
                    _run(qc_cmd, output / "logs" / f"{subject}_smri_auto_qc.log", qc_record,
                         {"modality": "smri_auto_qc", "participant": subject,
                          "inputs": qc_fingerprint})
                    if not qc_manifest.is_file():
                        raise ValueError(f"sMRI automatic QC did not produce a manifest for {subject}")
            if modality == "dwi" and project.recon_spec:
                recon = output / "reconstruction"
                recon.mkdir(exist_ok=True)
                recon_args = [str(derivatives), str(recon), "participant", "--participant-label", tag,
                              "--recon-spec", project.recon_spec, "-w", str(work / f"{subject}_recon"),
                              "--nthreads", str(threads), "--mem", str(memory_mb)]
                recon_engine = runtime(project, project.images["qsirecon"])
                if not recon_engine:
                    raise ValueError("Docker or Apptainer is required for the QSIRecon image")
                recon_cmd = _container_command(recon_engine, project.images["qsirecon"], project.bids, output,
                                               license_file, recon_args, threads=threads, memory_mb=memory_mb,
                                               extra_mounts=((work,) if work != output / "work" else ()) +
                                               ((Path(project.recon_spec),) if project.recon_spec.endswith(".json") else ()))
                recon_status = status.parent / f"{subject}_qsirecon.json"
                recon_inputs = [*input_fingerprint, ["spec", project.recon_spec],
                                ["image", project.images["qsirecon"]],
                                ["qsiprep_record", status.stat().st_mtime_ns]]
                if project.recon_spec.endswith(".json"):
                    spec_file = Path(project.recon_spec)
                    recon_inputs.append([str(spec_file), spec_file.stat().st_size, spec_file.stat().st_mtime_ns])
                recon_previous = json.loads(recon_status.read_text(encoding="utf-8")) if recon_status.is_file() else {}
                if not (recon_previous.get("status") == "complete" and
                        recon_previous.get("inputs") == recon_inputs):
                    _run(recon_cmd, output / "logs" / f"{subject}_qsirecon.log", recon_status,
                         {"modality": "qsirecon", "participant": subject, "threads": threads,
                          "memory_mb": memory_mb, "qc_reports": str(recon), "inputs": recon_inputs}, recon)
                if project.dwi_connectomes:
                    subject_rows = [row for row in rows if row.participant_id == subject and row.dwi]
                    for row in subject_rows:
                        if "mrtrix" in project.dwi_connectomes:
                            from .dwi_matrix import run_session_matrices
                            run_session_matrices(project, row, output, multi_session=len(subject_rows) > 1)
                        if "dsi_studio" in project.dwi_connectomes:
                            from .dwi_dsi import run_session_dsi
                            run_session_dsi(project, row, output, multi_session=len(subject_rows) > 1)
            if modality == "fmri" and project.fmri_atlas_dir:
                from .fmri_fc import run_subject_fc
                run_subject_fc(project, subject, output)
            if modality == "fmri":
                qc_script = Path(__file__).resolve().parents[2] / "pipelines/fmri/generic/auto_qc.py"
                sdc_script = qc_script.with_name("sdc_check.py")
                qc_output = output / "qc" / "auto" / subject
                qc_manifest = qc_output / f"{subject}_task-{project.fmri_task}_auto_qc.json"
                qc_record = output / "qc" / f"{subject}_fmri_auto.json"
                qc_sources = [qc_script, sdc_script, *sorted(path for path in (derivatives / subject).rglob("*")
                                                  if path.is_file() and (path.name.endswith(
                                                      ("_desc-confounds_timeseries.tsv", "_desc-preproc_bold.nii.gz",
                                                       "_desc-brain_mask.nii.gz", "_desc-preproc_bold.json",
                                                       "_boldref.nii.gz", "_desc-preproc_T1w.nii.gz")))),
                              *sorted(path for path in (project.bids / subject).rglob("*")
                                      if path.is_file() and path.name.endswith(("_bold.nii.gz", "_bold.nii", "_bold.json", "_fmap.json", "_epi.json", "_phasediff.json", "_fieldmap.json"))),
                              *sorted(path for path in project.bids.glob("*_bold.json") if path.is_file()),
                              derivatives / f"{subject}.html"]
                qc_sources = [path for path in qc_sources if path.is_file()]
                qc_fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                                  for path in qc_sources]
                qc_complete = qc_record.is_file() and qc_manifest.is_file() and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("status") == "complete" and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("inputs") == qc_fingerprint
                if not qc_complete:
                    qc_cmd = _container_command(engine, image, project.bids, output, None,
                                                [str(qc_script), "--derivatives", str(derivatives),
                                                 "--subject", subject, "--task", project.fmri_task,
                                                 "--out", str(qc_output), "--bids", str(project.bids)],
                                                entry="python", threads=threads, memory_mb=memory_mb,
                                                extra_mounts=(qc_script.parent,))
                    _run(qc_cmd, output / "logs" / f"{subject}_fmri_auto_qc.log", qc_record,
                         {"modality": "fmri_auto_qc", "participant": subject,
                          "inputs": qc_fingerprint})
                    if not qc_manifest.is_file():
                        raise ValueError(f"fMRI automatic QC did not produce a manifest for {subject}")
            if modality == "dwi":
                qc_script = Path(__file__).resolve().parents[2] / "pipelines/dwi/generic/auto_qc.py"
                qc_output = output / "qc" / "auto" / subject
                qc_manifest = qc_output / f"{subject}_auto_qc.json"
                qc_record = output / "qc" / f"{subject}_dwi_auto.json"
                qc_sources = [qc_script, *sorted(path for path in (derivatives / subject).rglob("*")
                                                  if path.is_file() and path.name.endswith(
                                                      ("_desc-image_qc.tsv", "_dwiref.nii.gz",
                                                       "_desc-brain_mask.nii.gz"))),
                              *sorted(path for path in (project.bids / subject).rglob("*")
                                      if path.is_file() and (path.name.endswith("_T1w.nii.gz") or
                                                             path.name.endswith("_T1w.nii") or
                                                             path.name.endswith("_dwi.json") or
                                                             path.parent.name == "fmap" and path.suffix == ".json")),
                              *sorted(path for path in project.bids.glob("*_dwi.json") if path.is_file()),
                              derivatives / f"{subject}.html"]
                qc_sources = [path for path in qc_sources if path.is_file()]
                qc_fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                                  for path in qc_sources]
                qc_complete = qc_record.is_file() and qc_manifest.is_file() and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("status") == "complete" and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("inputs") == qc_fingerprint
                if not qc_complete:
                    qc_cmd = _container_command(engine, image, project.bids, output, None,
                                                [str(qc_script), "--derivatives", str(derivatives),
                                                 "--subject", subject, "--out", str(qc_output),
                                                 "--bids", str(project.bids)],
                                                entry="python", threads=threads, memory_mb=memory_mb,
                                                extra_mounts=(qc_script,))
                    _run(qc_cmd, output / "logs" / f"{subject}_dwi_auto_qc.log", qc_record,
                         {"modality": "dwi_auto_qc", "participant": subject,
                          "inputs": qc_fingerprint})
                    if not qc_manifest.is_file():
                        raise ValueError(f"DWI automatic QC did not produce a manifest for {subject}")
        if modality == "smri":
            organize_smri(output)
        else:
            organize_route(output)
        return
    if modality == "flair":
        image = project.images["lstai"]
        for row in rows:
            if not row.flair:
                continue
            tag = row.participant_id + ("_" + row.session_id if row.session_id else "")
            folder = project.bids / row.participant_id / row.session_id / "anat"
            t1, flair = _one_image(folder, "T1w"), _one_image(folder, "FLAIR")
            target = derivatives / tag
            target.mkdir(parents=True, exist_ok=True)
            (work / tag).mkdir(parents=True, exist_ok=True)
            raw = target / "raw"
            raw.mkdir(exist_ok=True)
            collector = Path(__file__).resolve().parents[2] / "pipelines/flair/generic/collect_wmh.py"
            greedy = collector.parent / "greedy"
            launcher = collector.parent / "run_lst.sh"
            atlas_sources = sorted(project.flair_atlas_dir.glob(f"{tag}_atlas-*_space-FLAIR_dseg.nii*")) \
                if project.flair_atlas_dir else []
            fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                           for path in (t1, flair, collector, greedy, launcher, *atlas_sources)]
            fingerprint.append(["image", image])
            args = [str(launcher), "--t1", str(t1), "--flair", str(flair), "--output", str(raw),
                    "--temp", str(work / tag), "--threshold", "0.5", "--probability_map",
                    "--device", "cpu", "--threads", str(threads)]
            cmd = _container_command(engine, image, project.bids, output, None, args,
                                     entry="sh",
                                     threads=threads, memory_mb=memory_mb,
                                     extra_mounts=(greedy.parent,))
            status = output / "qc" / f"{tag}_flair.json"
            if status.is_file():
                previous = json.loads(status.read_text())
                if (previous.get("status") == "complete" and previous.get("inputs") == fingerprint
                        and all((target / name).is_file() for name in
                                ("wmh_mask.nii.gz", "wmh_prob.nii.gz", "wmh_summary.csv", "qc_metrics.json"))):
                    _run_flair_regional(project, row, output, t1, flair, target, threads, memory_mb)
                    continue
            status.parent.mkdir(parents=True, exist_ok=True)
            detail = {"modality": "flair", "participant": tag, "threads": threads,
                      "memory_mb": memory_mb, "qc_reports": str(target),
                      "inputs": fingerprint, "image": image}
            _run(cmd, output / "logs" / f"{tag}_flair.log", status, detail)
            collect_args = [str(collector), "--raw-out", str(raw), "--temp", str(work / tag),
                            "--flair", str(flair), "--destination", str(target), "--participant", tag]
            if project.flair_atlas_dir:
                collect_args.extend(["--atlas-dir", str(project.flair_atlas_dir)])
            collect_cmd = _container_command(engine, image, project.bids, output, None, collect_args,
                                             entry="python3", threads=threads, memory_mb=memory_mb,
                                             extra_mounts=(collector,) + ((project.flair_atlas_dir,)
                                                                          if project.flair_atlas_dir else ()))
            _run(collect_cmd, output / "logs" / f"{tag}_flair_qc.log", status, detail)
            try:
                expected = ("wmh_mask.nii.gz", "wmh_prob.nii.gz", "wmh_summary.csv", "qc_metrics.json")
                if not all((target / name).is_file() for name in expected):
                    raise ValueError(f"LST-AI collector did not write every expected derivative for {tag}")
                detail["qc_metrics"] = json.loads((target / "qc_metrics.json").read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                detail["status"] = "failed"
                detail["qc_error"] = str(exc)
                status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
                raise
            detail["status"] = "complete"
            status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
            _run_flair_regional(project, row, output, t1, flair, target, threads, memory_mb)
        organize_route(output)
