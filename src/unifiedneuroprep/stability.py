"""Stability tiers (stable / experimental) of the CLI, processing routes, workbench endpoints and MCP tools.

The one source is data/stability.toml; docs/STABILITY.md is generated from it:
    PYTHONPATH=src python3 -m unifiedneuroprep.stability --write    (or --check, exit 1 when out of date)
"""
from __future__ import annotations

import argparse
from functools import lru_cache
from pathlib import Path
import sys
import tomllib

DATA = Path(__file__).resolve().parent / "data" / "stability.toml"
SECTIONS = {"cli": "CLI commands", "routes": "Processing routes and optional features",
            "web": "Local workbench endpoints", "mcp": "MCP tools"}
TIERS = ("stable", "experimental")


@lru_cache(maxsize=1)
def load() -> dict:
    with DATA.open("rb") as stream:
        data = tomllib.load(stream)
    for section in SECTIONS:
        for name, entry in data.get(section, {}).items():
            if entry.get("tier") not in TIERS:
                raise ValueError(f"stability.toml: {section}.{name} needs tier = stable or experimental")
    return data


def entries(section: str) -> dict[str, dict]:
    return dict(load().get(section, {}))


def tier(section: str, name: str) -> str:
    """The tier of one interface; KeyError when it is not listed (tests require every interface listed)."""
    return entries(section)[name]["tier"]


def mcp_contract() -> str:
    return str(load()["mcp_contract"])


def annotate_cli(parser: argparse.ArgumentParser, subparsers) -> None:
    """Mark experimental commands in ./run.sh --help and add a one-line stability note."""
    cli = entries("cli")
    for action in getattr(subparsers, "_choices_actions", []):
        if cli.get(action.dest, {}).get("tier") == "experimental" and action.help and \
                not action.help.startswith("[experimental]"):
            action.help = "[experimental] " + action.help
    experimental = sorted(name for name, entry in cli.items() if entry["tier"] == "experimental")
    parser.epilog = ("Stability: experimental commands (" + ", ".join(experimental) + ") may change in any "
                     "release; all others are stable. Tiers of every command, route, workbench action and MCP tool: "
                     "docs/STABILITY.md.")


def _cell(text: object) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def markdown() -> str:
    data = load()
    lines = [
        "# Stability tiers",
        "",
        "<!-- Generated from src/unifiedneuroprep/data/stability.toml by "
        "`PYTHONPATH=src python3 -m unifiedneuroprep.stability --write`; edit the TOML, not this file. -->",
        "",
        "Every public interface of UnifiedNeuroPrep has one of two tiers. The machine-readable list is "
        "`src/unifiedneuroprep/data/stability.toml`; a test fails when a CLI command, processing route, workbench "
        "action or MCP tool is missing from it, or when this page is out of date.",
        "",
        "| Tier | Meaning |",
        "| --- | --- |",
    ]
    lines += [f"| **{name}** | {_cell(data['tiers'][name])} |" for name in TIERS]
    lines += ["", "Experimental CLI commands are marked `[experimental]` in `./run.sh --help`; experimental MCP tools "
              "say so at the start of their description and in their `_meta` (below). Hidden options used "
              "internally by Slurm jobs (`run --unit`, `run --finish`, `run --clean-work`) are not a public "
              "interface."]
    for section, title in SECTIONS.items():
        rows = data.get(section, {})
        lines += ["", f"## {title}", ""]
        if section == "routes":
            lines += ["| Route or feature | Tier | What | End-to-end evidence | Evidence in the repository |",
                      "| --- | --- | --- | --- | --- |"]
            lines += [f"| `{name}` | {entry['tier']} | {_cell(entry.get('summary', ''))} | "
                      f"{_cell(entry.get('validation', ''))} | {_cell(entry.get('evidence', ''))} |"
                      for name, entry in rows.items()]
        elif section == "mcp":
            lines += ["| Tool | Tier | Version | What | Evidence |", "| --- | --- | --- | --- | --- |"]
            lines += [f"| `{name}` | {entry['tier']} | {entry.get('version', '')} | {_cell(entry.get('summary', ''))} "
                      f"| {_cell(entry.get('evidence', ''))} |" for name, entry in rows.items()]
        else:
            label = "Command" if section == "cli" else "Endpoint or action"
            lines += [f"| {label} | Tier | What | Evidence |", "| --- | --- | --- | --- |"]
            lines += [f"| `{name}` | {entry['tier']} | {_cell(entry.get('summary', ''))} | "
                      f"{_cell(entry.get('evidence', ''))} |" for name, entry in rows.items()]
        if section == "web":
            lines += ["", "Actions are the `action` field of `POST /api/action`; every POST needs the per-start "
                      "token and a loopback `Origin` (see [THREAT_MODEL.md](THREAT_MODEL.md))."]
    lines += [
        "",
        "## MCP contract",
        "",
        f"The MCP server publishes contract version **{data['mcp_contract']}** in the `_meta` of its `initialize` "
        "and `server/discover` results (`unifiedneuroprep/contract`), and every tool in `tools/list` carries "
        "`_meta.unifiedneuroprep/contract` with its `tier` and integer `version`. "
        "`tests/test_mcp_contract.py` compares each tool's name, version, tier, description, input schema and "
        "result shape (keys and value types on a fixed test project) with the snapshot "
        "`tests/contracts/mcp_contract.json`, and checks that no tool writes project files (other than the audit "
        "log) or starts a job.",
        "",
        "To change a tool deliberately: raise its `version` in `stability.toml` (and `mcp_contract` for a "
        "breaking change to a stable tool), then rewrite the snapshot with "
        "`UNIFIEDNEUROPREP_UPDATE_CONTRACT=1 PYTHONPATH=src python3 -m unittest tests.test_mcp_contract` "
        "(run from the repository folder) and regenerate this page. The update refuses to write when a tool "
        "changed without a new version.",
        "",
    ]
    return "\n".join(lines)


def doc_path(repo: Path | None = None) -> Path:
    return (repo or Path(__file__).resolve().parents[2]) / "docs" / "STABILITY.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m unifiedneuroprep.stability", description=__doc__.splitlines()[0])
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--write", action="store_true", help="write docs/STABILITY.md")
    group.add_argument("--check", action="store_true", help="exit 1 when docs/STABILITY.md is out of date")
    args = parser.parse_args(argv)
    text, path = markdown(), doc_path()
    if args.write:
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path}")
        return 0
    if args.check:
        current = path.read_text(encoding="utf-8") if path.is_file() else ""
        if current != text:
            print(f"{path} is out of date; run with --write", file=sys.stderr)
            return 1
        return 0
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
