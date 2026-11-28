"""Plan and execute independent local modality routes."""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import os
from pathlib import Path
import re
import subprocess

from .extensions import has_input, load_extensions
from .inventory import Session
from .leftout import plan_left_out, write_left_out, write_preflight
from .project import Project
from .preflight import (STOP_CODES, DUPLICATE_RUN_FIX, Finding, bids_owner, anatomy_findings, bold_findings,
                        dwi_findings, fieldmap_findings, image_findings, nifti_header)

BACKENDS = {"smri", "fmri", "dwi", "eeg", "flair"}


@dataclass(frozen=True)
class Stage:
    modality: str
    sessions: int
    status: str
    reason: str
    command: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()
    # (participant_id, session_id, category, reason) of visits the plan leaves out (left_out.tsv)
    left_out: tuple[tuple[str, str, str, str], ...] = ()


def _tag(subject: str, session: str) -> str:
    return f"{subject}_{session}" if session else subject


def _left_out_items(left_out: dict) -> tuple[tuple[str, str, str, str], ...]:
    return tuple((subject, session, category, reason) for (subject, session), (category, reason) in left_out.items())


# Sidecars a route reads; an invalid one is an ERROR, any other invalid JSON a WARN (source pre-flights).
_USED_JSON = {
    "smri": ("_T1w.json",),
    "fmri": ("_T1w.json", "_bold.json", "_sbref.json", "_epi.json", "_phasediff.json", "_phase1.json",
             "_phase2.json", "_magnitude.json", "_magnitude1.json", "_magnitude2.json", "_fieldmap.json"),
    "dwi": ("_dwi.json", "_T1w.json", "_sbref.json", "_epi.json", "_phasediff.json", "_phase1.json",
            "_phase2.json", "_magnitude.json", "_magnitude1.json", "_magnitude2.json", "_fieldmap.json"),
    "flair": ("_T1w.json", "_FLAIR.json"),
}


def _ignored_by_fmriprep(project: Project) -> set[str]:
    from .fmriprep_patches import DEFAULT_FMRIPREP_ARGS
    args = list(project.fmriprep_args if project.fmriprep_args is not None else DEFAULT_FMRIPREP_ARGS)
    ignored: set[str] = set()
    if "--ignore" in args:
        for item in args[args.index("--ignore") + 1:]:
            if item.startswith("-"):
                break
            ignored.add(item)
    return ignored


def _images(folder: Path, suffix: str) -> list[Path]:
    return sorted([*folder.glob(f"*_{suffix}.nii"), *folder.glob(f"*_{suffix}.nii.gz")])


def preflight_findings(project: Project, modality: str, rows: list[Session],
                       all_rows: list[Session] | None = None, sdc_sources: dict | None = None) -> list[Finding]:
    """Coded pre-flight findings of the visits a route would process (ports of the source pre-flights).

    all_rows (default rows) is the whole inventory, scanned for BOLD of other tasks. sdc_sources (optional) is filled
    with the SDC source of every BOLD / DWI run for the per-site SDC plan (sdc_plan.py).
    """
    findings: list[Finding] = []
    checked_json: set[Path] = set()
    subject_index: dict = {}  # B0FieldIdentifier records per subject, built once (fmap_cross_session)
    used = _USED_JSON.get(modality, ())
    if modality in ("fmri", "dwi") and not (project.bids / "dataset_description.json").is_file():
        findings.append(Finding("ERROR", "no_dataset_description", str(project.bids),
                                "fMRIPrep and QSIPrep need dataset_description.json"))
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
                if sidecar in checked_json or sidecar.name.startswith("."):
                    continue
                checked_json.add(sidecar)
                try:
                    data = json.loads(sidecar.read_text(encoding="utf-8"))
                    if not isinstance(data, dict):
                        raise ValueError("expected a JSON object")
                except (OSError, ValueError) as exc:
                    owner = bids_owner(sidecar, project.bids)
                    findings.append(Finding("ERROR" if ("_" + sidecar.name).endswith(used) else "WARN",
                                            "json_invalid", str(sidecar), f"invalid BIDS JSON ({exc})", *owner))
        for t1 in _images(visit / "anat", "T1w"):
            findings.extend(image_findings(t1, project.bids))
        ignored = _ignored_by_fmriprep(project) if modality == "fmri" else {"t2w", "flair"}
        findings.extend(anatomy_findings(visit, project.bids, uses_t2w="t2w" not in ignored,
                                         uses_flair="flair" not in ignored))
        if modality == "fmri":
            bolds = sorted([*(visit / "func").glob(f"*_task-{project.fmri_task}_*bold.nii"),
                            *(visit / "func").glob(f"*_task-{project.fmri_task}_*bold.nii.gz")])
            findings.extend(bold_findings(bolds, project.bids))
            # copies of a scan (within the visit, across visits and subjects): the dataset-wide check of make_plan
            findings.extend(fieldmap_findings(visit, project.bids, bolds, "func", subject_index, sdc_sources))
        if modality == "dwi":
            images = _images(visit / "dwi", "dwi")
            geometries = set()
            for image in images:
                findings.extend(dwi_findings(image, project.bids))
                try:
                    header = nifti_header(image)
                    geometries.add((header["shape"], header["voxel_size"]))
                except (OSError, EOFError, ValueError):
                    pass  # check_dwi already reports the broken header.
            if len(geometries) > 1:
                findings.append(Finding("WARN", "dwi_shapes_differ", str(visit / "dwi"),
                                        "DWI runs differ in matrix shape or voxel size", row.participant_id,
                                        row.session_id))
            if len(images) > 1:  # copies of a run: the dataset-wide check of make_plan (QSIPrep would concatenate)
                findings.append(Finding("INFO", "multiple_dwi", str(visit / "dwi"),
                                        f"{len(images)} DWI runs; QSIPrep concatenates them", row.participant_id,
                                        row.session_id))
            findings.extend(fieldmap_findings(visit, project.bids, images, "dwi", sources=sdc_sources))
            from .dwi_recon import b_scheme, raw_bvals, read_bvals
            try:
                if images and b_scheme(read_bvals(raw_bvals(project.bids, row))) == "unshelled":
                    findings.append(Finding("WARN", "unshelled_dwi", str(visit / "dwi"),
                                            "b-values without shells; SHORELine head motion correction and DSI "
                                            "Studio GQI only (no MRtrix)", row.participant_id, row.session_id))
            except (OSError, ValueError):
                pass  # dwi_findings reports unreadable gradients.
        if modality == "flair":
            from .flair_inputs import choose as choose_flair_input, resolution_advisories
            folder = visit / "anat"
            chosen = {}
            for suffix in ("T1w", "FLAIR"):
                image, rule = choose_flair_input(folder, suffix)
                chosen[suffix] = image
                if image is None:
                    findings.append(Finding("ERROR", "image_count", str(folder), rule,
                                            row.participant_id, row.session_id))
                    continue
                if rule != "single":
                    findings.append(Finding("WARN", "input_choice", str(folder), f"{rule}; using {image.name}",
                                            row.participant_id, row.session_id))
                if suffix == "FLAIR":
                    findings.extend(image_findings(image, project.bids))
            findings.extend(Finding("WARN", "low_resolution", str(folder), note, row.participant_id, row.session_id)
                            for note in resolution_advisories(chosen["T1w"], chosen["FLAIR"]))
            if project.flair_atlas_dir:
                participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
                if not list(project.flair_atlas_dir.glob(f"{participant}_atlas-*_space-FLAIR_dseg.nii*")):
                    findings.append(Finding("ERROR", "no_flair_atlas", str(project.flair_atlas_dir),
                                            f"no native-FLAIR atlas for {participant}", row.participant_id,
                                            row.session_id))
    if modality == "dwi" and project.dwi_syn_sdc_sessions:
        from .dwi_recon import syn_sdc_findings  # [dwi].syn_sdc_sessions: field-map conflicts, partly listed subjects
        findings.extend(syn_sdc_findings(project, rows))
    if modality == "fmri":
        # BOLD of other tasks is never processed by this route, so its problems cannot hold a visit back.
        others: dict[str, int] = {}
        for row in rows if all_rows is None else all_rows:
            for bold in (project.bids / row.participant_id / row.session_id / "func").glob("*_bold.nii*"):
                task = re.search(r"_task-([A-Za-z0-9]+)", bold.name)
                if task and task.group(1) != project.fmri_task:
                    others[task.group(1)] = others.get(task.group(1), 0) + 1
        findings.extend(Finding("WARN", "task_bold", f"task-{task}",
                                f"{count} run(s); not processed by this route ([fmri].task = {project.fmri_task})")
                        for task, count in sorted(others.items()))
    accepted = set(project.accept_preflight)
    return [replace(item, level="WARN", detail=item.detail + "; accepted by [execution].accept_preflight")
            if item.level == "ERROR" and item.code in accepted else item for item in findings]


def eeg_env(project: Project, threads: int, memory_mb: int | None) -> dict[str, str]:
    """Environment of pipelines/eeg/generic/run_local.sh (the [eeg] settings, runtime, threads and memory)."""
    from .local import eeg_engine
    return {"EEG_EVENT_COLUMN": project.eeg_event_column,
            "EEG_OPEN_LABELS": ",".join(project.eeg_open_labels),
            "EEG_CLOSED_LABELS": ",".join(project.eeg_closed_labels),
            "EEG_RUNTIME": eeg_engine(project) or "", "EEG_IMAGE": project.eeg_image,
            "EEG_PYTHON": project.eeg_python, "EEG_THREADS": str(threads),
            "EEG_MEMORY_MB": str(memory_mb), "RUN_DIR": str(project.output / "eeg"),
            "EEG_MONTAGE": project.eeg_montage, "EEG_ICA": str(project.eeg_ica).lower(),
            "EEG_SOURCE": str(project.eeg_source).lower(), "EEG_SOURCE_ATLAS": project.eeg_source_atlas,
            "EEG_LINE_FREQ": "" if project.eeg_line_freq is None else f"{project.eeg_line_freq:g}",
            "EEG_REFERENCE": project.eeg_reference}


def make_plan(project: Project, rows: list[Session], repo: Path, *, write_tables: bool = True) -> list[Stage]:
    """Stages per route. write_tables=False computes the same plan without refreshing preflight.tsv and
    left_out.tsv (read-only callers such as the MCP server)."""
    from .local import requirements, resources, work_directory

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
            if write_tables:
                write_left_out(project, modality, rows)
            stages.append(Stage(modality, 0, "skip", "no eligible BIDS sessions"))
            continue
        missing, detail = requirements(project, modality)
        sdc_sources: dict = {}  # SDC source per run -> the per-site SDC plan, decided before any processing
        findings = preflight_findings(project, modality, eligible, rows, sdc_sources) if modality != "eeg" else []
        # Duplicate scans over every visit of the dataset (duplicates.py): copies the rules settle are left out
        # automatically, an owner question stops the route (STOP_CODES).
        from .duplicates import CODES as DUPLICATE_CODES, route_check, summary as duplicate_summary
        copies = route_check(project, modality, rows, repo, write=write_tables)
        findings = findings + copies.findings
        if modality in ("fmri", "dwi"):
            # copies left out (single runs, or whole visits) are no SDC source of the per-site plan
            from .sdc_plan import route_findings
            copy_names = {Path(item["file"]).name for item in copies.rows if item.get("action") == "exclude"}
            findings += route_findings(project, modality,
                                       [row for row in eligible
                                        if (row.participant_id, row.session_id) not in copies.visits_out],
                                       sdc_sources, leave_out=[run for run in sdc_sources if Path(run).name in copy_names],
                                       write=write_tables)
        if write_tables:
            write_preflight(project.output / modality / "preflight.tsv", findings)
        left_out = plan_left_out(project, modality, eligible, findings, copies.visits_out)
        eligible = [row for row in eligible if (row.participant_id, row.session_id) not in left_out]
        if write_tables:
            write_left_out(project, modality, rows)
        missing.extend(item.message() for item in findings if item.level == "ERROR" and not item.subject)
        # Duplicate scans a rule cannot settle (whose scan is it? a copy no filter can leave out): no visit is left
        # out, a person decides first. Visits a researcher excluded do not stop the route; accept_preflight = [code]
        # processes the copies anyway.
        stop = [item for item in findings if item.level == "ERROR" and item.code in STOP_CODES and
                left_out.get((item.subject, item.session), ("",))[0] != "excluded"]
        if stop:
            names = ", ".join(Path(item.path).name for item in stop[:3]) + (", ..." if len(stop) > 3 else "")
            codes = ", ".join(sorted({item.code for item in stop}))
            missing.append(f"duplicate scans: {len(stop)} file(s) need a person's decision ({codes}: {names}; see "
                           f"{project.output / modality / 'duplicates.tsv'}); the route stops until then: "
                           f"{DUPLICATE_RUN_FIX}")
        if not eligible:
            errors = [item.message() for item in findings if item.level == "ERROR" and item.subject]
            reasons = errors[:5] or [reason for _, reason in list(left_out.values())[:5]]
            missing.append(f"every visit is left out (see {project.output / modality / 'left_out.tsv'})" +
                           (": " + "; ".join(reasons) if reasons else ""))
        elif left_out:
            detail += (f"; {len(left_out)} visit(s) left out, the others run (see "
                       f"{project.output / modality / 'left_out.tsv'})")
        work, work_issue = work_directory(project, modality, eligible)
        if work_issue:
            missing.append(work_issue)
        elif modality in ("smri", "fmri") and project.work_dir is None and work != project.output / modality / "work":
            detail += f"; automatic short work directory: {work} (temporary storage)"
        warnings = [item.message() for item in findings if item.level == "WARN" and item.code not in DUPLICATE_CODES]
        if copies.rows:
            warnings.insert(0, duplicate_summary(project, modality, copies.rows))
        advisories = warnings[:5] + ([f"{len(warnings) - 5} more warning(s) in "
                                      f"{project.output / modality / 'preflight.tsv'}"] if len(warnings) > 5 else [])
        if modality == "eeg":
            from .eeg_preflight import check_eeg
            missing.extend(check_eeg(project, repo, advisories))
        if modality in ("smri", "fmri"):
            # One fMRIPrep run per visit (BIDS filter per session), so each visit keeps its own anatomy.
            detail += f"; one fMRIPrep run per visit ({len(eligible)} visit(s))"
        if missing:
            reason = "missing: " + ", ".join(missing)
            if advisories:
                reason += "; review: " + "; ".join(advisories)
            stages.append(Stage(modality, len(eligible), "blocked", reason, left_out=_left_out_items(left_out)))
            continue
        if advisories:
            detail += "; review: " + "; ".join(advisories)
        if modality != "eeg":
            stages.append(Stage(modality, len(eligible), "ready", detail, ("local container", modality),
                                left_out=_left_out_items(left_out)))
            continue
        entry = repo / "pipelines/eeg/generic/run_local.sh"
        if not entry.is_file():
            stages.append(Stage(modality, len(eligible), "blocked", f"backend missing: {entry}"))
            continue
        threads, memory_mb = resources(project)
        env = eeg_env(project, threads, memory_mb)
        stages.append(Stage(modality, len(eligible), "ready", detail,
                            ("bash", str(entry), str(project.bids), str(project.output / "eeg"), project.name),
                            tuple(sorted(env.items())), left_out=_left_out_items(left_out)))
    return stages


def _log_start(project: Project, stage: Stage) -> None:
    from .processing_log import MAIN_STEP, log_step
    unit = "subjects' visits" if stage.modality == "dwi" else "visits"
    log_step(project, stage.modality, MAIN_STEP.get(stage.modality, "extension"), "started",
             [f"{stage.sessions} {unit}" + (f"; {len(stage.left_out)} left out by the plan "
                                                             f"({project.output / stage.modality / 'left_out.tsv'})"
                                                             if stage.left_out else ""),
              f"tool logs: {project.output / stage.modality / 'logs'}"])


def _log_end(project: Project, stage: Stage, exc: Exception | None) -> None:
    from .processing_log import MAIN_STEP, log_route_counts, log_step
    step = MAIN_STEP.get(stage.modality, "extension")
    written = log_route_counts(project, stage.modality) if stage.modality in BACKENDS else 0
    if exc is None:
        if not written:
            log_step(project, stage.modality, step, "done", [f"results: {project.output / stage.modality}"])
        return
    failures = list(getattr(exc, "failures", None) or [])
    logs = f"tool logs: {project.output / stage.modality / 'logs'}; run records: {project.output / stage.modality / 'qc'}"
    if failures:
        log_step(project, stage.modality, step, "warning",
                 [f"{len(failures)} of {stage.sessions} visits failed; the other visits finished", *failures, logs])
    else:
        log_step(project, stage.modality, step, "stopped", [f"the route stopped: {exc}", logs])


def submit(project: Project, stages: list[Stage], progress=None) -> None:
    failures: list[str] = []
    for stage in stages:
        if stage.status != "ready":
            continue
        if progress:
            progress("processing", stage.modality, "running")
        _log_start(project, stage)
        try:
            output = project.output / stage.modality
            output.mkdir(parents=True, exist_ok=True)
            if stage.modality in BACKENDS and stage.modality != "eeg":
                from .inventory import discover
                from .local import run_stage
                left = {(subject, session) for subject, session, *_ in stage.left_out}
                rows = [row for row in discover(project.bids) if (row.participant_id, row.session_id) not in left]
                run_stage(project, stage.modality, rows, output)
                _log_end(project, stage, None)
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
            _log_end(project, stage, None)
            if progress:
                progress("processing", stage.modality, "complete")
        except (OSError, ValueError, RuntimeError, subprocess.CalledProcessError) as exc:
            _log_end(project, stage, exc)
            failures.append(f"{stage.modality}: {exc}")
            if progress:
                progress("processing", stage.modality, "failed", str(exc))
        if stage.modality in BACKENDS:
            try:
                write_left_out(project, stage.modality)  # after the run: failures become not_processed rows
            except (OSError, ValueError) as exc:
                failures.append(f"{stage.modality}: left-out table not written ({exc})")
    if failures:
        raise ValueError("failed stages: " + "; ".join(failures))
