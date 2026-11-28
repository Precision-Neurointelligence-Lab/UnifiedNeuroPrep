from __future__ import annotations

import json
from pathlib import Path


def _link_input(source: Path, destination: Path) -> None:
    source = source.resolve()
    if destination.is_symlink():
        if destination.resolve() == source:
            return
        destination.unlink()
    elif destination.exists():
        raise ValueError(f"anatomical view conflict: {destination}")
    try:
        destination.symlink_to(source)
    except FileExistsError:  # another task made the same link at the same time
        if not (destination.is_symlink() and destination.resolve() == source):
            raise ValueError(f"anatomical view conflict: {destination}")


def prepare_anat_view(bids: Path, destination: Path) -> int:
    """Build a T1w-only BIDS view with links; source data are never changed."""
    if destination == bids or bids in destination.parents:
        raise ValueError("anatomical view must be outside the source BIDS tree")
    destination.mkdir(parents=True, exist_ok=True)
    description = destination / "dataset_description.json"
    if not description.exists():
        description.write_text(json.dumps({"Name": "Anatomical view", "BIDSVersion": "1.10.0",
                                           "DatasetType": "raw"}, indent=2) + "\n")
    source_participants = bids / "participants.tsv"
    if source_participants.is_file():
        target = destination / "participants.tsv"
        _link_input(source_participants, target)
    count = 0
    for sub in bids.glob("sub-*"):
        if not sub.is_dir():
            continue
        visits = list(p for p in sub.glob("ses-*") if p.is_dir()) or [sub]
        for visit in visits:
            anat = visit / "anat"
            if not anat.is_dir():
                continue
            session = visit.name if visit != sub else "ses-01"
            target = destination / sub.name / session / "anat"
            for image in anat.glob("*_T1w.nii*"):
                target.mkdir(parents=True, exist_ok=True)
                name = image.name if visit != sub else image.name.replace("_T1w", "_ses-01_T1w")
                link = target / name
                _link_input(image, link)
                sidecar = image.name.replace(".nii.gz", ".json").replace(".nii", ".json")
                json_file = anat / sidecar
                if json_file.is_file():
                    dst = target / name.replace(".nii.gz", ".json").replace(".nii", ".json")
                    _link_input(json_file, dst)
                count += 1
    if count == 0:
        raise ValueError("no T1w images found for sMRI")
    return count
