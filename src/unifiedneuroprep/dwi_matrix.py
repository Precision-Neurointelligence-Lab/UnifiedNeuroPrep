"""Compute and validate an MRtrix structural matrix from registered inputs."""
from __future__ import annotations

import csv
import gzip
import json
import math
from pathlib import Path
import re
import shutil

from .local import _container_command, resources, runtime, _run
from .inventory import Session
from .project import Project
from .images import image_identity


def _matrix_qc(path: Path) -> dict:
    with path.open(newline="", encoding="utf-8") as stream:
        rows = [[float(value) for value in row] for row in csv.reader(stream) if row]
    n = len(rows)
    if not n or any(len(row) != n for row in rows):
        raise ValueError(f"matrix is empty or non-square: {path}")
    unmeasured = {i for i, row in enumerate(rows) if all(math.isnan(value) for value in row)}
    if len(unmeasured) == n:
        raise ValueError(f"all matrix nodes are without DWI measurement: {path}")
    for i in range(n):
        for j in range(n):
            value = rows[i][j]
            if i in unmeasured or j in unmeasured:
                if not math.isnan(value):
                    raise ValueError(f"unmeasured node has a numeric edge: {path}")
            elif not math.isfinite(value) or value < 0:
                raise ValueError(f"matrix has negative or non-finite measured values: {path}")
    largest_asymmetry = max((abs(rows[i][j] - rows[j][i]) for i in range(n) for j in range(i)
                             if i not in unmeasured and j not in unmeasured), default=0.0)
    if largest_asymmetry > 1e-5:
        raise ValueError(f"matrix is asymmetric ({largest_asymmetry}): {path}")
    return {"nodes": n, "nodes_without_dwi": len(unmeasured),
            "nonzero_edges": sum(rows[i][j] > 0 for i in range(n) for j in range(i)
                                 if i not in unmeasured and j not in unmeasured),
            "max_asymmetry": largest_asymmetry, "finite_measured_edges": True, "nonnegative": True}


def _mark_unmeasured(path: Path, nodes: list[int], expected: int) -> None:
    """Distinguish regions outside DWI coverage from zero measured connections."""
    with path.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.reader(stream))
    observed = len(rows)
    if not observed or observed > expected or any(len(row) != observed for row in rows):
        raise ValueError(f"MRtrix matrix is malformed ({observed} rows); expected up to {expected}: {path}")
    if observed < expected and not set(range(observed + 1, expected + 1)).issubset(nodes):
        raise ValueError(f"MRtrix matrix omits an atlas node that was not marked without DWI: {path}")
    # tck2connectome stops at the highest label still present after resampling.
    # Restore trailing source-atlas nodes before marking missing coverage.
    if observed < expected:
        for row in rows:
            row.extend(["0"] * (expected - observed))
        rows.extend([["0"] * expected for _ in range(expected - observed)])
    if not nodes and observed == expected:
        return
    missing = {node - 1 for node in nodes}
    if any(node < 0 or node >= expected for node in missing):
        raise ValueError(f"invalid unmeasured atlas node in {path}")
    for i in range(expected):
        for j in range(expected):
            if i in missing or j in missing:
                rows[i][j] = "nan"
    temporary = path.with_suffix(path.suffix + ".part")
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)
    temporary.replace(path)


def compute_matrix(project: Project, tractogram: Path, atlas: Path, participant: str,
                   label: str, weights: Path | None = None) -> Path:
    """Atlas must already be on the same DWI grid as the tractogram."""
    if not re.fullmatch(r"sub-[A-Za-z0-9]+(?:_ses-[A-Za-z0-9]+)?", participant):
        raise ValueError("participant must be sub-ID or sub-ID_ses-ID")
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", label):
        raise ValueError("label must be a simple atlas name")
    for source in (tractogram, atlas, weights):
        if source is not None and not source.is_file():
            raise ValueError(f"matrix input missing: {source}")
    image = project.images.get("qsirecon")
    engine = runtime(project, image)
    if not engine or not image:
        raise ValueError("QSIRecon image and Docker or Apptainer are required for MRtrix")
    threads, memory_mb = resources(project)
    destination = project.output / "dwi" / "connectivity"
    destination.mkdir(parents=True, exist_ok=True)
    matrix = destination / f"{participant}_atlas-{label}_sc.csv"
    arguments = [str(tractogram.resolve()), str(atlas.resolve()), str(matrix),
                 "-assignment_radial_search", "2", "-symmetric",
                 "-nthreads", str(threads), "-force"]
    if weights:
        arguments.extend(["-tck_weights_in", str(weights.resolve())])
    cmd = _container_command(engine, image, project.bids, project.output, None, arguments,
                             entry="tck2connectome", threads=threads, memory_mb=memory_mb,
                             extra_mounts=tuple(source.resolve() for source in (tractogram, atlas, weights)
                                                if source is not None and project.output not in source.resolve().parents))
    record = project.output / "dwi" / "qc" / f"{participant}_atlas-{label}_sc.json"
    record.parent.mkdir(parents=True, exist_ok=True)
    _run(cmd, project.output / "dwi" / "logs" / f"{participant}_atlas-{label}_sc.log", record,
         {"modality": "dwi_matrix", "participant": participant, "atlas": label})
    evidence = json.loads(record.read_text(encoding="utf-8"))
    try:
        evidence["matrix_qc"] = _matrix_qc(matrix)
    except (OSError, ValueError) as exc:
        evidence["status"] = "failed"
        evidence["matrix_qc_error"] = str(exc)
        record.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
        raise
    record.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    from .organize import organize_route
    organize_route(project.output / "dwi")
    return matrix


_METRICS = {
    "radius2_count": ("-stat_edge", "sum"),
    "sift_radius2_count": ("-stat_edge", "sum", "-tck_weights_in"),
    "sift_invnodevol_radius2_count": ("-stat_edge", "sum", "-scale_invnodevol", "-tck_weights_in"),
    "radius2_meanlength": ("-stat_edge", "mean", "-scale_length"),
}


def _session_file(path: Path, row: Session) -> bool:
    """Match BIDS entities without confusing sub-01 with sub-010."""
    subject = row.participant_id
    session = row.session_id
    subject_found = subject in path.parts or path.name.startswith(subject + "_")
    session_found = not session or session in path.parts or f"_{session}_" in path.name
    no_other_session = session or not any(part.startswith("ses-") for part in path.parts)
    return subject_found and session_found and bool(no_other_session)


def _one(files: list[Path], description: str) -> Path:
    if len(files) != 1:
        raise ValueError(f"expected one {description}, found {len(files)}: " + ", ".join(map(str, files)))
    return files[0]


def _reconstruction_inputs(output: Path, row: Session, multi_session: bool) -> tuple[Path, Path]:
    recon = output / "reconstruction"
    work = output / "work" / f"{row.participant_id}_recon"
    preferred = sorted(path for path in recon.rglob("*_model-ifod2_streamlines.tck.gz")
                       if _session_file(path, row))
    preferred += sorted(path for path in recon.rglob("*_model-ifod2_streamlines.tck")
                        if _session_file(path, row))
    if preferred:
        tck = _one(preferred, f"QSIRecon tractogram for {row.participant_id} {row.session_id}")
    else:
        # QSIRecon may retain the tractogram only in its work directory.
        # A subject-level work path cannot identify the session when several exist.
        candidates = sorted(work.rglob("tracked.tck")) if work.is_dir() else []
        if row.session_id and multi_session:
            candidates = [path for path in candidates if row.session_id in path.parts]
        tck = _one(candidates, f"QSIRecon tractogram for {row.participant_id} {row.session_id}")
    weights = _one(sorted(path for path in recon.rglob("*_model-sift2_streamlineweights.csv")
                          if _session_file(path, row)),
                   f"QSIRecon SIFT2 weights for {row.participant_id} {row.session_id}")
    return tck, weights


def _dwi_atlases(atlas_dir: Path, row: Session) -> list[tuple[str, Path]]:
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    result = []
    for path in sorted(atlas_dir.rglob(f"{participant}_atlas-*_dseg.nii*")):
        match = re.fullmatch(re.escape(participant) + r"_atlas-([A-Za-z][A-Za-z0-9_-]*)_dseg\.nii(?:\.gz)?", path.name)
        if match:
            result.append((match.group(1), path))
    labels = [name for name, _ in result]
    if not result or len(labels) != len(set(labels)):
        raise ValueError(f"expected uniquely named DWI-space atlases for {participant} in {atlas_dir}")
    return result


def _dwi_mask(output: Path, row: Session) -> Path:
    masks = sorted(path for path in (output / "derivatives").rglob("*_desc-brain_mask.nii.gz")
                   if _session_file(path, row) and "dwi" in path.parts)
    return _one(masks, f"QSIPrep DWI brain mask for {row.participant_id} {row.session_id}")


def _prepare_atlas(project: Project, output: Path, row: Session, label: str, atlas: Path,
                   image: str, engine: str, threads: int, memory_mb: int | None) -> tuple[Path, dict]:
    mask = _dwi_mask(output, row)
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    repo = Path(__file__).resolve().parents[2]
    script = repo / "pipelines/dwi/generic/prepare_mrtrix_atlas.py"
    prepared = output / "connectivity" / "atlases" / f"{participant}_atlas-{label}_desc-mrtrix_dseg.nii.gz"
    detail_file = prepared.with_suffix(".json")
    label_file = atlas.with_suffix(".labels.json")
    inputs = (atlas, mask, script) + ((label_file,) if label_file.is_file() else ())
    fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                   for path in inputs]
    fingerprint.append(["image", image_identity(image)])
    record = output / "qc" / f"{participant}_atlas-{label}_mrtrix_atlas.json"
    if record.is_file() and prepared.is_file() and detail_file.is_file():
        previous = json.loads(record.read_text(encoding="utf-8"))
        if previous.get("status") == "complete" and previous.get("inputs") == fingerprint:
            return prepared, json.loads(detail_file.read_text(encoding="utf-8"))
    arguments = [str(script), "--atlas", str(atlas), "--mask", str(mask), "--out", str(prepared)]
    if label_file.is_file():
        arguments.extend(["--labels-file", str(label_file)])
    mounts = tuple(path for path in (repo, atlas, mask, label_file) if path.is_file() or path.is_dir()
                   if project.output not in path.resolve().parents)
    command = _container_command(engine, image, project.bids, project.output, None, arguments,
                                 entry="python", threads=threads, memory_mb=memory_mb,
                                 extra_mounts=mounts)
    record.parent.mkdir(parents=True, exist_ok=True)
    detail = {"modality": "dwi_mrtrix_atlas", "participant": participant,
              "atlas": label, "inputs": fingerprint}
    _run(command, output / "logs" / f"{participant}_atlas-{label}_mrtrix_atlas.log", record, detail)
    if not prepared.is_file() or not detail_file.is_file():
        detail["status"] = "failed"
        detail["error"] = "prepared atlas or label map missing"
        record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
        raise ValueError(f"MRtrix atlas preparation did not write {prepared} and its label map")
    return prepared, json.loads(detail_file.read_text(encoding="utf-8"))


def _plain_tractogram(source: Path, output: Path, participant: str) -> Path:
    if source.suffix != ".gz":
        return source
    destination = output / "work" / participant / "tractogram.tck"
    destination.parent.mkdir(parents=True, exist_ok=True)
    stamp = destination.with_suffix(".source.json")
    fingerprint = [str(source.resolve()), source.stat().st_size, source.stat().st_mtime_ns]
    if destination.is_file() and stamp.is_file() and json.loads(stamp.read_text()) == fingerprint:
        return destination
    pending = destination.with_suffix(".tck.part")
    with gzip.open(source, "rb") as compressed, pending.open("wb") as plain:
        shutil.copyfileobj(compressed, plain)
    pending.replace(destination)
    stamp.write_text(json.dumps(fingerprint) + "\n", encoding="utf-8")
    return destination


def _tractogram_count(path: Path) -> int | None:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rb") as stream:
        header = stream.read(65536).split(b"END\n", 1)[0]
    match = re.search(rb"(?:^|\n)count:\s*(\d+)", header)
    return int(match.group(1)) if match else None


def _weight_summary(path: Path) -> tuple[int, int]:
    count = negatives = 0
    with path.open("rb") as stream:
        for line in stream:
            for token in line.split(b"#", 1)[0].replace(b",", b" ").split():
                value = float(token)
                if not math.isfinite(value):
                    raise ValueError(f"nonfinite SIFT2 weight in {path}")
                count += 1
                negatives += value < 0
    return count, negatives


def _tracking_qc(output: Path, row: Session, tck: Path, weights: Path) -> dict:
    """Check streamlines against SIFT2 weights and the recorded ACT command."""
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    record = output / "qc" / f"{participant}_mrtrix_tracking.json"
    commands = sorted(path for path in (output / "reconstruction").rglob(f"commands_{participant}.txt")
                      if path.is_file())
    # Each reconstruction has its own folder and command log: use the one that produced this tractogram.
    commands = [path for path in commands if path.parent in tck.parents] or commands
    inputs = [*[[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns]
                 for path in (tck, weights, *commands)], ["check_version", 1]]
    if record.is_file():
        previous = json.loads(record.read_text(encoding="utf-8"))
        if previous.get("inputs") == inputs:
            return previous
    expected = _tractogram_count(tck)
    observed, negatives = _weight_summary(weights)
    flags = []
    if not observed:
        flags.append("SIFT2 weights are empty")
    if negatives:
        flags.append(f"{negatives} SIFT2 weights are negative")
    if expected is None:
        flags.append("tractogram header has no streamline count")
    elif expected != observed:
        flags.append(f"SIFT2 weights ({observed}) differ from tractogram streamlines ({expected})")
    act_used = None
    if len(commands) == 1:
        text = commands[0].read_text(encoding="utf-8", errors="replace")
        act_used = bool(re.search(r"\btckgen\b[^\n]*\s-act\b", text))
        if not act_used:
            flags.append("QSIRecon command log does not show ACT tracking")
    else:
        flags.append("QSIRecon ACT command log is unavailable or ambiguous")
    result = {"modality": "dwi_mrtrix_tracking", "participant": participant,
              "status": "complete", "inputs": inputs, "tractogram": str(tck),
              "weights": str(weights), "tractogram_streamlines": expected,
              "sift2_weights": observed, "negative_weights": negatives,
              "act_tracking": act_used, "review_flags": flags}
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    return result


def run_session_matrices(project: Project, row: Session, output: Path,
                         multi_session: bool = False) -> list[Path]:
    """After QSIRecon, compute the four original MRtrix measures for each DWI atlas."""
    assert project.dwi_atlas_dir is not None
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    from .dwi_atlas import session_atlases
    atlases = session_atlases(project, row, output)
    source_tck, weights = _reconstruction_inputs(output, row, multi_session)
    _tracking_qc(output, row, source_tck, weights)
    tractogram = _plain_tractogram(source_tck, output, participant)
    image = project.images.get("qsirecon")
    engine = runtime(project, image)
    if not image or not engine:
        raise ValueError("QSIRecon image and Docker or Apptainer are required for MRtrix")
    threads, memory_mb = resources(project)
    destination = output / "connectivity"
    qc_dir = output / "qc"
    destination.mkdir(parents=True, exist_ok=True)
    qc_dir.mkdir(parents=True, exist_ok=True)
    matrices = []
    for label, atlas in atlases:
        prepared, atlas_qc = _prepare_atlas(project, output, row, label, atlas, image, engine,
                                            threads, memory_mb)
        for metric, flags in _METRICS.items():
            matrix = destination / f"{participant}_atlas-{label}_{metric}_sc.csv"
            record = qc_dir / f"{participant}_atlas-{label}_{metric}_sc.json"
            sources = (source_tck, atlas, weights, prepared)
            fingerprint = [(str(p.resolve()), p.stat().st_size, p.stat().st_mtime_ns) for p in sources]
            fingerprint.append(("image", image))
            fingerprint.append(("diagonal", "kept"))  # QSIRecon's built-in measures keep the diagonal.
            if record.is_file() and matrix.is_file():
                previous = json.loads(record.read_text(encoding="utf-8"))
                if previous.get("status") == "complete" and previous.get("inputs") == [list(x) for x in fingerprint]:
                    matrices.append(matrix)
                    continue
            arguments = [str(tractogram.resolve()), str(prepared.resolve()), str(matrix),
                         "-assignment_radial_search", "2", "-symmetric",
                         "-nthreads", str(threads), "-force"]
            for flag in flags:
                if flag == "-tck_weights_in":
                    arguments.extend([flag, str(weights.resolve())])
                else:
                    arguments.append(flag)
            mounts = tuple(path.resolve() for path in (prepared, weights, tractogram)
                           if project.output not in path.resolve().parents)
            command = _container_command(engine, image, project.bids, project.output, None,
                                         arguments, entry="tck2connectome", threads=threads,
                                         memory_mb=memory_mb, extra_mounts=mounts)
            detail = {"modality": "dwi_mrtrix", "participant": participant,
                      "atlas": label, "metric": metric, "inputs": fingerprint,
                      "atlas_qc": atlas_qc}
            _run(command, output / "logs" / f"{participant}_atlas-{label}_{metric}_sc.log", record, detail)
            try:
                _mark_unmeasured(matrix, atlas_qc["nodes_without_dwi"], len(atlas_qc["labels"]))
                detail["matrix_qc"] = _matrix_qc(matrix)
            except (OSError, ValueError) as exc:
                detail["status"] = "failed"
                detail["matrix_qc_error"] = str(exc)
                record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
                raise
            record.write_text(json.dumps(detail, indent=2) + "\n", encoding="utf-8")
            matrices.append(matrix)
    return matrices
