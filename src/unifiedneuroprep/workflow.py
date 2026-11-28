"""Plan and execute independent local modality routes."""
from __future__ import annotations

from dataclasses import dataclass
import json
import os
from pathlib import Path
import subprocess

from .extensions import has_input, load_extensions
from .inventory import Session
from .project import Project
from .preflight import check_dwi, check_image

BACKENDS = {"smri", "fmri", "dwi", "eeg", "flair"}


@dataclass(frozen=True)
class Stage:
    modality: str
    sessions: int
    status: str
    reason: str
    command: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()


def _input_issues(project: Project, modality: str, rows: list[Session],
                  advisories: list[str] | None = None) -> list[str]:
    issues: list[str] = []
    checked_json: set[Path] = set()
    if modality in ("smri", "fmri", "dwi", "flair"):
        for row in rows:
            subject = project.bids / row.participant_id
            visit = subject / row.session_id
            folders = [project.bids, subject, visit, visit / "anat"]
            if modality in ("fmri", "dwi"):
                folders.append(visit / "fmap")
                folders.append(visit / ("func" if modality == "fmri" else "dwi"))
            if row.session_id:
                folders += [subject / "anat", subject / "fmap"]
            for folder in folders:
                for sidecar in folder.glob("*.json"):
                    if sidecar in checked_json:
                        continue
                    checked_json.add(sidecar)
                    try:
                        data = json.loads(sidecar.read_text(encoding="utf-8"))
                        if not isinstance(data, dict):
                            raise ValueError("expected a JSON object")
                    except (OSError, ValueError) as exc:
                        issues.append(f"{sidecar}: invalid BIDS JSON ({exc})")
    if modality in ("smri", "fmri", "dwi", "flair"):
        for row in rows:
            folder = project.bids / row.participant_id / row.session_id / "anat"
            for t1 in sorted([*folder.glob("*_T1w.nii"), *folder.glob("*_T1w.nii.gz")]):
                issues.extend(check_image(t1))
    if modality == "fmri":
        for row in rows:
            folder = project.bids / row.participant_id / row.session_id / "func"
            for bold in sorted([*folder.glob(f"*_task-{project.fmri_task}_*bold.nii"),
                                *folder.glob(f"*_task-{project.fmri_task}_*bold.nii.gz")]):
                issues.extend(check_image(bold, min_volumes=35))
    if modality == "dwi":
        for row in rows:
            folder = project.bids / row.participant_id / row.session_id / "dwi"
            images = sorted([*folder.glob("*_dwi.nii"), *folder.glob("*_dwi.nii.gz")])
            geometries = set()
            for image in images:
                issues.extend(check_dwi(image, bids=project.bids, advisories=advisories))
                try:
                    from .preflight import nifti_header
                    header = nifti_header(image)
                    geometries.add((header["shape"], header["voxel_size"]))
                except (OSError, EOFError, ValueError):
                    pass  # check_dwi already reports the broken header.
            if len(geometries) > 1 and advisories is not None:
                advisories.append(f"{folder}: DWI runs differ in matrix shape or voxel size")
    if modality == "flair":
        for row in rows:
            folder = project.bids / row.participant_id / row.session_id / "anat"
            for suffix in ("T1w", "FLAIR"):
                images = [*folder.glob(f"*_{suffix}.nii"), *folder.glob(f"*_{suffix}.nii.gz")]
                if len(images) != 1:
                    issues.append(f"{folder}: expected one {suffix} image, found {len(images)}")
                elif suffix == "FLAIR":
                    issues.extend(check_image(images[0]))
            if project.flair_atlas_dir:
                participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
                if not list(project.flair_atlas_dir.glob(f"{participant}_atlas-*_space-FLAIR_dseg.nii*")):
                    issues.append(f"{participant}: no native-FLAIR atlas in {project.flair_atlas_dir}")
    return issues


def make_plan(project: Project, rows: list[Session], repo: Path) -> list[Stage]:
    from .local import eeg_engine, requirements, resources, work_directory

    stages: list[Stage] = []
    extensions = load_extensions(repo)
    for modality in project.modalities:
        if modality not in BACKENDS:
            ext = extensions.get(modality)
            if ext is None:
                stages.append(Stage(modality, 0, "blocked", f"no extension manifest: extensions/{modality}.toml"))
                continue
            eligible = [row for row in rows if has_input(project.bids, row.participant_id, row.session_id, ext)]
            if not eligible:
                stages.append(Stage(modality, 0, "skip", "no matching BIDS files"))
                continue
            missing = [key for key in ext.required_tools if key not in project.tools or not project.tools[key].exists()]
            missing += [str(asset) for asset in ext.required_assets if not (repo / asset).exists()]
            if not ext.entry.is_file():
                missing.append(str(ext.entry))
            if missing:
                stages.append(Stage(modality, len(eligible), "blocked", "missing extension requirements: " + ", ".join(missing)))
                continue
            output = project.output / modality
            env = {"UNIFIEDNEUROPREP_BIDS": str(project.bids), "UNIFIEDNEUROPREP_OUTPUT": str(output),
                   "UNIFIEDNEUROPREP_STUDY": project.name}
            env.update({"UNIFIEDNEUROPREP_TOOL_" + key.upper(): str(value) for key, value in project.tools.items()})
            stages.append(Stage(modality, len(eligible), "ready", "",
                                ("bash", str(ext.entry), str(project.bids), str(output), project.name),
                                tuple(sorted(env.items()))))
            continue

        eligible = [row for row in rows if getattr(row, modality) and
                    (modality not in ("fmri", "dwi", "flair") or row.smri)]
        if modality == "fmri":
            eligible = [row for row in eligible if list((project.bids / row.participant_id / row.session_id / "func").glob(
                f"*_task-{project.fmri_task}_*bold.nii*"))]
        if not eligible:
            stages.append(Stage(modality, 0, "skip", "no eligible BIDS sessions"))
            continue
        missing, detail = requirements(project, modality)
        work, work_issue = work_directory(project, modality, eligible)
        if work_issue:
            missing.append(work_issue)
        elif modality in ("smri", "fmri") and project.work_dir is None and work != project.output / modality / "work":
            detail += f"; automatic short work directory: {work} (temporary storage)"
        advisories: list[str] = []
        missing.extend(_input_issues(project, modality, eligible, advisories))
        if missing:
            reason = "missing: " + ", ".join(missing)
            if advisories:
                reason += "; review: " + "; ".join(advisories)
            stages.append(Stage(modality, len(eligible), "blocked", reason))
            continue
        if advisories:
            detail += "; review: " + "; ".join(advisories)
        if modality != "eeg":
            stages.append(Stage(modality, len(eligible), "ready", detail, ("local container", modality)))
            continue
        entry = repo / "pipelines/eeg/generic/run_local.sh"
        if not entry.is_file():
            stages.append(Stage(modality, len(eligible), "blocked", f"backend missing: {entry}"))
            continue
        threads, memory_mb = resources(project)
        env = {"EEG_EVENT_COLUMN": project.eeg_event_column,
               "EEG_OPEN_LABELS": ",".join(project.eeg_open_labels),
               "EEG_CLOSED_LABELS": ",".join(project.eeg_closed_labels),
               "EEG_RUNTIME": eeg_engine(project) or "", "EEG_IMAGE": project.eeg_image,
               "EEG_PYTHON": project.eeg_python, "EEG_THREADS": str(threads),
               "EEG_MEMORY_MB": str(memory_mb), "RUN_DIR": str(project.output / "eeg"),
               "EEG_MONTAGE": project.eeg_montage, "EEG_ICA": str(project.eeg_ica).lower(),
               "EEG_SOURCE": str(project.eeg_source).lower(), "EEG_SOURCE_ATLAS": project.eeg_source_atlas}
        stages.append(Stage(modality, len(eligible), "ready", detail,
                            ("bash", str(entry), str(project.bids), str(project.output / "eeg"), project.name),
                            tuple(sorted(env.items()))))
    return stages


def submit(project: Project, stages: list[Stage], progress=None) -> None:
    failures: list[str] = []
    for stage in stages:
        if stage.status != "ready":
            continue
        if progress:
            progress("processing", stage.modality, "running")
        try:
            output = project.output / stage.modality
            output.mkdir(parents=True, exist_ok=True)
            if stage.modality in BACKENDS and stage.modality != "eeg":
                from .inventory import discover
                from .local import run_stage
                run_stage(project, stage.modality, discover(project.bids), output)
                if progress:
                    progress("processing", stage.modality, "complete")
                continue
            env = os.environ.copy()
            env.update(stage.env)
            if stage.modality == "eeg":
                from .local import requirements, resources
                missing, _ = requirements(project, "eeg")
                if missing:
                    raise ValueError("local requirements missing: " + ", ".join(missing))
                threads, memory_mb = resources(project)
                env.update({"EEG_THREADS": str(threads), "EEG_MEMORY_MB": str(memory_mb)})
            subprocess.run(stage.command, env=env, check=True)
            if progress:
                progress("processing", stage.modality, "complete")
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            failures.append(f"{stage.modality}: {exc}")
            if progress:
                progress("processing", stage.modality, "failed", str(exc))
    if failures:
        raise ValueError("failed stages: " + "; ".join(failures))
