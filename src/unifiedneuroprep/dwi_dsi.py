"""Run the portable DSI Studio structural-connectivity route after QSIRecon."""
from __future__ import annotations

import json
from pathlib import Path

from .dwi_matrix import _dwi_mask, _one, _session_file
from .dwi_atlas import session_atlases
from .inventory import Session
from .local import _container_command, _run, resources, runtime
from .project import Project
from .images import image_identity


def _inputs(output: Path, row: Session, multi_session: bool) -> tuple[Path, Path, Path]:
    recon = output / "reconstruction"
    fib = _one(sorted(path for path in recon.rglob("*_model-gqi_dwimap.fib.gz")
                      if _session_file(path, row)), "QSIRecon GQI FIB")
    tracts = sorted(path for path in recon.rglob("*_model-gqi_streamlines.trk.gz")
                    if _session_file(path, row))
    if not tracts:
        work = output / "work" / f"{row.participant_id}_recon"
        tracts = sorted(work.rglob("*.trk.gz")) if work.is_dir() else []
        if row.session_id and multi_session:
            tracts = [path for path in tracts if row.session_id in path.parts]
    tract = _one(tracts, "QSIRecon GQI tractogram")
    return fib, tract, _dwi_mask(output, row)


def run_session_dsi(project: Project, row: Session, output: Path, multi_session: bool = False) -> list[Path]:
    assert project.dwi_atlas_dir is not None
    atlases = session_atlases(project, row, output)
    fib, tract, mask = _inputs(output, row, multi_session)
    image = project.images.get("qsirecon")
    engine = runtime(project, image)
    if not image or not engine:
        raise ValueError("QSIRecon image and Docker or Apptainer are required for DSI Studio")
    participant = row.participant_id + ("_" + row.session_id if row.session_id else "")
    repo = Path(__file__).resolve().parents[2]
    script = repo / "pipelines/dwi/generic/run_dsi_studio.py"
    fixer = repo / "pipelines/dwi/tools/fix_fib_nan.py"
    threads, memory_mb = resources(project)
    results = []
    for label, atlas in atlases:
        destination = output / "connectivity" / participant / "dsistudio" / label
        final = destination / f"atlas-{label}_pipeline-dsistudio_sc.mat"
        record = output / "qc" / f"{participant}_atlas-{label}_dsistudio_sc.json"
        labels = atlas.with_suffix(".labels.json")
        sources = (fib, tract, mask, atlas, script, fixer) + ((labels,) if labels.is_file() else ())
        fingerprint = [[str(path.resolve()), path.stat().st_size, path.stat().st_mtime_ns] for path in sources]
        fingerprint.append(["image", image_identity(image)])
        if record.is_file() and final.is_file() and (destination / "matrix_qc.json").is_file():
            previous = json.loads(record.read_text(encoding="utf-8"))
            if previous.get("status") == "complete" and previous.get("inputs") == fingerprint:
                results.append(final)
                continue
        destination.mkdir(parents=True, exist_ok=True)
        arguments = [str(script), "--fib", str(fib), "--tract", str(tract),
                     "--atlas", str(atlas), "--mask", str(mask), "--out", str(destination),
                     "--fixer", str(fixer), "--label", label, "--threads", str(threads)]
        if labels.is_file():
            arguments.extend(["--labels-file", str(labels)])
        mounts = tuple(path for path in (repo, project.dwi_atlas_dir, fib, tract, mask)
                       if project.output not in path.resolve().parents)
        command = _container_command(engine, image, project.bids, project.output, None,
                                     arguments, entry="python", threads=threads, memory_mb=memory_mb,
                                     extra_mounts=mounts)
        detail = {"modality": "dwi_dsi_studio", "participant": participant, "atlas": label,
                  "inputs": fingerprint}
        record.parent.mkdir(parents=True, exist_ok=True)
        _run(command, output / "logs" / f"{participant}_atlas-{label}_dsistudio_sc.log", record, detail)
        try:
            if not final.is_file():
                raise ValueError(f"missing DSI Studio connectivity product: {final}")
            detail["matrix_qc"] = json.loads((destination / "matrix_qc.json").read_text())
            detail["outputs"] = [str(final)]
            detail["status"] = "complete"
        except (OSError, ValueError) as exc:
            detail["status"] = "failed"
            detail["matrix_qc_error"] = str(exc)
            record.write_text(json.dumps(detail, indent=2) + "\n")
            raise
        record.write_text(json.dumps(detail, indent=2) + "\n")
        results.append(final)
    return results
