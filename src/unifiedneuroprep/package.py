"""Create local, self-contained modality archives; no network destination."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tarfile

from .project import Project
from .qc import write_qc
from .eeg_output import recording_sources
from .provenance import write_provenance


def package_project(project: Project) -> list[Path]:
    """Bundle existing products, reports, QC and logs for each processed route."""
    write_qc(project)
    provenance = write_provenance(project) if isinstance(project, Project) else None
    archives = []
    for modality in project.modalities:
        root = project.output / modality
        if not root.is_dir():
            continue
        sources = [root / name for name in ("derivatives", "features", "reconstruction", "registered_atlases", "connectivity", "qc", "logs", "products.csv", "index.csv", "processing_manifest.json", "eeg_settings.json")]
        if modality == "eeg":
            sources.extend(recording_sources(root, strict=True))
        sources = [path for path in sources if path.exists()]
        if not sources:
            continue
        destination = project.output / "packages" / modality
        destination.mkdir(parents=True, exist_ok=True)
        archive = destination / f"{project.name}_{modality}.tar"
        temporary = archive.with_suffix(".tar.part")
        with tarfile.open(temporary, "w") as bundle:
            for source in sources:
                bundle.add(source, arcname=source.relative_to(project.output), recursive=True)
            summary = project.output / "qc_summary.json"
            bundle.add(summary, arcname="qc_summary.json")
            if provenance:
                bundle.add(provenance, arcname="provenance.json")
            reviews = project.output / "qc_reviews.json"
            if reviews.is_file():
                bundle.add(reviews, arcname="qc_reviews.json")
            inventory = project.output / "metadata" / "sessions.csv"
            if inventory.is_file():
                bundle.add(inventory, arcname="metadata/sessions.csv")
        with tarfile.open(temporary, "r") as check:
            members = check.getmembers()
            if not members or not any(member.name == "qc_summary.json" for member in members):
                raise RuntimeError(f"incomplete package: {temporary}")
        temporary.replace(archive)
        digest = hashlib.sha256()
        with archive.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        manifest = {"modality": modality, "archive": archive.name, "sha256": digest.hexdigest(),
                    "members": len(members), "note": "Local package; QC requires review."}
        (destination / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
        archives.append(archive)
    return archives
