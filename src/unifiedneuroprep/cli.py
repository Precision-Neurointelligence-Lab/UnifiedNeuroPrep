from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

from .inventory import discover, write_index
from .extensions import load_extensions
from .project import load_project
from .workflow import make_plan, submit


def _repo() -> Path:
    return Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "dicom":
        from .dicom_runtime import run_dicom
        try:
            return run_dicom(argv[1:])
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(f"unifiedneuroprep dicom: {exc}", file=sys.stderr)
            return 2
    parser = argparse.ArgumentParser(prog="unifiedneuroprep", description="Unified BIDS multimodal preprocessing")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("dicom", help="DICOM to BIDS: scan, probe, convert, classify, assemble")
    web = sub.add_parser("web", help="open the local browser workbench")
    web.add_argument("--port", type=int, default=8765)
    web.add_argument("--no-browser", action="store_true")
    matrix = sub.add_parser("dwi-matrix", help="compute an MRtrix matrix from a DWI-space atlas and tractogram")
    matrix.add_argument("project", type=Path)
    matrix.add_argument("--tractogram", type=Path, required=True)
    matrix.add_argument("--atlas", type=Path, required=True)
    matrix.add_argument("--participant", required=True, help="sub-ID or sub-ID_ses-ID")
    matrix.add_argument("--label", required=True, help="atlas name")
    matrix.add_argument("--weights", type=Path, help="optional SIFT2 weights")
    review = sub.add_parser("review", help="record a researcher QC decision with local evidence")
    review.add_argument("project", type=Path, help="project.toml")
    review.add_argument("--modality", required=True)
    review.add_argument("--target", default="all", help="subject/session label or all")
    review.add_argument("--decision", choices=("accept", "rerun", "exclude"), required=True)
    review.add_argument("--note", default="")
    review.add_argument("--evidence", action="append", default=[], help="path relative to the project output")
    for name in ("all", "inventory", "plan", "run", "qc", "package", "chat"):
        p = sub.add_parser(name)
        p.add_argument("project", type=Path, nargs="?" if name == "chat" else None, help="project.toml")
        if name == "chat":
            p.add_argument("--provider", help="openai, openai-compatible, anthropic, gemini or ollama")
            p.add_argument("--model", help="API model name (or UNIFIEDNEUROPREP_MODEL)")
            p.add_argument("--api-url", help="custom HTTPS endpoint; required for openai-compatible")
            p.add_argument("--ask", help="ask one question and exit")
    args = parser.parse_args(argv)
    try:
        if args.command == "web":
            from .web import serve
            serve(args.port, not args.no_browser)
            return 0
        if args.command == "chat" and args.project is None:
            from .chat import chat_session
            return chat_session(None, [], _repo(), args.provider, args.model, args.ask, args.api_url)
        project = load_project(args.project)
        if args.command in ("all", "run", "qc", "package", "review"):
            from .jobs import job_status
            if job_status(project).get("status") == "running":
                raise ValueError("a local web processing job is running for this project")
        if args.command == "review":
            from .qc import write_qc
            from .reviews import record_human_review
            write_qc(project)
            event = record_human_review(project, args.modality, args.target, args.decision,
                                        args.note, args.evidence)
            write_qc(project)
            print(f"QC {event['decision']} decision -> {project.output / 'qc_reviews.json'}")
            return 0
        if args.command == "dwi-matrix":
            from .dwi_matrix import compute_matrix
            result = compute_matrix(project, args.tractogram, args.atlas, args.participant,
                                    args.label, args.weights)
            print(f"Structural matrix -> {result}")
            return 0
        extensions = load_extensions(_repo())
        rows = discover(project.bids, extensions)
        if not rows:
            raise ValueError("no BIDS sessions found")
        if args.command in ("all", "inventory"):
            path = project.output / "metadata" / "sessions.csv"
            write_index(project, rows, path, extensions)
            print(f"{len(rows)} sessions -> {path}")
            if args.command == "inventory":
                return 0
        if args.command == "qc":
            from .qc import write_qc
            path, summary = write_qc(project)
            for route in summary["routes"]:
                print(f"{route['modality']:6} {route['attention']}")
            print(f"QC evidence index -> {path}")
            return 0
        if args.command == "package":
            from .package import package_project
            archives = package_project(project)
            if not archives:
                raise ValueError("no processed outputs to package")
            for archive in archives:
                print(f"Local package -> {archive}")
            return 0
        if args.command == "chat":
            from .chat import chat_session
            return chat_session(project, rows, _repo(), args.provider, args.model, args.ask, args.api_url)
        stages = make_plan(project, rows, _repo())
        for stage in stages:
            print(f"{stage.modality:6} {stage.status:7} {stage.sessions:5} sessions {stage.reason}")
            if stage.command:
                print("       " + " ".join(stage.command))
        if args.command == "plan":
            return 0 if all(stage.status != "blocked" for stage in stages) else 2
        blocked = [s for s in stages if s.status == "blocked"]
        ready = any(s.status == "ready" for s in stages)
        if not ready and args.command != "all":
            raise ValueError("no runnable stages; see blocked reasons above")
        if args.command == "all":
            failure = None
            if ready:
                try:
                    submit(project, stages)
                except ValueError as exc:
                    failure = str(exc)
            from .qc import write_qc
            from .package import package_project
            path, summary = write_qc(project)
            for route in summary["routes"]:
                print(f"{route['modality']:6} {route['attention']}")
            print(f"QC evidence index -> {path}")
            archives = package_project(project)
            for archive in archives:
                print(f"Local package -> {archive}")
            if failure:
                print(f"unifiedneuroprep: {failure}", file=sys.stderr)
                return 2
            if not ready and not archives:
                raise ValueError("no runnable stages or processed outputs; see plan above")
        else:
            write_index(project, rows, project.output / "metadata" / "sessions.csv", extensions)
            submit(project, stages)
        if blocked:
            print("Completed runnable stages; blocked stages remain listed above.", file=sys.stderr)
            return 2
        return 0
    except (OSError, ValueError, RuntimeError) as exc:
        print(f"unifiedneuroprep: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
