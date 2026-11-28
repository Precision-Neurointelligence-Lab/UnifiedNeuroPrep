"""./run.sh doctor: a read-only install self-check to run before a first project.

Every check reports OK, WARN, FAIL or INFO with a one-line fix hint. Nothing is pulled, built or written into the
input or output folders; the only write is a temporary file, created and deleted at once, to confirm that a folder
is writable. External commands are version or status queries with short timeouts, so the check takes seconds.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import importlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace

from .runtimes import engine_available

OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "INFO"
TIMEOUT = 5  # seconds for each external status command
LOW_DISK_GB = 2
# The CLI itself needs only the standard library (pyproject.toml lists no dependencies); importing its modules
# catches a Python build without a module they use (for example fcntl on native Windows).
RUNTIME_MODULES = ("cli", "workflow", "local", "scheduler", "inventory", "preflight", "qc", "package",
                   "provenance", "processing_log", "init_project", "assistant", "web", "dicom2bids")
MRI_LICENSE_ROUTES = ("smri", "fmri", "dwi")
WORK_PATH_ROUTES = ("smri", "fmri")


@dataclass
class Check:
    name: str
    status: str
    detail: str
    fix: str = ""


def _which(name: str) -> str | None:
    return shutil.which(name)


def _version(binary: str) -> str:
    """First line of `<binary> --version`, or "" when it does not answer."""
    try:
        result = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=TIMEOUT,
                                check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    text = (result.stdout or result.stderr or "").strip()
    return text.splitlines()[0][:120] if text else ""


def _docker_daemon() -> str:
    """Docker server version, or "" when the daemon is unreachable for this user."""
    try:
        result = subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], capture_output=True,
                                text=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return result.stdout.strip() if result.returncode == 0 else ""


def _docker_has(image: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _existing_parent(path: Path) -> Path | None:
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            return candidate
    return None


def _writable(folder: Path, probe: bool = True) -> str:
    """"" when a temporary file can be created (and is deleted at once) in folder, else the reason.

    probe=False only asks the operating system for write permission (os.access) and creates nothing, for
    read-only callers such as the MCP server."""
    if not probe:
        return "" if os.access(folder, os.W_OK | os.X_OK) else "no write permission"
    try:
        with tempfile.NamedTemporaryFile(dir=folder, prefix=".unp-doctor-"):
            pass
        return ""
    except OSError as exc:
        return exc.strerror or str(exc)


def _free_gb(path: Path) -> float | None:
    try:
        return shutil.disk_usage(path).free / 1024**3
    except OSError:
        return None


# ---------------------------------------------------------------- checks

def check_python() -> list[Check]:
    checks = []
    version = platform.python_version()
    if sys.version_info >= (3, 11):
        checks.append(Check("Python", OK, f"{version} ({sys.executable})"))
    else:
        checks.append(Check("Python", FAIL, f"{version}; 3.11 or newer is needed",
                            "install Python 3.11+ and set UNIFIEDNEUROPREP_PYTHON to it"))
    if sys.platform == "win32":
        checks.append(Check("Platform", FAIL, "native Windows", "use WSL2 with Docker or Apptainer"))
    missing = []
    for name in RUNTIME_MODULES:
        try:
            importlib.import_module(f"unifiedneuroprep.{name}")
        except Exception as exc:  # noqa: BLE001 - any import failure is the finding
            missing.append(f"{name} ({type(exc).__name__}: {exc})")
    if missing:
        checks.append(Check("Python modules", FAIL, "cannot import " + "; ".join(missing)[:300],
                            "use a complete CPython 3.11+ build (the CLI needs only the standard library)"))
    else:
        checks.append(Check("Python modules", OK, f"{len(RUNTIME_MODULES)} CLI modules import "
                                                  "(no third-party packages required)"))
    try:
        importlib.import_module("ssl")
    except ImportError:
        checks.append(Check("Python ssl", WARN, "the ssl module is missing",
                            "only needed for HTTPS model providers (chat, ask); use a Python built with OpenSSL"))
    return checks


def check_runtime(project) -> tuple[list[Check], dict]:
    """Container runtimes found; facts maps runtime name -> bool (docker means a reachable daemon)."""
    checks: list[Check] = []
    found = {name: _which(name) for name in ("apptainer", "singularity", "docker")}
    # The Apptainer engine falls back to the `singularity` command (same syntax; see runtimes.py).
    found["apptainer"] = found["apptainer"] or found["singularity"]
    facts = {"apptainer": bool(found["apptainer"]), "docker_binary": bool(found["docker"]), "docker": False}
    setting = getattr(project, "container_runtime", "auto")
    if found["apptainer"] and found["apptainer"] == found["singularity"]:
        checks.append(Check("Apptainer", OK, "`singularity` (" + (_version(found["singularity"]) or
                                                                 "version not reported") +
                            "); used for the Apptainer runtime because `apptainer` is not on PATH"))
    elif found["apptainer"]:
        checks.append(Check("Apptainer", OK, _version(found["apptainer"]) or "found (version not reported)"))
    if found["docker"]:
        server = _docker_daemon()
        facts["docker"] = bool(server)
        client = _version(found["docker"]) or "found"
        if server:
            checks.append(Check("Docker", OK, f"{client}; daemon {server} reachable"))
        else:
            fix = "start the Docker daemon or add this user to the docker group"
            if found["apptainer"] and setting == "auto":
                fix += '; or set [execution].container_runtime = "apptainer" (auto picks Docker for image tags)'
            checks.append(Check("Docker", WARN if found["apptainer"] else FAIL,
                                f"{client}; daemon not reachable for this user", fix))
    if not found["apptainer"] and not found["docker"]:
        checks.append(Check("Container runtime", FAIL, "neither Apptainer (or Singularity) nor Docker found on PATH",
                            "install Docker (laptop or workstation) or Apptainer (shared systems), "
                            "or load it in this shell"))
    elif setting in ("docker", "apptainer") and not found[setting]:
        checks.append(Check("Container runtime", FAIL, f"project.toml selects {setting}, which is not on PATH",
                            f"install or load {setting}, or set [execution].container_runtime = \"auto\""))
    return checks, facts


def _project_images(project) -> list[tuple[str, str, bool]]:
    """(name, reference, required) of every image the project's routes would use."""
    from .local import IMAGE_KEY
    images: list[tuple[str, str, bool]] = []
    seen = set()

    def add(name: str, reference: str | None, required: bool = True) -> None:
        if name not in seen:
            seen.add(name)
            images.append((name, reference or "", required))

    for modality in project.modalities:
        if modality in IMAGE_KEY:
            add(IMAGE_KEY[modality], project.images.get(IMAGE_KEY[modality]))
        if modality == "dwi" and project.recon_spec:
            add("qsirecon", project.images.get("qsirecon"))
        if modality == "fmri" and project.fmri_atlas_dir:
            add("unifiedneuroprep", project.images.get("unifiedneuroprep", "unifiedneuroprep:0.1"))
        if modality == "flair" and project.flair_regional:
            add("flair_regional", project.images.get("flair_regional"))
        if modality == "eeg" and project.eeg_runtime != "python":
            add("eeg", project.eeg_image)
    return images


def _default_images(facts: dict) -> list[tuple[str, str, bool]]:
    """The references ./run.sh init would write here: docker:// URIs when Apptainer would run them."""
    from .init_project import REGISTRY_IMAGES, SHARED_IMAGE
    prefix = "docker://" if facts.get("apptainer") and not facts.get("docker") else ""
    return [*((name, prefix + tag, False) for name, tag in REGISTRY_IMAGES.items()),
            ("unifiedneuroprep", SHARED_IMAGE, False)]


def _fetched_copy(project, reference: str) -> Path | None:
    """The verified .sif that ./run.sh images fetch would have written for reference (a stat, no network)."""
    from .images import image_cache, sif_name, verified
    try:
        target = image_cache(project) / sif_name(reference)
    except ValueError:
        return None
    from .init_project import SHARED_IMAGE
    source = ("containers/Dockerfile" if reference.removeprefix("docker://") == SHARED_IMAGE
              else "docker://" + reference.removeprefix("docker://"))
    return target if target.is_file() and verified(target, source) else None


def check_images(project, facts: dict, config: Path | None = None) -> list[Check]:
    from .init_project import IMAGE_HELP, SHARED_IMAGE
    from .local import runtime
    checks = []
    fetch = f"./run.sh images fetch {config or '<project.toml>'}"
    settings = project or SimpleNamespace(container_runtime="auto")
    known: dict = {}

    def need(name: str) -> tuple[bool, list[str], str]:
        """(needed now, routes that need it, reasons); routes come from a quick plan without pre-flight."""
        if "needs" not in known:
            try:
                from .images import image_routes, route_needs
                known["routes"], known["needs"] = image_routes(project), route_needs(project, quick=True)
            except (OSError, ValueError, KeyError):
                known["routes"], known["needs"] = image_routes(project), None
        used = known["routes"].get(name, ("", []))[1]
        if known["needs"] is None:
            return True, used, ""
        states = [(route, *known["needs"].get(route, (False, "not in the plan"))) for route in used]
        return (any(needed for _, needed, _ in states), [route for route, needed, _ in states if needed],
                "; ".join(f"{route}: {why}" for route, _, why in states))

    def settings_engine(name: str) -> str | None:
        reference = dict((n, r) for n, r, _ in _project_images(project)).get(name, "")
        if name == "eeg" and project.eeg_runtime in ("docker", "apptainer"):
            return project.eeg_runtime
        return runtime(settings, reference)

    def missing(label: str, detail: str, name: str, status: str = WARN, hint: str = "") -> Check:
        """A registry image without a local copy: WARN with the exact fetch command when a route that will run
        needs it, else INFO (images are fetched on demand)."""
        if project is None:
            return Check(label, status, detail, hint)
        needed, routes, why = need(name)
        if not needed:
            return Check(label, INFO, f"{detail}; not needed now ({why})")
        command = f"{fetch} " + " ".join(f"--route {route}" for route in routes)
        return Check(label, status, detail + (f" (needed: {why})" if why else ""),
                     hint or (f"{command} --write-config (pulls and verifies the .sif once and names it in [images])"
                             if settings_engine(name) == "apptainer" else command))
    for name, reference, required in (_project_images(project) if project else _default_images(facts)):
        label = f"Image {name}"
        purpose = IMAGE_HELP.get(name, "EEG environment" if name == "eeg" else name)
        bad = FAIL if required else WARN
        if not reference:
            checks.append(Check(label, FAIL, f"[images].{name} is not set ({purpose})",
                                "run ./run.sh init again or set the image in project.toml"))
            continue
        digest = " (digest-pinned)" if "@sha256:" in reference else ""
        engine = runtime(settings, reference)
        if name == "eeg" and getattr(project, "eeg_runtime", "auto") in ("docker", "apptainer"):
            engine = project.eeg_runtime if engine_available(project.eeg_runtime) else None
        if reference.endswith((".sif", ".simg")):
            path = Path(reference).expanduser()
            if not path.is_file():
                checks.append(Check(label, bad, f"{reference}: file not found ({purpose})",
                                    "build the .sif once (apptainer build <file>.sif docker://<image>) "
                                    "and set its path in [images]"))
            elif not os.access(path, os.R_OK):
                checks.append(Check(label, bad, f"{reference}: not readable by this user", "fix the permissions"))
            elif engine != "apptainer":
                checks.append(Check(label, bad, f"{reference}: a SIF file needs Apptainer"
                                    + (f" (selected runtime: {engine})" if engine else " (not found)"),
                                    "install or load Apptainer"))
            else:
                checks.append(Check(label, OK, f"{reference} ({path.stat().st_size / 1024**3:.1f} GiB)"))
            continue
        if engine is None:
            checks.append(Check(label, WARN, f"{reference}: no container runtime to run it", "see Container runtime"))
        elif engine == "apptainer":
            copy = _fetched_copy(project, reference) if project else None
            if copy is not None:
                where = "[eeg].image" if name == "eeg" else f"[images].{name}"
                if name == "eeg":
                    fix = f'set {where} = "{copy}" and [eeg].runtime = "apptainer"'
                elif reference == SHARED_IMAGE:
                    fix = f'set {where} = "{copy}"'
                else:
                    fix = f"{fetch} --write-config (sets the local .sif paths)"
                registry = "" if reference == SHARED_IMAGE else " in the registry (each job would pull it again)"
                checks.append(Check(label, bad if reference == SHARED_IMAGE else WARN,
                                    f"{reference}: a local copy exists at {copy}, but {where} still names the "
                                    f"image{registry}", fix))
            elif reference.startswith("docker://"):
                checks.append(missing(label, f"{reference}{digest}: not available locally; pulled into the "
                                      "Apptainer cache on first use; offline availability not checked", name,
                                      hint="" if project else f"for offline or many-job use, build once: apptainer "
                                      f"build {name}.sif {reference}, then set the path in [images]"))
            else:
                hint = ((f"./run.sh images build eeg {config}" if project else
                         "build it from containers/Dockerfile (see containers/README.md)") + " and set the .sif path"
                        if reference == SHARED_IMAGE else
                        f"{fetch} --write-config, or use a .sif path or a docker:// URI" if project else
                        "use a .sif path or a docker:// URI")
                checks.append(Check(label, bad, f"{reference}: Apptainer needs a SIF path or docker:// URI "
                                    f"({purpose})", hint))
        else:  # docker
            if reference.startswith("docker://"):
                checks.append(Check(label, bad, f"{reference}: Docker needs a tag without docker://",
                                    "remove the docker:// prefix or select Apptainer"))
            elif not facts.get("docker"):
                checks.append(Check(label, WARN, f"{reference}{digest}: Docker daemon not reachable; local "
                                    "cache not checked", "see Docker"))
            elif _docker_has(reference):
                checks.append(Check(label, OK, f"{reference}{digest}: in the local Docker cache"))
            elif reference == SHARED_IMAGE:
                checks.append(Check(label, INFO, f"{reference}: built automatically from containers/Dockerfile "
                                    "when an EEG, DICOM or fMRI FC step first needs it"))
            else:
                checks.append(missing(label, f"{reference}{digest}: not in the local Docker cache; pulled on "
                                      "first use (needs registry access)", name,
                                      hint="" if project else f"pre-pull with: docker pull {reference}"))
    return checks


def check_registry() -> Check:
    from .init_project import registry_reachable
    if registry_reachable(timeout=2.0):
        return Check("Registry", OK, "public container registry reachable from this host "
                                     "(compute nodes may differ)")
    return Check("Registry", WARN, "public container registry not reachable from this host",
                 "use local .sif files or pre-loaded Docker images in [images]")


def check_license(project) -> Check:
    from .init_project import LICENSE_URL, _license_found
    configured = project.tools.get("fs_license") if project else None
    needed = bool(project) and (bool(set(MRI_LICENSE_ROUTES) & set(project.modalities)) or
                                ("flair" in project.modalities and project.flair_regional))
    environment = _license_found()
    if configured:
        if configured.is_file() and os.access(configured, os.R_OK):
            return Check("FreeSurfer license", OK, f"{configured} ([tools].fs_license)")
        return Check("FreeSurfer license", FAIL if needed else WARN,
                     f"[tools].fs_license {configured} is missing or unreadable",
                     f"fix the path in project.toml (free license: {LICENSE_URL})")
    if environment:
        if needed:
            return Check("FreeSurfer license", WARN, f"found at {environment}, but project.toml has no "
                                                    "[tools].fs_license", "run ./run.sh init again, or add "
                                                    f'fs_license = "{environment}" under [tools]')
        return Check("FreeSurfer license", OK, f"{environment} ($FS_LICENSE or $FREESURFER_HOME)")
    return Check("FreeSurfer license", WARN, "not found in [tools].fs_license, $FS_LICENSE or "
                                             "$FREESURFER_HOME/license.txt (needed for sMRI, fMRI, DWI and "
                                             "FLAIR regional routes)",
                 f"register for a free license at {LICENSE_URL} and pass --fs-license to init")


def check_resources(project, backend: str) -> list[Check]:
    from .local import MIN_MEMORY_GB, _available_memory_gb, resources
    checks = []
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    settings = project or SimpleNamespace(max_threads=None, memory_gb=None)
    threads, usable_mb = resources(settings)
    where = "this allocation" if os.environ.get("SLURM_JOB_ID") else "local routes"
    detail = f"{cores} thread(s) available; {where} use {threads}"
    if project is not None and backend == "slurm":
        from .local import task_threads
        from .scheduler import route_resources
        per_route = []
        for route in project.modalities:
            try:
                cpus = route_resources(project, route)[0]
            except (OSError, ValueError):
                continue
            used = task_threads(project, cpus)
            per_route.append(f"{route} {used} of {cpus}" if used != cpus else f"{route} {cpus}")
        if per_route:
            detail += "; Slurm task threads per route: " + ", ".join(per_route)
            if project.max_threads:
                detail += f" ([execution].max_threads = {project.max_threads})"
    checks.append(Check("CPU", OK, detail))
    detected = _available_memory_gb()
    minimum = dict(MIN_MEMORY_GB)
    if project is not None and project.eeg_source:
        minimum["eeg"] = 8
    modalities = [m for m in (project.modalities if project else MIN_MEMORY_GB) if m in minimum]
    if usable_mb is None:
        checks.append(Check("Memory", WARN, "available memory could not be detected",
                            "set [execution].memory_gb in project.toml"))
    else:
        usable = usable_mb / 1024
        short = [f"{m} ({minimum[m]} GiB)" for m in modalities if usable_mb < minimum[m] * 1024]
        detail = (f"{usable:.1f} GiB usable (80% of {detected:.1f} GiB available)" if detected is not None
                  else f"{usable:.1f} GiB usable")
        if not short:
            checks.append(Check("Memory", OK, f"{detail}; enough for " + ", ".join(modalities)))
        elif backend == "slurm":
            checks.append(Check("Memory", INFO, f"{detail} on this submit host; below the minimum for "
                                + ", ".join(short) + ", but Slurm units request their own memory"))
        else:
            checks.append(Check("Memory", FAIL if project else WARN,
                                f"{detail}; below the minimum for " + ", ".join(short),
                                "use a computer or job with more memory, or skip those routes"))
    folders: list[tuple[str, Path]] = []
    if project is not None:
        folders.append(("Disk output", project.output))
        if project.work_dir:
            folders.append(("Disk work_dir", project.work_dir))
    folders.append(("Disk temp", Path(tempfile.gettempdir())))
    for label, folder in folders:
        parent = _existing_parent(folder)
        free = _free_gb(parent) if parent else None
        if free is None:
            checks.append(Check(label, WARN, f"{folder}: free space unknown"))
        elif free < LOW_DISK_GB:
            checks.append(Check(label, FAIL, f"{folder}: {free:.1f} GiB free", "free space or choose another folder"))
        else:
            from .local import MIN_AUTO_WORK_FREE_GB
            status = OK if free >= MIN_AUTO_WORK_FREE_GB else WARN
            hint = "" if status == OK else ("fMRIPrep and QSIPrep need tens of GiB per visit; free space or move "
                                            "the folder")
            checks.append(Check(label, status, f"{folder}: {free:.0f} GiB free", hint))
    return checks


def check_slurm(project, backend: str) -> Check:
    found = [name for name in ("sbatch", "squeue", "sacct") if _which(name)]
    if os.environ.get("SLURM_JOB_ID"):
        return Check("Slurm", INFO, "inside a Slurm job: routes run in this allocation")
    if project is not None and project.backend == "slurm" and "sbatch" not in found:
        return Check("Slurm", FAIL, 'project.toml sets backend = "slurm" but sbatch is not on PATH',
                     'load Slurm or set [execution].backend = "auto"')
    if "sbatch" in found:
        missing = [name for name in ("squeue", "sacct") if name not in found]
        detail = (f"{', '.join(found)} found: ./run.sh run submits job arrays" if backend == "slurm"
                  else f"{', '.join(found)} found; backend is {backend}")
        if missing:
            return Check("Slurm", WARN, detail + f"; {', '.join(missing)} missing",
                         "status and retries need squeue and sacct")
        return Check("Slurm", INFO, detail)
    return Check("Slurm", INFO, "not found: routes run on this computer, one after the other")


SLURM_QUERY_TIMEOUT = 15  # seconds for sinfo / sacctmgr (accounting queries can be slow on busy clusters)


def _query(command: list[str]) -> tuple[str | None, str]:
    """(stdout, "") of a read-only Slurm query, or (None, reason) when it is missing, fails or times out."""
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=SLURM_QUERY_TIMEOUT, check=False)
    except FileNotFoundError:
        return None, f"{command[0]} not found"
    except subprocess.TimeoutExpired:
        return None, f"{command[0]} did not answer within {SLURM_QUERY_TIMEOUT} s"
    except OSError as exc:
        return None, f"{command[0]}: {exc.strerror or exc}"
    if result.returncode:
        return None, f"{command[0]} failed: " + (result.stderr.strip() or f"exit code {result.returncode}")[:200]
    return result.stdout, ""


def _listing(names) -> str:
    names = sorted(set(names))
    return ", ".join(names[:12]) + (f" (+{len(names) - 12} more)" if len(names) > 12 else "") if names else "none"


def _constraint_features(expression: str) -> list[str]:
    """Feature names of a Slurm constraint expression (operators, brackets and *count suffixes removed)."""
    names = []
    for token in re.split(r"[&|,()\[\]]", expression):
        token = re.sub(r"\*\d+$", "", token.strip())
        if token and token not in names:
            names.append(token)
    return names


def check_slurm_settings(project, backend: str) -> list[Check]:
    """The configured [slurm] partition(s), constraint, account and QOS exist for this user (read-only sinfo and
    sacctmgr queries). Missing commands or a slow scheduler give WARN (Slurm backend) or nothing (local backend)."""
    if project is None or not project.slurm:
        return []
    settings = project.slurm
    partition = settings.get("partition") or []
    partitions = [name for item in (partition if isinstance(partition, list) else [partition])
                  for name in str(item).split(",") if name]
    account, qos, constraint = settings.get("account"), settings.get("qos"), settings.get("constraint")
    if not (partitions or account or qos or constraint):
        return []
    profile = f" (profile {settings['profile']})" if settings.get("profile") else ""
    where = f"[slurm]{profile}"
    checks: list[Check] = []

    def unchecked(name: str, reason: str) -> None:
        if backend == "slurm":
            checks.append(Check(name, WARN, f"{reason}; not checked", "run ./run.sh doctor on the cluster's login "
                                                                       "node, or check with sinfo / sacctmgr"))

    if partitions or constraint:
        listed, reason = _query(["sinfo", "-h", "-o", "%R"])
        if listed is None:
            unchecked("Slurm partition", reason)
        elif partitions:
            visible = set(listed.split())
            missing = [name for name in partitions if name not in visible]
            if not missing:
                checks.append(Check("Slurm partition", OK, f"{', '.join(partitions)} available{profile}"))
            else:
                every, _ = _query(["sinfo", "-h", "-a", "-o", "%R"])
                hidden = set(every.split()) if every else set()
                for name in missing:
                    detail = (f"{where} partition {name} exists but is not available to this user" if name in hidden
                              else f"{where} partition {name} does not exist on this cluster")
                    checks.append(Check("Slurm partition", FAIL, detail,
                                        f"set [slurm].partition to partitions you may use: {_listing(visible)}"))
        if listed is not None and constraint:
            command = ["sinfo", "-h", "-o", "%f"] + (["-p", ",".join(partitions)] if partitions else [])
            features_text, reason = _query(command)
            if features_text is None:
                unchecked("Slurm constraint", reason)
            else:
                offered = {item for line in features_text.split() for item in line.split(",") if item}
                unknown = [name for name in _constraint_features(constraint) if name not in offered]
                if unknown:
                    checks.append(Check("Slurm constraint", FAIL,
                                        f"{where} constraint {constraint}: no node" +
                                        (f" in {', '.join(partitions)}" if partitions else "") +
                                        f" offers {', '.join(unknown)}",
                                        f"use node features from sinfo -o %f: {_listing(offered)}"))
                else:
                    checks.append(Check("Slurm constraint", OK, f"{constraint}: features offered by the nodes"))
    if account or qos:
        import getpass
        user = os.environ.get("USER") or getpass.getuser()
        text, reason = _query(["sacctmgr", "-n", "-P", "show", "assoc", f"user={user}",
                               "format=account,partition,qos"])
        rows = [line.split("|") for line in (text or "").splitlines() if line.count("|") >= 2]
        if text is None:
            unchecked("Slurm account/QOS", reason)
        elif not rows:
            unchecked("Slurm account/QOS", f"sacctmgr lists no associations for {user}")
        else:
            accounts = {row[0] for row in rows}
            if account and account not in accounts:
                checks.append(Check("Slurm account", FAIL, f"{where} account {account} is not associated with "
                                    f"user {user}", f"set [slurm].account to one of: {_listing(accounts)}"))
            elif account:
                checks.append(Check("Slurm account", OK, f"{account} associated with {user}"))
            if qos:
                usable = [row for row in rows if (account not in accounts or row[0] == account) and
                          (not row[1] or not partitions or row[1] in partitions)]
                allowed = {name for row in usable for name in row[2].split(",") if name}
                if not allowed:
                    checks.append(Check("Slurm QOS", INFO, f"{qos}: the associations list no QOS; not checked"))
                elif qos in allowed:
                    checks.append(Check("Slurm QOS", OK, f"{qos} allowed for {account or user}"))
                else:
                    known, _ = _query(["sacctmgr", "-n", "-P", "show", "qos", "format=name"])
                    exists = known is None or qos in known.split()
                    detail = (f"{where} QOS {qos} is not allowed for " + (f"account {account}" if account else user)
                              if exists else f"{where} QOS {qos} does not exist")
                    checks.append(Check("Slurm QOS", FAIL, detail, f"set [slurm].qos to one of: {_listing(allowed)}"))
    return checks


def check_optional_tools(project, facts: dict) -> list[Check]:
    checks = []
    dcm2niix = os.environ.get("DCM2NIIX", "dcm2niix")
    has_tool = bool(Path(dcm2niix).is_file() or _which(dcm2niix))
    try:
        has_nibabel = importlib.util.find_spec("nibabel") is not None
    except (ImportError, ValueError):
        has_nibabel = False
    if has_tool and has_nibabel:
        checks.append(Check("DICOM tools", OK, "dcm2niix and nibabel found (local DICOM conversion)"))
    else:
        missing = ", ".join(name for name, ok in (("dcm2niix", has_tool), ("nibabel", has_nibabel)) if not ok)
        fallback = facts.get("docker_binary")
        checks.append(Check("DICOM tools", INFO if fallback else WARN,
                            f"{missing} not found; only needed for ./run.sh dicom" +
                            ("; Docker runs the included environment instead" if fallback else ""),
                            "" if fallback else "install dcm2niix and nibabel (pip install nibabel) for DICOM input"))
    if project is not None and "eeg" in project.modalities and project.eeg_runtime == "python":
        binary = project.eeg_python
        present = Path(binary).is_file() if "/" in binary else bool(_which(binary))
        checks.append(Check("EEG Python", OK if present else FAIL,
                            f"[eeg].python {binary}" + ("" if present else " not found"),
                            "" if present else "install the EEG environment (containers/eeg-requirements.lock.txt) "
                                               "or use a container runtime"))
        if present:
            checks += check_eeg_modules(project)
    return checks


def check_eeg_modules(project) -> list[Check]:
    """Host-Python EEG route: every module the route imports must import in [eeg].python."""
    from .eeg_env import CONTAINER_HINT, INSTALL_HINT, old_glibc_note, probe_imports, required_modules
    binary = project.eeg_python
    modules = required_modules(bool(getattr(project, "eeg_source", False)))
    note = old_glibc_note()
    hint = f"{note}; {CONTAINER_HINT}" if note else INSTALL_HINT.format(python=binary)
    try:
        found = probe_imports(binary, [module for module, _ in modules])
    except RuntimeError as exc:
        return [Check("EEG modules", FAIL, str(exc)[:400], hint)]
    checks = []
    for module, package in modules:
        state = found.get(module) or {"ok": False, "error": "not reported"}
        if not state.get("ok"):
            checks.append(Check(f"EEG module {module}", FAIL,
                                f"{module} does not import in {binary}: {state.get('error', '')}"[:400],
                                hint if note else f"{hint}, or pip install the locked {package} pin into "
                                                  "that environment"))
    if not checks:
        versions = ", ".join(f"{module} {found[module].get('version') or '?'}" for module, _ in modules)
        checks.append(Check("EEG modules", OK, f"all import in {binary}: {versions}"))
    return checks


def _longest_visit(bids: Path, limit: int = 20000) -> list:
    """One synthetic visit with the longest subject and session labels (cheap two-level listing)."""
    from .inventory import Session
    best, seen = ("", ""), 0
    try:
        subjects = [p for p in bids.iterdir() if p.name.startswith("sub-") and p.is_dir()]
    except OSError:
        return []
    for subject in subjects:
        sessions = [p.name for p in subject.iterdir() if p.name.startswith("ses-") and p.is_dir()] or [""]
        for session in sessions:
            if len(subject.name) + len(session) > len(best[0]) + len(best[1]):
                best = (subject.name, session)
            seen += 1
        if seen >= limit:
            break
    if not best[0]:
        return []
    return [Session(best[0], best[1], True, True, False, False, False)]


def check_project(config: Path, project, write_probe: bool = True) -> list[Check]:
    from .local import _has_datatype_folder, work_directory
    checks = []
    bids, output = project.bids, project.output
    subjects = 0
    try:
        subjects = sum(1 for p in bids.iterdir() if p.name.startswith("sub-") and p.is_dir())
    except OSError as exc:
        checks.append(Check("Input", FAIL, f"{bids}: {exc.strerror or exc}", "fix the permissions"))
    if not os.access(bids, os.R_OK | os.X_OK):
        checks.append(Check("Input", FAIL, f"{bids}: not readable", "fix the permissions"))
    elif subjects == 0:
        checks.append(Check("Input", FAIL, f"{bids}: no sub-* folders", "point [project].bids at a BIDS dataset"))
    elif not (bids / "dataset_description.json").is_file():
        checks.append(Check("Input", WARN, f"{bids}: {subjects} sub-* folder(s) but no dataset_description.json",
                            "add dataset_description.json (Name, BIDSVersion); BIDS tools expect it"))
    else:
        checks.append(Check("Input", OK, f"{bids}: BIDS, {subjects} sub-* folder(s)"))
    if config == bids or bids in config.parents:
        checks.append(Check("project.toml", WARN, "project.toml is inside the input folder",
                            "keep the project file outside the read-only input"))
    for label, folder in (("Output", output), *((("work_dir", project.work_dir),) if project.work_dir else ())):
        parent = _existing_parent(folder)
        reason = _writable(parent, write_probe) if parent else "no existing parent folder"
        where = "" if parent == folder else f" (created on first run under {parent})"
        if reason:
            checks.append(Check(label, FAIL, f"{folder}: not writable{where}: {reason}",
                                "choose a writable folder outside the input"))
        else:
            checks.append(Check(label, OK, f"{folder}: outside the input, writable{where}"))
    routes = [m for m in WORK_PATH_ROUTES if m in project.modalities]
    if routes:
        rows = _longest_visit(bids)
        work, issue = work_directory(project, routes[0], rows)
        if issue:
            checks.append(Check("Work path length", FAIL, issue[:400],
                                "set [execution].work_dir to a short writable path outside the input"))
        elif rows:
            from .local import work_token
            default = (project.work_dir / routes[0] / work_token(project)) if project.work_dir else \
                output / routes[0] / "work"
            note = "" if work == default else " (the plan uses this short temporary path automatically)"
            checks.append(Check("Work path length", OK, f"{work} fits FreeSurfer's path limit{note}"))
    named = [str(path) for path in (bids, output, project.work_dir) if path and _has_datatype_folder(path)]
    if named:
        checks.append(Check("Datatype folder names", INFO, "a path holds a folder named like a BIDS datatype ("
                            + ", ".join(named) + "); containers see it at a neutral mount path automatically"))
    return checks


# ---------------------------------------------------------------- entry points

def run_doctor(config: Path | None = None, *, registry: bool = True, write_probe: bool = True) -> dict:
    """All checks; config is an optional project.toml. write_probe=False checks folder permissions without
    creating a probe file (read-only callers)."""
    from .project import load_project
    checks: list[Check] = []
    project = None
    checks += check_python()
    if config is not None:
        config = Path(config).expanduser().resolve()
        try:
            project = load_project(config)
            checks.append(Check("project.toml", OK, f"{config} ({', '.join(project.modalities)})"))
        except (OSError, ValueError, KeyError) as exc:
            message = f"missing key {exc}" if isinstance(exc, KeyError) else str(exc)
            checks.append(Check("project.toml", FAIL, f"{config}: {message}"[:400],
                                "fix project.toml or run ./run.sh init; the checks below use the defaults"))
    backend = "local"
    if project is not None:
        from .scheduler import choose_backend
        backend = choose_backend(project)
    elif _which("sbatch") and not os.environ.get("SLURM_JOB_ID"):
        backend = "slurm"
    runtime_checks, facts = check_runtime(project)
    checks += runtime_checks
    checks += check_images(project, facts, config if project is not None else None)
    if registry:
        checks.append(check_registry())
    checks.append(check_license(project))
    checks += check_resources(project, backend)
    checks.append(check_slurm(project, backend))
    checks += check_slurm_settings(project, backend)
    checks += check_optional_tools(project, facts)
    if project is not None:
        checks += check_project(config, project, write_probe)
    counts = {status: sum(1 for check in checks if check.status == status) for status in (OK, WARN, FAIL, INFO)}
    return {"project": str(config) if config else None, "checks": [asdict(check) for check in checks],
            "summary": counts, "exit_code": 1 if counts[FAIL] else 0}


def render(report: dict) -> str:
    rows = report["checks"]
    width = max([len(row["name"]) for row in rows] + [5])
    lines = ["UnifiedNeuroPrep doctor: " + (f"project {report['project']}" if report["project"]
                                            else "no project.toml (default images)"), ""]
    for row in rows:
        lines.append(f"{row['status']:4}  {row['name']:{width}}  {row['detail']}")
        if row["fix"] and row["status"] != OK:
            lines.append(f"{'':4}  {'':{width}}  fix: {row['fix']}")
    counts = report["summary"]
    lines += ["", f"{counts[OK]} OK, {counts[WARN]} WARN, {counts[FAIL]} FAIL, {counts[INFO]} INFO" +
              ("" if counts[FAIL] else " - ready for ./run.sh init" if not report["project"]
               else " - ready for ./run.sh plan")]
    return "\n".join(lines) + "\n"


def main(config: Path | None = None, as_json: bool = False) -> int:
    report = run_doctor(config)
    print(json.dumps(report, indent=1) if as_json else render(report), end="\n" if as_json else "")
    return report["exit_code"]
