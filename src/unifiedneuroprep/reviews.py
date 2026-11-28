"""Append-only local QC decisions and explicitly requested AI observations."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import secrets
import threading

from .project import Project


_lock = threading.Lock()
DECISIONS = {"accept", "rerun", "exclude"}


def _path(project: Project) -> Path:
    return project.output / "qc_reviews.json"


def read_reviews(project: Project) -> list[dict]:
    path = _path(project)
    if not path.is_file():
        return []
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or not isinstance(data.get("events"), list):
        raise ValueError("invalid QC review record")
    return data["events"]


def _append(project: Project, event: dict) -> dict:
    path = _path(project)
    with _lock:
        events = read_reviews(project)
        events.append(event)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix(".json.part")
        temporary.write_text(json.dumps({"schema_version": 1, "events": events}, indent=2) + "\n",
                             encoding="utf-8")
        temporary.replace(path)
    return event


def _evidence(project: Project, paths: list[str]) -> list[str]:
    if not isinstance(paths, list) or len(paths) > 20 or any(not isinstance(p, str) for p in paths):
        raise ValueError("choose at most 20 local evidence files")
    result = []
    root = project.output.resolve()
    for name in paths:
        path = (root / name).resolve()
        if root not in path.parents or not path.is_file():
            raise ValueError("QC evidence must be an existing file inside the project output")
        result.append(str(path.relative_to(root)))
    return result


def record_human_review(project: Project, modality: str, target: str,
                        decision: str, note: str, evidence: list[str],
                        ai_review_id: str = "") -> dict:
    if modality not in project.modalities or decision not in DECISIONS:
        raise ValueError("choose a project modality and accept, rerun or exclude")
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", target):
        raise ValueError("target must be a short subject/session label or 'all'")
    if not isinstance(note, str) or len(note) > 4000:
        raise ValueError("review note must be under 4000 characters")
    if ai_review_id and not any(event.get("id") == ai_review_id and event.get("kind") == "ai_observation"
                                and event.get("modality") in (modality, "multiple")
                                for event in read_reviews(project)):
        raise ValueError("selected AI observation is not part of this modality's local QC record")
    checked = _evidence(project, evidence)
    if any(not name.startswith(modality + "/") for name in checked):
        raise ValueError("selected QC figures must belong to the reviewed modality")
    if (project.output / "qc_summary.json").is_file() and "qc_summary.json" not in checked:
        checked.append("qc_summary.json")
    event = _append(project, {"id": secrets.token_urlsafe(10), "kind": "human_decision",
                              "created_at": datetime.now(timezone.utc).isoformat(),
                              "modality": modality, "target": target, "decision": decision,
                              "note": note.strip(), "evidence": checked,
                              "ai_review_id": ai_review_id or None})
    from .processing_log import log_step
    log_step(project, "all", "qc", "info", [f"researcher decision: {decision} {modality} {target}"
                                            + (f" ({note.strip()})" if note.strip() else ""),
                                            f"recorded in {project.output / 'qc_reviews.json'}"])
    return event


def record_ai_review(project: Project, provider: str, model: str,
                     answer: str, evidence: list[str]) -> dict:
    checked = _evidence(project, evidence)
    if not checked or not isinstance(answer, str) or not answer.strip():
        raise ValueError("AI review needs selected evidence and a nonempty answer")
    modalities = {name.split("/", 1)[0] for name in checked}
    return _append(project, {"id": secrets.token_urlsafe(10), "kind": "ai_observation",
                             "created_at": datetime.now(timezone.utc).isoformat(),
                             "modality": next(iter(modalities)) if len(modalities) == 1 else "multiple",
                             "provider": provider, "model": model, "answer": answer[:8000],
                             "evidence": checked,
                             "note": "AI observation only; a researcher decides use or exclusion."})
