"""Run DICOM stages with local tools or the shared UnifiedNeuroPrep image."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import socket
import subprocess
import re

from .dicom2bids import main as dicom_main, read_tsv

IMAGE = "unifiedneuroprep:0.1"


def _option(argv: list[str], flag: str, default: str = "") -> str:
    try:
        return argv[argv.index(flag) + 1]
    except (ValueError, IndexError):
        return default


def _inside_shared_login() -> bool:
    return bool(re.search(r"-ln\d", socket.gethostname()))


def run_dicom(argv: list[str]) -> int:
    if not argv or argv[0] in ("-h", "--help"):
        dicom_main(argv)
        return 0
    stage = argv[0]
    if stage not in ("scan", "probe", "convert", "classify", "assemble"):
        dicom_main(argv)
        return 0
    if _inside_shared_login():
        raise ValueError("DICOM intake belongs on a workstation or compute node, not a shared login node")
    if stage not in ("probe", "convert"):
        dicom_main(argv)
        return 0
    tool = _option(argv, "--dcm2niix", os.environ.get("DCM2NIIX", "dcm2niix"))
    local_tool = bool(Path(tool).is_file() or shutil.which(tool))
    local_python = stage == "probe" or importlib.util.find_spec("nibabel") is not None
    if local_tool and local_python:
        dicom_main(argv)
        return 0
    if tool not in ("dcm2niix", ""):
        raise ValueError(f"selected dcm2niix is unavailable: {tool}")
    if not shutil.which("docker"):
        raise ValueError("DICOM conversion needs dcm2niix and nibabel, or Docker for the shared image")
    work_value = _option(argv, "--work")
    if not work_value:
        raise ValueError("DICOM stage needs --work")
    work = Path(work_value).expanduser().resolve()
    if not (work / "series.tsv").is_file():
        raise ValueError("scan DICOM sources before probe or convert")
    image = subprocess.run(["docker", "image", "inspect", IMAGE],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    repo = Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()
    if image.returncode:
        print("Preparing the shared UnifiedNeuroPrep environment (first run only)...", flush=True)
        subprocess.run(["docker", "build", "-f", "containers/Dockerfile", "-t", IMAGE, "."],
                       cwd=repo, check=True)
    sources = set()
    for row in read_tsv(work / "series.tsv"):
        path = Path(row["source"]).resolve()
        directory = path if path.is_dir() else path.parent
        if directory != work and work not in directory.parents:
            sources.add(directory)
    work_tmp = work / "tmp"
    work_tmp.mkdir(mode=0o700, exist_ok=True)
    command = ["docker", "run", "--rm", "--user", f"{os.getuid()}:{os.getgid()}",
               "--env", f"TMPDIR={work_tmp}", "--volume", f"{work}:{work}:rw"]
    for source in sorted(sources):
        command += ["--volume", f"{source}:{source}:ro"]
    forwarded = list(argv)
    forwarded[forwarded.index("--work") + 1] = str(work)
    command += [IMAGE, "dicom", *forwarded]
    completed = subprocess.run(command, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    if completed.stdout:
        print(completed.stdout, end="")
    if completed.returncode:
        raise ValueError(f"DICOM {stage} failed in the shared image (exit {completed.returncode})")
    return 0
