from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re
import tomllib

from .sdc_plan import SdcSettings, parse_settings as _sdc_settings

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
    fmriprep_patches: bool = True
    fmriprep_args: tuple[str, ...] | None = None
    accept_preflight: tuple[str, ...] = ()
    dwi_fs_subjects_dir: Path | None = None
    dwi_unshelled_hmc_model: str = "tensor"
    eeg_line_freq: float | None = None
    eeg_reference: str = "auto"
    flair_bianca_check_percent: float | None = None
    backend: str = "auto"
    image_cache: Path | None = None  # [execution].image_cache: where ./run.sh images fetch writes .sif files
    auto_fetch_images: bool = False  # [execution].auto_fetch_images: run fetches missing images first (opt-in)
    # Optional [slurm] table (validated by _slurm_settings); empty means scheduler defaults.
    slurm: dict = field(default_factory=dict)
    # [dwi].syn_sdc_sessions: sub-X / sub-X_ses-Y labels that get field-map-less SyN distortion correction
    dwi_syn_sdc_sessions: tuple[str, ...] = ()
    # [dwi].fs_reuse_check: identity + quality check of a FreeSurfer from an external fs_subjects_dir
    dwi_fs_reuse_check: bool = True
    # [execution].duplicate_check: the dataset-wide duplicate-scan check of every pre-flight (duplicates.py)
    duplicate_check: bool = True
    # [execution].duplicate_decisions: a person's decisions on duplicate scans (None: <output>/duplicate_decisions.tsv)
    duplicate_decisions: Path | None = None
    # [fmri] / [dwi] sdc_mixed, sdc_keep_sites, sdc_site_nosdc, sdc_max_fraction: the per-site SDC plan (sdc_plan.py)
    fmri_sdc: SdcSettings = SdcSettings()
    dwi_sdc: SdcSettings = SdcSettings()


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
    backend = execution.get("backend", "auto")
    if backend not in ("auto", "local", "slurm"):
        raise ValueError("execution.backend must be auto, local or slurm")
    slurm = _slurm_settings(data.get("slurm", {}), path.parent)
    container_runtime = execution.get("container_runtime", "auto")
    if container_runtime not in ("auto", "docker", "apptainer"):
        raise ValueError("execution.container_runtime must be auto, docker, or apptainer")
    max_threads = execution.get("max_threads")
    if max_threads is not None and (not isinstance(max_threads, int) or isinstance(max_threads, bool) or max_threads < 1):
        raise ValueError("execution.max_threads must be a positive integer")
    memory_gb = execution.get("memory_gb")
    if memory_gb is not None and (not isinstance(memory_gb, (int, float)) or isinstance(memory_gb, bool) or memory_gb <= 0):
        raise ValueError("execution.memory_gb must be positive")
    fmriprep_patches = execution.get("fmriprep_patches", True)
    if not isinstance(fmriprep_patches, bool):
        raise ValueError("execution.fmriprep_patches must be true or false")
    fmriprep_args = execution.get("fmriprep_args")
    if fmriprep_args is not None and (not isinstance(fmriprep_args, list) or
                                      any(not isinstance(item, str) or not item for item in fmriprep_args)):
        raise ValueError("execution.fmriprep_args must be a list of nonempty strings")
    accept_preflight = execution.get("accept_preflight", [])
    if not isinstance(accept_preflight, list) or any(
            not isinstance(code, str) or not re.fullmatch(r"[a-z][a-z0-9_]*", code) for code in accept_preflight):
        raise ValueError("execution.accept_preflight must list pre-flight codes such as fmap_not_linked")
    duplicate_check = execution.get("duplicate_check", True)
    if not isinstance(duplicate_check, bool):
        raise ValueError("execution.duplicate_check must be true or false")
    duplicate_decisions = execution.get("duplicate_decisions")
    if duplicate_decisions is not None and (not isinstance(duplicate_decisions, str) or not duplicate_decisions):
        raise ValueError("execution.duplicate_decisions must be a nonempty file path")
    work_dir = execution.get("work_dir")
    if work_dir is not None and (not isinstance(work_dir, str) or not work_dir):
        raise ValueError("execution.work_dir must be a nonempty directory path")
    work_dir = resolve(work_dir) if work_dir else None
    if work_dir and (work_dir == bids or bids in work_dir.parents):
        raise ValueError("execution.work_dir must be outside the BIDS input tree")
    image_cache = execution.get("image_cache")
    if image_cache is not None and (not isinstance(image_cache, str) or not image_cache):
        raise ValueError("execution.image_cache must be a nonempty directory path")
    image_cache = resolve(image_cache) if image_cache else None
    if image_cache and (image_cache == bids or bids in image_cache.parents):
        raise ValueError("execution.image_cache must be outside the BIDS input tree")
    auto_fetch_images = execution.get("auto_fetch_images", False)
    if not isinstance(auto_fetch_images, bool):
        raise ValueError("execution.auto_fetch_images must be true or false")
    images = data.get("images", {})
    if not isinstance(images, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v for k, v in images.items()):
        raise ValueError("[images] must map names to container tags or image paths")
    dwi = data.get("dwi", {})
    dwi_output_resolution = dwi.get("output_resolution", 1.2)
    if (not isinstance(dwi_output_resolution, (int, float)) or
            isinstance(dwi_output_resolution, bool) or dwi_output_resolution <= 0):
        raise ValueError("dwi.output_resolution must be a positive number in millimeters")
    recon_spec = dwi.get("recon_spec")
    if recon_spec is not None and (not isinstance(recon_spec, str) or not recon_spec):
        raise ValueError("dwi.recon_spec must be a nonempty string")
    if recon_spec and recon_spec.endswith((".json", ".yaml", ".yml")):
        recon_spec = str(resolve(recon_spec))
    fs_subjects_dir = dwi.get("fs_subjects_dir", "auto")
    if not isinstance(fs_subjects_dir, str):
        raise ValueError('dwi.fs_subjects_dir must be "auto", "" or a FreeSurfer SUBJECTS_DIR path')
    unshelled_hmc = dwi.get("unshelled_hmc_model", "tensor")
    if unshelled_hmc not in ("tensor", "3dSHORE", "eddy"):
        raise ValueError("dwi.unshelled_hmc_model must be tensor, 3dSHORE or eddy")
    syn_sdc_sessions = _syn_sdc_sessions(dwi.get("syn_sdc_sessions", []), resolve)
    fs_reuse_check = dwi.get("fs_reuse_check", True)
    if not isinstance(fs_reuse_check, bool):
        raise ValueError("dwi.fs_reuse_check must be true or false")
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
    if connectomes and recon_spec is None:
        recon_spec = "auto"  # Per-scan GQI and MRtrix specs chosen from the shell scheme.
    if fs_subjects_dir == "auto":
        # Reuse the sMRI route's FreeSurfer (same fMRIPrep recon-all) for MRtrix HSVS ACT.
        fs_subjects_dir = (str(output / "smri/derivatives/sourcedata/freesurfer")
                           if "smri" in modalities else "")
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
    fmri_sdc = _sdc_settings(fmri, "fmri")
    dwi_sdc = _sdc_settings(dwi, "dwi")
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
    # Optional study threshold: CHECK when the BIANCA mask removes more than this % of the WMH (default: not QC).
    bianca_check = flair.get("bianca_check_percent")
    if bianca_check is not None and (isinstance(bianca_check, bool) or not isinstance(bianca_check, (int, float))
                                     or not 0 <= bianca_check <= 100):
        raise ValueError("flair.bianca_check_percent must be a number from 0 to 100")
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
    line_freq = eeg.get("line_freq")
    if line_freq is not None and (isinstance(line_freq, bool) or not isinstance(line_freq, (int, float))
                                  or not 0 <= line_freq < 1000):
        raise ValueError("eeg.line_freq must be a frequency in Hz (0 = no notch filter)")
    reference = eeg.get("reference", "auto")
    if not isinstance(reference, str) or not reference.strip():
        raise ValueError("eeg.reference must be auto, none or a channel name")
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
                   columns, {key: resolve(value) for key, value in tools.items()}, fmriprep_patches,
                   tuple(fmriprep_args) if fmriprep_args is not None else None, tuple(accept_preflight),
                   resolve(fs_subjects_dir) if fs_subjects_dir else None, unshelled_hmc,
                   float(line_freq) if line_freq is not None else None, reference.strip(),
                   flair_bianca_check_percent=float(bianca_check) if bianca_check is not None else None,
                   backend=backend, slurm=slurm, image_cache=image_cache,
                   auto_fetch_images=auto_fetch_images,
                   dwi_syn_sdc_sessions=syn_sdc_sessions, dwi_fs_reuse_check=fs_reuse_check,
                   duplicate_check=duplicate_check,
                   duplicate_decisions=resolve(duplicate_decisions) if duplicate_decisions else None,
                   fmri_sdc=fmri_sdc, dwi_sdc=dwi_sdc)


_SYN_LABEL = re.compile(r"^sub-[A-Za-z0-9]+(?:_ses-[A-Za-z0-9]+)?$")


def _syn_sdc_sessions(value: object, resolve) -> tuple[str, ...]:
    """[dwi].syn_sdc_sessions: a list of sub-X / sub-X_ses-Y labels, or the path of a text / TSV file with one per
    line (a "participant_id[ session_id]" header, or "sub-X[_ses-Y]" or "sub-X<tab>ses-Y" first; further columns
    such as a reason and lines starting with # are ignored)."""
    message = ("dwi.syn_sdc_sessions must be a list of sub-X or sub-X_ses-Y labels, or the path of a file "
               "listing them")
    if isinstance(value, str):
        if not value:
            return ()
        path = resolve(value)
        if not path.is_file():
            raise ValueError(f"dwi.syn_sdc_sessions file does not exist: {path}")
        labels, columns = [], None
        for line in path.read_text(encoding="utf-8").splitlines():
            fields = re.split(r"[\s,]+", line.strip()) if line.strip() else []
            if not fields or fields[0].startswith("#"):
                continue
            if columns is None and "participant_id" in fields:
                columns = fields
                continue
            if columns:
                item = dict(zip(columns, fields))
                subject, session = item.get("participant_id", ""), item.get("session_id", "")
            else:
                subject, session = fields[0], fields[1] if len(fields) > 1 and fields[1].startswith("ses-") else ""
            if session and "_ses-" not in subject:
                subject = f"{subject}_{session if session.startswith('ses-') else 'ses-' + session}"
            if subject and not subject.startswith("sub-"):
                subject = "sub-" + subject
            labels.append(subject)
        message += f" (file {path})"
        value = labels
    if not isinstance(value, list) or any(not isinstance(item, str) or not _SYN_LABEL.fullmatch(item)
                                          for item in value):
        raise ValueError(message)
    return tuple(sorted(set(value)))


SLURM_ROUTE_KEYS = ("cpus", "mem_gb", "time")
_SLURM_TIME = re.compile(r"^(?:\d+-)?\d+(?::\d{1,2}){0,2}$")
PROFILE_KEYS = ("profile", "profiles", "profiles_file")


def _slurm_settings(table: object, base: Path | None = None) -> dict:
    """Validate the optional [slurm] table; nothing in it is required.

    A cluster profile is a reusable set of [slurm] keys (account, partition list, QOS, constraint, setup lines,
    per-route requests) under [slurm.profiles.<name>], or under [profiles.<name>] of a shared TOML file named by
    slurm.profiles_file. slurm.profile = "<name>" selects one; keys set directly under [slurm] (and
    [slurm.<route>]) override the profile's. The result is one flat table plus "profile" (the selected name)."""
    if not isinstance(table, dict):
        raise ValueError("[slurm] must be a table")
    table = dict(table)
    name = table.pop("profile", None)
    profiles = table.pop("profiles", {})
    profiles_file = table.pop("profiles_file", None)
    if not isinstance(profiles, dict) or any(not isinstance(value, dict) for value in profiles.values()):
        raise ValueError("[slurm.profiles] must hold one table per profile, e.g. [slurm.profiles.cpu]")
    if profiles_file is not None:
        if not isinstance(profiles_file, str) or not profiles_file:
            raise ValueError("slurm.profiles_file must be a TOML file path")
        path = Path(profiles_file).expanduser()
        if not path.is_absolute() and base is not None:
            path = base / path
        try:
            with path.open("rb") as stream:
                shared = tomllib.load(stream).get("profiles", {})
        except OSError as exc:
            raise ValueError(f"slurm.profiles_file {path}: {exc.strerror or exc}") from exc
        except tomllib.TOMLDecodeError as exc:
            raise ValueError(f"slurm.profiles_file {path}: {exc}") from exc
        if not isinstance(shared, dict) or any(not isinstance(value, dict) for value in shared.values()):
            raise ValueError(f"slurm.profiles_file {path} must hold [profiles.<name>] tables")
        profiles = {**shared, **profiles}  # a profile in project.toml replaces one of the same name in the file
    checked = {}
    for key, values in profiles.items():
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", key):
            raise ValueError(f"slurm profile name {key!r} must begin with a letter")
        if set(values) & set(PROFILE_KEYS):
            raise ValueError(f"slurm profile {key}: profile, profiles and profiles_file belong under [slurm]")
        checked[key] = _slurm_keys(values, f"slurm.profiles.{key}")
    result: dict = {}
    if name is not None:
        if not isinstance(name, str) or name not in checked:
            known = ", ".join(sorted(checked)) or "none defined"
            raise ValueError(f"slurm.profile {name!r} is not defined (profiles: {known})")
        result = {key: (dict(value) if isinstance(value, dict) else value) for key, value in checked[name].items()}
    for key, value in _slurm_keys(table, "slurm").items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = {**result[key], **value}
        else:
            result[key] = value
    if name is not None:
        result["profile"] = name
    return result


def _slurm_keys(table: dict, where: str) -> dict:
    result: dict = {}
    for key, value in table.items():
        if key in ("account", "qos"):
            if not isinstance(value, str) or not value or any(c.isspace() for c in value):
                raise ValueError(f"{where}.{key} must be a nonempty name without spaces")
        elif key == "partition":
            names = value if isinstance(value, list) else [value]
            if not names or any(not isinstance(item, str) or not item or any(c.isspace() for c in item)
                                for item in names):
                raise ValueError(f"{where}.partition must be a name or a list of names, e.g. [\"normal\", \"long\"]")
        elif key == "constraint":
            if not isinstance(value, str) or not value or any(c.isspace() for c in value):
                raise ValueError(f"{where}.constraint must be a Slurm feature expression without spaces")
        elif key in ("max_concurrent", "max_array_size"):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{where}.{key} must be a positive integer")
        elif key == "max_retries":
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 3:
                raise ValueError(f"{where}.max_retries must be an integer from 0 to 3")
        elif key in ("extra_args", "setup"):
            if not isinstance(value, list) or any(not isinstance(item, str) or not item for item in value):
                raise ValueError(f"{where}.{key} must be a list of nonempty strings")
        elif key == "max_time":
            if not isinstance(value, str) or not _SLURM_TIME.fullmatch(value):
                raise ValueError(f"{where}.max_time must be a Slurm time such as 2-00:00:00")
        elif key == "requeue":
            if not isinstance(value, bool):
                raise ValueError(f"{where}.requeue must be true or false")
        elif key == "max_mem_gb":
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{where}.max_mem_gb must be a positive number")
        elif isinstance(value, dict) and re.fullmatch(r"[a-z][a-z0-9_]*", key):
            # Per-route (or "finish") overrides: [slurm.fmri] cpus / mem_gb / time.
            for name, item in value.items():
                if key == "eeg" and name == "subjects_per_task":
                    # EEG runs as array tasks of this many subjects each (scheduler.eeg_subjects_per_task).
                    if isinstance(item, bool) or not isinstance(item, int) or item < 1:
                        raise ValueError(f"{where}.eeg.subjects_per_task must be a positive integer")
                    continue
                if name not in SLURM_ROUTE_KEYS:
                    raise ValueError(f"{where}.{key} may set only cpus, mem_gb and time"
                                     + (" (and subjects_per_task)" if key == "eeg" else ""))
                if name == "time" and (not isinstance(item, str) or not _SLURM_TIME.fullmatch(item)):
                    raise ValueError(f"{where}.{key}.time must be a Slurm time such as 20:00:00")
                if name == "cpus" and (isinstance(item, bool) or not isinstance(item, int) or item < 1):
                    raise ValueError(f"{where}.{key}.cpus must be a positive integer")
                if name == "mem_gb" and (isinstance(item, bool) or not isinstance(item, (int, float)) or item <= 0):
                    raise ValueError(f"{where}.{key}.mem_gb must be a positive number")
        else:
            raise ValueError(f"unknown [slurm] key: {key}" if where == "slurm" else f"unknown key in {where}: {key}")
        result[key] = value
    return result
