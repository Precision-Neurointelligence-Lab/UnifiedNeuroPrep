"""./run.sh images: list, fetch and build the container images a project needs.

    images list  <project.toml> [--route R] [--cache DIR] [--hash] [--json]       read-only
    images fetch <project.toml> [--route R ...] [--cache DIR] [--dry-run] [--write-config] [--force] [--verify]
                 [--offline]
    images build eeg [<project.toml>] [--cache DIR] [--dry-run] [--force]

Apptainer: `apptainer pull <cache>/<name>_<tag>.sif docker://<image>` into the image cache ([execution].image_cache,
default <output>/images; never inside the input). The pull writes a temporary file that is renamed only after it
is complete, then `<sif>.sha256` and a small JSON record (source, tag, digest when the registry reports it, size,
date, tool version) are written next to it. A file whose record matches its size and modification time counts as
verified and is not pulled again (--verify recomputes the SHA-256 first). Docker: `docker pull`, and the image ID
is recorded in the cache folder.

The included environment (EEG, fMRI FC, DICOM; containers/Dockerfile) is not in a registry. Docker builds it with
`docker build`; for Apptainer, `images build eeg` translates containers/Dockerfile into a temporary definition file
and runs `apptainer build`, then `apptainer build --fakeroot`.
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import datetime
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
import urllib.error
import urllib.parse
import urllib.request

from .runtimes import apptainer_command, engine_available

SIF_SUFFIXES = (".sif", ".simg")
SHARED_IMAGE = "unifiedneuroprep:0.1"  # same value as init_project.SHARED_IMAGE (built, not pulled)
SHARED_NAME = "unifiedneuroprep"
TIMEOUT = 5  # seconds for local status queries and each registry request
CHUNK = 4 * 1024 * 1024
SIF_MAGIC = b"SIF_MAGIC"
PURPOSE = {"fmriprep": "fMRIPrep", "qsiprep": "QSIPrep", "qsirecon": "QSIRecon", "lstai": "LST-AI",
           "unifiedneuroprep": "included environment (fMRI FC)", "eeg": "included environment (EEG)",
           "flair_regional": "FSL + FreeSurfer environment (FLAIR regional)"}
DOCKER_BUILD_HINT = ("build it on a computer with Docker: docker build -f containers/Dockerfile -t "
                     f"{SHARED_IMAGE} . && docker save {SHARED_IMAGE} -o unifiedneuroprep.tar; copy the tar here "
                     "and convert it: apptainer build unifiedneuroprep_0.1.sif docker-archive://unifiedneuroprep.tar")


# ---------------------------------------------------------------- references and paths

def is_file_reference(reference: str) -> bool:
    return reference.endswith(SIF_SUFFIXES) or reference.startswith(("/", "./", "../", "~"))


def kind_of(reference: str) -> str:
    """unset, file (a local image file), build (the included environment) or registry."""
    if not reference:
        return "unset"
    if is_file_reference(reference):
        return "file"
    if reference.removeprefix("docker://") == SHARED_IMAGE:
        return "build"
    return "registry"


def parse_reference(reference: str) -> dict:
    """registry, repository, tag and digest of a Docker image reference (docker:// prefix allowed)."""
    ref = reference.removeprefix("docker://")
    digest = ""
    if "@" in ref:
        ref, digest = ref.split("@", 1)
    first, _, rest = ref.partition("/")
    if rest and ("." in first or ":" in first or first == "localhost"):
        registry, path = first, rest
    else:
        registry, path = "docker.io", ref
    slash, colon = path.rfind("/"), path.rfind(":")
    repository, tag = (path[:colon], path[colon + 1:]) if colon > slash else (path, "")
    if registry == "docker.io" and "/" not in repository:
        repository = "library/" + repository
    if not repository or not re.fullmatch(r"[a-z0-9]+(?:[._/-][a-z0-9]+)*", repository):
        raise ValueError(f"not a container image name: {reference}")
    return {"registry": registry, "repository": repository, "tag": tag or ("" if digest else "latest"),
            "digest": digest}


def sif_name(reference: str) -> str:
    """<name>_<tag>.sif, e.g. nipreps/fmriprep:25.1.3 -> fmriprep_25.1.3.sif (digest pins add sha256-<12>)."""
    parts = parse_reference(reference)
    stem = parts["repository"].rsplit("/", 1)[-1]
    labels = [parts["tag"]] if parts["tag"] else []
    if parts["digest"]:
        labels.append("sha256-" + parts["digest"].split(":", 1)[-1][:12])
    return re.sub(r"[^A-Za-z0-9._-]", "-", "_".join([stem, *labels])) + ".sif"


def image_cache(project, override: Path | None = None) -> Path:
    """--cache, else [execution].image_cache, else <output>/images; never inside the input."""
    if override is not None:
        cache = Path(override).expanduser().resolve()
    else:
        cache = getattr(project, "image_cache", None) or project.output / "images"
    if cache == project.bids or project.bids in cache.parents:
        raise ValueError(f"the image cache {cache} is inside the input folder; choose a folder outside it")
    return cache


def docker_record_path(cache: Path, reference: str) -> Path:
    return cache / ("docker_" + sif_name(reference).removesuffix(".sif") + ".json")


# ---------------------------------------------------------------- project images

@dataclass
class Item:
    name: str                       # [images] key, or "eeg" for [eeg].image
    reference: str
    routes: list[str] = field(default_factory=list)
    engine: str | None = None       # docker, apptainer or None (no runtime)
    kind: str = "registry"
    needed: bool = True             # False when no route that uses it will run now
    reasons: list[str] = field(default_factory=list)  # "<route>: <why needed or not>"

    @property
    def config_key(self) -> str:
        return "eeg.image" if self.name == "eeg" else f"images.{self.name}"


def _docker_daemon() -> bool:
    try:
        return subprocess.run(["docker", "info", "--format", "{{.ServerVersion}}"], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def fetch_engine(project, reference: str, name: str = "") -> str | None:
    """The runtime that would run (and so should fetch) this image; Apptainer when Docker has no daemon."""
    from .local import runtime
    if name == "eeg" and project.eeg_runtime in ("docker", "apptainer"):
        return project.eeg_runtime if engine_available(project.eeg_runtime) else None
    engine = runtime(project, reference or None)
    if (engine == "docker" and project.container_runtime == "auto" and engine_available("apptainer")
            and not _docker_daemon()):
        return "apptainer"
    return engine


def image_routes(project) -> dict[str, tuple[str, list[str]]]:
    """name -> (configured reference, routes using it) for every configured route; no runtime queries.
    A route that needs no container (EEG with runtime = "python") adds nothing."""
    from .local import IMAGE_KEY
    found: dict[str, tuple[str, list[str]]] = {}

    def add(name: str, reference: str | None, route: str) -> None:
        entry = found.setdefault(name, (reference or "", []))
        if route not in entry[1]:
            entry[1].append(route)

    for modality in project.modalities:
        if modality in IMAGE_KEY:
            add(IMAGE_KEY[modality], project.images.get(IMAGE_KEY[modality]), modality)
        if modality == "dwi" and project.recon_spec:
            add("qsirecon", project.images.get("qsirecon"), modality)
        if modality == "fmri" and project.fmri_atlas_dir:
            add(SHARED_NAME, project.images.get(SHARED_NAME, SHARED_IMAGE), modality)
        if modality == "flair" and project.flair_regional:
            add("flair_regional", project.images.get("flair_regional"), modality)
        if modality == "eeg" and project.eeg_runtime != "python":
            add("eeg", project.eeg_image, modality)
    return found


def _as_fetched(project, items: list[Item]):
    """The project as if every registry or included image were already local, so the plan shows which routes
    would run once the images are there (a route blocked only by a missing image still counts as needed)."""
    from dataclasses import replace
    images, eeg_image = dict(project.images), project.eeg_image
    for item in items:
        if item.kind not in ("registry", "build") or item.engine is None:
            continue
        bare = item.reference.removeprefix("docker://")
        stand_in = "docker://" + bare if item.engine == "apptainer" else bare
        if item.name == "eeg":
            eeg_image = stand_in
        else:
            images[item.name] = stand_in
    return replace(project, images=images, eeg_image=eeg_image)


def route_needs(project, repo: Path | None = None, rows=None, *, quick=False, items=None) -> dict[str, tuple]:
    """route -> (needed, reason) for the built-in routes of the project.

    A route needs its images when the plan would run it and at least one of its units is not complete yet.
    quick=True (doctor) skips the plan's pre-flight checks and stops at the first unfinished unit."""
    from .extensions import load_extensions
    from .inventory import discover
    from .scheduler import eligible_rows, stage_units, unit_complete
    from .workflow import BACKENDS, Stage, make_plan
    repo = repo or Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2]))
    if rows is None:
        rows = discover(project.bids, load_extensions(repo))
    if quick:
        stages = []
        for route in project.modalities:
            if route in BACKENDS:
                count = len(eligible_rows(project, route, rows))
                stages.append(Stage(route, count, "ready" if count else "skip", "" if count else
                                    "no eligible BIDS sessions"))
    else:
        if items is None:
            items = project_items(project, need=False)
        stages = make_plan(_as_fetched(project, items), rows, repo, write_tables=False)
    needs: dict[str, tuple] = {}
    for stage in stages:
        if stage.modality not in BACKENDS:
            continue
        if stage.status == "skip":
            needs[stage.modality] = (False, stage.reason or "nothing to process")
            continue
        if stage.status == "blocked":
            needs[stage.modality] = (False, "blocked: " + stage.reason[:160])
            continue
        units = stage_units(project, stage, rows)
        pending = 0
        for unit in units:
            if not unit_complete(project, unit, rows):
                pending += 1
                if quick:
                    break
        if units and not pending:
            needs[stage.modality] = (False, f"outputs already complete ({len(units)} unit(s))")
        elif quick:
            needs[stage.modality] = (True, "has unfinished units")
        else:
            needs[stage.modality] = (True, f"{pending} of {len(units)} unit(s) to process")
    return needs


def project_items(project, routes: list[str] | None = None, *, need=True, repo=None, rows=None,
                  needs: dict | None = None) -> list[Item]:
    """Every image the configured routes use. need=True marks which are needed now (route_needs); routes filters
    by route or image name (ValueError when a name matches nothing)."""
    items = [Item(name, reference, list(used)) for name, (reference, used) in image_routes(project).items()]
    if routes:
        unknown = [r for r in routes if not any(r == i.name or r in i.routes for i in items)]
        if unknown:
            known = sorted({*(i.name for i in items), *(route for item in items for route in item.routes)})
            raise ValueError(f"--route {', '.join(unknown)}: no image for it in this project "
                             f"(choose from {', '.join(known) or 'none'})")
        items = [i for i in items if i.name in routes or set(i.routes) & set(routes)]
    for item in items:
        item.kind = kind_of(item.reference)
        item.engine = fetch_engine(project, item.reference, item.name)
    if need:
        if needs is None:
            everything = items if not routes else project_items(project, need=False)
            needs = route_needs(project, repo, rows, items=everything)
        for item in items:
            states = [(route, *needs.get(route, (False, "route not in the plan"))) for route in item.routes]
            item.needed = any(needed for _, needed, _ in states)
            item.reasons = [f"{route}: {reason}" for route, _, reason in states]
    return items


def is_missing(item: Item, cache: Path, docker_cache=None) -> bool:
    """True when a registry or included image has no local copy that the runtime would use (no network)."""
    if item.kind not in ("registry", "build") or item.engine is None:
        return False
    if item.engine == "apptainer":
        target = cache / sif_name(item.reference)
        source = "containers/Dockerfile" if item.kind == "build" else \
            "docker://" + item.reference.removeprefix("docker://")
        return not (target.is_file() and verified(target, source))
    if item.kind == "build":
        return False  # Docker builds the included environment automatically on first use
    check = docker_cache or (lambda reference: _docker_inspect(reference) is not None)
    return not check(item.reference.removeprefix("docker://"))


def fetch_commands(config: str, items: list[Item]) -> list[str]:
    """The one-line commands that get the given (missing, needed) images."""
    commands = []
    pulls = [i for i in items if not (i.kind == "build" and i.engine == "apptainer")]
    if pulls:
        routes = list(dict.fromkeys(route for item in pulls for route in item.routes))
        commands.append(f"./run.sh images fetch {config} " + " ".join(f"--route {route}" for route in routes))
    if any(i.kind == "build" and i.engine == "apptainer" for i in items):
        commands.append(f"./run.sh images build eeg {config}")
    return commands


def plan_note(project, config: str, rows, repo: Path | None = None) -> list[str]:
    """Lines for the plan output: missing images that routes about to run still need, and the commands."""
    try:
        cache = image_cache(project)
        items = project_items(project, need=False)
        missing = [item for item in items if is_missing(item, cache)]
        if not missing:
            return []
        needs = route_needs(project, repo, rows, items=items)
    except (OSError, ValueError):
        return []
    lines = []
    for item in missing:
        states = [needs.get(route, (False, "")) for route in item.routes]
        item.needed = any(needed for needed, _ in states)
    wanted = [item for item in missing if item.needed]
    if not wanted:
        return []
    lines.append("images: not available locally yet, needed by routes this run will process: " +
                 ", ".join(f"{item.name} ({item.reference}; {', '.join(item.routes)})" for item in wanted))
    if getattr(project, "auto_fetch_images", False):
        lines.append("        [execution].auto_fetch_images = true: run fetches them before it starts")
    for command in fetch_commands(config, wanted):
        lines.append(f"        get them with: {command}")
    return lines


def image_identity(image: str) -> str:
    """The name a run record uses for an image: a .sif written by images fetch counts as its registry source, so
    switching [images] from docker://<image> to the fetched copy does not make finished units look changed."""
    if not image.endswith(SIF_SUFFIXES):
        return image
    path = Path(image).expanduser()
    record = read_record(path) if path.is_file() else None
    source = (record or {}).get("source", "")
    if source.startswith("docker://") and record.get("file") == path.name and recorded_sha256(path):
        return source
    return image


# ---------------------------------------------------------------- files, hashes, records

def human(size: float | None) -> str:
    if size is None:
        return "unknown"
    if size >= 1024**3:
        return f"{size / 1024**3:.1f} GiB"
    return f"{size / 1024**2:.0f} MiB"


def free_bytes(path: Path) -> int | None:
    for candidate in (path, *path.parents):
        if candidate.is_dir():
            try:
                return shutil.disk_usage(candidate).free
            except OSError:
                return None
    return None


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(CHUNK), b""):
            digest.update(block)
    return digest.hexdigest()


def looks_like_sif(path: Path) -> bool:
    try:
        with path.open("rb") as stream:
            return SIF_MAGIC in stream.read(64)
    except OSError:
        return False


def record_path(sif: Path) -> Path:
    return sif.with_name(sif.name + ".json")


def sidecar_path(sif: Path) -> Path:
    return sif.with_name(sif.name + ".sha256")


def read_record(sif: Path) -> dict | None:
    try:
        return json.loads(record_path(sif).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def recorded_sha256(sif: Path) -> str:
    """The hash in <sif>.sha256 when the record matches the file's size and modification time, else ""."""
    record = read_record(sif)
    try:
        stat = sif.stat()
        text = sidecar_path(sif).read_text(encoding="utf-8").split()
    except OSError:
        return ""
    if not record or not text or record.get("size_bytes") != stat.st_size or \
            record.get("mtime_ns") != stat.st_mtime_ns or record.get("sha256") != text[0]:
        return ""
    return text[0]


def verified(sif: Path, source: str | None = None, recompute: bool = False) -> bool:
    """True when sif has a matching record (and source, when given); recompute also rehashes the file."""
    known = recorded_sha256(sif)
    if not known or (source is not None and (read_record(sif) or {}).get("source") != source):
        return False
    return not recompute or sha256_file(sif) == known


def write_record(sif: Path, sha: str, record: dict) -> None:
    stat = sif.stat()
    record = {**record, "file": sif.name, "sha256": sha, "size_bytes": stat.st_size, "mtime_ns": stat.st_mtime_ns,
              "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
    for path, text in ((sidecar_path(sif), f"{sha}  {sif.name}\n"),
                       (record_path(sif), json.dumps(record, indent=1, sort_keys=True) + "\n")):
        temporary = path.with_name(f".{path.name}.part")
        temporary.write_text(text, encoding="utf-8")
        temporary.replace(path)


def tool_version(binary: str) -> str:
    try:
        result = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=TIMEOUT, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return ((result.stdout or result.stderr or "").strip().splitlines() or [""])[0][:120]


# ---------------------------------------------------------------- registry (digest and size, optional)

_ACCEPT = ", ".join(("application/vnd.oci.image.index.v1+json",
                     "application/vnd.docker.distribution.manifest.list.v2+json",
                     "application/vnd.oci.image.manifest.v1+json",
                     "application/vnd.docker.distribution.manifest.v2+json"))
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


def _get_json(url: str, token: str | None, timeout: float) -> tuple[dict, dict]:
    headers = {"Accept": _ACCEPT, "User-Agent": "unifiedneuroprep-images"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as response:
        return dict(response.headers.items()), json.loads(response.read(4_000_000))


def _token(challenge: str, timeout: float) -> str | None:
    fields = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    if not challenge.lower().startswith("bearer") or "realm" not in fields:
        return None
    query = urllib.parse.urlencode({key: fields[key] for key in ("service", "scope") if key in fields})
    request = urllib.request.Request(fields["realm"] + ("?" + query if query else ""),
                                     headers={"User-Agent": "unifiedneuroprep-images"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        data = json.loads(response.read(1_000_000))
    return data.get("token") or data.get("access_token")


def registry_info(reference: str, timeout: float = TIMEOUT) -> dict | None:
    """{"digest", "size"} of a public registry image (anonymous token), or None when not obtainable.

    size is the compressed size of the linux image for this machine's architecture (config + layers)."""
    try:
        parts = parse_reference(reference)
        host = "registry-1.docker.io" if parts["registry"] == "docker.io" else parts["registry"]
        base = f"https://{host}/v2/{parts['repository']}/manifests/"
        token = None
        try:
            headers, manifest = _get_json(base + (parts["digest"] or parts["tag"]), None, timeout)
        except urllib.error.HTTPError as exc:
            if exc.code != 401:
                return None
            token = _token(exc.headers.get("WWW-Authenticate", ""), timeout)
            if not token:
                return None
            headers, manifest = _get_json(base + (parts["digest"] or parts["tag"]), token, timeout)
        lower = {key.lower(): value for key, value in headers.items()}
        digest = parts["digest"] or lower.get("docker-content-digest", "")
        if "manifests" in manifest:
            arch = _ARCH.get(platform.machine().lower(), "amd64")
            chosen = next((entry for entry in manifest["manifests"]
                           if entry.get("platform", {}).get("os") == "linux"
                           and entry.get("platform", {}).get("architecture") == arch), None)
            if chosen is None:
                return {"digest": digest, "size": None}
            _, manifest = _get_json(base + chosen["digest"], token, timeout)
        layers = manifest.get("layers") or []
        size = sum(int(layer.get("size", 0)) for layer in layers) + int(manifest.get("config", {}).get("size", 0))
        return {"digest": digest, "size": size or None}
    except (OSError, ValueError, KeyError, TypeError, urllib.error.URLError):
        return None


# ---------------------------------------------------------------- error explanations

PROBLEMS = (
    ("no space", ("no space left", "disk quota", "quota exceeded", "not enough space", "file too large"),
     "free space, or fetch into a larger folder with --cache DIR (or [execution].image_cache); Apptainer also "
     "needs room in APPTAINER_CACHEDIR and APPTAINER_TMPDIR (when unset, images fetch/build put both inside the "
     "image cache): point them at a large folder"),
    ("permission", ("permission denied", "read-only file system", "operation not permitted", "not permitted"),
     "choose a folder you can write with --cache DIR (or [execution].image_cache)"),
    ("no network", ("could not resolve", "no such host", "temporary failure in name resolution", "network is "
                    "unreachable", "connection refused", "connection reset", "i/o timeout", "timed out", "timeout",
                    "tls handshake", "dial tcp", "proxyconnect", "no route to host"),
     "run the fetch where the internet is reachable (on clusters often a login or data-transfer node), or copy "
     "the .sif from another computer and set its path in [images]"),
    ("registry", ("manifest unknown", "not found", "unauthorized", "denied", "toomanyrequests", "rate limit",
                  "pull access denied", "repository does not exist"),
     "check the image name and tag in project.toml; for a rate limit, wait or log in to the registry "
     "(apptainer registry login / docker login)"),
)


def explain(text: str) -> tuple[str, str]:
    """(problem, fix hint) for a failed pull or build from its output."""
    lower = text.lower()
    for problem, needles, hint in PROBLEMS:
        if any(needle in lower for needle in needles):
            return problem, hint
    return "failed", "see the tool output above; rerun with --dry-run to check paths and free space"


def _run_streamed(command: list[str], cwd: Path | None = None, out=None, env: dict | None = None) -> tuple[int, str]:
    """Run command with its output shown as it arrives; (exit code, last lines of output)."""
    out = out or sys.stdout
    tail: list[str] = []
    try:
        process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                   errors="replace", env=env)
    except OSError as exc:
        return 127, f"{command[0]}: {exc.strerror or exc}"
    assert process.stdout is not None
    with process.stdout:
        for line in process.stdout:
            print("    " + line.rstrip(), file=out, flush=True)
            tail = (tail + [line.rstrip()])[-40:]
    return process.wait(), "\n".join(tail)


# ---------------------------------------------------------------- listing

def describe(project, items: list[Item], cache: Path, hash_files: bool = False) -> list[dict]:
    rows = []
    docker_up = None
    for item in items:
        row = {"name": item.name, "config_key": item.config_key, "routes": item.routes, "reference": item.reference,
               "kind": item.kind, "runtime": item.engine, "needed": item.needed, "need_reasons": item.reasons,
               "present": False, "readable": None, "size_bytes": None,
               "sha256": None, "path": None, "fetch_target": None, "status": ""}
        if item.kind == "unset":
            row["status"] = f"[{item.config_key}] is not set"
        elif item.kind == "file":
            path = Path(item.reference).expanduser()
            row["path"] = str(path)
            if not path.is_file():
                row["status"] = "file not found"
            else:
                row["present"] = True
                row["readable"] = os.access(path, os.R_OK)
                row["size_bytes"] = path.stat().st_size
                row["sha256"] = recorded_sha256(path) or (sha256_file(path) if hash_files and row["readable"]
                                                          else None)
                row["status"] = "present, readable" if row["readable"] else "present, NOT readable by this user"
        elif item.engine == "docker":
            reference = item.reference.removeprefix("docker://")
            if docker_up is None:
                docker_up = _docker_daemon()
            if not docker_up:
                row["status"] = "Docker daemon not reachable; local cache not checked"
            else:
                row["present"] = _docker_inspect(reference) is not None
                row["status"] = ("in the local Docker cache" if row["present"] else
                                 "built automatically on first use" if item.kind == "build" else
                                 "not in the local Docker cache")
            row["fetch_target"] = f"docker image {reference}"
        elif item.engine == "apptainer":
            target = cache / sif_name(item.reference)
            row["fetch_target"] = str(target)
            if target.is_file():
                row["present"] = True
                row["path"] = str(target)
                row["readable"] = os.access(target, os.R_OK)
                row["size_bytes"] = target.stat().st_size
                row["sha256"] = recorded_sha256(target) or (sha256_file(target) if hash_files else None)
                row["status"] = ("fetched (verified record)" if recorded_sha256(target) else
                                 "a file exists at the fetch path but has no matching record")
                row["status"] += "; project.toml still names the registry image"
            else:
                row["status"] = ("not built (./run.sh images build eeg)" if item.kind == "build" else
                                 "not fetched (Apptainer would pull it on first use)")
        else:
            row["status"] = "no container runtime (Docker or Apptainer) found"
        rows.append(row)
    return rows


def render_list(project, rows: list[dict], cache: Path) -> str:
    free = free_bytes(cache)
    lines = [f"Images for {project.name}: cache {cache} ({human(free)} free)", ""]
    labels = {"registry": "registry name", "file": "local file", "build": "included environment (built locally)",
              "unset": "not set"}
    for row in rows:
        lines.append(f"{row['name']}  (routes: {', '.join(row['routes'])}; [{row['config_key']}])")
        lines.append(f"  configured  {row['reference'] or '-'}  [{labels[row['kind']]}]")
        lines.append(f"  needed      {'yes' if row['needed'] else 'no'} ({'; '.join(row['need_reasons'])})")
        lines.append(f"  runtime     {row['runtime'] or 'none found'}")
        lines.append(f"  status      {row['status']}")
        if row["size_bytes"] is not None:
            lines.append(f"  size        {human(row['size_bytes'])}")
        if row["present"] and (row["kind"] == "file" or row["runtime"] == "apptainer"):
            lines.append("  sha256      " + (row["sha256"] or "not recorded (--hash computes it)"))
        if row["fetch_target"] and row["kind"] != "file":
            lines.append(f"  fetch to    {row['fetch_target']}")
    return "\n".join(lines) + "\n"


def _docker_inspect(reference: str) -> dict | None:
    try:
        result = subprocess.run(["docker", "image", "inspect", reference], capture_output=True, text=True,
                                timeout=TIMEOUT * 4, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode:
        return None
    try:
        data = json.loads(result.stdout)
        return data[0] if isinstance(data, list) and data else {}
    except ValueError:
        return {}


# ---------------------------------------------------------------- fetch

@dataclass
class Result:
    name: str
    status: str                 # fetched, present, would-fetch, failed
    detail: str = ""
    hint: str = ""
    path: str = ""              # local .sif path or Docker tag the config should name
    keys: list[str] = field(default_factory=list)


class Fetcher:
    def __init__(self, project, cache: Path, *, dry_run=False, force=False, recompute=False, offline=False,
                 repo: Path | None = None, out=None):
        self.project, self.cache, self.dry_run, self.force = project, cache, dry_run, force
        self.recompute, self.offline, self.out = recompute, offline, out or sys.stdout
        self.repo = repo or Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2]))
        self.estimates: list[int] = []
        self.unknown_estimate = False

    def say(self, text: str = "") -> None:
        print(text, file=self.out, flush=True)

    def info(self, reference: str) -> dict | None:
        return None if self.offline else registry_info(reference)

    def ensure_cache(self) -> str:
        """"" when the cache folder exists or was created and is writable, else the reason."""
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            return exc.strerror or str(exc)
        return "" if os.access(self.cache, os.W_OK | os.X_OK) else "no write permission"

    # -- one image
    def fetch(self, item: Item) -> Result:
        result = Result(item.name, "failed", keys=[item.config_key])
        if item.kind == "unset":
            result.detail = f"[{item.config_key}] is not set ({PURPOSE.get(item.name, item.name)})"
            result.hint = "set the image in project.toml or run ./run.sh init again"
            return result
        if item.kind == "file":
            path = Path(item.reference).expanduser()
            if path.is_file() and os.access(path, os.R_OK):
                return Result(item.name, "present", f"local file {path} ({human(path.stat().st_size)}); "
                              "nothing to fetch", path=str(path), keys=[item.config_key])
            result.detail = f"{path}: " + ("not readable by this user" if path.is_file() else "file not found")
            result.hint = ("fix the permissions" if path.is_file() else
                           "copy the image there, or set a registry name (for example docker://<image>:<tag>) "
                           "in project.toml and fetch again")
            return result
        if item.engine is None:
            result.detail = "no container runtime found"
            result.hint = ("install or load Apptainer (shared systems, e.g. module load apptainer) or Docker "
                           "(workstations)")
            return result
        if item.kind == "build":
            if item.engine == "docker":
                return self.docker_build(item, result)
            return build_shared(self.project, self.cache, dry_run=self.dry_run, force=self.force, repo=self.repo,
                                out=self.out, keys=[item.config_key], name=item.name)
        if item.engine == "docker":
            return self.docker_pull(item, result)
        return self.apptainer_pull(item, result)

    def apptainer_pull(self, item: Item, result: Result) -> Result:
        reference = item.reference.removeprefix("docker://")
        source = "docker://" + reference
        target = self.cache / sif_name(reference)
        result.path = str(target)
        binary = apptainer_command()
        if not self.force and target.is_file() and verified(target, source, self.recompute):
            result.status, result.detail = "present", f"{target} (verified record; not pulled again)"
            return result
        info = self.info(reference)
        size = info.get("size") if info else None
        if size:
            self.estimates.append(size)
        else:
            self.unknown_estimate = True
        temporary = target.with_name(f".{target.stem}.partial-{os.getpid()}.sif")
        command = [binary or "apptainer", "pull", str(temporary), source]
        if self.dry_run:
            result.status = "would-fetch"
            result.detail = (f"{' '.join(shlex.quote(c) for c in command)}\n      then rename to {target}, write "
                             f"{sidecar_path(target).name} and {record_path(target).name}; download about "
                             f"{human(size) if size else 'unknown size'}")
            return result
        if binary is None:
            result.detail = "apptainer (or singularity) is not on PATH"
            result.hint = "install or load Apptainer in this shell (e.g. module load apptainer)"
            return result
        reason = self.ensure_cache()
        if reason:
            result.detail = f"cannot write the image cache {self.cache}: {reason}"
            result.hint = explain("permission denied")[1]
            return result
        free = free_bytes(self.cache)
        if size and free is not None and free < size:
            result.detail = f"{self.cache} has {human(free)} free; the image needs about {human(size)}"
            result.hint = explain("no space left")[1]
            return result
        self.say(f"Pulling {source} -> {target}")
        code, tail = _run_streamed(command, out=self.out, env=apptainer_env(self.cache))
        if code or not temporary.is_file() or not looks_like_sif(temporary):
            temporary.unlink(missing_ok=True)
            problem, hint = explain(tail)
            result.detail = f"apptainer pull failed ({problem}" + (f", exit {code})" if code else
                                                                    "; no valid SIF written)")
            result.hint = hint
            return result
        sha = sha256_file(temporary)
        os.replace(temporary, target)
        write_record(target, sha, {"name": item.name, "source": source, "reference": item.reference,
                                   "tag": parse_reference(reference)["tag"],
                                   "digest": (info or {}).get("digest") or None,
                                   "tool": "apptainer", "tool_version": tool_version(binary)})
        result.status, result.detail = "fetched", f"{target} ({human(target.stat().st_size)}, sha256 {sha[:16]}...)"
        return result

    def docker_pull(self, item: Item, result: Result) -> Result:
        reference = item.reference.removeprefix("docker://")
        result.path = reference
        record = docker_record_path(self.cache, reference)
        if not self.dry_run and not _docker_daemon():
            result.detail = "the Docker daemon is not reachable for this user"
            result.hint = "start Docker or add this user to the docker group; on shared systems use Apptainer"
            return result
        present = None if self.dry_run and not _docker_daemon() else _docker_inspect(reference)
        if present is not None and not self.force:
            result.status, result.detail = "present", f"{reference} in the local Docker cache"
            if not self.dry_run:
                self._docker_record(item, reference, present, record)
            return result
        info = self.info(reference)
        size = info.get("size") if info else None
        if size:
            self.estimates.append(size)
        else:
            self.unknown_estimate = True
        command = ["docker", "pull", reference]
        if self.dry_run:
            result.status = "would-fetch"
            result.detail = (f"{' '.join(command)}\n      then record the image ID in {record}; download about "
                             f"{human(size) if size else 'unknown size'} (2-3 times that once extracted)")
            return result
        self.say(f"Pulling {reference} with Docker")
        code, tail = _run_streamed(command, out=self.out)
        present = _docker_inspect(reference) if code == 0 else None
        if present is None:
            problem, hint = explain(tail)
            result.detail, result.hint = f"docker pull failed ({problem}, exit {code})", hint
            return result
        image_id = self._docker_record(item, reference, present, record)
        result.status, result.detail = "fetched", f"{reference} (image ID {image_id[:19]})"
        return result

    def _docker_record(self, item: Item, reference: str, inspect: dict, record: Path) -> str:
        image_id = str(inspect.get("Id", ""))
        if self.ensure_cache():
            return image_id  # the cache folder is optional for Docker; the image itself is in Docker's store
        data = {"name": item.name, "source": reference, "image_id": image_id,
                "repo_digests": inspect.get("RepoDigests") or [], "size_bytes": inspect.get("Size"),
                "tool": "docker", "tool_version": tool_version("docker"),
                "date": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")}
        temporary = record.with_name(f".{record.name}.part")
        temporary.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        temporary.replace(record)
        return image_id

    def docker_build(self, item: Item, result: Result) -> Result:
        reference = item.reference.removeprefix("docker://")
        result.path = reference
        command = ["docker", "build", "-f", str(self.repo / "containers/Dockerfile"), "-t", reference,
                   str(self.repo)]
        if self.dry_run:
            result.status = "would-fetch"
            result.detail = " ".join(shlex.quote(c) for c in command) + " (download size unknown)"
            self.unknown_estimate = True
            return result
        if not _docker_daemon():
            result.detail = "the Docker daemon is not reachable for this user"
            result.hint = "start Docker or add this user to the docker group"
            return result
        present = _docker_inspect(reference)
        if present is not None and not self.force:
            result.status, result.detail = "present", f"{reference} in the local Docker cache"
            self._docker_record(item, reference, present, docker_record_path(self.cache, reference))
            return result
        self.say(f"Building {reference} from containers/Dockerfile")
        code, tail = _run_streamed(command, out=self.out)
        present = _docker_inspect(reference) if code == 0 else None
        if present is None:
            problem, hint = explain(tail)
            result.detail, result.hint = f"docker build failed ({problem}, exit {code})", hint
            return result
        image_id = self._docker_record(item, reference, present, docker_record_path(self.cache, reference))
        result.status, result.detail = "fetched", f"{reference} built (image ID {image_id[:19]})"
        return result


APPTAINER_DIR_VARS = (("APPTAINER_CACHEDIR", "SINGULARITY_CACHEDIR", "cache"),
                      ("APPTAINER_TMPDIR", "SINGULARITY_TMPDIR", "tmp"))


# The temporary folder holds the unpacked image (hundreds of thousands of small files, 2-3 times the download).
# A node-local /tmp is much faster for that than shared storage, so it is kept when it has this much free space.
TMP_MIN_FREE = 40 * 1024**3


def _apptainer_defaults(image_folder: Path) -> dict[str, Path]:
    """Folders used when the user set neither the Apptainer nor the Singularity variable.

    Layer cache (a few large files): inside the image cache, never the home quota. Temporary folder: the system one
    (TMPDIR, else /tmp) when it has TMP_MIN_FREE free, because unpacking on shared storage is slow; otherwise (e.g. a
    small /tmp on a login node) inside the image cache, so a pull never fills it."""
    defaults = {}
    for name, legacy, leaf in APPTAINER_DIR_VARS:
        if os.environ.get(name) or os.environ.get(legacy):
            continue
        if leaf == "tmp":
            free = free_bytes(Path(os.environ.get("TMPDIR") or "/tmp"))
            if free is not None and free >= TMP_MIN_FREE:
                continue
        defaults[name] = image_folder / ".apptainer" / leaf
    return defaults


def apptainer_env(image_folder: Path | None) -> dict | None:
    """Environment for apptainer pull/build: the user's variables unchanged; unset cache/temp folders point into the
    image cache (created here). None (inherit) when nothing needs to change."""
    if image_folder is None:
        return None
    defaults = _apptainer_defaults(Path(image_folder))
    if not defaults:
        return None
    env = dict(os.environ)
    for name, path in defaults.items():
        path.mkdir(parents=True, exist_ok=True)
        env[name] = str(path)
    return env


def apptainer_dirs(image_folder: Path | None = None) -> list[tuple[str, Path]]:
    """Folders Apptainer uses while pulling: its layer cache and its temporary folder (set by the user, else inside
    the image cache when one is given)."""
    defaults = _apptainer_defaults(Path(image_folder)) if image_folder is not None else {}
    home = Path.home()
    cache = os.environ.get("APPTAINER_CACHEDIR") or os.environ.get("SINGULARITY_CACHEDIR") or \
        (str(defaults["APPTAINER_CACHEDIR"]) if "APPTAINER_CACHEDIR" in defaults else None) or str(
        home / (".apptainer" if shutil.which("apptainer") or not shutil.which("singularity") else ".singularity")
        / "cache")
    temp = os.environ.get("APPTAINER_TMPDIR") or os.environ.get("SINGULARITY_TMPDIR") or \
        (str(defaults["APPTAINER_TMPDIR"]) if "APPTAINER_TMPDIR" in defaults else None) or \
        os.environ.get("TMPDIR") or "/tmp"
    return [("Apptainer layer cache (APPTAINER_CACHEDIR)", Path(cache)),
            ("Apptainer temporary folder (APPTAINER_TMPDIR)", Path(temp))]


def _fetch_items(fetcher: "Fetcher", items: list[Item], out) -> list[Result]:
    """Fetch each item once (items sharing an image reuse the first result) and print one line per item."""
    results: list[Result] = []
    done: dict[tuple, Result] = {}
    for item in items:
        key = (item.engine, item.kind, item.reference)
        if key in done and item.kind != "file":
            earlier = done[key]
            result = Result(item.name, earlier.status, f"same image as {earlier.name}", earlier.hint, earlier.path,
                            [item.config_key])
        else:
            result = fetcher.fetch(item)
            done[key] = result
        results.append(result)
        label = {"fetched": "OK", "present": "OK", "would-fetch": "PLAN", "failed": "FAIL"}[result.status]
        print(f"{label:4}  {item.name:16} {result.status:11} {result.detail}", file=out)
        if result.hint:
            print(f"{'':4}  {'':16} fix: {result.hint}", file=out)
    return results


def _config_changes(project, results: list[Result]) -> dict[str, str]:
    return {r.keys[0].split(".", 1)[1]: r.path for r in results
            if r.status in ("fetched", "present") and r.path and r.keys[0].startswith("images.")
            and project.images.get(r.keys[0].split(".", 1)[1]) != r.path}


def auto_fetch(project, config: Path, rows=None, repo: Path | None = None, *, dry_run=False, out=None) -> int:
    """[execution].auto_fetch_images or run --fetch-images: before anything runs or is submitted, download the
    missing images of the routes this run will process (same on-demand rule as images fetch) on this machine.

    Returns 0 when ready (or nothing is missing) and 1 when a download failed; then nothing may start. Fetched
    Apptainer files are written into [images] (as with --write-config) so Slurm jobs use the local copies."""
    out = out or sys.stdout
    if os.environ.get("SLURM_JOB_ID"):
        print("images: automatic fetch skipped inside a Slurm job (compute nodes often have no internet); run "
              f"./run.sh images fetch {config} where the internet is reachable", file=out)
        return 0
    cache = image_cache(project)
    items = project_items(project, rows=rows, repo=repo)
    wanted = [item for item in items if item.needed and is_missing(item, cache)]
    builds = [item for item in wanted if item.kind == "build"]
    pulls = [item for item in wanted if item.kind != "build"]
    if builds:
        print(f"images: {', '.join(i.name for i in builds)} is built, not downloaded: run ./run.sh images build eeg "
              f"{config} once (automatic fetch only downloads registry images)", file=out)
    if not pulls:
        print("images: nothing to fetch for this run", file=out)
        return 0
    print(("images: would fetch" if dry_run else "images: fetching") + " before this run: " +
          ", ".join(f"{i.name} ({i.reference}; {', '.join(i.routes)})" for i in pulls) + f" into {cache}", file=out)
    fetcher = Fetcher(project, cache, dry_run=dry_run, out=out)
    results = _fetch_items(fetcher, pulls, out)
    if dry_run:
        return 0
    failed = [r for r in results if r.status == "failed"]
    if failed:
        print(f"images: {len(failed)} image(s) could not be fetched ({', '.join(r.name for r in failed)}); nothing "
              "was started or submitted. Fix the cause above, or fetch them with ./run.sh images fetch "
              f"{config}", file=out)
        return 1
    changes = _config_changes(project, results)
    if changes:
        backup = write_images(config, changes)
        print(f"images: [images] in {config} now names the fetched files ({', '.join(sorted(changes))}); previous "
              f"version kept as {backup}", file=out)
    return 0


def fetch(project, config: Path, *, routes=None, cache: Path | None = None, dry_run=False, write_config=False,
          force=False, recompute=False, offline=False, out=None) -> int:
    out = out or sys.stdout
    items = project_items(project, routes)
    folder = image_cache(project, cache)
    if not routes:  # on demand: only images of routes that will run and still have unfinished units
        for item in items:
            if not item.needed:
                print(f"skip  {item.name:16} not needed now ({'; '.join(item.reasons)})", file=out)
        items = [item for item in items if item.needed]
        if not items:
            print("Nothing to fetch: no route that will run needs a container image now "
                  "(--route R fetches a route's images anyway).", file=out)
            return 0
    fetcher = Fetcher(project, folder, dry_run=dry_run, force=force, recompute=recompute, offline=offline, out=out)
    print(("Dry run (nothing is changed): " if dry_run else "") +
          f"{len(items)} image(s) for {project.name}; cache {folder} ({human(free_bytes(folder))} free)", file=out)
    if dry_run and any(item.engine == "apptainer" and item.kind in ("registry", "build") for item in items):
        for label, path in apptainer_dirs(folder):
            print(f"  {label}: {path} ({human(free_bytes(path))} free)", file=out)
    results = _fetch_items(fetcher, items, out)
    if dry_run:
        known = sum(fetcher.estimates)
        estimate = (f"about {human(known)} to download" if known else "") + \
            (" plus images of unknown size" if fetcher.unknown_estimate and known else "") + \
            ("unknown (registry not queried or size not reported)" if not known else "")
        print(f"Space needed: {estimate}; Apptainer also needs temporary room in its cache and temp folders "
              "(about 2-3 times the download while converting)." if any(
                  item.engine == "apptainer" for item in items) else f"Space needed: {estimate}.", file=out)
    changes = _config_changes(project, results)
    eeg = next((r for r in results if r.name == "eeg" and r.status in ("fetched", "present") and r.path), None)
    if not dry_run and (changes or (eeg and (project.eeg_image != eeg.path))):
        if write_config and changes:
            backup = write_images(config, changes)
            print(f"Updated [images] in {config} ({', '.join(sorted(changes))}); previous version kept as {backup}",
                  file=out)
        elif changes:
            print("\nPaste into project.toml (or run again with --write-config):\n[images]", file=out)
            for key, value in changes.items():
                print(f"{key} = {json.dumps(value)}", file=out)
        if eeg and project.eeg_image != eeg.path:
            engine = "apptainer" if eeg.path.endswith(SIF_SUFFIXES) else "docker"
            print(f"\nFor EEG, set in project.toml (--write-config changes only [images]):\n[eeg]\n"
                  f"runtime = \"{engine}\"\nimage = {json.dumps(eeg.path)}", file=out)
    failed = [r for r in results if r.status == "failed"]
    if failed:
        print(f"\n{len(failed)} image(s) failed: {', '.join(r.name for r in failed)}", file=out)
        return 1
    return 0


# ---------------------------------------------------------------- project.toml [images] rewrite

_HEADER = re.compile(r"^\s*\[\[?\s*([^\]]+?)\s*\]\]?\s*(?:#.*)?$")
_KEY = re.compile(r"^(\s*)([A-Za-z0-9_-]+|\"[^\"]*\")(\s*=\s*)(.*)$")


def _split_value(rest: str) -> tuple[str, str]:
    """(string value text, trailing text) of a single-line TOML string value; ValueError otherwise."""
    if rest.startswith(('"""', "'''")) or rest[:1] not in ('"', "'"):
        raise ValueError("not a single-line string")
    quote, index = rest[0], 1
    while index < len(rest):
        if quote == '"' and rest[index] == "\\":
            index += 2
            continue
        if rest[index] == quote:
            return rest[:index + 1], rest[index + 1:]
        index += 1
    raise ValueError("unterminated string")


def update_images_text(text: str, values: dict[str, str]) -> str:
    """text with [images] <key> = "<value>" set for each key; comments and all other lines unchanged."""
    lines = text.splitlines(keepends=True)
    start = end = None
    for number, line in enumerate(lines):
        match = _HEADER.match(line)
        if match and start is None and match.group(1) == "images" and not line.lstrip().startswith("[["):
            start = number
        elif match and start is not None:
            end = number
            break
    pending = dict(values)
    if start is None:
        tail = "" if not text or text.endswith("\n") else "\n"
        block = "".join(f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in pending.items())
        new = text + tail + ("\n" if text.strip() else "") + "[images]\n" + block
    else:
        end = len(lines) if end is None else end
        last_key = start
        for number in range(start + 1, end):
            match = _KEY.match(lines[number])
            if not match:
                continue
            last_key = number
            key = match.group(2).strip('"')
            if key not in pending:
                continue
            line = lines[number]
            newline = line[len(line.rstrip("\r\n")):]
            _, trailing = _split_value(match.group(4).rstrip("\r\n"))
            lines[number] = (match.group(1) + match.group(2) + match.group(3)
                             + json.dumps(pending.pop(key), ensure_ascii=False) + trailing + newline)
        if pending:
            if not lines[last_key].endswith("\n"):
                lines[last_key] += "\n"
            added = [f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in pending.items()]
            lines[last_key + 1:last_key + 1] = added
        new = "".join(lines)
    before, after = tomllib.loads(text), tomllib.loads(new)
    expected = dict(before)
    expected["images"] = {**before.get("images", {}), **values}
    if after != expected:
        raise ValueError("could not rewrite [images] safely; paste the printed lines instead")
    return new


def write_images(config: Path, values: dict[str, str]) -> Path:
    """Rewrite only [images] entries of project.toml (temporary file, then rename); returns the backup path."""
    text = config.read_text(encoding="utf-8")
    new = update_images_text(text, values)
    backup = config.with_name(config.name + ".bak")
    shutil.copy2(config, backup)
    temporary = config.with_name(f".{config.name}.part")
    temporary.write_text(new, encoding="utf-8")
    temporary.replace(config)
    return backup


# ---------------------------------------------------------------- build the included environment for Apptainer

BUILD_ROOT = "/opt/unifiedneuroprep/build"  # replaces /tmp destinations: /tmp is bind-mounted during %post
_HIDDEN = ("/tmp", "/var/tmp", "/dev", "/proc", "/sys", "/run", "/home", "/root")


def _logical_lines(text: str) -> list[str]:
    lines, current = [], ""
    for raw in text.splitlines():
        stripped = raw.strip()
        if not current and (not stripped or stripped.startswith("#")):
            continue
        if stripped.endswith("\\"):
            current += stripped[:-1].rstrip() + " "
            continue
        lines.append(current + stripped)
        current = ""
    if current.strip():
        lines.append(current.strip())
    return lines


def dockerfile_to_def(text: str, repo: Path | None = None, labels: dict[str, str] | None = None) -> tuple[str, list]:
    """An Apptainer definition equivalent to a simple Dockerfile (FROM, RUN, COPY, WORKDIR, ENV, ENTRYPOINT).

    COPY sources stay relative to the build context (build with the repository as working directory);
    destinations under /tmp and other folders mounted at build time move to BUILD_ROOT, and RUN lines are
    rewritten to match. Any other instruction raises ValueError so a changed Dockerfile is noticed in tests."""
    base, workdir = "", ""
    files: list[tuple[str, str]] = []
    post: list[str] = []
    environment: list[str] = []
    runscript = ""
    moved: dict[str, str] = {}
    for line in _logical_lines(text):
        instruction, _, rest = line.partition(" ")
        instruction, rest = instruction.upper(), rest.strip()
        if instruction == "FROM":
            if base:
                raise ValueError("multi-stage Dockerfiles are not supported")
            base = rest.split()[0]
        elif instruction == "WORKDIR":
            workdir = rest if rest.startswith("/") else f"{workdir.rstrip('/')}/{rest}"
            post.append(f"mkdir -p {shlex.quote(workdir)}")
        elif instruction == "COPY":
            parts = shlex.split(rest)
            if not parts or parts[0].startswith("--") or rest.startswith("["):
                raise ValueError(f"unsupported COPY form: {line}")
            *sources, dest = parts
            if not dest.startswith("/"):
                dest = f"{workdir.rstrip('/')}/{dest}"
            for source in sources:
                if source.startswith("/") or ".." in Path(source).parts or any(ch in source for ch in "*?["):
                    raise ValueError(f"COPY source must be a plain relative path: {source}")
                if repo is not None and not (repo / source).exists():
                    raise ValueError(f"COPY source not found in the repository: {source}")
                target = dest.rstrip("/") + "/" + Path(source).name if dest.endswith("/") or len(sources) > 1 \
                    else dest
                hidden = next((root for root in _HIDDEN if target == root or target.startswith(root + "/")), None)
                if hidden:
                    new = BUILD_ROOT + target[len(hidden):]
                    moved[target] = new
                    target = new
                files.append((source, target))
        elif instruction == "RUN":
            if rest.startswith("["):
                raise ValueError(f"unsupported RUN exec form: {line}")
            for old, new in moved.items():
                rest = rest.replace(old, new)
            post.append((f"cd {shlex.quote(workdir)} && " if workdir else "") + rest)
        elif instruction == "ENV":
            tokens = shlex.split(rest, posix=True)
            if tokens and "=" not in tokens[0]:
                tokens = [f"{tokens[0]}={' '.join(tokens[1:])}"]
            for token in tokens:
                key, _, value = token.partition("=")
                escaped = value.replace("\\", "\\\\").replace('"', '\\"')
                environment.append(f'export {key}="{escaped}"')
            post.extend(environment[-len(tokens):])
        elif instruction == "ENTRYPOINT":
            try:
                words = json.loads(rest)
            except ValueError:
                raise ValueError(f"ENTRYPOINT must use the exec form: {line}") from None
            runscript = "exec " + " ".join(shlex.quote(word) for word in words) + ' "$@"'
        else:
            raise ValueError(f"unsupported Dockerfile instruction for the Apptainer build: {instruction}")
    if not base:
        raise ValueError("the Dockerfile has no FROM line")
    # Mirror .dockerignore: no byte-code caches from the working tree.
    roots = sorted({target for _, target in files})
    cleanup = ("find " + " ".join(shlex.quote(t) for t in roots) +
               " \\( -name __pycache__ -o -name '*.pyc' \\) -prune -exec rm -rf {} + 2>/dev/null || true")
    sections = ["Bootstrap: docker", f"From: {base}", ""]
    if labels:
        sections += ["%labels", *(f"    {key} {value}" for key, value in labels.items()), ""]
    sections += ["%files", *(f"    {source} {target}" for source, target in files), ""]
    sections += ["%post", "    set -e", f"    {cleanup}", *(f"    {line}" for line in post), ""]
    if environment:
        sections += ["%environment", *(f"    {line}" for line in environment), ""]
    if runscript:
        sections += ["%runscript", f"    {runscript}", ""]
    return "\n".join(sections), files


def shared_def(repo: Path) -> str:
    from . import __version__
    dockerfile = repo / "containers/Dockerfile"
    lock = repo / "containers/eeg-requirements.lock.txt"
    labels = {"org.opencontainers.image.title": "UnifiedNeuroPrep included environment",
              "org.opencontainers.image.version": __version__,
              "org.opencontainers.image.description": "Translated from containers/Dockerfile by ./run.sh images build",
              "unifiedneuroprep.eeg_lock_sha256": sha256_file(lock) if lock.is_file() else "missing"}
    text, _ = dockerfile_to_def(dockerfile.read_text(encoding="utf-8"), repo, labels)
    return text


PRIVILEGE = ("fakeroot", "subuid", "subgid", "user namespace", "unprivileged", "must be root", "root user",
             "permission denied", "operation not permitted", "setuid", "not allowed", "requires root")


def build_shared(project, cache: Path | None, *, dry_run=False, force=False, repo: Path | None = None, out=None,
                 keys: list[str] | None = None, name: str = "eeg") -> Result:
    """Build the included environment as <cache>/unifiedneuroprep_0.1.sif with Apptainer."""
    out = out or sys.stdout
    repo = (repo or Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2]))).resolve()
    result = Result(name, "failed", keys=keys or ["eeg.image"])
    if cache is None:
        result.detail, result.hint = "no image cache folder", "give a project.toml or --cache DIR"
        return result
    target = cache / sif_name(SHARED_IMAGE)
    result.path = str(target)
    source = "containers/Dockerfile"
    try:
        definition = shared_def(repo)
    except (OSError, ValueError) as exc:
        result.detail, result.hint = f"cannot translate {source}: {exc}", "check containers/Dockerfile"
        return result
    def_sha = hashlib.sha256(definition.encode()).hexdigest()
    if not force and target.is_file() and verified(target, source, False) and \
            (read_record(target) or {}).get("definition_sha256") == def_sha:
        result.status, result.detail = "present", f"{target} (verified record, same definition; not rebuilt)"
        return result
    binary = apptainer_command()
    def_file = cache / f".{target.stem}.{os.getpid()}.def"
    temporary = target.with_name(f".{target.stem}.partial-{os.getpid()}.sif")
    commands = [[binary or "apptainer", "build", str(temporary), str(def_file)],
                [binary or "apptainer", "build", "--fakeroot", str(temporary), str(def_file)]]
    if dry_run:
        print(f"Definition file ({def_file}, translated from {source}):", file=out)
        print("\n".join("    " + line for line in definition.splitlines()), file=out)
        result.status = "would-fetch"
        result.detail = (f"in {repo}: {' '.join(shlex.quote(c) for c in commands[0])}\n      if not allowed: "
                         f"{' '.join(shlex.quote(c) for c in commands[1])}\n      then rename to {target}, write "
                         f"{sidecar_path(target).name} and {record_path(target).name}; size unknown (a Python "
                         "base image and the locked EEG wheels are downloaded)")
        return result
    if binary is None:
        result.detail = "apptainer (or singularity) is not on PATH"
        result.hint = ("install or load Apptainer (e.g. module load apptainer); with Docker the included "
                       "environment is built automatically on first use")
        return result
    try:
        cache.mkdir(parents=True, exist_ok=True)
        def_file.write_text(definition, encoding="utf-8")
    except OSError as exc:
        result.detail = f"cannot write the image cache {cache}: {exc.strerror or exc}"
        result.hint = explain("permission denied")[1]
        return result
    mode, tail, code = "", "", 1
    for attempt, command in zip(("plain", "fakeroot"), commands):
        print(f"Building {target.name} from {source} ({'apptainer build' if attempt == 'plain' else 'with --fakeroot'})",
              file=out, flush=True)
        temporary.unlink(missing_ok=True)
        code, output = _run_streamed(command, cwd=repo, out=out, env=apptainer_env(cache))
        tail += output + "\n"
        if code == 0 and temporary.is_file() and looks_like_sif(temporary):
            mode = attempt
            break
        problem = explain(output)[0]
        lower = output.lower()
        if problem in ("no space", "no network") and not any(word in lower for word in PRIVILEGE):
            break  # --fakeroot would fail the same way
    if not mode:
        temporary.unlink(missing_ok=True)
        lower = tail.lower()
        if any(word in lower for word in PRIVILEGE):
            result.detail = ("apptainer build is not allowed for this user here (neither a plain build nor "
                             f"--fakeroot); the definition file is kept at {def_file}")
            result.hint = DOCKER_BUILD_HINT
        else:
            problem, hint = explain(tail)
            result.detail = f"apptainer build failed ({problem}, exit {code}); definition kept at {def_file}"
            result.hint = hint
        return result
    sha = sha256_file(temporary)
    os.replace(temporary, target)
    def_file.replace(target.with_name(target.name + ".def"))
    from . import __version__
    write_record(target, sha, {"name": name, "source": source, "reference": SHARED_IMAGE, "tag": "0.1",
                               "digest": None, "definition_sha256": def_sha, "build_mode": mode,
                               "unifiedneuroprep_version": __version__, "tool": "apptainer",
                               "tool_version": tool_version(binary)})
    result.status = "fetched"
    result.detail = f"{target} built ({mode}; {human(target.stat().st_size)}, sha256 {sha[:16]}...)"
    return result


def build(target_name: str, project, cache: Path | None, *, dry_run=False, force=False, out=None) -> int:
    out = out or sys.stdout
    if target_name not in ("eeg", SHARED_NAME):
        print(f"images build: unknown image {target_name!r} (only eeg)", file=sys.stderr)
        return 2
    folder = image_cache(project, cache) if project is not None else (Path(cache).expanduser().resolve()
                                                                      if cache else None)
    if folder is None:
        print("images build eeg: give a project.toml or --cache DIR", file=sys.stderr)
        return 2
    print(("Dry run (nothing is changed): " if dry_run else "") +
          f"included environment -> {folder} ({human(free_bytes(folder))} free)", file=out)
    if dry_run:
        for label, path in apptainer_dirs(folder):
            print(f"  {label}: {path} ({human(free_bytes(path))} free)", file=out)
    result = build_shared(project, folder, dry_run=dry_run, force=force, out=out)
    label = {"fetched": "OK", "present": "OK", "would-fetch": "PLAN", "failed": "FAIL"}[result.status]
    print(f"{label:4}  eeg {result.status:11} {result.detail}", file=out)
    if result.hint:
        print(f"      fix: {result.hint}", file=out)
    if result.status in ("fetched", "present"):
        print(f"\nSet in project.toml:\n[eeg]\nruntime = \"apptainer\"\nimage = {json.dumps(result.path)}\n"
              f"[images]\n{SHARED_NAME} = {json.dumps(result.path)}   # fMRI FC uses the same environment", file=out)
    return 1 if result.status == "failed" else 0


# ---------------------------------------------------------------- CLI

def main(argv: list[str] | None = None) -> int:
    from .project import load_project
    parser = argparse.ArgumentParser(prog="unifiedneuroprep images",
                                     description="list, fetch and build the container images a project needs")
    sub = parser.add_subparsers(dest="action", required=True)
    listing = sub.add_parser("list", help="each image the routes need: configured name, presence, size, sha256 "
                                          "and fetch path (read-only)")
    listing.add_argument("project", type=Path)
    listing.add_argument("--route", action="append", default=[], help="only this route or image name (repeatable)")
    listing.add_argument("--cache", type=Path, help="image cache folder (default [execution].image_cache or "
                                                    "<output>/images)")
    listing.add_argument("--hash", action="store_true", help="compute missing SHA-256 sums (slow for large images)")
    listing.add_argument("--json", action="store_true", help="machine-readable output")
    pull = sub.add_parser("fetch", help="pull every image the routes need into the image cache and verify it")
    pull.add_argument("project", type=Path)
    pull.add_argument("--route", action="append", default=[], help="only this route or image name (repeatable)")
    pull.add_argument("--cache", type=Path, help="image cache folder (default [execution].image_cache or "
                                                 "<output>/images)")
    pull.add_argument("--dry-run", action="store_true", help="print commands, paths and free space; change nothing")
    pull.add_argument("--write-config", action="store_true",
                      help="rewrite only the [images] entries of project.toml to the fetched .sif paths")
    pull.add_argument("--force", action="store_true", help="pull again even when a verified copy exists")
    pull.add_argument("--verify", action="store_true", help="recompute the SHA-256 of existing copies first")
    pull.add_argument("--offline", action="store_true", help="do not ask the registry for digests and sizes")
    make = sub.add_parser("build", help="build the included environment (EEG, fMRI FC) as an Apptainer SIF")
    make.add_argument("image", choices=("eeg",), help="eeg: the included environment from containers/Dockerfile")
    make.add_argument("project", type=Path, nargs="?", help="project.toml (for the default cache folder)")
    make.add_argument("--cache", type=Path, help="output folder for the SIF")
    make.add_argument("--dry-run", action="store_true", help="print the definition file and commands only")
    make.add_argument("--force", action="store_true", help="rebuild even when a verified SIF exists")
    args = parser.parse_args(argv)
    try:
        project = load_project(args.project) if args.project else None
        if args.action == "build":
            return build(args.image, project, args.cache, dry_run=args.dry_run, force=args.force)
        if args.action == "list":
            items = project_items(project, args.route)
            cache = image_cache(project, args.cache)
            rows = describe(project, items, cache, args.hash)
            if args.json:
                print(json.dumps({"project": str(args.project.resolve()), "cache": str(cache),
                                  "cache_free_bytes": free_bytes(cache), "images": rows}, indent=1))
            else:
                print(render_list(project, rows, cache), end="")
            return 0
        return fetch(project, args.project.resolve(), routes=args.route, cache=args.cache, dry_run=args.dry_run,
                     write_config=args.write_config, force=args.force, recompute=args.verify, offline=args.offline)
    except (OSError, ValueError, KeyError) as exc:
        message = f"missing key {exc}" if isinstance(exc, KeyError) else str(exc)
        print(f"unifiedneuroprep images: {message}", file=sys.stderr)
        return 2

