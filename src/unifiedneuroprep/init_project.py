"""Minimal-question project setup shared by `./run.sh init` and the web workbench.

Only what cannot be detected is asked, in this order:
  1. the input folder (BIDS or DICOM; DICOM goes to `./run.sh dicom` first),
  2. the output folder (outside the input),
  3. the FreeSurfer license file, only when an sMRI, fMRI, DWI or FLAIR-regional route will run and no license is
     found in $FS_LICENSE or $FREESURFER_HOME/license.txt,
  4. container image paths, only when an image cannot be pulled (registry unreachable, or an Apptainer image that is
     not in a registry),
  5. the resting-state task label, only when several rest-like BOLD tasks exist.
Everything else (modalities and visits, runtime, CPU and memory, Slurm, work directory) is detected and shown.
resolve() is pure: it returns the next questions for the answers given so far, so the CLI and the web ask the same.
"""
from __future__ import annotations

from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tomllib

from .project import MODALITIES
from .runtimes import engine_available

LICENSE_URL = "https://surfer.nmr.mgh.harvard.edu/registration.html"
REGISTRY_IMAGES = {"fmriprep": "nipreps/fmriprep:25.1.3", "qsiprep": "pennlinc/qsiprep:1.1.1",
                   "qsirecon": "pennlinc/qsirecon:1.2.0", "lstai": "jqmcginnis/lst-ai:v1.2.0"}
SHARED_IMAGE = "unifiedneuroprep:0.1"  # built from containers/Dockerfile; not in a registry
IMAGE_HELP = {"fmriprep": "fMRIPrep (sMRI and fMRI)", "qsiprep": "QSIPrep (DWI)", "qsirecon": "QSIRecon (DWI)",
              "lstai": "LST-AI (FLAIR)", "unifiedneuroprep": "included environment for fMRI FC and EEG",
              "flair_regional": "FSL + FreeSurfer environment for FLAIR regional analysis"}
LICENSE_ROUTES = ("smri", "fmri", "dwi")
_DICOM_SUFFIXES = (".dcm", ".ima", ".dicom")


def input_kind(path: Path) -> str:
    """bids | dicom | missing | unknown."""
    if not path.exists():
        return "missing"
    if path.is_file():
        return "dicom" if path.name.lower().endswith((".zip", ".tar", ".tgz", ".tar.gz") + _DICOM_SUFFIXES) \
            else "unknown"
    if (path / "dataset_description.json").is_file() or any(p.is_dir() for p in path.glob("sub-*")):
        return "bids"
    checked = 0
    for root, _, names in os.walk(path):
        for name in names:
            file = Path(root, name)
            if name.lower().endswith(_DICOM_SUFFIXES + (".zip",)):
                return "dicom"
            try:
                with file.open("rb") as stream:
                    stream.seek(128)
                    if stream.read(4) == b"DICM":
                        return "dicom"
            except OSError:
                pass
            checked += 1
            if checked >= 200:
                return "unknown"
    return "unknown"


def registry_reachable(timeout: float = 3.0) -> bool:
    """True when the public container registry answers (images can be pulled)."""
    try:
        with socket.create_connection(("registry-1.docker.io", 443), timeout=timeout):
            return True
    except OSError:
        return False


def detect_runtime(preferred: str = "auto") -> str:
    if preferred in ("docker", "apptainer"):
        return preferred if engine_available(preferred) else ""
    if shutil.which("docker"):
        try:
            if subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=5).returncode == 0:
                return "docker"
        except (OSError, subprocess.TimeoutExpired):
            pass
    return "apptainer" if engine_available("apptainer") else ("docker" if shutil.which("docker") else "")


def _docker_has(image: str) -> bool:
    try:
        return subprocess.run(["docker", "image", "inspect", image], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=20).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _license_found() -> str:
    for candidate in (os.environ.get("FS_LICENSE", ""),
                      str(Path(os.environ["FREESURFER_HOME"]) / "license.txt") if os.environ.get("FREESURFER_HOME")
                      else ""):
        if candidate and Path(candidate).expanduser().is_file():
            return str(Path(candidate).expanduser().resolve())
    return ""


def _study_name(bids: Path) -> str:
    name = ""
    try:
        name = str(json.loads((bids / "dataset_description.json").read_text(encoding="utf-8")).get("Name", ""))
    except (OSError, ValueError, AttributeError):
        pass
    for candidate in (name, bids.name):
        cleaned = re.sub(r"[^A-Za-z0-9_-]+", "_", candidate).strip("_-")
        if cleaned and cleaned[0].isalpha():
            return cleaned[:60]
    return "Study"


def detect(bids: Path, runtime_preference: str = "auto") -> dict:
    """What a project needs to know about the input and this computer, without asking."""
    from .extensions import load_extensions
    from .inventory import discover
    from .local import _available_memory_gb
    from .scheduler import _repo
    rows = discover(bids, load_extensions(_repo()))
    visits = {m: sum(1 for row in rows if getattr(row, m)) for m in MODALITIES}
    routes = [m for m in MODALITIES if visits[m] and (m in ("smri", "eeg") or
                                                      any(getattr(r, m) and r.smri for r in rows))]
    tasks = Counter()
    for bold in bids.glob("sub-*/**/func/*_bold.nii*"):
        found = re.search(r"_task-([A-Za-z0-9]+)", bold.name)
        if found:
            tasks[found.group(1)] += 1
    cores = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else (os.cpu_count() or 1)
    memory = _available_memory_gb()
    return {"name": _study_name(bids), "subjects": len({row.participant_id for row in rows}),
            "visits": len(rows), "longitudinal_subjects": len({row.participant_id for row in rows if row.long}),
            "modality_visits": visits, "routes": routes, "bold_tasks": dict(tasks),
            "rest_tasks": sorted(task for task in tasks if "rest" in task.lower()),
            "runtime": detect_runtime(runtime_preference), "cpus": cores,
            "memory_gb": round(memory, 1) if memory else None,
            "slurm": bool(shutil.which("sbatch")) and not os.environ.get("SLURM_JOB_ID")}


def needed_images(modalities: list[str], runtime: str, flair_regional: bool = False) -> list[str]:
    keys = []
    if {"smri", "fmri"} & set(modalities):
        keys.append("fmriprep")
    if "dwi" in modalities:
        keys += ["qsiprep", "qsirecon"]
    if "flair" in modalities:
        keys.append("lstai")
        if flair_regional:
            keys.append("flair_regional")
    if ("fmri" in modalities or "eeg" in modalities) and runtime == "apptainer":
        keys.append("unifiedneuroprep")  # Docker builds it automatically; Apptainer needs a SIF
    return keys


def _image_ok(value: str, runtime: str) -> bool:
    if value.endswith((".sif", ".simg")):
        return Path(value).expanduser().is_file()
    if runtime == "apptainer":
        return value.startswith("docker://")
    return bool(value)


def _pullable(key: str, runtime: str, reachable: bool) -> str:
    """The image reference to use without asking, or "" when the user must give a local image."""
    if key in REGISTRY_IMAGES:
        tag = REGISTRY_IMAGES[key]
        if runtime == "docker":
            return tag if reachable or _docker_has(tag) else ""
        if runtime == "apptainer":
            return "docker://" + tag if reachable else ""
        return tag  # no runtime: the plan reports it; asking for images would not help
    return ""


def _inside(path: Path, parent: Path) -> bool:
    return path == parent or parent in path.parents


def resolve(answers: dict, *, reachable=None) -> dict:
    """Next questions for the answers so far, the detected facts and, when nothing is left, the values to write.

    answers: input, output, fs_license, task, images {key: ref}, name, modalities, runtime, flair_regional.
    """
    result: dict = {"questions": [], "errors": [], "notes": [], "detected": None, "values": None,
                    "input_kind": ""}

    def ask(key: str, prompt: str, help_text: str = "", choices: list[str] | None = None) -> dict:
        result["questions"].append({"key": key, "prompt": prompt, "help": help_text, "choices": choices or []})
        return result

    raw_input = str(answers.get("input") or "").strip()
    if not raw_input:
        return ask("input", "Input folder (a BIDS dataset, or a DICOM folder or archive)")
    source = Path(raw_input).expanduser().resolve()
    kind = input_kind(source)
    result["input_kind"] = kind
    if kind == "missing":
        result["errors"].append(f"{source} does not exist")
        return ask("input", "Input folder (a BIDS dataset, or a DICOM folder or archive)")
    if kind == "dicom":
        result["notes"].append(
            f"{source} holds DICOM. Convert it to BIDS first with ./run.sh dicom (scan, probe, convert, classify, "
            "review mapping.tsv, assemble) or the workbench DICOM conversation, then run init with the new BIDS "
            "folder.")
        return result
    if kind == "unknown":
        result["errors"].append(f"{source} is neither a BIDS dataset (sub-* folders) nor DICOM")
        return ask("input", "Input folder (a BIDS dataset, or a DICOM folder or archive)")
    raw_output = str(answers.get("output") or "").strip()
    if not raw_output:
        return ask("output", "Output folder (outside the input; derivatives, QC and packages go here)")
    output = Path(raw_output).expanduser().resolve()
    if _inside(output, source):
        result["errors"].append("the output folder must be outside the input folder")
        return ask("output", "Output folder (outside the input; derivatives, QC and packages go here)")
    detected = detect(source, str(answers.get("runtime") or "auto"))
    result["detected"] = detected
    modalities = [m for m in (answers.get("modalities") or detected["routes"])]
    if not modalities:
        result["errors"].append("no processable modality found in the input (T1w, BOLD, DWI, EEG or FLAIR)")
        return result
    runtime = detected["runtime"]
    values = {"name": answers.get("name") or detected["name"], "bids": str(source), "output": str(output),
              "modalities": modalities, "runtime": answers.get("runtime") or "auto", "images": {},
              "runtime_found": runtime}
    # Rest task: asked only when several rest-like tasks exist.
    if "fmri" in modalities:
        task = str(answers.get("task") or "")
        rest = detected["rest_tasks"]
        if task and task not in detected["bold_tasks"]:
            result["errors"].append(f"no BOLD runs of task-{task}; found " +
                                    (", ".join(sorted(detected["bold_tasks"])) or "none"))
            task = ""
        if not task:
            if len(rest) == 1:
                task = rest[0]
            elif len(rest) > 1:
                return ask("task", "Several resting-state tasks exist; which one should fMRI process?",
                           "BOLD runs per task: " + ", ".join(f"{t} {detected['bold_tasks'][t]}" for t in rest),
                           rest)
            else:
                task = "rest"
                if detected["bold_tasks"]:
                    result["notes"].append("no rest-like BOLD task (found " + ", ".join(sorted(detected["bold_tasks"]))
                                           + "); fMRI stays skipped until [fmri].task names one")
        values["task"] = task
    # FreeSurfer license: only when a route that uses FreeSurfer will run.
    regional = bool(answers.get("flair_regional"))
    if set(LICENSE_ROUTES) & set(modalities) or ("flair" in modalities and regional):
        license_file = str(answers.get("fs_license") or "").strip()
        if license_file and not Path(license_file).expanduser().is_file():
            result["errors"].append(f"FreeSurfer license file not found: {license_file}")
            license_file = ""
        license_file = license_file or _license_found()
        if not license_file:
            return ask("fs_license", "FreeSurfer license file (license.txt)",
                       f"Free registration: {LICENSE_URL}")
        values["fs_license"] = str(Path(license_file).expanduser().resolve())
    # Images: only those that cannot be pulled.
    given = dict(answers.get("images") or {})
    network = None
    for key in needed_images(modalities, runtime, regional):
        current = str(given.get(key) or "")
        if current and _image_ok(current, runtime):
            values["images"][key] = current
            continue
        if current:
            result["errors"].append(f"image for {key} is not usable with {runtime or 'this runtime'}: {current}")
        if network is None:
            network = (reachable() if callable(reachable) else reachable) if reachable is not None \
                else registry_reachable()
        reference = _pullable(key, runtime, network)
        if reference:
            values["images"][key] = reference
            continue
        if key == "unifiedneuroprep":
            help_text = ("Build it once from containers/Dockerfile (see containers/README.md) and give the .sif "
                         "path; it is used for fMRI FC and EEG.")
        elif runtime == "apptainer":
            help_text = (f"The registry is unreachable from here; build a .sif elsewhere (apptainer build x.sif "
                         f"docker://{REGISTRY_IMAGES.get(key, '')}) and give its path.")
        else:
            help_text = f"The registry is unreachable; load {REGISTRY_IMAGES.get(key, key)} (docker load) and give its tag."
        return ask(f"image:{key}", f"Container image for {IMAGE_HELP.get(key, key)}", help_text)
    if runtime == "apptainer" and any(ref.startswith("docker://") for ref in values["images"].values()):
        result["notes"].append("Apptainer converts docker:// images into its cache on first use; for many Slurm "
                               "tasks or compute nodes without internet, run ./run.sh images fetch <project.toml> "
                               "--write-config once (it downloads only what the planned routes need).")
    if detected["slurm"]:
        result["notes"].append("Slurm found: ./run.sh run submits one job array per route plus a finish job.")
    result["values"] = values
    return result


# ---------------------------------------------------------------- project.toml

COMMENTS = {
    "project.name": "Study label used in package names.",
    "project.bids": "Input BIDS dataset (read only).",
    "project.output": "All derivatives, QC, logs and packages (outside the input).",
    "project.modalities": "Routes to run; detected from the input. Remove one to skip it.",
    "execution.backend": "auto: Slurm job arrays when sbatch is available (and not inside a job), else local.",
    "execution.container_runtime": "auto: Docker tags use Docker; .sif files or docker:// images use Apptainer.",
    "execution.image_cache": "Where ./run.sh images fetch writes .sif files (default <output>/images).",
    "execution.auto_fetch_images": "true: run downloads the missing images of the routes it will process first.",
    "images.fmriprep": "fMRIPrep for sMRI and fMRI.",
    "images.qsiprep": "QSIPrep for DWI preprocessing.",
    "images.qsirecon": "QSIRecon for DWI reconstruction.",
    "images.lstai": "LST-AI for FLAIR lesion segmentation.",
    "images.unifiedneuroprep": "Included environment for fMRI FC and EEG (Docker builds it automatically).",
    "tools.fs_license": f"FreeSurfer license (free: {LICENSE_URL}).",
    "fmri.task": "BIDS task label of the resting-state BOLD runs.",
    "fmri.atlas_dir": "bundled: the 13 included atlases (MNI152NLin6Asym); or a directory of your own atlases.",
    "dwi.recon_spec": "DSI Studio GQI; \"auto\" adds MRtrix (single- or multi-shell) chosen per scan.",
    "dwi.atlas_dir": "bundled: the included atlases registered to each DWI session.",
    "dwi.connectomes": "Structural matrices; add \"mrtrix\" (with recon_spec = \"auto\") for MRtrix ACT.",
    "eeg.runtime": "auto, docker, apptainer or python.",
    "eeg.image": "EEG environment image (the included environment).",
}
SLURM_HINT = """# [slurm]                      # Optional; used when the backend is Slurm. Nothing here is required.
# profile = "cpu"              # A cluster profile: [slurm.profiles.cpu] here or in profiles_file (docs/SLURM.md).
# account = "my_account"
# partition = "normal"         # Or a list: ["normal", "long"].
# qos = "normal"
# max_concurrent = 50          # Array tasks running at a time per route.
# extra_args = ["--requeue"]   # Any other sbatch options.
# setup = ["module load apptainer"]  # Shell lines run before each job.
# [slurm.fmri]                 # Per-route overrides of the unit defaults.
# cpus = 8
# mem_gb = 64
# time = "20:00:00"
"""
ORDER = ("project", "execution", "slurm", "images", "tools", "fmri", "dwi", "flair", "eeg", "phenotype")


def _value(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, list):
        return "[" + ", ".join(_value(item) for item in value) + "]"
    raise ValueError(f"cannot write {value!r} to project.toml")


def _table(name: str, table: dict) -> list[str]:
    lines = [f"[{name}]"]
    for key, value in table.items():
        if isinstance(value, dict):
            continue
        comment = COMMENTS.get(f"{name}.{key}")
        lines.append(f"{key} = {_value(value)}" + (f"  # {comment}" if comment else ""))
    lines.append("")
    for key, value in table.items():
        if isinstance(value, dict):
            lines += _table(f"{name}.{key}", value)
    return lines


def render(data: dict) -> str:
    lines = ["# UnifiedNeuroPrep project (written by ./run.sh init; edit freely, init keeps your answers).", ""]
    for name in [*ORDER, *sorted(set(data) - set(ORDER))]:
        if name == "slurm" and name not in data:
            lines += [SLURM_HINT]
        if name in data and isinstance(data[name], dict):
            lines += _table(name, data[name])
    return "\n".join(lines).rstrip() + "\n"


def project_data(values: dict, existing: dict | None = None) -> dict:
    """Merge resolved answers into an existing project table (other keys stay as they are)."""
    data = json.loads(json.dumps(existing or {}))
    project = data.setdefault("project", {})
    project.update(name=values["name"], bids=values["bids"], output=values["output"],
                   modalities=list(values["modalities"]))
    execution = data.setdefault("execution", {})
    execution.setdefault("backend", "auto")
    execution.setdefault("container_runtime", values.get("runtime") or "auto")
    images = data.setdefault("images", {})
    modalities = values["modalities"]
    for key, reference in values["images"].items():
        images[key] = reference
    for key, tag in REGISTRY_IMAGES.items():  # every route image, so a route added later finds one
        images.setdefault(key, ("docker://" + tag) if values.get("runtime_found") == "apptainer" else tag)
    if values.get("fs_license"):
        data.setdefault("tools", {})["fs_license"] = values["fs_license"]
    if "fmri" in modalities:
        fmri = data.setdefault("fmri", {})
        fmri["task"] = values.get("task", "rest")
        fmri.setdefault("atlas_dir", "bundled")
    if "dwi" in modalities:
        dwi = data.setdefault("dwi", {})
        dwi.setdefault("recon_spec", "dsi_studio_gqi")
        dwi.setdefault("atlas_dir", "bundled")
        dwi.setdefault("connectomes", ["dsi_studio"])
    shared = values["images"].get("unifiedneuroprep")
    if "eeg" in modalities and shared:
        data.setdefault("eeg", {})["image"] = shared
    return data


def answers_from_file(path: Path) -> tuple[dict, dict]:
    """(answers, raw data) of an existing project.toml, so init asks nothing already answered."""
    with path.open("rb") as stream:
        data = tomllib.load(stream)

    def absolute(value: str) -> str:
        candidate = Path(value).expanduser()
        return str(candidate if candidate.is_absolute() else (path.parent / candidate).resolve())

    project = data.get("project", {})
    answers = {"name": project.get("name"), "modalities": project.get("modalities"),
               "images": dict(data.get("images", {})),
               "runtime": data.get("execution", {}).get("container_runtime", "auto"),
               "task": data.get("fmri", {}).get("task"),
               "flair_regional": data.get("flair", {}).get("regional", False)}
    for key, value in (("input", project.get("bids")), ("output", project.get("output")),
                       ("fs_license", data.get("tools", {}).get("fs_license"))):
        if value:
            answers[key] = absolute(value)
    return {key: value for key, value in answers.items() if value not in (None, "", {})}, data


def write_project(path: Path, values: dict, existing: dict | None = None) -> bool:
    """Write project.toml (temporary name, then rename; an earlier version is kept as .bak). False when unchanged."""
    text = render(project_data(values, existing))
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        shutil.copy2(path, path.with_name(path.name + ".bak"))
    temporary = path.with_name(f".{path.name}.part")
    temporary.write_text(text, encoding="utf-8")
    temporary.replace(path)
    return True


def describe(detected: dict) -> list[str]:
    visits = ", ".join(f"{m} {n}" for m, n in detected["modality_visits"].items() if n) or "none"
    lines = [f"Detected: {detected['subjects']} subject(s), {detected['visits']} visit(s), "
             f"{detected['longitudinal_subjects']} with more than one visit",
             f"  visits with data: {visits}",
             f"  routes that can run: {', '.join(detected['routes']) or 'none'}"]
    if detected["bold_tasks"]:
        lines.append("  BOLD tasks: " + ", ".join(f"{t} ({n} runs)" for t, n in sorted(detected["bold_tasks"].items())))
    lines.append(f"  container runtime: {detected['runtime'] or 'none found (install Docker or Apptainer)'}")
    memory = f"{detected['memory_gb']} GiB" if detected["memory_gb"] else "unknown memory"
    lines.append(f"  this computer: {detected['cpus']} CPU, {memory}")
    lines.append("  scheduler: " + ("Slurm (sbatch found): units run as job arrays" if detected["slurm"]
                                    else "none: routes run here, one after the other"))
    return lines
