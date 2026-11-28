"""Portable processing provenance, without private input paths or credentials."""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from importlib import metadata
import json
from pathlib import Path
import platform
import shutil
import subprocess

from . import __version__
from .project import Project


def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def _atlas_files(path: Path | None, space: str) -> dict:
    if path is None:
        return {"space": space, "atlases": []}
    files = sorted(file for file in path.glob("*.nii*") if file.is_file())
    return {"space": space, "atlases": [
        {"file": file.name, "sha256": _digest(file)} for file in files[:64]],
        "truncated": len(files) > 64}


def _descriptions(project: Project) -> dict[str, list[dict]]:
    result = {}
    for modality in project.modalities:
        root = project.output / modality / "derivatives"
        candidates = [root / "dataset_description.json", *root.glob("*/dataset_description.json")]
        descriptions = []
        for path in candidates:
            if not path.is_file():
                continue
            relative = str(path.relative_to(project.output))
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                generated = data.get("GeneratedBy") if isinstance(data, dict) else None
                valid = isinstance(generated, list) and bool(generated) and all(
                    isinstance(item, dict) and isinstance(item.get("Name"), str) and item["Name"]
                    for item in generated)
                descriptions.append({"file": relative, "generated_by_valid": valid,
                                     "generated_by": generated if valid else None})
            except (OSError, ValueError) as exc:
                descriptions.append({"file": relative, "generated_by_valid": False,
                                     "error": str(exc)})
        result[modality] = descriptions
    return result


def _runtime_versions() -> dict[str, str]:
    versions = {}
    for name in ("docker", "apptainer"):
        executable = shutil.which(name)
        if executable:
            try:
                result = subprocess.run([executable, "--version"], capture_output=True,
                                        text=True, timeout=5, check=False)
                versions[name] = (result.stdout or result.stderr).strip()[:300]
            except (OSError, subprocess.TimeoutExpired):
                versions[name] = "unavailable"
    return versions


def _image_reference(ref: str) -> dict:
    local_file = ref.endswith((".sif", ".simg")) and Path(ref).expanduser().is_file()
    visible = Path(ref).name if local_file or Path(ref).is_absolute() else ref
    return {"reference": visible,
            "immutable_digest": ref.split("@sha256:", 1)[1] if "@sha256:" in ref else None,
            "reference_kind": "local image file" if local_file else "container reference"}


def write_provenance(project: Project) -> Path:
    libraries = {}
    for name in ("mne", "nilearn", "nibabel"):
        try:
            libraries[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            pass
    images = {name: _image_reference(ref) for name, ref in project.images.items()}
    result = {
        "schema_version": 1,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pipeline": {"name": "UnifiedNeuroPrep", "version": __version__},
        "software": {"python": platform.python_version(), "libraries": libraries,
                     "container_runtime_setting": project.container_runtime,
                     "runtime_versions": _runtime_versions(),
                     "container_images": images, "eeg_image": _image_reference(project.eeg_image),
                     "configured_tools": {name: path.name for name, path in project.tools.items()}},
        "settings": {"modalities": list(project.modalities), "fmri_task": project.fmri_task,
                     "max_threads": project.max_threads, "memory_gb": project.memory_gb,
                     "fmri_atlas_space": project.fmri_atlas_space,
                     "dwi_output_resolution_mm": project.dwi_output_resolution,
                     "dwi_connectomes": list(project.dwi_connectomes),
                     "dwi_recon_spec": Path(project.recon_spec).name if project.recon_spec else None,
                     "dwi_recon_spec_sha256": _digest(Path(project.recon_spec))
                     if project.recon_spec and Path(project.recon_spec).is_file() else None,
                     "eeg_ica": project.eeg_ica, "eeg_source": project.eeg_source,
                     "eeg_runtime": project.eeg_runtime,
                     "eeg_python": Path(project.eeg_python).name,
                     "eeg_event_column": project.eeg_event_column,
                     "eeg_open_labels": list(project.eeg_open_labels),
                     "eeg_closed_labels": list(project.eeg_closed_labels),
                     "eeg_montage": project.eeg_montage,
                     "eeg_source_atlas": project.eeg_source_atlas,
                     "flair_regional": project.flair_regional,
                     "phenotype_columns": project.phenotype_columns},
        "atlas_definitions": {
            "fmri": _atlas_files(project.fmri_atlas_dir, project.fmri_atlas_space),
            "dwi": _atlas_files(project.dwi_atlas_dir, "MNI152NLin2009cAsym; registered to diffusion grid"),
            "flair": _atlas_files(project.flair_atlas_dir, "native FLAIR")},
        "derivative_descriptions": _descriptions(project),
        "note": "GeneratedBy is audited for available native derivative dataset descriptions. "
                "A missing description is reported here; this file does not assert BIDS compliance. "
                "Mutable image tags do not identify an immutable build; use digest-pinned images when available.",
    }
    path = project.output / "provenance.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".json.part")
    temporary.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)
    return path
