"""Sequential workstation execution through pinned external tool containers."""
from __future__ import annotations

from datetime import datetime, timezone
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
from .fmriprep_patches import DEFAULT_FMRIPREP_ARGS, fmriprep_patches
from .project import Project
from .runtimes import engine_available, engine_command
from .images import image_identity

MIN_MEMORY_GB = {"smri": 8, "fmri": 8, "dwi": 8, "eeg": 2, "flair": 8}
IMAGE_KEY = {"smri": "fmriprep", "fmri": "fmriprep", "dwi": "qsiprep", "flair": "lstai"}
# FreeSurfer 7.3.2 mris_expand succeeded at 210 characters and crashed at 220
# with the same surfaces in the source pipeline. Leave margin for version and
# workflow-name differences when estimating the nested midthickness path.
MAX_MIDTHICKNESS_PATH = 204
MIN_AUTO_WORK_FREE_GB = 16


def _midthickness_path_length(work: Path, rows: list[Session]) -> int:
    # Every visit runs in its own work folder: <work>/sub-X_ses-Y (or <work>/sub-X without sessions), see
    # _run_fmriprep_visit. The workflow names below are the longest ones fMRIPrep 23.1-25.2 use there.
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


def auto_work_root(project: Project) -> Path:
    """Private short work folder under the system temporary folder, used when the normal path is too long."""
    digest = hashlib.sha256(str(project.output).encode()).hexdigest()[:12]
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return Path(tempfile.gettempdir()) / f"unp-{uid}-{digest}"


def work_token(project: Project) -> str:
    """Short project-unique folder name used under a configured [execution].work_dir.

    Two projects that share one work_dir and use the same subject labels would otherwise share visit folders and
    clear each other's caches (see prepare_work_folder). The token is a hash of the resolved output folder and the
    project name, so each project only creates, reuses and cleans folders under its own token."""
    return hashlib.sha256(f"{Path(project.output).resolve()}\n{project.name}".encode()).hexdigest()[:8]


def work_directory(project: Project, modality: str,
                   rows: list[Session]) -> tuple[Path, str | None]:
    """Choose a safe work path; use temporary storage only when needed.

    With [execution].work_dir the route's work folder is <work_dir>/<route>/<token> (work_token); folders made
    by older versions directly under <work_dir>/<route> are left alone and not reused. The default
    <output>/<route>/work and the automatic temporary folder are already private to one project."""
    work = (project.work_dir / modality / work_token(project)) if project.work_dir else \
        project.output / modality / "work"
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
    short_work = auto_work_root(project) / modality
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


WORK_INPUTS = ".unifiedneuroprep_inputs.json"


def prepare_work_folder(folder: Path, inputs: dict[str, str]) -> bool:
    """Create one visit's or subject's work folder; clear it when it was made for other input paths.

    Nipype caches absolute input paths. When the BIDS folder (or the output, or a staged copy of the input) moved,
    a cache made for the old path fails on the rerun (seen with a cache pointing at a vanished node-local BIDS copy),
    so a recorded mismatch removes the folder first. A non-empty folder WITHOUT a record (made by an older version or
    by hand) is treated the same way, because its cached paths cannot be checked; the cost is one recomputation.
    Returns True when the folder was cleared.
    """
    record = folder / WORK_INPUTS
    cleared = False
    if folder.is_dir():
        previous = None
        if record.is_file():
            try:
                previous = json.loads(record.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                previous = None
        unrecorded = not record.is_file() and any(folder.iterdir())
        if unrecorded or (record.is_file() and previous != inputs):
            reason = "it has no input record (older version)" if unrecorded else f"it was made for other input paths ({previous})"
            print(f"Clearing work folder {folder}: {reason}", flush=True)
            shutil.rmtree(folder)
            cleared = True
    folder.mkdir(parents=True, exist_ok=True)
    temporary = folder / (WORK_INPUTS + ".part")
    temporary.write_text(json.dumps(inputs, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    temporary.replace(record)
    return cleared


def work_inputs(project: Project, input_bids: Path | None = None) -> dict[str, str]:
    """The input paths a work folder depends on (see prepare_work_folder)."""
    return {"bids": str(project.bids), "input": str(input_bids or project.bids), "output": str(project.output)}


def unit_work_folders(work: Path, modality: str, subject: str, session: str) -> list[Path]:
    """Work folders of one processing unit (dropped before a retry after a file-system error)."""
    tag = f"{subject}_{session}" if session else subject
    if modality == "dwi":
        return sorted({work / subject, *work.glob(f"{subject}_recon"), *work.glob(f"{subject}_*_recon")})
    return [work / tag]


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
    # Inside a Slurm allocation the job's memory request is the limit (cgroup v1 nodes show the whole node above).
    if os.environ.get("SLURM_JOB_ID"):
        per_node = os.environ.get("SLURM_MEM_PER_NODE", "")
        per_cpu = os.environ.get("SLURM_MEM_PER_CPU", "")
        cpus = os.environ.get("SLURM_CPUS_PER_TASK") or os.environ.get("SLURM_CPUS_ON_NODE") or "1"
        if per_node.isdigit() and int(per_node) > 0:
            candidates.append(int(per_node) * 1024**2)
        elif per_cpu.isdigit() and int(per_cpu) > 0 and cpus.isdigit():
            candidates.append(int(per_cpu) * int(cpus) * 1024**2)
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


DEFAULT_MAX_THREADS = 8  # outside a Slurm job, when [execution].max_threads is not set


def _slurm_job_cpus() -> int | None:
    """CPUs of the current Slurm allocation (SLURM_CPUS_PER_TASK, else SLURM_CPUS_ON_NODE); None outside a job."""
    if not os.environ.get("SLURM_JOB_ID"):
        return None
    for name in ("SLURM_CPUS_PER_TASK", "SLURM_CPUS_ON_NODE"):
        value = os.environ.get(name, "").strip()
        if value.isdigit() and int(value) > 0:
            return int(value)
    return None


def task_threads(project: Project, cpus: int) -> int:
    """Threads a Slurm task with `cpus` CPUs uses: all of them, or [execution].max_threads when set (it wins)."""
    return max(1, min(cpus, project.max_threads) if project.max_threads else cpus)


def resources(project: Project) -> tuple[int, int | None]:
    """(threads, usable MiB). Threads: [execution].max_threads when set (at most the CPUs this process may use);
    otherwise every CPU of the Slurm allocation inside a job, or at most 8 outside one."""
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    allocated = _slurm_job_cpus()
    if project.max_threads:
        threads = max(1, min(cores, project.max_threads))
    elif allocated is not None:
        threads = max(1, min(cores, allocated))
    else:
        threads = max(1, min(cores, DEFAULT_MAX_THREADS))
    detected = _available_memory_gb()
    memory = min(project.memory_gb, detected) if project.memory_gb is not None and detected is not None else (project.memory_gb or detected)
    # Reserve some memory for the OS and for the launcher itself.
    usable_mb = max(0, int(memory * 1024 * 0.8)) if memory is not None else None
    return threads, usable_mb


def _plan_resources(project: Project, modality: str) -> tuple[int, int | None, str]:
    """(threads, usable MiB, how units run): this computer's resources, or a Slurm unit's request."""
    from .scheduler import choose_backend, route_resources
    if os.environ.get("UNIFIEDNEUROPREP_IN_UNIT") or choose_backend(project) != "slurm":
        threads, memory_mb = resources(project)
        return threads, memory_mb, "sequential"
    cpus, mem_gb, time_limit = route_resources(project, modality)
    if modality == "eeg":
        from .scheduler import eeg_subjects_per_task
        unit = f"{eeg_subjects_per_task(project)} subjects"
    else:
        unit = {"dwi": "subject", "smri": "visit", "fmri": "visit", "flair": "visit"}.get(modality, "route")
    threads = task_threads(project, cpus)
    note = "" if threads == cpus else f"; [execution].max_threads {project.max_threads} leaves CPUs idle"
    return threads, int(mem_gb * 1024 * 0.8), (f"Slurm array, one job per {unit} ({cpus} CPU, {mem_gb:g} GB, "
                                               f"{time_limit}{note})")


def runtime(project: Project, image: str | None = None) -> str | None:
    preferred = (project.container_runtime,) if project.container_runtime != "auto" else (
        ("apptainer", "docker") if image and (image.endswith((".sif", ".simg")) or image.startswith("docker://"))
        else ("docker", "apptainer"))
    return next((name for name in preferred if engine_available(name)), None)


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
        if not binary or not (Path(binary).is_file() if "/" in binary else engine_available(binary)):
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
        threads, memory_mb, mode = _plan_resources(project, modality)
        required_gb = 8 if project.eeg_source else MIN_MEMORY_GB[modality]
        if memory_mb is None or memory_mb < required_gb * 1024:
            missing.append(f"at least {required_gb} GiB usable memory or [execution].memory_gb")
        return missing, f"{engine or 'container runtime'}; {threads} CPU thread(s); {memory_mb or '?'} MiB memory; {mode}"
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
        from .dwi_recon import recon_requirements
        missing.extend(recon_requirements(project))
    if modality == "dwi" and project.dwi_connectomes:
        if not project.recon_spec:
            missing.append("[dwi].recon_spec for structural connectivity")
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
    threads, memory_mb, mode = _plan_resources(project, modality)
    minimum_mb = MIN_MEMORY_GB[modality] * 1024
    if memory_mb is not None and memory_mb < minimum_mb:
        missing.append(f"at least {MIN_MEMORY_GB[modality]} GiB usable memory")
    if memory_mb is None and project.memory_gb is None:
        missing.append("detectable memory or [execution].memory_gb")
    detail = f"{engine or 'container runtime'}; {threads} CPU thread(s); {memory_mb or '?'} MiB memory; {mode}"
    return missing, detail


# PyBIDS (all versions in the supported images) takes the datatype of a file from the FIRST folder named like a
# BIDS datatype anywhere in its absolute path: under <output>/dwi/derivatives even the T1w became "dwi", so QSIRecon
# found no anatomy ("requires a T1w/ACPC-to-template transform"). Such folders are mounted at a neutral path.
BIDS_DATATYPE_FOLDERS = frozenset({"anat", "func", "dwi", "fmap", "perf", "eeg", "ieeg", "meg", "beh", "pet",
                                   "micr", "nirs", "motion", "mrs"})
NEUTRAL_MOUNT_ROOT = "/unp_mnt"


def _has_datatype_folder(path: Path) -> bool:
    return any(part in BIDS_DATATYPE_FOLDERS for part in Path(path).parts)


def _neutral_mounts(mounts: list[tuple[Path, bool]], arguments: list[str], bids_roots: tuple[Path, ...] = ()
                    ) -> tuple[list[tuple[Path, str, bool]], list[str]]:
    """(host, container path, read only) per mount. Folders PyBIDS indexes (the BIDS input and bids_roots) whose
    path holds a datatype folder name get an extra neutral mount; arguments naming them follow."""
    import re
    placed = [(Path(path), str(path), read_only) for path, read_only in mounts]
    moved: dict[str, str] = {}
    for root in (mounts[0][0], *bids_roots):
        root = Path(root)
        if _has_datatype_folder(root) and not root.is_file():
            target = f"{NEUTRAL_MOUNT_ROOT}/{hashlib.sha1(str(root).encode()).hexdigest()[:10]}"
            placed.append((root, target, root == mounts[0][0]))
            moved.update({str(root): target, str(root.resolve()): target})
    if not moved:
        return placed, arguments
    # Whole folder names only, also inside "--opt=path"; longest first.
    hosts = sorted(moved, key=len, reverse=True)
    pattern = re.compile("|".join(f"(?:{re.escape(host)})(?![^/\\s'\":,;)\\]])" for host in hosts))
    return placed, [pattern.sub(lambda match: moved[match.group(0)], argument) for argument in arguments]


def _container_command(engine: str, image: str, bids: Path, output: Path,
                       license_file: Path | None, arguments: list[str], *, entry: str | None = None,
                       threads: int = 1, memory_mb: int | None = None,
                       extra_mounts: tuple[Path, ...] = (),
                       writable_mounts: tuple[Path, ...] = (),
                       file_mounts: tuple[tuple[str, str], ...] = (),
                       bids_roots: tuple[Path, ...] = ()) -> list[str]:
    """Container call; file_mounts place single read-only host files at other paths inside the image;
    bids_roots are extra folders the tool indexes with PyBIDS (see _neutral_mounts)."""
    image = str(Path(image).expanduser().resolve()) if image.endswith((".sif", ".simg")) else image
    mounts = [(bids, True), (output, False)]
    if license_file:
        mounts.append((license_file, True))
    mounts.extend((path, True) for path in extra_mounts)
    mounts.extend((path, False) for path in writable_mounts)
    mounts, arguments = _neutral_mounts(mounts, arguments, bids_roots)
    if engine == "docker":
        cmd = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
               "--cpus", str(threads), "--env", "HOME=/tmp"]
        if entry:
            cmd.extend(["--entrypoint", entry])
        if memory_mb is not None:
            cmd.extend(["--memory", f"{memory_mb}m"])
        for path, target, read_only in mounts:
            cmd.extend(["--mount", f"type=bind,src={path},dst={target}" + (",readonly" if read_only else "")])
        for source, target in file_mounts:
            cmd.extend(["--mount", f"type=bind,src={source},dst={target},readonly"])
        return [*cmd, image, *arguments]
    cmd = [engine_command("apptainer"), "run" if entry is None else "exec", "--cleanenv"]
    for path, target, read_only in mounts:
        cmd.extend(["--bind", f"{path}:{target}" + (":ro" if read_only else "")])
    for source, target in file_mounts:
        cmd.extend(["--bind", f"{source}:{target}:ro"])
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
    result.extend([["image", image_identity(image)], ["modality", modality]])
    if modality == "fmri":
        result.extend([["task", project.fmri_task], ["atlas_space", project.fmri_atlas_space]])
    if modality == "dwi":
        result.extend([["output_resolution", project.dwi_output_resolution],
                       ["unshelled_hmc_model", project.dwi_unshelled_hmc_model]])
        from .dwi_recon import syn_fingerprint
        result.extend(syn_fingerprint(project, subject, sessions))
    if modality in ("fmri", "dwi"):
        from .sdc_plan import fingerprint as sdc_plan_fingerprint  # visits run without SDC by the per-site plan
        result.extend(sdc_plan_fingerprint(project, modality, subject, sessions))
    return result


def _native_products(modality: str, derivatives: Path, subject: str, task: str,
                     sessions: tuple[str, ...] = (), *, per_visit: bool = False,
                     freesurfer: bool | None = None) -> list[str]:
    """Return missing native outputs; tool exit status alone does not prove completion.

    per_visit checks one fMRIPrep visit run (one session): its own report and FreeSurfer subject sub-X_ses-Y.
    """
    if per_visit:
        return _visit_products(modality, derivatives, subject, sessions[0] if sessions else "", task,
                               modality == "smri" if freesurfer is None else freesurfer)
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
    if not (derivatives / f"{subject}.html").is_file() and not (
            modality == "dwi" and len(sessions) > 1 and
            all((subject_dir / session / f"{subject}_{session}.html").is_file() for session in sessions)):
        missing.append("native HTML report")
    if modality == "dwi":
        missing += [f"QSIPrep MNI transform cut short: {path} ({problem})"
                    for path, problem in _cut_qsiprep_transforms(subject_dir)]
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


def _cut_qsiprep_transforms(subject_dir: Path) -> list[tuple[Path, str]]:
    """QSIPrep MNI transforms (HDF5) a kill cut short: gzip tests cannot see it, the stored end of file can."""
    from .fmriprep_visits import partial_files_checker
    transforms = sorted(subject_dir.rglob("*_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5"))
    if not transforms:
        return []
    checker = partial_files_checker()
    return [(path, problem) for path in transforms if (problem := checker.check(str(path)))]


def _visit_products(modality: str, derivatives: Path, subject: str, session: str, task: str,
                    freesurfer: bool) -> list[str]:
    """Missing outputs of one visit run: its report, its preprocessed outputs and a finished FreeSurfer run."""
    from .fmriprep_visits import visit_reports, visit_tag
    tag = visit_tag(subject, session)
    folder = derivatives / subject / session if session else derivatives / subject
    if modality == "smri":
        required = {"preprocessed T1w": "*_desc-preproc_T1w.nii.gz",
                    "MNI152NLin6Asym T1w": "*_space-MNI152NLin6Asym*_desc-preproc_T1w.nii.gz"}
    else:
        required = {"preprocessed BOLD": f"*_task-{task}_*desc-preproc_bold.nii.gz",
                    "confounds": f"*_task-{task}_*desc-confounds_timeseries.tsv"}
    missing = [f"{tag}: {label}" for label, pattern in required.items() if not any(folder.rglob(pattern))]
    if not any(path.is_file() for path in visit_reports(derivatives, subject, session)):
        missing.append(f"{tag}: native HTML report")
    if freesurfer:
        from importlib.util import module_from_spec, spec_from_file_location
        checker_path = Path(__file__).resolve().parents[2] / "pipelines/fmri/tools/fs_status.py"
        spec = spec_from_file_location("unifiedneuroprep_fs_status_gate", checker_path)
        assert spec and spec.loader
        checker = module_from_spec(spec)
        spec.loader.exec_module(checker)
        fs = derivatives / "sourcedata" / "freesurfer" / tag
        if not fs.is_dir():
            missing.append(f"FreeSurfer {tag}")
        elif problem := checker.problem(fs):
            missing.append(f"FreeSurfer {tag}: {problem}")
    return missing


def _qsirecon_args(recon_spec: str, derivatives: Path, recon: Path, subject: str, work: Path,
                   threads: int, memory_mb: int | None, license_file: Path | None, *,
                   session: str | None = None, output_resolution: float | None = None,
                   fs_subjects_dir: Path | None = None, skip_odf_reports: bool = False,
                   omp_threads: int | None = None, work_name: str | None = None,
                   atlases: tuple[str, ...] = ()) -> list[str]:
    """QSIRecon arguments; QSIRecon refuses to start without a FreeSurfer license file."""
    args = [str(derivatives), str(recon), "participant", "--participant-label", subject.removeprefix("sub-")]
    if session:
        args += ["--session-id", session.removeprefix("ses-")]
    args += ["--input-type", "qsiprep", "--recon-spec", recon_spec,
             "-w", str(work / (work_name or f"{subject}_recon")), "--nprocs", str(threads)]
    if omp_threads:
        args += ["--omp-nthreads", str(omp_threads)]
    if memory_mb is not None:
        args += ["--mem", str(memory_mb)]
    if output_resolution:
        args += ["--output-resolution", str(output_resolution)]
    if license_file:
        args += ["--fs-license-file", str(license_file)]
    if fs_subjects_dir:
        args += ["--fs-subjects-dir", str(fs_subjects_dir)]
    if atlases:
        args += ["--atlases", *atlases]
    if skip_odf_reports:
        args.append("--skip-odf-reports")
    return args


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
    detail["started_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    detail.pop("finished_at", None)
    status_path.write_text(json.dumps(detail, indent=2) + "\n")
    print(f"Running {detail['modality']} for {detail['participant']} (log: {log_path})", flush=True)
    old_crashes = _crash_inventory(crash_root) if crash_root else {}
    try:
        with log_path.open("a") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True)
    except subprocess.CalledProcessError as exc:
        detail["status"] = "failed"
        detail["exit_code"] = exc.returncode
        detail["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        status_path.write_text(json.dumps(detail, indent=2) + "\n")
        raise RuntimeError(f"{detail['modality']} failed for {detail['participant']}; see {log_path}") from exc
    crashes = sorted(path for path, stamp in _crash_inventory(crash_root).items()
                     if old_crashes.get(path) != stamp) if crash_root else []
    detail["finished_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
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
    fingerprint.append(["image", image_identity(image)])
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
    # bash reads a script piece by piece while it runs it: when a script of the repository is edited or updated during
    # the hours of recon-all and registration, bash goes on at the old byte offset in the new text and can skip the
    # last steps. Run a private copy of the shell steps (same layout, contents and times, so the content-hash method
    # stamps of the steps still match), removed when the visit ends.
    code = Path(tempfile.mkdtemp(prefix=".scripts-", dir=work))
    try:
        (code / "generic").mkdir()
        shutil.copy2(script, code / "generic" / script.name)
        shutil.copytree(pipeline / "01_wmh", code / "01_wmh", ignore=shutil.ignore_patterns("__pycache__"))
        args = [str(code / "generic" / script.name), str(t1), str(flair), tag, row.session_id, str(target),
                project.name, str(work), str(output), str(fs_source) if fs_source else "",
                str(license_file), str(threads)]
        cmd = _container_command(engine, image, project.bids, project.output, license_file, args,
                                 entry="bash", threads=threads, memory_mb=memory_mb,
                                 extra_mounts=(repo,))
        record.parent.mkdir(parents=True, exist_ok=True)
        _run(cmd, output / "logs" / f"{tag}_flair_regions.log", record,
             {"modality": "flair_regions", "participant": tag, "inputs": fingerprint})
    finally:
        shutil.rmtree(code, ignore_errors=True)
    missing = [str(path) for path in expected if not path.is_file() or not path.stat().st_size]
    if missing:
        detail = json.loads(record.read_text(encoding="utf-8"))
        detail["status"] = "failed"
        detail["missing_products"] = missing
        record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"FLAIR regional analysis omitted outputs for {tag}: {', '.join(missing)}")


def _fingerprint(paths) -> list[list[object]]:
    return [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns] for path in paths]


def _record_complete(record: Path, fingerprint: list) -> bool:
    if not record.is_file():
        return False
    previous = json.loads(record.read_text(encoding="utf-8"))
    return previous.get("status") == "complete" and previous.get("inputs") == fingerprint


def _visits(rows: list[Session], modality: str) -> list[tuple[str, str]]:
    """(subject, session) units of one route, in inventory order."""
    return list(dict.fromkeys((row.participant_id, row.session_id) for row in rows if getattr(row, modality)))


def _fmriprep_omp_threads(threads: int) -> int:
    # Half of the threads per process above 4 threads, all of them otherwise (as in the source pipeline).
    return threads // 2 if threads > 4 else threads


def _fmriprep_visit_args(project: Project, modality: str, input_bids: Path, run_out: Path, subject: str,
                         work: Path, threads: int, memory_mb: int | None, license_file: Path | None,
                         filter_file: Path | None) -> list[str]:
    args = [str(input_bids), str(run_out), "participant", "--participant-label", subject.removeprefix("sub-")]
    if filter_file is not None:
        args += ["--bids-filter-file", str(filter_file)]
    args += ["--fs-license-file", str(license_file), "-w", str(work),
             "--nthreads", str(threads), "--omp-nthreads", str(_fmriprep_omp_threads(threads)),
             "--mem-mb", str(memory_mb), "--skip-bids-validation"]
    if modality == "smri":
        args.extend(["--anat-only", "--output-spaces", "MNI152NLin6Asym:res-2"])
    else:
        args.extend(["--task-id", project.fmri_task])
        if project.fmri_atlas_dir:
            args.extend(["--output-spaces", f"{project.fmri_atlas_space}:res-2"])
    args.extend(project.fmriprep_args if project.fmriprep_args is not None else DEFAULT_FMRIPREP_ARGS)
    if memory_mb is not None and memory_mb < 16 * 1024:
        args.append("--low-mem")
    return args


def _run_fmriprep_visit(project: Project, modality: str, subject: str, session: str, output: Path,
                        input_bids: Path, work_root: Path, engine: str, threads: int,
                        memory_mb: int | None) -> None:
    """One fMRIPrep run for one visit; sessioned visits run in their own folder and are merged afterwards."""
    from .fmriprep_visits import (fmriprep_version, merge_visit, prepare_resume, run_report,
                                  visit_filter, visit_tag, write_filter)
    tag = visit_tag(subject, session)
    derivatives = output / "derivatives"
    image = project.images[IMAGE_KEY[modality]]
    license_file = project.tools.get("fs_license")
    fingerprint = _subject_fingerprint(project, subject, modality, (session,), image)
    filter_file = selected = None
    version = None
    if session:
        version = fmriprep_version(engine, image)
        selected = visit_filter(session, version)
    if modality == "fmri":
        # BOLD copies the plan's duplicate check left out (duplicates.tsv): the filter keeps the other runs only
        from .duplicates import fmri_filter, sbref_runs_ok
        runs = fmri_filter(project, subject, session)
        if runs is not None:
            selected = selected or {}
            for key in ("bold", "sbref") if sbref_runs_ok(project, subject, session) else ("bold",):
                selected.setdefault(key, {})["run"] = runs
    if selected is not None:
        filter_file = output / "filters" / f"{tag}.json"
        fingerprint.append(["bids_filter", selected])
    run_out = output / "runs" / tag if session else derivatives
    work = work_root / tag
    args = _fmriprep_visit_args(project, modality, input_bids, run_out, subject, work, threads, memory_mb,
                                license_file, filter_file)
    if modality == "fmri":
        from .sdc_plan import ignore_args, visit_action
        if visit_action(project, "fmri", subject, session) == "nosdc":
            args = ignore_args(args)  # the per-site SDC plan: fieldmaps joins the ONE --ignore list
    freesurfer = "--fs-no-reconall" not in args
    patches = fmriprep_patches(image, modality, project.fmriprep_patches)
    status = output / "qc" / f"{tag}_{modality}.json"
    previous = json.loads(status.read_text(encoding="utf-8")) if status.is_file() else {}
    same_inputs = previous.get("inputs") == fingerprint
    products = (subject, project.fmri_task, (session,))
    if previous.get("status") == "complete" and same_inputs and not _native_products(
            modality, derivatives, *products, per_visit=True, freesurfer=freesurfer):
        return
    finished_run = session and previous.get("status") == "complete" and same_inputs and \
        run_report(run_out, subject, session) is not None
    if not finished_run:
        if session and previous and not same_inputs and run_out.exists():
            shutil.rmtree(run_out)  # inputs changed: never resume FreeSurfer from other images
        removed = prepare_resume(run_out, subject, session, shared=not session)
        if removed:  # also kept in the run record (removed_before_resume)
            log_path = output / "logs" / f"{tag}_{modality}.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a") as log:
                log.writelines(f"Removed before resume: {item}\n" for item in removed)
            print(f"{tag}: removed {len(removed)} item(s) an interrupted attempt left broken (see {log_path})",
                  flush=True)
        if filter_file is not None:
            write_filter(filter_file, selected)
        prepare_work_folder(work, work_inputs(project, input_bids))
        cmd = _container_command(engine, image, project.bids, output, license_file, args,
                                 threads=threads, memory_mb=memory_mb,
                                 writable_mounts=(work_root,) if work_root != output / "work" else (),
                                 file_mounts=tuple((item["file"], item["target"]) for item in patches))
        status.parent.mkdir(parents=True, exist_ok=True)
        run_out.mkdir(parents=True, exist_ok=True)
        _run(cmd, output / "logs" / f"{tag}_{modality}.log", status,
             {"modality": modality, "participant": tag, "subject": subject, "session": session,
              "threads": threads, "memory_mb": memory_mb, "qc_reports": str(derivatives),
              "inputs": fingerprint, "fmriprep_patches": patches, "fmriprep_version": version,
              "bids_filter": selected, "run_folder": str(run_out), "removed_before_resume": removed},
             run_out)
    if session:
        if run_report(run_out, subject, session) is None:
            detail = json.loads(status.read_text(encoding="utf-8"))
            detail["status"] = "failed"
            detail["missing_products"] = [f"{tag}: native HTML report"]
            status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
            raise ValueError(f"{modality} ended without a report for {tag}; see {status}")
        merge_visit(run_out, derivatives, subject, session)
        shutil.rmtree(run_out, ignore_errors=True)
    missing_products = _native_products(modality, derivatives, *products, per_visit=True,
                                        freesurfer=freesurfer)
    if missing_products:
        detail = json.loads(status.read_text(encoding="utf-8"))
        detail["status"] = "failed"
        detail["missing_products"] = missing_products
        status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"{modality} did not produce required outputs for {tag}: " + ", ".join(missing_products))


def _smri_visit_features(project: Project, subject: str, session: str, output: Path, input_bids: Path,
                         engine: str, threads: int, memory_mb: int | None) -> None:
    """Image export, MNI atlas volumes, surface statistics and automatic QC for one sMRI visit."""
    from .fmriprep_visits import visit_reports, visit_tag
    repo = Path(__file__).resolve().parents[2]
    tag = visit_tag(subject, session)
    image = project.images[IMAGE_KEY["smri"]]
    license_file = project.tools.get("fs_license")
    derivatives = output / "derivatives"
    fs = derivatives / "sourcedata" / "freesurfer"
    fs_subject = fs / tag
    visit_dir = derivatives / subject / session if session else derivatives / subject
    only = ["--session", session] if session else []

    script = repo / "pipelines/smri/export_images.py"
    images = output / "features" / "images"
    image_record = output / "qc" / f"{tag}_smri_images.json"
    fingerprint = _fingerprint([script, *sorted(fs_subject.glob("mri/brain.mgz"))])
    image_manifest = images / f"{tag}_smri_images.json"
    image_complete = image_manifest.is_file() and _record_complete(image_record, fingerprint)
    if image_complete:
        products = json.loads(image_manifest.read_text(encoding="utf-8")).get("products", [])
        image_complete = bool(products) and all(Path(item["image"]).is_file() for item in products)
    if not image_complete:
        image_cmd = _container_command(engine, image, project.bids, output, None,
                                       [str(script), "--derivatives", str(derivatives),
                                        "--subject", subject, *only, "--out", str(images)],
                                       entry="python", threads=threads, memory_mb=memory_mb,
                                       extra_mounts=(script,))
        _run(image_cmd, output / "logs" / f"{tag}_smri_images.log", image_record,
             {"modality": "smri_images", "participant": tag, "inputs": fingerprint})
        if not image_manifest.is_file():
            raise ValueError(f"sMRI image export did not produce a manifest for {tag}")

    mni_script = repo / "pipelines/smri/mni_features.py"
    atlas_dir = (repo / "assets/Parcellation").resolve()
    mni_out = output / "features" / "mni"
    mni_manifest = mni_out / f"{tag}_mni_features.json"
    mni_record = output / "qc" / f"{tag}_smri_mni.json"
    native_inputs = [path for pattern in (
        "*_space-MNI152NLin6Asym*_desc-preproc_T1w.nii.gz",
        "*_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5",
        "*_label-GM_probseg.nii.gz")
        for path in visit_dir.rglob(pattern)]
    mni_fingerprint = _fingerprint(sorted([mni_script, *native_inputs, *atlas_dir.glob("*.nii*")]))
    mni_complete = mni_manifest.is_file() and _record_complete(mni_record, mni_fingerprint)
    if mni_complete:
        products = json.loads(mni_manifest.read_text(encoding="utf-8")).get("products", [])
        mni_complete = bool(products) and all(
            Path(atlas["table"]).is_file() for product in products for atlas in product.get("atlases", []))
    if not mni_complete:
        mni_cmd = _container_command(engine, image, project.bids, output, None,
                                     [str(mni_script), "--derivatives", str(derivatives),
                                      "--subject", subject, *only, "--atlas-dir", str(atlas_dir),
                                      "--out", str(mni_out)],
                                     entry="python", threads=threads, memory_mb=memory_mb,
                                     extra_mounts=(mni_script, atlas_dir))
        _run(mni_cmd, output / "logs" / f"{tag}_smri_mni.log", mni_record,
             {"modality": "smri_mni", "participant": tag, "inputs": mni_fingerprint})
        if not mni_manifest.is_file():
            raise ValueError(f"sMRI atlas volumes did not produce a manifest for {tag}")

    surface_script = repo / "pipelines/smri/generic/surface_stats.py"
    annotations = repo / "pipelines/fmri/08_smri_mni/fsaverage_annots"
    surface_out = output / "features" / "surface"
    surface_manifest = surface_out / f"{tag}_surface_stats.json"
    surface_record = output / "qc" / f"{tag}_smri_surface.json"
    surface_fingerprint = _fingerprint(
        [surface_script, *sorted(annotations.glob("*.annot")),
         *sorted(path for path in fs_subject.glob("surf/*")
                 if path.is_file() and path.name.endswith((".white", ".sphere.reg", ".thickness"))),
         *sorted(path for path in fs_subject.glob("label/*cortex.label") if path.is_file())])
    surface_complete = surface_manifest.is_file() and _record_complete(surface_record, surface_fingerprint)
    if surface_complete:
        visits = json.loads(surface_manifest.read_text(encoding="utf-8")).get("visits", [])
        surface_complete = bool(visits) and all(
            Path(product["stats"]).is_file() for visit in visits for product in visit.get("products", [])) and \
            all(len(visit.get("products", [])) == 8 for visit in visits)
    if not surface_complete:
        surface_cmd = _container_command(engine, image, project.bids, output, license_file,
                                         [str(surface_script), "--freesurfer", str(fs),
                                          "--subject", subject, *only, "--annotations", str(annotations),
                                          "--license", str(license_file), "--out", str(surface_out)],
                                         entry="python", threads=threads, memory_mb=memory_mb,
                                         extra_mounts=(surface_script, annotations))
        _run(surface_cmd, output / "logs" / f"{tag}_smri_surface.log", surface_record,
             {"modality": "smri_surface", "participant": tag, "inputs": surface_fingerprint})
        if not surface_manifest.is_file():
            raise ValueError(f"sMRI surface statistics did not produce a manifest for {tag}")

    qc_script = repo / "pipelines/smri/generic/auto_qc.py"
    qc_output = output / "qc" / "auto" / tag
    qc_manifest = qc_output / f"{tag}_anatomical_qc.json"
    qc_record = output / "qc" / f"{tag}_smri_auto.json"
    raw_visit = project.bids / subject / session if session else project.bids / subject
    qc_sources = [qc_script, mni_manifest, *visit_reports(derivatives, subject, session),
                  *sorted(path for path in visit_dir.rglob("*")
                          if path.is_file() and path.name.endswith(("_T1w.nii.gz", "_brain_mask.nii.gz"))),
                  *sorted(fs_subject.glob("mri/brain.mgz")),
                  *sorted(path for path in mni_out.glob(subject + "*/mni_to_t1w_jacobian.nii.gz")
                          if path.is_file() and (path.parent.name == tag if session else
                                                 path.parent.name.startswith(subject + "_ses-"))),
                  *sorted(path for path in raw_visit.rglob("*_T1w.nii*") if path.is_file())]
    qc_fingerprint = _fingerprint(path for path in qc_sources if path.is_file())
    if not (qc_manifest.is_file() and _record_complete(qc_record, qc_fingerprint)):
        qc_cmd = _container_command(engine, image, project.bids, output, None,
                                    [str(qc_script), "--derivatives", str(derivatives),
                                     "--bids", str(input_bids), "--features", str(output / "features"),
                                     "--subject", subject, *only, "--out", str(qc_output)],
                                    entry="python", threads=threads, memory_mb=memory_mb,
                                    extra_mounts=(qc_script,))
        _run(qc_cmd, output / "logs" / f"{tag}_smri_auto_qc.log", qc_record,
             {"modality": "smri_auto_qc", "participant": tag, "inputs": qc_fingerprint})
        if not qc_manifest.is_file():
            raise ValueError(f"sMRI automatic QC did not produce a manifest for {tag}")


def _fmri_visit_qc(project: Project, subject: str, session: str, output: Path, engine: str,
                   threads: int, memory_mb: int | None) -> None:
    """Run-level automatic QC of one fMRI visit."""
    from .fmriprep_visits import visit_reports, visit_tag
    tag = visit_tag(subject, session)
    image = project.images[IMAGE_KEY["fmri"]]
    derivatives = output / "derivatives"
    visit_dir = derivatives / subject / session if session else derivatives / subject
    raw_visit = project.bids / subject / session if session else project.bids / subject
    qc_script = Path(__file__).resolve().parents[2] / "pipelines/fmri/generic/auto_qc.py"
    sdc_script = qc_script.with_name("sdc_check.py")
    qc_output = output / "qc" / "auto" / tag
    qc_manifest = qc_output / f"{tag}_task-{project.fmri_task}_auto_qc.json"
    qc_record = output / "qc" / f"{tag}_fmri_auto.json"
    raw_names = ("_bold.nii.gz", "_bold.nii", "_bold.json", "_fmap.json", "_epi.json", "_phasediff.json",
                 "_fieldmap.json")
    qc_sources = [qc_script, sdc_script,
                  *sorted(path for path in visit_dir.rglob("*") if path.is_file() and path.name.endswith(
                      ("_desc-confounds_timeseries.tsv", "_desc-preproc_bold.nii.gz", "_desc-brain_mask.nii.gz",
                       "_desc-preproc_bold.json", "_boldref.nii.gz", "_desc-preproc_T1w.nii.gz"))),
                  *sorted(path for path in raw_visit.rglob("*")
                          if path.is_file() and path.name.endswith(raw_names)),
                  *sorted(path for path in (project.bids / subject).glob("*/*.json")
                          if session and path.parent.name in ("func", "fmap")),
                  *sorted(path for path in project.bids.glob("*_bold.json") if path.is_file()),
                  *visit_reports(derivatives, subject, session, "func")]
    qc_fingerprint = _fingerprint(path for path in qc_sources if path.is_file())
    from .sdc_plan import visit_action
    no_sdc = visit_action(project, "fmri", subject, session) == "nosdc"  # without SDC by the per-site plan
    if no_sdc:
        qc_fingerprint.append(["sdc_plan", "nosdc"])
    if qc_manifest.is_file() and _record_complete(qc_record, qc_fingerprint):
        return
    only = ["--session", session] if session else []
    only += ["--no-sdc"] if no_sdc else []
    qc_cmd = _container_command(engine, image, project.bids, output, None,
                                [str(qc_script), "--derivatives", str(derivatives),
                                 "--subject", subject, *only, "--task", project.fmri_task,
                                 "--out", str(qc_output), "--bids", str(project.bids)],
                                entry="python", threads=threads, memory_mb=memory_mb,
                                extra_mounts=(qc_script.parent,))
    _run(qc_cmd, output / "logs" / f"{tag}_fmri_auto_qc.log", qc_record,
         {"modality": "fmri_auto_qc", "participant": tag, "inputs": qc_fingerprint})
    if not qc_manifest.is_file():
        raise ValueError(f"fMRI automatic QC did not produce a manifest for {tag}")


def _run_fmriprep_route(project: Project, modality: str, rows: list[Session], output: Path, work: Path,
                        engine: str, threads: int, memory_mb: int | None, organize: bool = True) -> None:
    """sMRI/fMRI: one fMRIPrep run per visit, then that visit's own features, FC and QC.

    A failing visit is recorded and the remaining visits still run (each visit is independent); the route fails at the
    end with every failed visit named.
    """
    from .fmriprep_visits import visit_tag
    input_bids = project.bids
    if modality == "smri":
        input_bids = output / "anat_bids"
        prepare_anat_view(project.bids, input_bids)
    failures: list[str] = []
    for subject, session in _visits(rows, modality):
        try:
            if modality == "fmri":
                # outputs an earlier run made from a copy the plan now leaves out never reach a table (PL 199 in docs/LESSONS.md)
                from .duplicates import set_aside_outputs
                moved = set_aside_outputs(project, output, subject, session)
                if moved:
                    print(f"{visit_tag(subject, session)}: {len(moved)} output file(s) of left-out duplicate runs "
                          f"set aside in {output / 'duplicates_set_aside'}", flush=True)
            _run_fmriprep_visit(project, modality, subject, session, output, input_bids, work, engine,
                                threads, memory_mb)
            if modality == "smri":
                _smri_visit_features(project, subject, session, output, input_bids, engine, threads, memory_mb)
            else:
                if project.fmri_atlas_dir:
                    from .fmri_fc import run_subject_fc
                    run_subject_fc(project, subject, output, session=session)
                _fmri_visit_qc(project, subject, session, output, engine, threads, memory_mb)
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            failures.append(f"{visit_tag(subject, session)}: {exc}")
            print(f"{modality} failed for {visit_tag(subject, session)}: {exc}", flush=True)
    if organize and modality == "smri":
        organize_smri(output)
    elif organize:
        organize_route(output)
    if failures:
        error = RuntimeError(f"{len(failures)} {modality} visit(s) failed: " + "; ".join(failures))
        error.failures = failures  # one "<visit>: <reason>" per failed visit (processing log)
        raise error


def run_stage(project: Project, modality: str, rows: list[Session], output: Path, *,
              organize: bool = True) -> None:
    """Run one route over rows. organize=False (one Slurm unit) leaves route-wide indexes to the finish job."""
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
    if modality in ("smri", "fmri"):
        _run_fmriprep_route(project, modality, rows, output, work, engine, threads, memory_mb, organize)
        return
    if modality == "dwi":
        input_bids = project.bids
        image = project.images[IMAGE_KEY[modality]]
        for subject in _subjects(rows, modality):
            subject_sessions = tuple(sorted({row.session_id for row in rows if row.participant_id == subject
                                             and getattr(row, modality)}))
            input_fingerprint = _subject_fingerprint(project, subject, modality, subject_sessions, image)
            tag = subject.removeprefix("sub-")
            args = [str(input_bids), str(derivatives), "participant", "--participant-label", tag]
            if modality == "dwi":
                from .dwi_recon import qsiprep_extra_args
                dwi_threads = max(1, threads - 1)  # workers plus the main thread stay within the budget
                args += ["--fs-license-file", str(license_file), "-w", str(work / subject),
                         "--nprocs", str(dwi_threads), "--omp-nthreads", str(dwi_threads),
                         "--mem", str(memory_mb), "--skip-bids-validation",
                         "--output-resolution", str(project.dwi_output_resolution)]
                args.extend(qsiprep_extra_args(project, [r for r in rows if r.participant_id == subject and r.dwi]))
                if memory_mb is not None and memory_mb < 16 * 1024:
                    args.append("--low-mem")
                # DWI copies the plan's duplicate check left out: QSIPrep would concatenate them into the visit
                from .duplicates import dwi_filter
                selected = dwi_filter(project, subject, subject_sessions)
                if selected is not None:
                    filter_file = output / "filters" / f"{subject}_dwi.json"
                    filter_file.parent.mkdir(parents=True, exist_ok=True)
                    filter_file.write_text(json.dumps(selected, indent=1) + "\n", encoding="utf-8")
                    args += ["--bids-filter-file", str(filter_file)]
                    input_fingerprint.append(["bids_filter", selected])
            cmd = _container_command(engine, image, project.bids, output, license_file, args,
                                     threads=threads, memory_mb=memory_mb,
                                     writable_mounts=(work,) if work != output / "work" else ())
            status = output / "qc" / f"{subject}_{modality}.json"
            previous = json.loads(status.read_text(encoding="utf-8")) if status.is_file() else {}
            complete = previous.get("status") == "complete" and previous.get("inputs") == input_fingerprint
            if not (complete and not _native_products(modality, derivatives, subject, project.fmri_task,
                                                      subject_sessions)):
                # A transform cut short by a kill counts as incomplete: remove it so QSIPrep writes it again.
                removed = []
                for path, problem in _cut_qsiprep_transforms(derivatives / subject):
                    path.unlink()
                    removed.append(f"{path} ({problem})")
                prepare_work_folder(work / subject, work_inputs(project, input_bids))
                status.parent.mkdir(parents=True, exist_ok=True)
                _run(cmd, output / "logs" / f"{subject}_{modality}.log", status,
                     {"modality": modality, "participant": subject, "threads": threads,
                      "memory_mb": memory_mb, "qc_reports": str(derivatives),
                      "inputs": input_fingerprint, **({"removed_before_resume": removed} if removed else {})},
                     derivatives)
            missing_products = _native_products(modality, derivatives, subject, project.fmri_task,
                                                subject_sessions)
            if missing_products:
                detail = json.loads(status.read_text(encoding="utf-8"))
                detail["status"] = "failed"
                detail["missing_products"] = missing_products
                status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
                raise ValueError(f"{modality} did not produce required outputs for {subject}: " +
                                 ", ".join(missing_products))
            if modality == "dwi":
                # --force-syn sessions: the QSIPrep report must name a distortion correction, not None; visits the
                # per-site SDC plan runs without SDC: it must say None
                from .dwi_recon import syn_report_problems
                from .sdc_plan import dwi_report_problems
                subject_rows = [r for r in rows if r.participant_id == subject and r.dwi]
                sdc_problems = (syn_report_problems(project, derivatives, subject_rows)
                                if project.dwi_syn_sdc_sessions else []) + \
                    dwi_report_problems(project, derivatives, subject_rows)
                if sdc_problems:
                    detail = json.loads(status.read_text(encoding="utf-8"))
                    detail.update(status="failed", sdc_report_problems=sdc_problems)
                    status.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
                    raise ValueError("; ".join(sdc_problems))
            if modality == "dwi" and project.recon_spec:
                from .dwi_recon import run_subject_recon
                subject_rows = [row for row in rows if row.participant_id == subject and row.dwi]
                built = run_subject_recon(project, subject_rows, output=output, derivatives=derivatives,
                                          work=work, license_file=license_file, qsiprep_record=status,
                                          input_fingerprint=input_fingerprint)
                for row, kinds in built if project.dwi_connectomes else ():
                    if "mrtrix" in project.dwi_connectomes and {"mrtrix", "custom"} & set(kinds):
                        from .dwi_matrix import run_session_matrices
                        run_session_matrices(project, row, output, multi_session=len(subject_rows) > 1)
                    if "dsi_studio" in project.dwi_connectomes and {"dsi_studio", "custom"} & set(kinds):
                        from .dwi_dsi import run_session_dsi
                        run_session_dsi(project, row, output, multi_session=len(subject_rows) > 1)
            if modality == "dwi":
                qc_script = Path(__file__).resolve().parents[2] / "pipelines/dwi/generic/auto_qc.py"
                qc_output = output / "qc" / "auto" / subject
                qc_manifest = qc_output / f"{subject}_auto_qc.json"
                qc_record = output / "qc" / f"{subject}_dwi_auto.json"
                qc_sources = [qc_script, *sorted(path for path in (derivatives / subject).rglob("*")
                                                  if path.is_file() and path.name.endswith(
                                                      ("_desc-image_qc.tsv", "_dwiref.nii.gz",
                                                       "_desc-brain_mask.nii.gz", ".html"))),
                              *sorted(path for path in (project.bids / subject).rglob("*")
                                      if path.is_file() and (path.name.endswith("_T1w.nii.gz") or
                                                             path.name.endswith("_T1w.nii") or
                                                             path.name.endswith(("_dwi.json", "_dwi.bval",
                                                                                 "_dwi.nii.gz", "_dwi.nii")) or
                                                             path.parent.name == "fmap" and path.suffix == ".json")),
                              *sorted(path for path in project.bids.glob("*_dwi.json") if path.is_file()),
                              derivatives / f"{subject}.html"]
                qc_sources = [path for path in qc_sources if path.is_file()]
                qc_fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                                  for path in qc_sources]
                from .dwi_recon import syn_listed, visit_label
                syn_labels = [visit_label(r) for r in rows if r.participant_id == subject and r.dwi
                              and syn_listed(project, r.participant_id, r.session_id)]
                if syn_labels:  # expected distortion correction = SyN for these sessions
                    qc_fingerprint.append(["syn_sdc_sessions", syn_labels])
                from .sdc_plan import nosdc_labels
                no_sdc = nosdc_labels(project, "dwi", subject, subject_sessions)
                if no_sdc:  # expected distortion correction = none (per-site SDC plan)
                    qc_fingerprint.append(["sdc_plan_nosdc", no_sdc])
                qc_complete = qc_record.is_file() and qc_manifest.is_file() and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("status") == "complete" and \
                    json.loads(qc_record.read_text(encoding="utf-8")).get("inputs") == qc_fingerprint
                if not qc_complete:
                    qc_cmd = _container_command(engine, image, project.bids, output, None,
                                                [str(qc_script), "--derivatives", str(derivatives),
                                                 "--subject", subject, "--out", str(qc_output),
                                                 "--bids", str(project.bids),
                                                 *(["--syn-sdc", ",".join(syn_labels)] if syn_labels else []),
                                                 *(["--no-sdc", ",".join(no_sdc)] if no_sdc else [])],
                                                entry="python", threads=threads, memory_mb=memory_mb,
                                                extra_mounts=(qc_script,))
                    _run(qc_cmd, output / "logs" / f"{subject}_dwi_auto_qc.log", qc_record,
                         {"modality": "dwi_auto_qc", "participant": subject,
                          "inputs": qc_fingerprint})
                    if not qc_manifest.is_file():
                        raise ValueError(f"DWI automatic QC did not produce a manifest for {subject}")
        if organize:
            organize_route(output)
        return
    if modality == "flair":
        image = project.images["lstai"]
        for row in rows:
            if not row.flair:
                continue
            tag = row.participant_id + ("_" + row.session_id if row.session_id else "")
            folder = project.bids / row.participant_id / row.session_id / "anat"
            from .flair_inputs import choose as choose_flair_input
            choice = {}
            for suffix in ("T1w", "FLAIR"):
                image_path, rule = choose_flair_input(folder, suffix)
                if image_path is None:
                    raise ValueError(f"{folder}: {rule}")
                choice[suffix] = (image_path.resolve(), rule)
            t1, flair = choice["T1w"][0], choice["FLAIR"][0]
            target = derivatives / tag
            target.mkdir(parents=True, exist_ok=True)
            prepare_work_folder(work / tag, work_inputs(project))
            raw = target / "raw"
            raw.mkdir(exist_ok=True)
            collector = Path(__file__).resolve().parents[2] / "pipelines/flair/generic/collect_wmh.py"
            greedy = collector.parent / "greedy"
            launcher = collector.parent / "run_lst.sh"
            atlas_sources = sorted(project.flair_atlas_dir.glob(f"{tag}_atlas-*_space-FLAIR_dseg.nii*")) \
                if project.flair_atlas_dir else []
            fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                           for path in (t1, flair, collector, greedy, launcher, *atlas_sources)]
            fingerprint.append(["image", image_identity(image)])
            # Source pipeline: one greedy registration thread inside LST-AI (repeatable); torch / numpy
            # CPU threads limited to the allocation by run_lst.sh --cpu-threads.
            args = [str(launcher), "--cpu-threads", str(threads),
                    "--t1", str(t1), "--flair", str(flair), "--output", str(raw),
                    "--temp", str(work / tag), "--threshold", "0.5", "--probability_map",
                    "--device", "cpu", "--threads", "1"]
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
                      "inputs": fingerprint, "image": image,
                      "input_choice": {suffix: {"file": str(path), "rule": rule}
                                       for suffix, (path, rule) in choice.items()}}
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
        if organize:
            organize_route(output)
