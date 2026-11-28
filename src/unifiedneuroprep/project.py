from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import tomllib

MODALITIES = ("smri", "fmri", "dwi", "eeg", "flair")
_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")


@dataclass(frozen=True)
class Project:
    name: str
    bids: Path
    output: Path
    modalities: tuple[str, ...]
    container_runtime: str
    max_threads: int | None
    memory_gb: float | None
    work_dir: Path | None
    images: dict[str, str]
    recon_spec: str | None
    dwi_atlas_dir: Path | None
    dwi_connectomes: tuple[str, ...]
    dwi_output_resolution: float
    fmri_task: str
    fmri_atlas_dir: Path | None
    fmri_atlas_space: str
    flair_atlas_dir: Path | None
    flair_regional: bool
    eeg_runtime: str
    eeg_image: str
    eeg_python: str
    eeg_event_column: str
    eeg_open_labels: tuple[str, ...]
    eeg_closed_labels: tuple[str, ...]
    eeg_montage: str
    eeg_ica: bool
    eeg_source: bool
    eeg_source_atlas: str
    phenotype: Path | None
    phenotype_columns: dict[str, str]
    tools: dict[str, Path]


def load_project(path: Path) -> Project:
    path = path.resolve()
    with path.open("rb") as stream:
        data = tomllib.load(stream)
    project = data.get("project", {})
    name = project.get("name", "")
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError("project.name must be a simple name beginning with a letter")
    def resolve(value: str) -> Path:
        p = Path(value).expanduser()
        return (p if p.is_absolute() else path.parent / p).resolve()
    bids = resolve(project["bids"])
    output = resolve(project["output"])
    if not bids.is_dir():
        raise ValueError(f"BIDS directory does not exist: {bids}")
    if output == bids or bids in output.parents:
        raise ValueError("output must be outside the BIDS input tree")
    modalities = tuple(project.get("modalities", MODALITIES))
    if not modalities or len(set(modalities)) != len(modalities) or any(
            not isinstance(m, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", m) for m in modalities):
        raise ValueError("modalities must contain unique lowercase modality names")
    execution = data.get("execution", {})
    backend = execution.get("backend", "local")
    if backend != "local":
        raise ValueError("this portable release supports execution.backend = local")
    container_runtime = execution.get("container_runtime", "auto")
    if container_runtime not in ("auto", "docker", "apptainer"):
        raise ValueError("execution.container_runtime must be auto, docker, or apptainer")
    max_threads = execution.get("max_threads")
    if max_threads is not None and (not isinstance(max_threads, int) or isinstance(max_threads, bool) or max_threads < 1):
        raise ValueError("execution.max_threads must be a positive integer")
    memory_gb = execution.get("memory_gb")
    if memory_gb is not None and (not isinstance(memory_gb, (int, float)) or isinstance(memory_gb, bool) or memory_gb <= 0):
        raise ValueError("execution.memory_gb must be positive")
    work_dir = execution.get("work_dir")
    if work_dir is not None and (not isinstance(work_dir, str) or not work_dir):
        raise ValueError("execution.work_dir must be a nonempty directory path")
    work_dir = resolve(work_dir) if work_dir else None
    if work_dir and (work_dir == bids or bids in work_dir.parents):
        raise ValueError("execution.work_dir must be outside the BIDS input tree")
    images = data.get("images", {})
    if not isinstance(images, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v for k, v in images.items()):
        raise ValueError("[images] must map names to container tags or image paths")
    dwi = data.get("dwi", {})
    dwi_output_resolution = dwi.get("output_resolution", 2.0)
    if (not isinstance(dwi_output_resolution, (int, float)) or
            isinstance(dwi_output_resolution, bool) or dwi_output_resolution <= 0):
        raise ValueError("dwi.output_resolution must be a positive number in millimeters")
    recon_spec = dwi.get("recon_spec")
    if recon_spec is not None and (not isinstance(recon_spec, str) or not recon_spec):
        raise ValueError("dwi.recon_spec must be a nonempty string")
    if recon_spec and recon_spec.endswith(".json"):
        recon_spec = str(resolve(recon_spec))
    atlas_dir = dwi.get("atlas_dir")
    if atlas_dir is not None and (not isinstance(atlas_dir, str) or not atlas_dir):
        raise ValueError("dwi.atlas_dir must be a nonempty directory path")
    connectomes = dwi.get("connectomes", ["mrtrix"] if atlas_dir else [])
    if (not isinstance(connectomes, list) or any(not isinstance(route, str) for route in connectomes)
            or len(connectomes) != len(set(connectomes))
            or any(route not in ("mrtrix", "dsi_studio") for route in connectomes)):
        raise ValueError("dwi.connectomes must list unique mrtrix and/or dsi_studio routes")
    if connectomes and not atlas_dir:
        raise ValueError("dwi.atlas_dir is required when dwi.connectomes is set")
    if atlas_dir == "bundled":
        atlas_dir = str(Path(__file__).resolve().parents[2] /
                        "pipelines/fmri/templates/Parcellation/MNI152NLin2009cAsym")
    fmri = data.get("fmri", {})
    fmri_task = fmri.get("task", "rest")
    if not isinstance(fmri_task, str) or not re.fullmatch(r"[A-Za-z0-9]+", fmri_task):
        raise ValueError("fmri.task must be a BIDS task label")
    fmri_atlas_dir = fmri.get("atlas_dir")
    if fmri_atlas_dir is not None and (not isinstance(fmri_atlas_dir, str) or not fmri_atlas_dir):
        raise ValueError("fmri.atlas_dir must be a nonempty directory path")
    fmri_atlas_space = fmri.get("atlas_space", "MNI152NLin6Asym")
    if fmri_atlas_space not in ("MNI152NLin2009cAsym", "MNI152NLin6Asym"):
        raise ValueError("fmri.atlas_space must be MNI152NLin2009cAsym or MNI152NLin6Asym")
    if fmri_atlas_dir == "bundled":
        if fmri_atlas_space != "MNI152NLin6Asym":
            raise ValueError("bundled fMRI atlases use MNI152NLin6Asym")
        fmri_atlas_dir = str(Path(__file__).resolve().parents[2] /
                             "assets/Parcellation")
    flair = data.get("flair", {})
    flair_atlas_dir = flair.get("atlas_dir")
    if flair_atlas_dir is not None and (not isinstance(flair_atlas_dir, str) or not flair_atlas_dir):
        raise ValueError("flair.atlas_dir must be a nonempty directory path")
    flair_regional = flair.get("regional", False)
    if not isinstance(flair_regional, bool):
        raise ValueError("flair.regional must be a boolean")
    eeg = data.get("eeg", {})
    pheno = data.get("phenotype", {})
    columns = pheno.get("columns", {})
    if not isinstance(columns, dict) or any(k not in ("participant_id", "session_id", "sex", "diagnosis", "age") for k in columns):
        raise ValueError("phenotype.columns may map participant_id, session_id, sex, diagnosis, age")
    tools = data.get("tools", {})
    if not isinstance(tools, dict) or any(not re.fullmatch(r"[a-z][a-z0-9_]*", key) for key in tools):
        raise ValueError("[tools] keys must be lowercase identifiers")
    runtime = eeg.get("runtime", "auto")
    if runtime not in ("auto", "docker", "apptainer", "python"):
        raise ValueError("eeg.runtime must be auto, docker, apptainer, or python")
    eeg_image = eeg.get("image", eeg.get("docker_image", "unifiedneuroprep:0.1"))
    eeg_python = eeg.get("python", "python3")
    if any(not isinstance(v, str) or not v for v in (eeg_image, eeg_python)):
        raise ValueError("eeg.image and eeg.python must be nonempty strings")
    event_column = eeg.get("event_column", "trial_type")
    if not isinstance(event_column, str) or not event_column:
        raise ValueError("eeg.event_column must be a nonempty column name")
    open_labels = eeg.get("open_labels", ["EO", "eyes_open", "eyes open"])
    closed_labels = eeg.get("closed_labels", ["EC", "eyes_closed", "eyes closed"])
    if any(not isinstance(x, list) or not x or any(not isinstance(v, str) or not v for v in x)
           for x in (open_labels, closed_labels)):
        raise ValueError("eeg.open_labels and eeg.closed_labels must be nonempty string lists")
    montage = eeg.get("montage", "")
    source_atlas = eeg.get("source_atlas", "Schaefer2018_100Parcels_7Networks_order")
    if not isinstance(montage, str) or not isinstance(source_atlas, str) or not source_atlas:
        raise ValueError("eeg.montage and eeg.source_atlas must be strings")
    if any(not isinstance(eeg.get(key, default), bool) for key, default in (("ica", True), ("source", False))):
        raise ValueError("eeg.ica and eeg.source must be booleans")
    return Project(name, bids, output, modalities,
                   container_runtime, max_threads, float(memory_gb) if memory_gb is not None else None,
                   work_dir, images, recon_spec, resolve(atlas_dir) if atlas_dir else None,
                   tuple(connectomes), float(dwi_output_resolution), fmri_task,
                   resolve(fmri_atlas_dir) if fmri_atlas_dir else None, fmri_atlas_space,
                   resolve(flair_atlas_dir) if flair_atlas_dir else None, flair_regional,
                   runtime, eeg_image, eeg_python,
                   event_column, tuple(open_labels), tuple(closed_labels),
                   montage, eeg.get("ica", True), eeg.get("source", False), source_atlas,
                   resolve(pheno["file"]) if pheno.get("file") else None,
                   columns, {key: resolve(value) for key, value in tools.items()})
