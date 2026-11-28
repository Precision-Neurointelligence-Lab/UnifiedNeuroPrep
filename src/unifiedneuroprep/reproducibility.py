"""Run environment, container digests and a reproducibility level for each modality package.

Privacy: nothing written here names a user, a host, a home folder, an e-mail address or licence contents.
Image files are named by file name only, absolute paths become file names, the FreeSurfer licence is recorded
only as present or absent, and ``scrub`` replaces any remaining home folder, user name or host name.

Levels (see docs/REPRODUCIBILITY.md):
  0 no records    nothing has run yet
  1 inspectable   outputs and the QC summary only
  2 versioned     UnifiedNeuroPrep version and code fingerprint, image references with versions, the container
                  runtime version and the result-relevant settings are recorded
  3 pinned        every container image is pinned (SHA-256 of a local image file, or a registry or local image
                  digest) and every applied source patch is hashed
  4 rerunnable    pinned, and every run record fingerprints its inputs and keeps its exact command
  5 reproduced    a researcher recorded that an independent rerun matched (QC review target "reproduced")
"""
from __future__ import annotations

import ast
from datetime import datetime, timezone
from functools import lru_cache
import getpass
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess

from . import __version__
from .images import image_identity

REPO = Path(__file__).resolve().parents[2]
DIGEST_CACHE = "image_digests.json"  # <output>/metadata/image_digests.json; local cache, never packaged
REPRODUCED_TARGET = "reproduced"  # ./run.sh review ... --target reproduced --decision accept
LEVELS = {0: "no records", 1: "inspectable", 2: "versioned", 3: "pinned", 4: "rerunnable", 5: "reproduced"}
REASONS = {
    0: "no run records or results yet",
    1: "outputs and the QC summary are available",
    2: "tool versions, code fingerprint, runtime version and result-relevant settings are recorded",
    3: "every container image is pinned by SHA-256 or digest and every applied patch is hashed",
    4: "pinned, and every run record fingerprints its inputs and keeps its exact command",
    5: "a researcher recorded that an independent rerun matched",
}
KNOWN_ROUTES = ("smri", "fmri", "dwi", "flair", "eeg")
_PRIMARY_IMAGE = {"smri": "fmriprep", "fmri": "fmriprep", "dwi": "qsiprep", "flair": "lstai"}
_RUNTIMES = ("docker", "apptainer", "singularity")
_DENOISE_KEYS = ("HIGH_PASS", "LOW_PASS", "STANDARDIZE", "USE_RUN_SPECIFIC_BRAIN_MASK", "DROP_NONSTEADY_STATE",
                 "NO_SIGNAL_ROIS", "CONFOUNDS")


def sha256_file(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            value.update(block)
    return value.hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------- privacy ----------

def _private_tokens() -> list[tuple[str, str]]:
    """(text, replacement) pairs to remove, longest first; home folders before user and host names."""
    pairs = []
    for home in {str(Path.home()), os.path.realpath(Path.home())}:
        if len(home) > 1:
            pairs.append((home, "~"))
    try:
        user = getpass.getuser()
    except Exception:  # noqa: BLE001 - no user name available is fine
        user = ""
    host = socket.gethostname()
    for name, replacement in ((host, "<host>"), (host.split(".", 1)[0], "<host>"), (user, "<user>")):
        if name and len(name) >= 3:
            pairs.append((name, replacement))
    return sorted(set(pairs), key=lambda item: -len(item[0]))


def scrub(value, tokens: list[tuple[str, str]] | None = None):
    """Copy of a JSON-like value without home folders, user names or host names."""
    tokens = _private_tokens() if tokens is None else tokens
    if isinstance(value, dict):
        return {scrub(key, tokens): scrub(item, tokens) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(item, tokens) for item in value]
    if isinstance(value, str):
        for text, replacement in tokens:
            if text.startswith("/") or text.startswith("~"):
                value = value.replace(text, replacement)
            else:
                value = re.sub(rf"(?<![A-Za-z0-9]){re.escape(text)}(?![A-Za-z0-9])", replacement, value)
        return value
    return value


def share_tokens(roots: dict[str, Path | str | None]) -> list[tuple[str, str]]:
    """``scrub`` tokens for a shareable package: each root folder (as given and resolved) becomes its label,
    e.g. {"<bids>": input, "<output>": output, "<work>": work}, then home folder, user and host name as usual.
    Longest first, so a root inside the home folder becomes its label rather than ``~/...``."""
    pairs = list(_private_tokens())
    for label, root in roots.items():
        if not root:
            continue
        for text in {str(root), os.path.realpath(root)}:
            text = text.rstrip("/")
            if len(text) > 1:
                pairs.append((text, label))
    longest: dict[str, str] = {}
    for text, replacement in pairs:  # one replacement per text; a root label wins over "~"
        if text not in longest or replacement.startswith("<") and replacement not in ("<user>", "<host>"):
            longest[text] = replacement
    return sorted(longest.items(), key=lambda item: -len(item[0]))


def _visible(text: str) -> str:
    """A path-like string shown without its folders."""
    return Path(text).name if text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:[\\/]", text) else text


def image_reference(ref: str) -> dict:
    local_file = ref.endswith((".sif", ".simg")) and not ref.startswith("docker://") and \
        Path(ref).expanduser().is_file()
    visible = Path(ref).name if local_file or Path(ref).is_absolute() or ref.startswith("~") else ref
    return {"reference": visible,
            "immutable_digest": ref.split("@sha256:", 1)[1] if "@sha256:" in ref else None,
            "reference_kind": "local image file" if local_file else "container reference"}


# ---------- digests ----------

def _read_cache(path: Path | None) -> dict:
    if path is None or not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data.get("images", {}) if isinstance(data, dict) and isinstance(data.get("images"), dict) else {}


def image_file_sha256(path: Path, cache_dir: Path | None = None) -> str:
    """SHA-256 of a local image file, cached by (path, size, mtime) so large images are hashed once."""
    resolved = path.expanduser().resolve()
    stat = resolved.stat()
    key = hashlib.sha256(str(resolved).encode()).hexdigest()  # the cache never stores the path itself
    cache_file = cache_dir / DIGEST_CACHE if cache_dir is not None else None
    cache = _read_cache(cache_file)
    entry = cache.get(key) or {}
    if entry.get("size") == stat.st_size and entry.get("mtime_ns") == stat.st_mtime_ns and entry.get("sha256"):
        return entry["sha256"]
    digest = sha256_file(resolved)
    if cache_file is not None:
        cache = _read_cache(cache_file)  # another process may have added entries meanwhile
        cache[key] = {"name": resolved.name, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns,
                      "sha256": digest, "computed_at": _now()}
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            temporary = cache_file.with_name(f".{cache_file.name}.{os.getpid()}.part")
            temporary.write_text(json.dumps({"schema_version": 1, "images": cache}, indent=2) + "\n",
                                 encoding="utf-8")
            temporary.replace(cache_file)
        except OSError:
            pass  # a read-only output folder only costs a re-hash next time
    return digest


def docker_image_identity(ref: str) -> dict:
    """Local image ID and registry digests from `docker image inspect`; empty when Docker is unavailable."""
    executable = shutil.which("docker")
    if not executable:
        return {}
    try:
        result = subprocess.run([executable, "image", "inspect", "--format", "{{json .}}", ref],
                                capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    if result.returncode != 0 or not result.stdout.strip():
        return {}
    try:
        data = json.loads(result.stdout.strip().splitlines()[0])
    except ValueError:
        return {}
    if isinstance(data, list):
        data = data[0] if data else {}
    if not isinstance(data, dict):
        return {}
    return {"image_id": data.get("Id") or None, "repo_digests": sorted(data.get("RepoDigests") or [])}


@lru_cache(maxsize=1)
def runtime_versions() -> dict[str, str]:
    versions = {}
    for name in ("docker", "apptainer", "singularity"):
        executable = shutil.which(name)
        if name == "singularity" and "apptainer" in versions:
            continue  # recorded only when it stands in for Apptainer
        if executable:
            try:
                result = subprocess.run([executable, "--version"], capture_output=True,
                                        text=True, timeout=5, check=False)
                versions[name] = (result.stdout or result.stderr).strip()[:300] or "unavailable"
            except (OSError, subprocess.TimeoutExpired):
                versions[name] = "unavailable"
    return versions


def _code_files() -> list[Path]:
    files = sorted((REPO / "src" / "unifiedneuroprep").rglob("*.py"))
    pipelines = REPO / "pipelines"
    if pipelines.is_dir():
        files += sorted(path for path in pipelines.rglob("*") if path.is_file() and path.suffix != ".pyc"
                        and "__pycache__" not in path.parts and path.suffix.lower() != ".md")
    return files


@lru_cache(maxsize=1)
def code_fingerprint() -> dict:
    """Git commit when the code is a git checkout, plus a SHA-256 over the source and pipeline files."""
    total = hashlib.sha256()
    files = _code_files()
    for path in files:
        total.update(path.relative_to(REPO).as_posix().encode() + b"\0" + sha256_file(path).encode() + b"\n")
    result: dict = {"source_sha256": total.hexdigest(), "source_files": len(files),
                    "source_scope": "src/unifiedneuroprep/*.py and pipelines/ (documentation excluded)",
                    "git_commit": None, "git_dirty": None}
    git = shutil.which("git")
    if git and (REPO / ".git").exists():
        try:
            head = subprocess.run([git, "rev-parse", "HEAD"], cwd=REPO, capture_output=True, text=True,
                                  timeout=10, check=False)
            if head.returncode == 0 and re.fullmatch(r"[0-9a-f]{40,64}", head.stdout.strip()):
                result["git_commit"] = head.stdout.strip()
                status = subprocess.run([git, "status", "--porcelain", "--untracked-files=no"], cwd=REPO,
                                        capture_output=True, text=True, timeout=30, check=False)
                result["git_dirty"] = bool(status.stdout.strip()) if status.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            pass
    return result


def environment(project) -> dict:
    """Project-wide environment: versions, code, Python, OS and runtime, without host or user names."""
    license_file = (getattr(project, "tools", None) or {}).get("fs_license")
    return {
        "unifiedneuroprep": {"version": __version__, "code": code_fingerprint()},
        "python": {"version": platform.python_version(), "implementation": platform.python_implementation()},
        "host": {"os": platform.system(), "os_release": platform.release(), "architecture": platform.machine()},
        "container_runtime": {"setting": getattr(project, "container_runtime", "auto"),
                              "versions": runtime_versions()},
        "freesurfer_license": ("not configured" if license_file is None else
                               "present" if Path(license_file).is_file() else "absent"),
    }


# ---------- per-modality records ----------

def _records(root: Path) -> list[dict]:
    """Run records of one route (<route>/qc/*.json objects)."""
    result = []
    for path in sorted((root / "qc").glob("*.json")):
        if path.name == "structural_features.json":
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            data["_mtime"] = path.stat().st_mtime
            result.append(data)
    return result


def _eeg_summaries(root: Path) -> list[dict]:
    from .eeg_output import recording_sources
    try:
        files = [folder / "recording_summary.json" for folder in recording_sources(root)]
    except ValueError:
        files = []
    files = [path for path in files if path.is_file()] or sorted(root.glob("sub-*/**/recording_summary.json"))
    result = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            data["_mtime"] = path.stat().st_mtime
            result.append(data)
    return result


def _time_range(records: list[dict]) -> dict | None:
    started = sorted(str(item["started_at"]) for item in records if item.get("started_at"))
    finished = sorted(str(item["finished_at"]) for item in records if item.get("finished_at"))
    if started or finished:
        return {"first_started": started[0] if started else None,
                "last_finished": finished[-1] if finished else None, "source": "run records"}
    stamps = sorted(item["_mtime"] for item in records if item.get("_mtime"))
    if not stamps:
        return None
    iso = [datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="seconds") for stamp in stamps]
    return {"first_started": None, "first_record_written": iso[0], "last_finished": iso[-1],
            "source": "record file times (approximate; older records have no start time)"}


def _engine_of(command) -> str | None:
    if isinstance(command, list) and command and isinstance(command[0], str):
        name = Path(command[0]).name
        return name if name in _RUNTIMES else None
    return None


def _uses_image(command, ref: str) -> bool:
    if not isinstance(command, list):
        return False
    wanted = {ref}
    if ref.endswith((".sif", ".simg")) and not ref.startswith("docker://"):
        wanted.add(str(Path(ref).expanduser().resolve()))
    return any(item in wanted for item in command if isinstance(item, str))


def _current_runtime(project, ref: str) -> str | None:
    try:
        from .local import runtime
        return runtime(project, ref)
    except AttributeError:
        return None


def modality_images(project, modality: str) -> list[tuple[str, str | None]]:
    """(role, configured reference) of every container image the route uses; None when not configured."""
    images = getattr(project, "images", None) or {}
    if modality == "eeg":
        setting = getattr(project, "eeg_runtime", None)
        image = getattr(project, "eeg_image", None)
        if setting is None or image is None:
            return []
        engine = setting if setting != "auto" else _current_runtime(project, image)
        return [] if engine == "python" else [("eeg", image)]
    if modality not in _PRIMARY_IMAGE:
        return []
    roles = [_PRIMARY_IMAGE[modality]]
    if modality == "fmri" and getattr(project, "fmri_atlas_dir", None):
        roles.append("unifiedneuroprep")
    if modality == "dwi" and (getattr(project, "recon_spec", None) or getattr(project, "dwi_connectomes", ())):
        roles.append("qsirecon")
    if modality == "flair" and getattr(project, "flair_regional", False):
        roles.append("flair_regional")
    default = {"unifiedneuroprep": "unifiedneuroprep:0.1"}
    return [(role, images.get(role, default.get(role))) for role in roles]


def describe_image(project, role: str, ref: str | None, records: list[dict], cache_dir: Path | None) -> dict:
    if not ref:
        return {"role": role, "reference": None, "pinned": False, "version_hint": None, "runtime": None}
    entry = {"role": role, **image_reference(ref)}
    commands = [record.get("command") for record in records if _uses_image(record.get("command"), ref)]
    used = sorted({engine for engine in map(_engine_of, commands) if engine})
    entry["seen_in_run_records"] = bool(commands) or any(
        isinstance(item, list) and item[:1] == ["image"] and item[1:] in ([ref], [image_identity(ref)])
        for record in records for item in (record.get("inputs") or []))
    entry["runtime"] = used[0] if len(used) == 1 else (", ".join(used) if used else _current_runtime(project, ref))
    entry["runtime_source"] = "run records" if used else "this computer"
    found = re.search(r"\d+\.\d+(?:\.\d+)?", ref.rsplit("/", 1)[-1].split("@", 1)[0])
    entry["version_hint"] = found.group(0) if found else None
    entry["sha256"] = None
    pinned = bool(entry["immutable_digest"])
    is_file = ref.endswith((".sif", ".simg")) and not ref.startswith("docker://")
    if is_file:
        path = Path(ref).expanduser()
        entry["file_present"] = path.is_file()
        if path.is_file():
            entry["sha256"] = image_file_sha256(path, cache_dir)
            entry["size_bytes"] = path.stat().st_size
            pinned = True
    elif not ref.startswith("docker://") and entry["runtime"] in (None, "docker"):
        identity = docker_image_identity(ref)
        if identity:
            entry.update(identity)
            pinned = pinned or bool(identity.get("image_id") or identity.get("repo_digests"))
    entry["pinned"] = pinned
    return entry


def _qsirecon_edit(key: str) -> tuple[str, str, str]:
    from .dwi_recon import DSI_NEW, DSI_OLD, GRADIENT_NEW, GRADIENT_OLD
    return {"dsi_report_patch": ("dsi_studio.py", DSI_OLD, DSI_NEW),
            "shell_patch": ("gradients.py", GRADIENT_OLD, GRADIENT_NEW)}[key]


def applied_patches(project, modality: str, root: Path, records: list[dict]) -> list[dict]:
    """Source patches mounted into a tool image for this route, each with a SHA-256."""
    result: list[dict] = []
    if modality in ("smri", "fmri"):
        primary = [record for record in records if record.get("modality") == modality]
        seen = set()
        for record in primary:
            for item in record.get("fmriprep_patches") or []:
                name = Path(str(item.get("file", ""))).name
                if (name, item.get("sha256")) not in seen:
                    seen.add((name, item.get("sha256")))
                    result.append({"tool": "fMRIPrep", "name": name, "target": item.get("target"),
                                   "purpose": item.get("purpose"), "sha256": item.get("sha256"),
                                   "source": "run records"})
        image = (getattr(project, "images", None) or {}).get("fmriprep")
        if primary and not any("fmriprep_patches" in record for record in primary) and image:
            from .fmriprep_patches import fmriprep_patches
            for item in fmriprep_patches(image, modality, getattr(project, "fmriprep_patches", True)):
                result.append({"tool": "fMRIPrep", "name": Path(item["file"]).name, "target": item["target"],
                               "purpose": item["purpose"], "sha256": item["sha256"],
                               "source": "expected from the configuration (older run records do not list patches)"})
    if modality == "dwi":
        recon = [record for record in records if record.get("modality") == "qsirecon"]
        image = (getattr(project, "images", None) or {}).get("qsirecon") or ""
        folder = root / "work" / "qsirecon_patches" / hashlib.sha256(image.encode()).hexdigest()[:12]
        for key in ("dsi_report_patch", "shell_patch"):
            targets = sorted({target for record in recon for target in (record.get(key) or [])})
            if not targets:
                continue
            name, old, new = _qsirecon_edit(key)
            patched = folder / name
            result.append({"tool": "QSIRecon", "name": name, "target": targets[0],
                           "edit_sha256": hashlib.sha256((old + "\0" + new).encode()).hexdigest(),
                           "sha256": sha256_file(patched) if patched.is_file() else None,
                           "source": "run records; the patched module is the image's module with this edit"})
    return result


def _settings(project, modality: str) -> dict:
    """Project settings that change this route's results (paths shown as names only)."""
    get = lambda name, default=None: getattr(project, name, default)  # noqa: E731
    name_of = lambda path: Path(path).name if path else None  # noqa: E731
    settings: dict = {"accept_preflight": list(get("accept_preflight", ()) or ())}
    if modality in ("fmri", "dwi", "flair", "eeg"):   # copies left out by the plan change what is processed
        settings["duplicate_check"] = bool(get("duplicate_check", True))
    if modality in ("smri", "fmri"):
        from .fmriprep_patches import DEFAULT_FMRIPREP_ARGS
        args = get("fmriprep_args")
        settings.update({"fmriprep_patches_enabled": get("fmriprep_patches", True),
                         "fmriprep_fixed_args": list(DEFAULT_FMRIPREP_ARGS),
                         "fmriprep_args": [_visible(item) for item in args] if args is not None else "default"})
    if modality == "fmri":
        settings.update({"task": get("fmri_task"), "atlas_space": get("fmri_atlas_space"),
                         "atlas_dir": name_of(get("fmri_atlas_dir")),
                         "fc_denoising": _fc_denoising() if get("fmri_atlas_dir") else None})
    if modality == "dwi":
        spec = get("recon_spec")
        is_file = bool(spec) and str(spec).endswith((".json", ".yaml", ".yml"))
        settings.update({"output_resolution_mm": get("dwi_output_resolution"),
                         "unshelled_hmc_model": get("dwi_unshelled_hmc_model"),
                         "recon_spec": _visible(spec) if spec else None,
                         "recon_spec_sha256": sha256_file(Path(spec)) if is_file and Path(spec).is_file() else None,
                         "connectomes": list(get("dwi_connectomes", ()) or ()),
                         "atlas_dir": name_of(get("dwi_atlas_dir")),
                         "freesurfer_reused": bool(get("dwi_fs_subjects_dir")),
                         "fs_reuse_check": get("dwi_fs_reuse_check", True),
                         "syn_sdc_sessions": len(get("dwi_syn_sdc_sessions", ()) or ())})
    if modality in ("fmri", "dwi"):
        sdc = get(modality + "_sdc")  # the per-site SDC plan keys (sdc_plan.py)
        if sdc is not None:
            settings["sdc_plan"] = {"sdc_mixed": sdc.mixed, "sdc_keep_sites": list(sdc.keep_sites),
                                    "sdc_site_nosdc": sdc.site_nosdc if isinstance(sdc.site_nosdc, str)
                                    else list(sdc.site_nosdc), "sdc_max_fraction": sdc.max_fraction}
    if modality == "flair":
        settings.update({"regional": get("flair_regional", False), "atlas_dir": name_of(get("flair_atlas_dir"))})
    if modality == "eeg":
        settings.update({key: get("eeg_" + key) for key in ("runtime", "event_column", "montage", "ica", "source",
                                                            "source_atlas", "line_freq", "reference")})
        settings.update({"open_labels": list(get("eeg_open_labels", ()) or ()),
                         "closed_labels": list(get("eeg_closed_labels", ()) or ())})
    return settings


@lru_cache(maxsize=1)
def _fc_denoising() -> dict:
    """Denoising constants of the FC script, read without executing it."""
    script = REPO / "pipelines/fmri/02_denoise_roi_fc/denoise_roi_fc.py"
    if not script.is_file():
        return {}
    values: dict = {}
    for node in ast.parse(script.read_text(encoding="utf-8")).body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                and node.targets[0].id in _DENOISE_KEYS):
            try:
                values[node.targets[0].id.lower()] = ast.literal_eval(node.value)
            except ValueError:
                pass
    values["script_sha256"] = sha256_file(script)
    values["note"] = "defaults of the FC script; each run's denoise_settings.json lists the confounds used"
    return values


def _run_summary(modality: str, root: Path, records: list[dict]) -> dict:
    if modality == "eeg":
        done = [item for item in records if item.get("status") == "success"]
        fingerprinted = [item for item in done if (item.get("provenance") or {}).get("files")
                         and (item.get("provenance") or {}).get("code_sha256")]
        settings = (root / "eeg_settings.json").is_file()
        return {"records": len(records), "complete": len(done), "primary_complete": len(done),
                "with_inputs_fingerprint": len(fingerprinted),
                "with_command": len(done) if settings else 0,
                "commands_recorded_in": "eeg/eeg_settings.json with each recording's code SHA-256" if settings else None,
                "time_range": _time_range(records)}
    complete = [item for item in records if item.get("status") == "complete"]
    commanded = [item for item in complete if item.get("command")]
    primary = [item for item in complete if item.get("modality") == modality]
    return {"records": len(records), "complete": len(complete), "primary_complete": len(primary),
            "with_inputs_fingerprint": sum(bool(item.get("inputs")) for item in complete),
            "with_command": len(commanded),
            "commanded_without_inputs": sum(not item.get("inputs") for item in commanded),
            "primary_without_command": sum(not item.get("command") for item in primary),
            "primary_without_inputs": sum(not item.get("inputs") for item in primary),
            "commands_recorded_in": f"{modality}/qc/*.json (field 'command')" if commanded else None,
            "time_range": _time_range(records)}


def _reproduced(project) -> dict:
    """Latest researcher decision per modality for the review target 'reproduced'."""
    path = Path(getattr(project, "output")) / "qc_reviews.json"
    result: dict = {}
    try:
        events = json.loads(path.read_text(encoding="utf-8")).get("events", []) if path.is_file() else []
    except (OSError, ValueError, AttributeError):
        events = []
    for event in events:
        if isinstance(event, dict) and event.get("kind") == "human_decision" and \
                event.get("target") == REPRODUCED_TARGET:
            result[event.get("modality")] = {"decision": event.get("decision"), "recorded_at": event.get("created_at"),
                                             "note": event.get("note", "")[:500]}
    return result


def modality_provenance(project, modality: str) -> dict:
    """Images, patches, settings, run summary and reproducibility level of one route."""
    output = Path(getattr(project, "output"))
    root = output / modality
    records = _eeg_summaries(root) if modality == "eeg" else _records(root)
    command_records = [] if modality == "eeg" else records
    images = [describe_image(project, role, ref, command_records, output / "metadata")
              for role, ref in modality_images(project, modality)]
    configured = {ref for _, ref in modality_images(project, modality) if ref}
    in_records = {item[1] for record in command_records for item in (record.get("inputs") or [])
                  if isinstance(item, list) and len(item) == 2 and item[0] == "image" and isinstance(item[1], str)}
    section = {
        "modality": modality,
        "known_route": modality in KNOWN_ROUTES,
        "images": images,
        "images_in_records_not_configured": sorted(image_reference(ref)["reference"]
                                                   for ref in in_records - configured),
        "patches": applied_patches(project, modality, root, records),
        "settings": _settings(project, modality),
        "runs": _run_summary(modality, root, records),
        "reproduced": _reproduced(project).get(modality),
    }
    section["reproducibility"] = assess(section, environment(project))
    return scrub(section)


# ---------- levels ----------

def assess(section: dict, env: dict) -> dict:
    """Highest level whose conditions all hold, a one-line reason and what the next level still needs."""
    runs = section.get("runs") or {}
    missing: dict[int, list[str]] = {level: [] for level in range(1, 6)}
    if not runs.get("records"):
        missing[1].append("no run records or results yet: process the route first")
    if not section.get("known_route", True):
        missing[2].append("the container images of this route are not described by the provenance writer")
    code = (env.get("unifiedneuroprep") or {}).get("code") or {}
    if not code.get("source_sha256") and not code.get("git_commit"):
        missing[2].append("no UnifiedNeuroPrep code fingerprint")
    versions = (env.get("container_runtime") or {}).get("versions") or {}
    for image in section.get("images", []):
        role = image.get("role")
        if not image.get("reference"):
            missing[2].append(f"[images].{role} is not configured")
            continue
        if not image.get("version_hint") and not image.get("pinned"):
            missing[2].append(f"{role} image reference carries no version (tag or file name)")
        engine = image.get("runtime")
        if not engine:
            missing[2].append(f"no container runtime found for {role}; its version is not recorded")
        elif any(versions.get(name, "unavailable") == "unavailable" for name in engine.split(", ")):
            missing[2].append(f"{engine} version unavailable on this computer")
        if image.get("file_present") is False:
            missing[3].append(f"{role} image file is missing, so it cannot be hashed")
        elif not image.get("pinned"):
            missing[3].append(f"pin {role}: use a local .sif/.simg (hashed) or a digest reference (name@sha256:...)"
                              + ("; docker image inspect gave no ID" if image.get("runtime") == "docker" else ""))
    if section.get("modality") == "eeg" and not section.get("images") and runs.get("records"):
        missing[3].append("EEG ran in host Python; run it in a container image to pin the environment")
    unhashed = [patch.get("name") for patch in section.get("patches", [])
                if not (patch.get("sha256") or patch.get("edit_sha256"))]
    if unhashed:
        missing[3].append("patches without SHA-256: " + ", ".join(map(str, unhashed)))
    if section.get("images_in_records_not_configured"):
        missing[3].append("run records used image(s) that are no longer configured: "
                          + ", ".join(section["images_in_records_not_configured"]))
    if not runs.get("primary_complete"):
        missing[4].append("no complete main tool run record")
    for key, text in (("primary_without_inputs", "main run record(s) without an input fingerprint"),
                      ("primary_without_command", "main run record(s) without the exact command"),
                      ("commanded_without_inputs", "run record(s) with a command but no input fingerprint")):
        if runs.get(key):
            missing[4].append(f"{runs[key]} {text}")
    if section.get("modality") == "eeg" and runs.get("complete"):
        if runs.get("with_inputs_fingerprint", 0) < runs["complete"]:
            missing[4].append(f"{runs['complete'] - runs.get('with_inputs_fingerprint', 0)} EEG recording(s) "
                              "without an input fingerprint")
        if not runs.get("with_command"):
            missing[4].append("eeg_settings.json is missing")
    reproduced = section.get("reproduced") or {}
    if reproduced.get("decision") != "accept":
        missing[5].append(f"a researcher records a matching rerun: ./run.sh review <project.toml> --modality "
                          f"{section.get('modality')} --target {REPRODUCED_TARGET} --decision accept --note \"...\"")
    level = 0
    for candidate in range(1, 6):
        if missing[candidate]:
            break
        level = candidate
    following = missing.get(level + 1, [])
    return {"level": level, "label": LEVELS[level], "reason": REASONS[level],
            "missing_for_next": following, "scale": "0-5; see docs/REPRODUCIBILITY.md"}


def reproducibility_line(modality: str, result: dict | None) -> str:
    """One console line, e.g. 'fmri   reproducibility 3/5 pinned, integrity verified; next: ...'."""
    if not result or result.get("level") is None:
        return f"{modality:6} reproducibility not assessed" + (f" ({result['error']})" if result and
                                                              result.get("error") else "")
    text = f"{modality:6} reproducibility {result['level']}/5 {result['label']}"
    if result.get("integrity_verified"):  # package files re-read and matched checksums.json (not a level)
        text += ", integrity verified"
    if result.get("missing_for_next"):
        extra = len(result["missing_for_next"]) - 1
        text += f"; next: {result['missing_for_next'][0]}" + (f" (+{extra} more)" if extra > 0 else "")
    return text
