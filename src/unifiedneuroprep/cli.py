from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

from .inventory import discover, write_index
from .processing_log import log_package, log_plan, log_qc
from .extensions import load_extensions
from .project import load_project
from .reproducibility import reproducibility_line
from .workflow import make_plan, submit


def _repo() -> Path:
    return Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()


_ask = input  # replaced in tests


def _init(args) -> int:
    """Ask only what cannot be detected, write project.toml with comments, then show the plan."""
    from .init_project import answers_from_file, describe, resolve, write_project
    target = args.project.expanduser().resolve() if args.project else None
    if target is None and (Path.cwd() / "project.toml").is_file():
        target = (Path.cwd() / "project.toml").resolve()
    answers, existing = {}, None
    if target is not None and target.is_file():
        answers, existing = answers_from_file(target)
        print(f"Keeping the answers in {target}")
    flags = {"input": args.input, "output": args.output, "fs_license": args.fs_license, "task": args.task,
             "name": args.name}
    answers.update({key: str(value) for key, value in flags.items() if value})
    if args.modalities:
        answers["modalities"] = [item.strip() for item in args.modalities.split(",") if item.strip()]
    for item in args.image:
        key, sep, value = item.partition("=")
        if not sep or not key or not value:
            raise ValueError("--image takes NAME=IMAGE, e.g. fmriprep=/images/fmriprep.sif")
        answers.setdefault("images", {})[key] = value
    flag_of = {"input": "--input", "output": "--output", "fs_license": "--fs-license", "task": "--task"}
    shown = False
    while True:
        result = resolve(answers)
        for error in result["errors"]:
            print(f"  ! {error}")
        if result["detected"] and not shown:
            print("\n".join(describe(result["detected"])))
            shown = True
        if result["input_kind"] == "dicom":
            print("\n".join(result["notes"]))
            return 2
        if not result["questions"]:
            break
        question = result["questions"][0]
        key = question["key"]
        if args.yes:
            flag = flag_of.get(key) or f"--image {key.removeprefix('image:')}=<image>"
            raise ValueError(f"init needs {question['prompt'].lower()}: pass {flag}" +
                             (f" ({question['help']})" if question["help"] else ""))
        if question["help"]:
            print(f"  {question['help']}")
        choices = f" [{'/'.join(question['choices'])}]" if question["choices"] else ""
        try:
            reply = _ask(f"{question['prompt']}{choices}: ").strip()
        except EOFError as exc:
            raise ValueError("init stopped: no answer") from exc
        if key.startswith("image:"):
            answers.setdefault("images", {})[key.removeprefix("image:")] = reply
        else:
            answers[key] = reply
    for note in result["notes"]:
        print(f"  {note}")
    values = result["values"]
    bids = Path(values["bids"])
    if target is None:
        here = Path.cwd().resolve()
        inside = lambda path, parent: path == parent or parent in path.parents  # noqa: E731
        target = (Path(values["output"]) / "project.toml" if inside(here, _repo()) or inside(here, bids)
                  else here / "project.toml")
    if target == bids or bids in target.parents:
        raise ValueError("project.toml must be outside the input folder")
    changed = write_project(target, values, existing)
    print(("Wrote " if changed else "Unchanged: ") + str(target))
    print(f"Next: ./run.sh run {target}")
    return main(["plan", str(target)])


def _retry_selection(args):
    """--retry-failed alone: True (every left-out unit); with --retry-route/--retry-unit/--retry-file: a
    scheduler.RetrySelection. The selectors without --retry-failed are an error."""
    routes, labels, files = (getattr(args, "retry_route", []) or [], getattr(args, "retry_unit", []) or [],
                             getattr(args, "retry_file", []) or [])
    retry = getattr(args, "retry_failed", False)
    if not (routes or labels or files):
        return retry
    if not retry:
        raise ValueError("--retry-route, --retry-unit and --retry-file select what --retry-failed resubmits; "
                         "add --retry-failed")
    from .scheduler import RetrySelection
    return RetrySelection.build(routes, labels, files)


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "dicom":
        from .dicom_runtime import run_dicom
        try:
            return run_dicom(argv[1:])
        except (OSError, ValueError, subprocess.CalledProcessError) as exc:
            print(f"unifiedneuroprep dicom: {exc}", file=sys.stderr)
            return 2
    if argv and argv[0] == "skills":
        from .agent_skills import run_skills
        return run_skills(argv[1:])
    if argv and argv[0] == "methods":
        from .methods import main as methods_main
        return methods_main(argv[1:])
    if argv and argv[0] == "verify":
        from .verify_package import main as verify_main
        return verify_main(argv[1:], prog="unifiedneuroprep verify")
    if argv and argv[0] == "eeg-env":
        from .eeg_env import main as eeg_env_main
        return eeg_env_main(argv[1:])
    if argv and argv[0] == "images":
        from .images import main as images_main
        return images_main(argv[1:])
    parser = argparse.ArgumentParser(prog="unifiedneuroprep", description="Unified BIDS multimodal preprocessing")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("dicom", help="DICOM to BIDS: scan, probe, convert, classify, assemble")
    doctor = sub.add_parser("doctor", help="read-only install self-check (run first on a new computer)")
    doctor.add_argument("project", type=Path, nargs="?", help="optional project.toml to check as well")
    doctor.add_argument("--json", action="store_true", help="machine-readable output")
    sub.add_parser("skills", help="install the coding-agent skills for Claude Code, Codex or Cursor: list, install, check")
    sub.add_parser("methods", help="print a package's METHODS.md: steps that ran, recorded versions, references")
    sub.add_parser("verify", help="check a package (.tar or unpacked folder) against its SHA-256 checksums; "
                                  "exit 0 match, 1 mismatch, 2 incomplete")
    sub.add_parser("images", help="list, fetch (pull and verify) or build the container images a project needs")
    sub.add_parser("eeg-env", help="install the locked EEG environment into a host Python (for [eeg] runtime = python)")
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
    init = sub.add_parser("init", help="create or complete project.toml, asking only what cannot be detected")
    init.add_argument("project", type=Path, nargs="?", help="project.toml (default ./project.toml)")
    init.add_argument("--input", help="BIDS folder (DICOM: use ./run.sh dicom first)")
    init.add_argument("--output", help="output folder outside the input")
    init.add_argument("--fs-license", help="FreeSurfer license file")
    init.add_argument("--image", action="append", default=[], help="NAME=IMAGE for an image that cannot be pulled")
    init.add_argument("--task", help="resting-state BOLD task label (only asked when ambiguous)")
    init.add_argument("--name", help="study label (default: from dataset_description.json)")
    init.add_argument("--modalities", help="comma list to restrict the detected routes")
    init.add_argument("--yes", action="store_true", help="non-interactive: fail instead of asking")
    ask = sub.add_parser("ask", help="ask the project assistant one question (tools; actions need y/N)")
    ask.add_argument("project", type=Path, help="project.toml")
    ask.add_argument("question", help="question or request, in quotes")
    ask.add_argument("--provider", help="openai, openai-compatible, anthropic, gemini or ollama")
    ask.add_argument("--model", help="API model name (or UNIFIEDNEUROPREP_MODEL)")
    ask.add_argument("--api-url", help="custom HTTPS endpoint; required for openai-compatible")
    sub.add_parser("mcp", help="read-only MCP server on stdio for local AI clients (see docs/AGENTS_AND_MCP.md)").add_argument(
        "project", type=Path, nargs="*", help="project.toml files the client may inspect")
    for name in ("status", "cancel"):
        sub.add_parser(name, help="Slurm jobs of this project: " + (
            "counts per route and job ids" if name == "status" else "cancel queued and running jobs")
        ).add_argument("project", type=Path, help="project.toml")
    triage = sub.add_parser("triage", help="failed units grouped by known cause, with the fix and retry class")
    triage.add_argument("project", type=Path, help="project.toml")
    triage.add_argument("--json", action="store_true", help="machine-readable output")
    for name in ("all", "inventory", "plan", "run", "qc", "package", "chat"):
        p = sub.add_parser(name)
        if name == "run":
            p.add_argument("--unit", help=argparse.SUPPRESS)  # internal: one Slurm task, <route>:<sub>[:<ses>]
            p.add_argument("--clean-work", action="store_true", help=argparse.SUPPRESS)
            p.add_argument("--finish", action="store_true", help=argparse.SUPPRESS)  # internal: the finish job
            p.add_argument("--retry-failed", action="store_true",
                           help="Slurm: also resubmit units left out after a data or workflow error (all of them, "
                                "or only those chosen with --retry-route / --retry-unit / --retry-file)")
            p.add_argument("--retry-route", action="append", default=[], metavar="ROUTE",
                           help="with --retry-failed: only left-out units of this route (repeatable)")
            p.add_argument("--retry-unit", action="append", default=[], metavar="LABEL",
                           help="with --retry-failed: only this left-out unit, e.g. sub-01, sub-01_ses-1 or "
                                "fmri:sub-01:ses-1 (repeatable)")
            p.add_argument("--retry-file", action="append", default=[], type=Path, metavar="FILE",
                           help="with --retry-failed: labels from a file, one per line (left_out.tsv works too)")
            p.add_argument("--dry-run", action="store_true",
                           help="Slurm: write the job scripts and sbatch commands and print a summary; submit nothing")
        if name in ("all", "run"):
            p.add_argument("--fetch-images", action="store_true",
                           help="first download the missing container images of the routes this run will process "
                                "(as [execution].auto_fetch_images = true; on this machine, never inside a job)")
        if name in ("all", "package"):
            p.add_argument("--shareable", action="store_true",
                           help="rewrite local paths, home folder, user and host names in the packaged text records "
                                "(<bids>, <output>, <work>, ~, <user>, <host>); images and binary files unchanged")
        p.add_argument("project", type=Path, nargs="?" if name == "chat" else None, help="project.toml")
        if name == "chat":
            p.add_argument("--provider", help="openai, openai-compatible, anthropic, gemini or ollama")
            p.add_argument("--model", help="API model name (or UNIFIEDNEUROPREP_MODEL)")
            p.add_argument("--api-url", help="custom HTTPS endpoint; required for openai-compatible")
            p.add_argument("--ask", help="ask one question and exit")
    from .stability import annotate_cli
    annotate_cli(parser, sub)  # [experimental] marks and a tier note (data/stability.toml)
    args = parser.parse_args(argv)
    try:
        if args.command == "web":
            from .web import serve
            serve(args.port, not args.no_browser)
            return 0
        if args.command == "init":
            return _init(args)
        if args.command == "doctor":
            from .doctor import main as doctor_main
            return doctor_main(args.project, args.json)
        if args.command == "mcp":
            from .mcp import serve_stdio
            return serve_stdio(args.project, _repo())
        if args.command == "chat" and args.project is None:
            from .chat import chat_session
            return chat_session(None, [], _repo(), args.provider, args.model, args.ask, args.api_url)
        if args.command == "ask":
            from .assistant import ask_session
            from .chat import provider_from_settings
            provider = provider_from_settings(args.provider, args.model, args.api_url)
            return ask_session(args.project, args.question, provider, confirm=_ask)
        project = load_project(args.project)
        if args.command == "triage":
            from .triage import main as triage_main
            return triage_main(project, args.json)
        if args.command in ("status", "cancel"):
            from . import scheduler
            if args.command == "status":
                print(scheduler.status_text(project), end="")
            else:
                scheduler.cancel(project)
            return 0
        if args.command == "run" and (args.unit or args.finish):
            from . import scheduler
            if args.unit:
                return scheduler.run_unit(project, args.project.resolve(), args.unit, clean_work=args.clean_work)
            return scheduler.finish(project, args.project.resolve())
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
                print(reproducibility_line(route["modality"], route.get("reproducibility")))
            print(f"QC evidence index -> {path}")
            log_qc(project, path, summary)
            return 0
        if args.command == "package":
            from .package import package_project
            archives = package_project(project, shareable=args.shareable)
            log_package(project, archives, shareable=args.shareable)
            if not archives:
                raise ValueError("no processed outputs to package")
            for archive in archives:
                print(f"Local package -> {archive}")
            return 0
        if args.command == "chat":
            from .chat import chat_session
            return chat_session(project, rows, _repo(), args.provider, args.model, args.ask, args.api_url)
        if args.command in ("all", "run") and (args.fetch_images or project.auto_fetch_images):
            from .images import auto_fetch
            if auto_fetch(project, args.project.resolve(), rows, _repo(), dry_run=getattr(args, "dry_run", False)):
                return 1
            project = load_project(args.project)  # [images] may now name the fetched files
        stages = make_plan(project, rows, _repo())
        for stage in stages:
            print(f"{stage.modality:6} {stage.status:7} {stage.sessions:5} sessions {stage.reason}")
            if stage.command:
                print("       " + " ".join(stage.command))
        from .duplicates import report_lines
        for line in report_lines(project, [stage.modality for stage in stages]):
            print(line)  # every duplicate-scan hit of the plan: action, code, file, kept file
        from .images import plan_note
        for line in plan_note(project, str(args.project), rows, _repo()):
            print(line)
        log_plan(project, stages)
        retry_failed = _retry_selection(args)
        if getattr(args, "dry_run", False):
            from .scheduler import render_project
            render_project(project, args.project.resolve(), stages, rows, retry_failed=retry_failed)
            return 2 if any(stage.status == "blocked" for stage in stages) else 0
        if args.command == "plan":
            return 0 if all(stage.status != "blocked" for stage in stages) else 2
        blocked = [s for s in stages if s.status == "blocked"]
        ready = any(s.status == "ready" for s in stages)
        from .scheduler import choose_backend
        if ready and args.command in ("all", "run") and choose_backend(project) == "slurm":
            from .scheduler import submit_project
            if args.command != "all":  # all wrote the index above
                write_index(project, rows, project.output / "metadata" / "sessions.csv", extensions)
            submitted = submit_project(project, args.project.resolve(), stages, rows,
                                       retry_failed=retry_failed, shareable=getattr(args, "shareable", False))
            if submitted.get("finish"):
                print("Slurm jobs submitted; the finish job collects QC and writes packages. "
                      f"Check with ./run.sh status {args.project}")
            if blocked:
                print("Blocked stages remain listed above.", file=sys.stderr)
                return 2
            if submitted.get("not_submitted") or submitted.get("finish_refused"):
                print("Submission incomplete: sbatch refused part of it (see WARNING above).", file=sys.stderr)
                return 1
            return 0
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
                print(reproducibility_line(route["modality"], route.get("reproducibility")))
            print(f"QC evidence index -> {path}")
            log_qc(project, path, summary)
            archives = package_project(project, shareable=args.shareable)
            log_package(project, archives, shareable=args.shareable)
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
