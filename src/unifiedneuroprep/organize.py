"""Index derivative products without assuming a cohort or a compute cluster."""
from __future__ import annotations

import csv
import json
from pathlib import Path

from .eeg_output import recording_sources
from .locks import temporary_path


def _kind(path: Path) -> str:
    name = path.name
    if name.endswith(".html"):
        return "report"
    if name.endswith((".nii", ".nii.gz", ".mgz", ".gii")):
        return "image"
    if name.endswith((".csv", ".tsv", ".mat", ".npy", ".npz")):
        return "numeric"
    if name.endswith((".png", ".svg", ".jpg", ".jpeg")):
        return "qc_figure"
    return "other"


def organize_route(root: Path) -> Path:
    """Write a product inventory; native reports and QC stay with the derivatives."""
    derivatives = root / "derivatives"
    records = []
    if derivatives.is_dir():
        for path in sorted(derivatives.rglob("*")):
            if path.is_file():
                records.append({"path": str(path.relative_to(root)), "kind": _kind(path),
                                "bytes": path.stat().st_size})
    extras = [root / name for name in ("features", "reconstruction", "registered_atlases", "connectivity", "qc")]
    if root.name == "eeg":
        extras.extend(recording_sources(root))
    else:
        extras.extend(sorted(path for path in root.glob("sub-*") if path.is_dir()))
    for folder in extras:
        if folder.is_dir():
            for path in sorted(folder.rglob("*")):
                if path.is_file():
                    records.append({"path": str(path.relative_to(root)), "kind": _kind(path),
                                    "bytes": path.stat().st_size})
    destination = root / "products.csv"
    root.mkdir(parents=True, exist_ok=True)
    temporary = temporary_path(destination)  # written whole, then renamed: readers never see half a table
    with temporary.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=("path", "kind", "bytes"))
        writer.writeheader()
        writer.writerows(records)
    temporary.replace(destination)
    return destination


def organize_smri(root: Path) -> Path:
    """Extract FreeSurfer tables when fMRIPrep produced its sourcedata tree."""
    from importlib.util import module_from_spec, spec_from_file_location

    repo = Path(__file__).resolve().parents[2]
    script = repo / "pipelines" / "smri" / "fs_feature_tables.py"
    spec = spec_from_file_location("unifiedneuroprep_fs_feature_tables", script)
    assert spec and spec.loader
    parser = module_from_spec(spec)
    spec.loader.exec_module(parser)
    status_script = repo / "pipelines" / "fmri" / "tools" / "fs_status.py"
    status_spec = spec_from_file_location("unifiedneuroprep_fs_status", status_script)
    assert status_spec and status_spec.loader
    checker = module_from_spec(status_spec)
    status_spec.loader.exec_module(checker)
    fs = root / "derivatives" / "sourcedata" / "freesurfer"
    features = root / "features"
    features.mkdir(parents=True, exist_ok=True)
    rows = []
    if fs.is_dir():
        for subject in sorted(fs.iterdir()):
            if not subject.is_dir():
                continue
            problem = checker.problem(subject)
            record = {"modality": "smri_features", "participant": subject.name,
                      "status": "incomplete" if problem else "complete",
                      "reason": problem or "FreeSurfer completion and required statistics verified"}
            (root / "qc").mkdir(parents=True, exist_ok=True)
            (root / "qc" / f"{subject.name}_smri_features.json").write_text(
                json.dumps(record, indent=2) + "\n", encoding="utf-8")
            atlases = ("aseg", "wmparc", "brainvol", "aparc", "aparc.a2009s",
                       "aparc.DKTatlas", "BA_exvivo") + tuple(
                           f"Schaefer2018_{size}Parcels_7Networks_order" for size in (100, 200, 300, 400))
            for atlas in atlases:
                values = {}
                if atlas in parser.SEG_ATLASES:
                    path = parser.find_stats(subject, atlas)
                    if path:
                        values = parser.seg_features(path, "finaldata")
                else:
                    surface = features / "surface" / subject.name
                    paths = [parser.find_stats(subject, f"{hemi}.{atlas}") or
                             (surface / f"{hemi}.{atlas}.stats" if
                              (surface / f"{hemi}.{atlas}.stats").is_file() else None)
                             for hemi in ("lh", "rh")]
                    if all(paths):
                        for hemi, path in zip(("lh", "rh"), paths):
                            values.update(parser.surf_features(path, hemi, "finaldata", "default"))
                if values:
                    dst = features / f"{subject.name}_{atlas}.csv"
                    with dst.open("w", newline="", encoding="utf-8") as stream:
                        writer = csv.writer(stream)
                        writer.writerow(("measure", "value"))
                        writer.writerows(sorted(values.items()))
                    rows.append({"subject": subject.name, "atlas": atlas, "features": len(values),
                                 "table": str(dst.relative_to(root))})
    (root / "qc").mkdir(parents=True, exist_ok=True)
    table = root / "qc" / "structural_features.json"
    temporary = temporary_path(table)
    temporary.write_text(json.dumps(rows, indent=2) + "\n", encoding="utf-8")
    temporary.replace(table)
    return organize_route(root)
