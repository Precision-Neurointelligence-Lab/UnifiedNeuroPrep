"""Visits a route did not process, each with its reason: <output>/<modality>/left_out.tsv.

Every raw visit with data for a route is either processed or listed here, never dropped silently:
  no_t1w_session   the visit has the route's data but no T1w (the MRI routes need one per visit)   SKIPPED
  no_task_bold     fMRI: the visit's BOLD runs are all of other tasks than [fmri].task             SKIPPED
  preflight_error  an ERROR of the latest pre-flight (codes listed; preflight.tsv has the details)  ERROR
                   (the duplicate-scan codes in STOP_CODES stop the whole route instead: the visit is listed, no
                   other visit runs until a person decides)
  excluded         a researcher's QC decision "exclude" (./run.sh review), with its note           EXCLUDED
  duplicate_run    every file of the visit the route reads is a copy of another visit's scan (the  EXCLUDED
                   duplicate check of the plan, <output>/<route>/duplicates.tsv); runs that are copies inside a
                   processed visit are listed there only
  not_processed    no complete run record: the last failure and its record, or "not run yet"      FAIL / NOT_RUN
A researcher's note on a listed visit replaces the automatic reason, which is kept in automatic_reason. Only the
latest pre-flight (rewritten by every plan and run) is read, so a fixed input never keeps an old error.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .inventory import Session, discover
from .locks import temporary_path
from .preflight import STOP_CODES, Finding
from .project import Project
from .reviews import read_reviews

FIELDS = ("participant_id", "session_id", "modality", "category", "status", "reason", "evidence",
          "automatic_reason")
PREFLIGHT_FIELDS = ("level", "code", "participant_id", "session_id", "path", "detail")
MRI_ROUTES = ("smri", "fmri", "dwi", "flair")


def _tag(subject: str, session: str) -> str:
    return f"{subject}_{session}" if session else subject


def _write_tsv(path: Path, fields: tuple[str, ...], rows: list[dict]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = temporary_path(path)  # one name per writer: two runs at once never share it
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, delimiter="\t", lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    temporary.replace(path)
    return path


def write_preflight(path: Path, findings: list[Finding]) -> Path:
    """The latest pre-flight of a route (replaced by every plan)."""
    return _write_tsv(path, PREFLIGHT_FIELDS, [
        {"level": item.level, "code": item.code, "participant_id": item.subject, "session_id": item.session,
         "path": item.path, "detail": item.detail} for item in findings])


def read_preflight(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


def visit_errors(findings: list[dict], subject: str, session: str) -> list[str]:
    """ERROR codes that concern one visit: its own, its subject's and dataset-level ones."""
    codes = [row["code"] for row in findings if row.get("level") == "ERROR" and
             (not row.get("participant_id") or (row["participant_id"] == subject and
                                                 (not row.get("session_id") or row["session_id"] == session)))]
    return list(dict.fromkeys(codes))


def has_route_data(project: Project, modality: str, row: Session) -> bool:
    """The visit has the route's own data (a T1w is not required here)."""
    visit = project.bids / row.participant_id / row.session_id
    if modality == "fmri":
        return any(path.name.endswith((".nii", ".nii.gz")) for path in (visit / "func").glob("*_bold.nii*"))
    if modality == "flair":
        return any(path.name.endswith((".nii", ".nii.gz")) for path in (visit / "anat").glob("*_FLAIR.nii*"))
    return bool(getattr(row, modality, False))


def _decisions(project: Project, modality: str) -> dict[str, dict]:
    """Latest researcher decision per target label for one route."""
    latest: dict[str, dict] = {}
    for event in read_reviews(project):
        if event.get("kind") == "human_decision" and event.get("modality") in (modality, "multiple"):
            latest[str(event.get("target", ""))] = event
    return latest


def _decision(decisions: dict[str, dict], subject: str, session: str) -> dict | None:
    return decisions.get(_tag(subject, session)) or decisions.get(subject)


def review_exclusions(project: Project, modality: str, rows: list[Session]) -> dict[tuple[str, str], str]:
    """Visits a researcher decided to exclude, with the note."""
    decisions = _decisions(project, modality)
    result = {}
    for row in rows:
        event = _decision(decisions, row.participant_id, row.session_id)
        if event and event.get("decision") == "exclude":
            result[(row.participant_id, row.session_id)] = event.get("note") or "excluded by a researcher's QC decision"
    return result


def plan_left_out(project: Project, modality: str, rows: list[Session], findings: list[Finding],
                  duplicates: dict[tuple[str, str], str] | None = None) -> dict[tuple[str, str], tuple[str, str]]:
    """Visits the plan leaves out before processing: researcher exclusions, whole-visit copies of the duplicate check
    (duplicates: visit -> reason) and pre-flight ERRORs.

    ERRORs in STOP_CODES leave no visit out: they stop the whole route until a person decides."""
    table = [{"level": item.level, "code": item.code, "participant_id": item.subject, "session_id": item.session}
             for item in findings if item.code not in STOP_CODES]
    result: dict[tuple[str, str], tuple[str, str]] = {
        key: ("excluded", note) for key, note in review_exclusions(project, modality, rows).items()}
    wanted = {(row.participant_id, row.session_id) for row in rows}
    for key, reason in (duplicates or {}).items():
        if key in wanted:
            result.setdefault(key, ("duplicate_run", reason))
    for row in rows:
        key = (row.participant_id, row.session_id)
        codes = visit_errors(table, *key)
        if codes and key not in result:
            result[key] = ("preflight_error", "pre-flight ERROR: " + ", ".join(codes))
    if modality == "dwi":
        # QSIPrep processes all visits of a subject in one run, so one left-out visit leaves out the subject.
        for row in rows:
            key = (row.participant_id, row.session_id)
            other = next((reason for (subject, _), (_, reason) in result.items()
                          if subject == row.participant_id), None)
            if other and key not in result:
                result[key] = ("preflight_error", f"another visit of this subject is left out ({other}); QSIPrep "
                               "processes a subject's visits together")
    return result


def _record_failure(record: Path) -> str:
    data = json.loads(record.read_text(encoding="utf-8"))
    parts = [f"status {data.get('status', 'unknown')}"]
    if data.get("exit_code") is not None:
        parts.append(f"exit code {data['exit_code']}")
    for key in ("missing_products", "crash_files"):
        if data.get(key):
            parts.append(f"{key.replace('_', ' ')}: " + ", ".join(str(item) for item in data[key][:3]))
    if data.get("qc_error"):
        parts.append(str(data["qc_error"]))
    if data.get("log"):
        parts.append(f"log {data['log']}")
    return "; ".join(parts)


def _processing_state(project: Project, modality: str, subject: str, session: str) -> tuple[bool, str, str]:
    """(complete, failure, evidence) of one visit from the route's own run records."""
    root = project.output / modality
    if modality == "eeg":
        index = root / "index.csv"
        if not index.is_file():
            return False, "", ""
        with index.open(newline="", encoding="utf-8") as stream:
            rows = [row for row in csv.DictReader(stream)
                    if row.get("subject") == subject and (row.get("session") or "") == session]
        if any(row.get("status") == "success" for row in rows):
            return True, "", str(index)
        errors = [row.get("error") or row.get("status", "") for row in rows]
        return False, "; ".join(error for error in errors if error)[:500], str(index) if rows else ""
    tag = subject if modality == "dwi" else _tag(subject, session)
    record = root / "qc" / f"{tag}_{modality}.json"
    if not record.is_file():
        return False, "", ""
    try:
        if json.loads(record.read_text(encoding="utf-8")).get("status") != "complete":
            return False, _record_failure(record), str(record)
        for step in sorted(root.glob(f"qc/{tag}_{modality}_*.json")):
            if json.loads(step.read_text(encoding="utf-8")).get("status") == "failed":
                return False, f"{step.stem.removeprefix(tag + '_')}: " + _record_failure(step), str(step)
        if modality == "dwi":
            # QSIPrep runs per subject, but QSIRecon, the five-tissue check and the matrices run per visit and
            # keep visit records (qc/<sub>_<ses>_*.json); a visit is complete only when none of them failed.
            visit = _tag(subject, session)
            steps = sorted(path for path in root.glob(f"qc/{visit}_*.json") if path != record and
                           not path.name.startswith(f"{subject}_{modality}_"))
            for step in steps:
                data = json.loads(step.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("status") == "failed":
                    return False, f"{step.stem.removeprefix(visit + '_')}: " + _record_failure(step), str(step)
            recon = [step for step in steps if step.name.endswith("_qsirecon.json")]
            if project.recon_spec and not recon:
                return False, "", ""  # QSIRecon has not run for this visit yet
    except (OSError, ValueError) as exc:
        return False, f"unreadable run record ({exc})", str(record)
    return True, "", str(record)


def left_out_rows(project: Project, modality: str, rows: list[Session] | None = None) -> list[dict]:
    rows = discover(project.bids) if rows is None else rows
    root = project.output / modality
    preflight = read_preflight(root / "preflight.tsv")
    decisions = _decisions(project, modality)
    from .duplicates import left_out_visits, table_path
    copies = left_out_visits(project, modality)  # whole-visit copies of the latest plan's duplicate check
    from .scheduler import left_out_reasons
    scheduled = left_out_reasons(project, modality)  # Slurm units the finish job gave up on, with the reason
    result = []
    for row in rows:
        if not has_route_data(project, modality, row):
            continue
        subject, session = row.participant_id, row.session_id
        visit = project.bids / subject / session
        category = status = reason = evidence = ""
        complete, failure, record = _processing_state(project, modality, subject, session)
        event = _decision(decisions, subject, session)
        if event and event.get("decision") == "exclude":
            category, status = "excluded", "EXCLUDED"
            reason = event.get("note") or "excluded by a researcher's QC decision"
            evidence = str(project.output / "qc_reviews.json")
        elif (subject, session) in copies:
            category, status, reason = "duplicate_run", "EXCLUDED", copies[(subject, session)]
            evidence = str(table_path(project, modality))
        elif complete:
            continue
        elif modality in MRI_ROUTES and modality != "smri" and not row.smri:
            category, status, reason = "no_t1w_session", "SKIPPED", "no T1w in this visit; nothing to rerun"
        elif modality == "fmri" and not list((visit / "func").glob(f"*_task-{project.fmri_task}_*bold.nii*")):
            category, status = "no_task_bold", "SKIPPED"
            reason = f"no task-{project.fmri_task} BOLD in this visit (other tasks only)"
        elif codes := visit_errors(preflight, subject, session):
            category, status = "preflight_error", "ERROR"
            reason = "pre-flight ERROR: " + ", ".join(codes)
            evidence = str(root / "preflight.tsv")
        else:
            category = "not_processed"
            status = "FAIL" if failure else "NOT_RUN"
            reason = failure or "not run yet (or the route was blocked; see ./run.sh plan)"
            evidence = record
            slurm = scheduled.get((subject, session)) or scheduled.get((subject, ""))
            if slurm:
                status, reason = "FAIL", slurm[0] + (f"; {failure}" if failure else "")
                evidence = slurm[1] or record
        automatic = ""
        if event and event.get("note") and category != "excluded":
            automatic, reason = reason, event["note"]
        result.append({"participant_id": subject, "session_id": session, "modality": modality,
                       "category": category, "status": status, "reason": reason, "evidence": evidence,
                       "automatic_reason": automatic})
    return result


def write_left_out(project: Project, modality: str, rows: list[Session] | None = None) -> Path | None:
    """Write <output>/<modality>/left_out.tsv for a built-in route; None for other routes."""
    if modality not in (*MRI_ROUTES, "eeg"):
        return None
    return _write_tsv(project.output / modality / "left_out.tsv", FIELDS, left_out_rows(project, modality, rows))
