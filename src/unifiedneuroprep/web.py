"""Loopback-only workbench using the same local planning and processing code as CLI."""
from __future__ import annotations

import contextlib
import csv
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import threading
from urllib.parse import urlsplit
import webbrowser

from .chat import _answer, agent_decision, provider_from_settings
from .dicom2bids import read_tsv, write_tsv
from .dicom_runtime import run_dicom
from .extensions import load_extensions
from .inventory import discover, write_index
from .jobs import job_status, start_job
from .project import load_project
from .processing_log import log_package, log_plan, log_qc
from .qc import write_qc
from .reviews import record_ai_review, record_human_review
from .vision import WARNING, qc_images, selected_images
from .workflow import make_plan, submit


PUBLIC_FILES = {"index.html", "modalities.html", "case-study.html", "quality.html",
                "start.html", "questions.html", "project.html", "site.css", "site.js", "case-console.js",
                "workbench.js", "workbench.css", "home-carousel.js", "case-matrices-data.js",
                "datasets.html", "datasets.js", "dataset-card.js", "dataset-counts.js",
                "dataset-details.js", "dataset-bubbles.js", "modality-flow.js", "neo.js"}
IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".svg": "image/svg+xml", ".webp": "image/webp"}
MIME_TYPES = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
              ".js": "text/javascript; charset=utf-8",
              **IMAGE_TYPES}
MAX_BODY = 65536
_DICOM_LOCK = threading.Lock()


def _repo() -> Path:
    return Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()


def project_summary(path: str) -> dict:
    project = load_project(Path(path))
    rows = discover(project.bids, load_extensions(_repo()))
    stages = make_plan(project, rows, _repo())
    return {"name": project.name, "bids": str(project.bids), "output": str(project.output),
            "sessions": len(rows),
            "stages": [{"modality": s.modality, "sessions": s.sessions,
                        "status": s.status, "reason": s.reason, "left_out": len(s.left_out)} for s in stages]}


def create_project(data: dict) -> dict:
    """Create a minimal local project config without overwriting an existing file."""
    target = Path(str(data.get("project", ""))).expanduser().resolve()
    bids = Path(str(data.get("bids", ""))).expanduser().resolve()
    output = Path(str(data.get("output", ""))).expanduser().resolve()
    name = str(data.get("name", "")).strip()
    license_file = str(data.get("fs_license", "")).strip()
    if not license_file:
        available = os.environ.get("FS_LICENSE", "")
        if available and Path(available).expanduser().is_file():
            license_file = available
    modalities = data.get("modalities", [])
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", name):
        raise ValueError("project name must start with a letter and contain only letters, numbers, _ or -")
    if not bids.is_dir() or output == bids or bids in output.parents:
        raise ValueError("choose an existing BIDS directory and an output outside it")
    if not target.name.endswith(".toml") or target.exists() or target == bids or bids in target.parents:
        raise ValueError("choose a new .toml file outside the BIDS input")
    if not isinstance(modalities, list) or not modalities or any(
            m not in ("smri", "fmri", "dwi", "eeg", "flair") for m in modalities):
        raise ValueError("select at least one supported modality")
    if len(modalities) != len(set(modalities)):
        raise ValueError("duplicate modality")
    if license_file and not Path(license_file).expanduser().is_file():
        raise ValueError("the FreeSurfer license file does not exist")
    images = data.get("images") or {}
    if not isinstance(images, dict) or any(not isinstance(k, str) or not isinstance(v, str) or not v
                                           for k, v in images.items()):
        raise ValueError("images must map names to image references")
    task = str(data.get("task") or "rest")
    if not re.fullmatch(r"[A-Za-z0-9]+", task):
        raise ValueError("the fMRI task must be a BIDS task label")
    # The same writer as ./run.sh init, so both create the same commented project.toml.
    from .init_project import project_data, render
    values = {"name": name, "bids": str(bids), "output": str(output), "modalities": modalities,
              "runtime": "auto", "images": dict(images), "task": task,
              "fs_license": str(Path(license_file).expanduser().resolve()) if license_file else ""}
    content = render(project_data(values))
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8") as stream:
        stream.write(content)
    return {"project": str(target), "message": "Created project file." + (
        "" if license_file or not {"smri", "fmri", "dwi"} & set(modalities)
        else " Add [tools].fs_license: sMRI, fMRI and DWI need a FreeSurfer license.")}


def setup_questions(data: dict) -> dict:
    """Guided setup: the same detection and questions as ./run.sh init (only what cannot be detected)."""
    from .init_project import describe, resolve
    answers = {key: data[key] for key in ("input", "output", "fs_license", "task") if data.get(key)}
    if isinstance(data.get("images"), dict):
        answers["images"] = {str(k): str(v) for k, v in data["images"].items() if v}
    result = resolve(answers)
    result["summary"] = describe(result["detected"]) if result["detected"] else []
    return result


def dicom_action(data: dict) -> dict:
    """Run one explicitly requested DICOM stage; mapping review remains a separate step."""
    action = str(data.get("stage", "")).strip()
    if action not in ("scan", "probe", "convert", "classify", "assemble"):
        raise ValueError("choose scan, probe, convert, classify or assemble")
    work = str(data.get("work", "")).strip()
    if not work:
        raise ValueError("choose a private DICOM work directory")
    args = [action, "--work", work]
    if action == "scan":
        source = str(data.get("source", "")).strip()
        id_regex = str(data.get("id_regex", "")).strip()
        if not source or not id_regex:
            raise ValueError("scan needs source and an ID regex with a (?P<sub>...) pseudonym group")
        if "(?P<sub>" not in id_regex:
            raise ValueError("ID regex must have a (?P<sub>...) group")
        args += ["--source", source, "--id-regex", id_regex]
        if data.get("zip_is_series"):
            args.append("--zip-is-series")
    elif action in ("probe", "convert"):
        if action == "convert" and data.get("for"):
            args += ["--for", str(data["for"])]
        if data.get("dcm2niix"):
            args += ["--dcm2niix", str(data["dcm2niix"])]
    elif action == "assemble":
        out = str(data.get("out", "")).strip()
        if not out:
            raise ValueError("assemble needs a new BIDS output directory")
        args += ["--out", out]
        if data.get("for"):
            args += ["--for", str(data["for"])]
    output = io.StringIO()
    with _DICOM_LOCK, contextlib.redirect_stdout(output):
        run_dicom(args)
    return {"action": action, "output": output.getvalue()}


def mapping_rows(work: str) -> list[dict]:
    path = Path(work).expanduser().resolve() / "mapping.tsv"
    return [{key: row.get(key, "") for key in
             ("series_id", "file", "description", "datatype", "suffix", "task", "reason", "override")}
            for row in read_tsv(path)]


def save_overrides(data: dict) -> dict:
    path = Path(str(data.get("work", ""))).expanduser().resolve() / "mapping.tsv"
    rows = read_tsv(path)
    overrides = data.get("overrides", [])
    if not rows or not isinstance(overrides, list):
        raise ValueError("mapping.tsv is missing or overrides are invalid")
    allowed = re.compile(r"^(?:|exclude|(?:anat|func|dwi|fmap|pet|perf)/[A-Za-z0-9]+(?::[A-Za-z0-9]+)?)$")
    changes = {(str(o.get("series_id", "")), str(o.get("file", ""))): str(o.get("override", "")).strip()
               for o in overrides if isinstance(o, dict)}
    if any(not allowed.fullmatch(value) for value in changes.values()):
        raise ValueError("invalid BIDS override; use exclude or datatype/suffix[:task]")
    count = 0
    for row in rows:
        key = (row["series_id"], row["file"])
        if key in changes:
            row["override"] = changes[key]
            count += 1
    with path.open(newline="", encoding="utf-8") as stream:
        columns = csv.DictReader(stream, delimiter="\t").fieldnames
    write_tsv(path, rows, columns)
    return {"updated": count}


def handle_action(data: dict) -> dict:
    action = data.get("action")
    if action in ("run", "run_all", "qc", "package", "qc_review") and not callable(data.get("_progress")):
        project_path = str(data.get("project", "")).strip()
        if project_path and job_status(load_project(Path(project_path))).get("status") == "running":
            raise ValueError("a processing job is running; wait for it to finish before this action")
    if action == "project":
        return create_project(data)
    if action == "setup":
        return setup_questions(data)
    if action == "plan":
        return project_summary(str(data.get("project", "")))
    if action == "inventory":
        path = Path(str(data.get("project", "")))
        project = load_project(path)
        rows = discover(project.bids, load_extensions(_repo()))
        target = project.output / "metadata" / "sessions.csv"
        write_index(project, rows, target)
        return {"sessions": len(rows), "index": str(target)}
    if action == "qc":
        project = load_project(Path(str(data.get("project", ""))))
        path, summary = write_qc(project)
        log_qc(project, path, summary)
        return {"file": str(path), "routes": [
            {"modality": route["modality"], "attention": route["attention"],
             "run_records": len(route["run_records"]),
             "native_html_reports": route["native_html_reports"],
             "native_report_files": route["native_report_files"],
             "review_items": route["review_items"],
             "latest_decisions": route["latest_decisions"],
             "eeg_flagged_recordings": len(route.get("eeg_flagged_recordings", []))}
            for route in summary["routes"]]}
    if action == "qc_review":
        project = load_project(Path(str(data.get("project", ""))))
        event = record_human_review(project, str(data.get("modality", "")),
                                    str(data.get("target", "all")), str(data.get("decision", "")),
                                    data.get("note", ""), data.get("evidence", []),
                                    str(data.get("ai_review_id", "")))
        path, _ = write_qc(project)
        return {"review": event, "file": str(project.output / "qc_reviews.json"),
                "summary": str(path)}
    if action == "package":
        from .package import package_project
        project = load_project(Path(str(data.get("project", ""))))
        archives = package_project(project)
        log_package(project, archives)
        if not archives:
            raise ValueError("no processed outputs to package")
        return {"archives": [str(path) for path in archives]}
    if action == "run":
        path = Path(str(data.get("project", "")))
        project = load_project(path)
        rows = discover(project.bids, load_extensions(_repo()))
        stages = make_plan(project, rows, _repo())
        log_plan(project, stages)
        if not any(stage.status == "ready" for stage in stages):
            raise ValueError("no ready stages; inspect the plan")
        write_index(project, rows, project.output / "metadata" / "sessions.csv")
        submit(project, stages)
        return {"completed": [s.modality for s in stages if s.status == "ready"],
                "blocked": [s.modality for s in stages if s.status == "blocked"]}
    if action == "run_all":
        from .package import package_project
        project = load_project(Path(str(data.get("project", ""))))
        rows = discover(project.bids, load_extensions(_repo()))
        stages = make_plan(project, rows, _repo())
        log_plan(project, stages)
        ready = [stage.modality for stage in stages if stage.status == "ready"]
        if not ready:
            raise ValueError("no ready stages; inspect the plan")
        write_index(project, rows, project.output / "metadata" / "sessions.csv")
        errors = []
        progress = data.get("_progress")
        try:
            if callable(progress):
                submit(project, stages, progress=progress)
            else:
                submit(project, stages)
        except ValueError as exc:
            errors.append(str(exc))
        qc_file = None
        if callable(progress):
            progress("collecting QC")
        try:
            qc_file, qc_summary = write_qc(project)
            log_qc(project, qc_file, qc_summary)
        except (OSError, ValueError) as exc:
            errors.append("QC collection: " + str(exc))
        archives = []
        if callable(progress):
            progress("packaging")
        try:
            archives = package_project(project)
            log_package(project, archives)
        except (OSError, ValueError, RuntimeError) as exc:
            errors.append("packaging: " + str(exc))
        return {"attempted": ready,
                "blocked": [stage.modality for stage in stages if stage.status == "blocked"],
                "qc_file": str(qc_file) if qc_file else None,
                "archives": [str(path) for path in archives], "errors": errors}
    if action == "job_start":
        path = str(data.get("project", "")).strip()
        project = load_project(Path(path))
        plan = project_summary(path)
        attempted = [stage["modality"] for stage in plan["stages"] if stage["status"] == "ready"]
        return start_job(project, attempted, lambda progress: handle_action(
            {"action": "run_all", "project": path, "_progress": progress}))
    if action == "job_status":
        project = load_project(Path(str(data.get("project", ""))))
        return job_status(project)
    if action == "agent":
        question = data.get("question", "")
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 4000:
            raise ValueError("enter an agent request under 4000 characters")
        api_key = data.get("api_key", "")
        if not isinstance(api_key, str) or len(api_key) > 4096:
            raise ValueError("invalid API key")
        provider = provider_from_settings(data.get("provider"), data.get("model"),
                                          data.get("api_url"), api_key)
        chosen, answer = agent_decision(question.strip(), provider)
        if chosen == "answer":
            return {"action": chosen, "answer": answer}
        project_path = str(data.get("project", "")).strip()
        if not project_path:
            return {"action": "answer", "answer": "Choose a local project.toml first, then ask me to inspect or process it."}
        if chosen in ("run_all", "package"):
            plan = project_summary(project_path)
            if chosen == "run_all" and not any(stage["status"] == "ready" for stage in plan["stages"]):
                return {"action": "plan", "answer": "No modality is ready to run. Review the blocked and skipped reasons below.",
                        "result": plan}
            message = ("Review the modality plan, then confirm to process ready routes, collect QC and package locally."
                       if chosen == "run_all" else "Confirm to package existing local outputs.")
            return {"action": chosen, "answer": message, "plan": plan,
                    "requires_confirmation": True}
        result = handle_action({"action": chosen, "project": project_path})
        if chosen == "plan":
            message = "Local readiness plan: " + "; ".join(
                f"{stage['modality']} {stage['status']} ({stage['reason'] or 'ready'})"
                for stage in result["stages"])
        elif chosen == "inventory":
            message = f"Inventoried {result['sessions']} BIDS session(s). Index: {result['index']}"
        elif chosen == "job_status":
            message = (f"Local job: {result['status']} · {result.get('phase', 'none')}. "
                       + (result.get("error") or "Review stage status and logs in the workbench."))
        else:
            message = "Collected local QC evidence: " + result["file"] + ". " + "; ".join(
                f"{route['modality']}: {route['attention']}, decisions {route['latest_decisions']}"
                for route in result["routes"])
        return {"action": chosen, "answer": message, "result": result}
    if action == "agent_execute":
        if data.get("confirmed") is not True:
            raise ValueError("confirm the proposed local action before execution")
        chosen = data.get("proposed_action")
        if chosen not in ("run_all", "package"):
            raise ValueError("unsupported agent execution action")
        project_path = str(data.get("project", "")).strip()
        if not project_path:
            raise ValueError("choose a local project.toml")
        result = handle_action({"action": "job_start" if chosen == "run_all" and data.get("background") else chosen,
                                "project": project_path})
        if chosen == "run_all":
            if data.get("background"):
                return {"action": chosen, "answer": "Local processing started. The page can be reopened to view progress and logs.",
                        "job": result}
            message = "Attempted: " + ", ".join(result["attempted"])
            if result["blocked"]:
                message += "; blocked: " + ", ".join(result["blocked"])
            if result["errors"]:
                message += "; errors: " + "; ".join(result["errors"])
            message += ". Review native reports and QC evidence before using derivatives."
        else:
            message = "Created local packages: " + ", ".join(result["archives"])
        return {"action": chosen, "answer": message, "result": result}
    if action == "assistant":
        return assistant_ask(data)
    if action == "assistant_execute":
        return assistant_execute(data)
    if action == "chat":
        question = str(data.get("question", "")).strip()
        if not question or len(question) > 4000:
            raise ValueError("enter a question under 4000 characters")
        api_key = data.get("api_key", "")
        if not isinstance(api_key, str) or len(api_key) > 4096:
            raise ValueError("invalid API key")
        history = data.get("history", [])
        if not isinstance(history, list) or any(
                not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant")
                or not isinstance(turn.get("content"), str) for turn in history):
            raise ValueError("invalid conversation history")
        provider = provider_from_settings(data.get("provider"), data.get("model"),
                                          data.get("api_url"), api_key)
        return {"answer": _answer(question, history, provider)}
    if action == "vision_images":
        project = load_project(Path(str(data.get("project", ""))))
        return {"images": qc_images(project), "warning": WARNING}
    if action == "vision_review":
        if data.get("confirmed") is not True:
            raise ValueError("confirm the image token and API cost warning before sending")
        question = data.get("question", "")
        if not isinstance(question, str) or not 0 < len(question.strip()) <= 2000:
            raise ValueError("enter a QC review question under 2000 characters")
        api_key = data.get("api_key", "")
        if not isinstance(api_key, str) or len(api_key) > 4096:
            raise ValueError("invalid API key")
        project = load_project(Path(str(data.get("project", ""))))
        images = selected_images(project, data.get("images"))
        provider = provider_from_settings(data.get("provider"), data.get("model"),
                                          data.get("api_url"), api_key)
        labels = ", ".join(name for name, _, _ in images)
        prompt = f"Selected figure labels, in order: {labels}. {question.strip()}"
        answer = _answer(prompt, [], provider, images)
        record = record_ai_review(project, provider.name, provider.model, answer,
                                  [name for name, _, _ in images])
        write_qc(project)
        return {"answer": answer, "images": [name for name, _, _ in images],
                "review_id": record["id"]}
    if action == "dicom":
        return dicom_action(data)
    if action == "mapping":
        return {"rows": mapping_rows(str(data.get("work", "")))}
    if action == "overrides":
        return save_overrides(data)
    raise ValueError("unknown workbench action")


def _assistant(data: dict):
    from .assistant import Assistant
    project_path = str(data.get("project", "")).strip()
    if not project_path:
        raise ValueError("choose a local project.toml first")
    api_key = data.get("api_key", "")
    if not isinstance(api_key, str) or len(api_key) > 4096:
        raise ValueError("invalid API key")
    provider = provider_from_settings(data.get("provider"), data.get("model"), data.get("api_url"), api_key)
    return Assistant(Path(project_path), provider, _repo())


def assistant_ask(data: dict) -> dict:
    """Project assistant: read-only tools run at once; actions come back as a proposal to confirm."""
    history = data.get("history", [])
    if not isinstance(history, list) or any(
            not isinstance(turn, dict) or turn.get("role") not in ("user", "assistant")
            or not isinstance(turn.get("content"), str) for turn in history):
        raise ValueError("invalid conversation history")
    result = _assistant(data).ask(str(data.get("question", "")), history)
    return {"answer": result["answer"], "proposal": result["proposal"],
            "tools_used": [{"tool": item["tool"], "summary": item["summary"]} for item in result["tools_used"]]}


def assistant_execute(data: dict) -> dict:
    """Run (confirmed) or discard (cancelled) one stored assistant proposal through the CLI entry point."""
    from .assistant import run_cli
    from .scheduler import choose_backend
    assistant = _assistant(data)

    def executor(proposal: dict) -> dict:
        if proposal["tool"] == "run" and choose_backend(assistant.project) == "local":
            # A local run lasts hours: start the workbench's background job (process, QC, package) instead.
            job = handle_action({"action": "job_start", "project": proposal["project"]})
            return {"exit_code": 0, "job": job,
                    "output": "Local processing started (process ready routes, collect QC, package)."}
        return run_cli(proposal["argv"])

    return assistant.execute_proposal(str(data.get("proposal_id", "")), data.get("confirmed") is True, executor)


def allowed_host(host: str | None, port: int) -> bool:
    """The Host header names this loopback workbench (blocks DNS-rebinding pages that resolve to 127.0.0.1)."""
    return (host or "").strip().lower() in (f"127.0.0.1:{port}", f"localhost:{port}")


def peer_uid(client_port: int, server_port: int, table: str = "/proc/net/tcp") -> int | None:
    """Owner uid of the loopback TCP connection opened from client_port to server_port (Linux), else None.

    On a shared computer every local account can reach 127.0.0.1; the uid in the kernel's socket table tells
    whether the connecting process belongs to the user who started the workbench. None when the table is not
    available (other systems, restricted /proc) or the connection is not listed."""
    try:
        lines = Path(table).read_text(encoding="ascii", errors="replace").splitlines()[1:]
    except OSError:
        return None
    # Addresses are little-endian hex: 127.0.0.1 is 0100007F; any 127.x.y.z ends in 7F.
    local_end, remote = f"7F:{client_port:04X}", f"0100007F:{server_port:04X}"
    for line in lines:
        fields = line.split()
        if len(fields) > 7 and fields[1].upper().endswith(local_end) and fields[2].upper() == remote:
            try:
                return int(fields[7])
            except ValueError:
                return None
    return None


def same_user(client_port: int, server_port: int) -> bool:
    """False only when the socket table shows that another local account opened the connection."""
    if not hasattr(os, "getuid"):
        return True
    uid = peer_uid(client_port, server_port)
    return uid is None or uid == os.getuid()


def serve(port: int = 8765, open_browser: bool = True) -> None:
    # Shared login nodes should not host the browser workbench.
    if re.search(r"-ln\d", socket.gethostname()):
        raise ValueError("the web workbench cannot run on a shared login node; use a workstation or compute node")
    if not 1 <= port <= 65535:
        raise ValueError("port must be between 1 and 65535")
    token = secrets.token_urlsafe(32)
    root = (_repo() / "website").resolve()

    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, payload: dict) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def _local_request(self) -> bool:
            """Loopback Host header and, where the system shows it, a connection from this user's account."""
            if allowed_host(self.headers.get("Host"), port) and same_user(self.client_address[1], port):
                return True
            self._json(403, {"error": "request must come from this user's local workbench"})
            return False

        def do_GET(self) -> None:
            if not self._local_request():
                return
            path = urlsplit(self.path).path
            if path == "/api/health":
                self._json(200, {"mode": "local", "token": token})
                return
            name = path.lstrip("/") or "index.html"
            case_file = name.removeprefix("assets/case_study/")
            if name not in PUBLIC_FILES and not (
                    name.startswith("assets/case_study/") and
                    "/" not in case_file and case_file not in ("", ".", "..") and
                    Path(case_file).suffix.lower() in IMAGE_TYPES):
                self.send_error(404)
                return
            file = (root / name).resolve()
            if not file.is_file() or root not in file.parents:
                self.send_error(404)
                return
            body = file.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", MIME_TYPES[file.suffix.lower()])
            self.send_header("Content-Length", str(len(body)))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self) -> None:
            if not self._local_request():
                return
            origin = self.headers.get("Origin", "")
            expected = {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}
            if self.path != "/api/action" or origin not in expected or self.headers.get(
                    "X-UnifiedNeuroPrep-Token") != token:
                self._json(403, {"error": "request must come from this local workbench"})
                return
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 0 < size <= MAX_BODY:
                    raise ValueError("request is too large")
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError("request must be an object")
                self._json(200, handle_action(data))
            except (OSError, ValueError, KeyError, TypeError, RuntimeError,
                    subprocess.CalledProcessError) as exc:
                self._json(400, {"error": str(exc)})

    with ThreadingHTTPServer(("127.0.0.1", port), Handler) as server:
        address = f"http://127.0.0.1:{port}/"
        print(f"UnifiedNeuroPrep workbench: {address}")
        if open_browser:
            webbrowser.open(address)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nWorkbench stopped.")
