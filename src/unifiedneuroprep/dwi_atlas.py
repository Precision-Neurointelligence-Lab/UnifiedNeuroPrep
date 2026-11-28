"""Resolve session atlases or register template atlases onto the QSIPrep DWI grid."""
from __future__ import annotations

import json
from pathlib import Path

from .fmri_fc import atlas_files
from .inventory import Session
from .local import _container_command, _run, resources, runtime
from .project import Project
from .images import image_identity


def _one(files: list[Path], description: str) -> Path:
    if len(files) != 1:
        raise ValueError(f"expected one {description}, found {len(files)}: " + ", ".join(map(str, files)))
    return files[0]


def _session_file(path: Path, row: Session) -> bool:
    subject = row.participant_id
    session = row.session_id
    return ((subject in path.parts or path.name.startswith(subject + "_")) and
            (not session or session in path.parts or f"_{session}_" in path.name) and
            (bool(session) or not any(part.startswith("ses-") for part in path.parts)))


def session_atlases(project: Project, row: Session, output: Path) -> list[tuple[str, Path]]:
    """Use explicit DWI atlases first; otherwise register MNI2009c atlases once."""
    assert project.dwi_atlas_dir is not None
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    explicit = []
    for path in sorted(project.dwi_atlas_dir.rglob(f"{participant}_atlas-*_dseg.nii*")):
        name = path.name[len(participant) + len("_atlas-"):].split("_dseg.nii", 1)[0]
        if name and name[0].isalpha() and all(c.isalnum() or c in "_-" for c in name):
            explicit.append((name, path))
    if explicit:
        names = [name for name, _ in explicit]
        if len(names) != len(set(names)):
            raise ValueError(f"duplicate DWI atlas names for {participant}")
        return explicit
    templates = atlas_files(project.dwi_atlas_dir, "MNI152NLin2009cAsym")
    repo = Path(__file__).resolve().parents[2]
    bundled_intermediates = repo / "pipelines/fmri/templates/Parcellation/MNI152NLin2009cAsym"
    originals = (atlas_files(repo / "assets/Parcellation", "MNI152NLin6Asym")
                 if project.dwi_atlas_dir.resolve() == bundled_intermediates else {})
    if originals and set(templates) != set(originals):
        raise ValueError("bundled DWI intermediates do not match the original NLin6 atlas set")
    derivatives = output / "derivatives"
    reference = _one(sorted(path for path in derivatives.rglob("*_dwiref.nii.gz")
                            if _session_file(path, row) and "dwi" in path.parts),
                     f"QSIPrep DWI reference for {participant}")
    mask = _one(sorted(path for path in derivatives.rglob("*_desc-brain_mask.nii.gz")
                       if _session_file(path, row) and "dwi" in path.parts),
                f"QSIPrep DWI mask for {participant}")
    transforms = sorted(path for path in derivatives.rglob("*_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5")
                        if row.participant_id in path.parts or path.name.startswith(row.participant_id + "_"))
    # One anatomical space per session (QSIPrep sessionwise) gives one transform per session;
    # a single-session or merged anatomy has one subject-level transform.
    per_session = [path for path in transforms if row.session_id and
                   (row.session_id in path.parts or f"_{row.session_id}_" in path.name)]
    subject_level = [path for path in transforms if not any(
        part.startswith("ses-") for part in path.relative_to(derivatives).parts[:-1]) and "_ses-" not in path.name]
    transform = _one(per_session or subject_level, f"QSIPrep MNI2009c-to-ACPC transform for {participant}")
    script = repo / "pipelines/dwi/generic/register_atlas.py"
    image = project.images.get("qsirecon")
    engine = runtime(project, image)
    if not image or not engine:
        raise ValueError("QSIRecon image and Docker or Apptainer are required for atlas registration")
    threads, memory_mb = resources(project)
    destination = output / "registered_atlases"
    destination.mkdir(parents=True, exist_ok=True)
    result = []
    for name, source in templates.items():
        atlas = destination / f"{participant}_atlas-{name}_dseg.nii.gz"
        label_file = atlas.with_suffix(".labels.json")
        record = output / "qc" / f"{participant}_atlas-{name}_registration.json"
        original = originals.get(name)
        inputs = [source, reference, mask, transform, script] + ([original] if original else [])
        fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                       for path in inputs]
        fingerprint.append(["image", image_identity(image)])
        if record.is_file() and atlas.is_file() and label_file.is_file():
            previous = json.loads(record.read_text(encoding="utf-8"))
            if previous.get("status") == "complete" and previous.get("inputs") == fingerprint:
                result.append((name, atlas))
                continue
        args = [str(script), "--atlas", str(source), "--reference", str(reference),
                "--mask", str(mask), "--transform", str(transform), "--out", str(atlas)]
        if original:
            args.extend(["--source-labels", str(original)])
        mounts = tuple(path for path in inputs if project.output not in path.resolve().parents)
        command = _container_command(engine, image, project.bids, project.output, None, args,
                                     entry="python", threads=threads, memory_mb=memory_mb,
                                     extra_mounts=mounts)
        record.parent.mkdir(parents=True, exist_ok=True)
        detail = {"modality": "dwi_atlas_registration", "participant": participant,
                  "atlas": name, "inputs": fingerprint}
        _run(command, output / "logs" / f"{participant}_atlas-{name}_registration.log", record, detail)
        if not atlas.is_file() or not label_file.is_file():
            detail["status"] = "failed"
            detail["error"] = "registered atlas or expected label list missing"
            record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
            raise ValueError(detail["error"])
        result.append((name, atlas))
    return result
