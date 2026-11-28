"""Run the portable fMRI FC adapter and check its matrices."""
from __future__ import annotations

import csv
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile

from .local import _container_command, _run, resources, runtime
from .project import Project
from .images import image_identity

BUNDLED_ATLASES = {
    "Schaefer100PlusSubcort35": "Schaefer2018_100Parcels_7Networks_order_plusSubcort_FSLMNI152_2mm.nii",
    "Schaefer100PlusSubcortTian16": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S1_MNI152NLin6Asym_2mm.nii.gz",
    "Schaefer200": "Schaefer2018_200Parcels_7Networks_order_FSLMNI152_2mm.nii.gz",
    "Schaefer300": "Schaefer2018_300Parcels_7Networks_order_FSLMNI152_2mm.nii.gz",
    "Schaefer400": "Schaefer2018_400Parcels_7Networks_order_FSLMNI152_2mm.nii.gz",
    "Gordon333": "Gordon333_2mm.nii.gz",
    "Shen268": "Shen268_2mm.nii.gz",
    "AAL116": "AAL116_2mm.nii.gz",
    "AAL3v1": "AAL3v1_2mm.nii.gz",
    "Power264": "Power264_4mmSpheres.nii.gz",
    "Schaefer100PlusSubcortTian32": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S2_MNI152NLin6Asym_2mm.nii.gz",
    "Schaefer100PlusSubcortTian50": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S3_MNI152NLin6Asym_2mm.nii.gz",
    "Schaefer100PlusSubcortTian54": "Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S4_MNI152NLin6Asym_2mm.nii.gz",
}


def _catalog_name(name: str) -> str:
    name = name.removesuffix("_2mm")
    if name.startswith("fromNLin6_"):
        name = name.removeprefix("fromNLin6_")
    if name.startswith("Schaefer2018_100Parcels_7Networks_order_plusSubcort"):
        return "Schaefer100PlusSubcort35"
    match = re.match(r"Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S([1-4])_", name)
    if match:
        return "Schaefer100PlusSubcortTian" + {"1": "16", "2": "32", "3": "50", "4": "54"}[match.group(1)]
    match = re.match(r"Schaefer2018_(200|300|400)Parcels_", name)
    if match:
        return "Schaefer" + match.group(1)
    if name.startswith("Power264_"):
        return "Power264"
    for prefix in ("AAL116", "AAL3v1", "Gordon333", "Shen268"):
        if name == prefix or name.startswith(prefix + "_"):
            return prefix
    return name


def atlas_files(directory: Path, space: str) -> dict[str, Path]:
    bundled = Path(__file__).resolve().parents[2] / "assets/Parcellation"
    if directory.resolve() == bundled and space == "MNI152NLin6Asym":
        paths = {name: directory / filename for name, filename in BUNDLED_ATLASES.items()}
        missing = [str(path) for path in paths.values() if not path.is_file()]
        if missing:
            raise FileNotFoundError("missing bundled atlases: " + ", ".join(missing))
        return paths
    pattern = re.compile(r"atlas-([A-Za-z][A-Za-z0-9_-]*)_space-" + re.escape(space) + r"_dseg\.nii(?:\.gz)?$")
    converted = re.compile(r"([A-Za-z][A-Za-z0-9_-]*)_space-" + re.escape(space) + r"_res-2\.nii(?:\.gz)?$")
    paths: dict[str, Path] = {}
    for path in sorted(directory.glob("*.nii*")):
        match = pattern.fullmatch(path.name) or converted.fullmatch(path.name)
        if not match:
            continue
        name = _catalog_name(match.group(1))
        if name in paths:
            raise ValueError(f"duplicate atlas name {name}")
        paths[name] = path
    if not paths:
        raise ValueError(f"no matching {space} atlas images in {directory}")
    return paths


def fc_qc(path: Path) -> dict[str, int]:
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    labels = rows[0][1:] if rows else []
    n = len(labels)
    if n < 2 or len(rows) != n + 1 or len(set(labels)) != n:
        raise ValueError(f"invalid FC matrix shape or labels: {path}")
    if [row[0] for row in rows[1:]] != labels or any(len(row) != n + 1 for row in rows):
        raise ValueError(f"FC row and column labels differ: {path}")
    values = [[float(value) if value.strip() else math.nan for value in row[1:]] for row in rows[1:]]
    no_signal = {i for i, row in enumerate(values) if all(math.isnan(value) for value in row)}
    if len(no_signal) == n:
        raise ValueError(f"all FC regions have no signal: {path}")
    for i in range(n):
        for j in range(n):
            value = values[i][j]
            if i in no_signal or j in no_signal:
                if not math.isnan(value):
                    raise ValueError(f"no-signal FC region has a numeric edge: {path}")
            elif not math.isfinite(value) or abs(value) > 1.00001:
                raise ValueError(f"non-finite or out-of-range FC edge: {path}")
            elif i == j and abs(value) > 1e-5:
                raise ValueError(f"nonzero FC diagonal: {path}")
            elif abs(value - values[j][i]) > 1e-5:
                raise ValueError(f"asymmetric FC matrix: {path}")
    return {"regions": n, "no_signal_regions": len(no_signal),
            "valid_edges": sum(math.isfinite(values[i][j]) for i in range(n) for j in range(i))}


def _shared_image(project: Project, repo: Path) -> tuple[str, str]:
    image = project.images.get("unifiedneuroprep", "unifiedneuroprep:0.1")
    engine = runtime(project, image)
    if not engine:
        raise ValueError("Docker or Apptainer is required for fMRI FC")
    if engine == "docker" and image == "unifiedneuroprep:0.1":
        inspect = subprocess.run(["docker", "image", "inspect", image],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        usable = inspect.returncode == 0 and subprocess.run(
            ["docker", "run", "--rm", "--entrypoint", "python", image, "-c", "import nilearn"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        if not usable:
            print("Preparing the shared FC environment (first run only)...", flush=True)
            subprocess.run(["docker", "build", "-f", str(repo / "containers/Dockerfile"),
                            "-t", image, str(repo)], check=True)
    return engine, image


def run_subject_fc(project: Project, subject: str, output: Path, session: str = "") -> list[Path]:
    """ROI time series and FC for one visit (one session, or the whole subject without sessions)."""
    assert project.fmri_atlas_dir is not None
    tag = f"{subject}_{session}" if session else subject
    repo = Path(__file__).resolve().parents[2]
    script = repo / "pipelines/fmri/generic/run_fc.py"
    algorithm = repo / "pipelines/fmri/02_denoise_roi_fc/denoise_roi_fc.py"
    atlases = atlas_files(project.fmri_atlas_dir, project.fmri_atlas_space)
    token = f"_space-{project.fmri_atlas_space}_res-2_"
    visit = output / "derivatives" / subject / session if session else output / "derivatives" / subject
    bolds = sorted(path for path in visit.rglob("*_desc-preproc_bold.nii.gz")
                   if token in path.name and f"_task-{project.fmri_task}_" in path.name)
    if not bolds:
        raise ValueError(f"no task-{project.fmri_task} BOLD in {project.fmri_atlas_space}:res-2 for {tag}")
    sources = [script, algorithm, *atlases.values()]
    for bold in bolds:
        sources.append(bold)
        prefix = bold.name.split("_space-", 1)[0]
        confounds = bold.with_name(prefix + "_desc-confounds_timeseries.tsv")
        if not confounds.is_file():
            raise ValueError(f"missing fMRIPrep confounds: {confounds}")
        sources.append(confounds)
        sidecar = bold.with_name(bold.name.removesuffix(".nii.gz") + ".json")
        if sidecar.is_file():
            sources.append(sidecar)
    fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns] for path in sources]
    fingerprint.append(["image", image_identity(project.images.get("unifiedneuroprep", "unifiedneuroprep:0.1"))])
    destination = output / "connectivity" / subject / session if session else output / "connectivity" / subject
    record = output / "qc" / f"{tag}_fmri_fc.json"
    if record.is_file():
        previous = json.loads(record.read_text(encoding="utf-8"))
        if previous.get("status") == "complete" and previous.get("inputs") == fingerprint and all(
                Path(path).is_file() for path in previous.get("outputs", [])):
            return [Path(path) for path in previous["outputs"]]
    engine, image = _shared_image(project, repo)
    threads, memory_mb = resources(project)
    work = output / "work"
    work.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=f"{tag}_fc_", dir=work) as temporary:
        stage = Path(temporary) / "connectivity"
        args = [str(script), "--fmriprep-dir", str(output / "derivatives"),
                "--subject", subject, "--atlas-dir", str(project.fmri_atlas_dir),
                "--output", str(stage), "--task", project.fmri_task,
                "--space", project.fmri_atlas_space, *(["--session", session] if session else [])]
        mounts = tuple(path for path in (repo, project.fmri_atlas_dir)
                       if project.output not in path.resolve().parents)
        command = _container_command(engine, image, project.bids, project.output, None, args,
                                     entry="python", threads=threads, memory_mb=memory_mb,
                                     extra_mounts=mounts)
        record.parent.mkdir(parents=True, exist_ok=True)
        detail = {"modality": "fmri_fc", "participant": tag, "subject": subject, "session": session,
                  "atlases": sorted(atlases), "inputs": fingerprint}
        _run(command, output / "logs" / f"{tag}_fmri_fc.log", record, detail)
        try:
            qc = {}
            for bold in bolds:
                stem = bold.name.removesuffix(".nii.gz")
                for atlas in atlases:
                    folder = stage / atlas
                    ts = folder / f"{stem}_roi_ts_{atlas}.csv"
                    fc = folder / f"{stem}_fc_{atlas}.csv"
                    if not ts.is_file() or not fc.is_file():
                        raise ValueError(f"missing ROI time series or FC matrix for {bold.name}, {atlas}")
                    qc[f"{stem}/{atlas}"] = fc_qc(fc)
        except (OSError, ValueError) as exc:
            detail["status"] = "failed"
            detail["fc_qc_error"] = str(exc)
            record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
            raise
        backup = Path(temporary) / "previous"
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            os.replace(destination, backup)
        try:
            os.replace(stage, destination)
        except OSError:
            if backup.exists():
                os.replace(backup, destination)
            raise
        outputs = sorted(path for path in destination.rglob("*.csv") if path.is_file())
        detail.update({"status": "complete", "outputs": [str(path) for path in outputs], "fc_qc": qc})
        record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
        return outputs
