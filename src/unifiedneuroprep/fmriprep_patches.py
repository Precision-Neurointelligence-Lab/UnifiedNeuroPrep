"""Small source fixes for known fMRIPrep releases, mounted over single files inside the container.

Each patch replaces one Python module of the fMRIPrep image and changes only the behaviour described below; the
image itself is never modified. Patches are selected from the version in the image name or tag (for example
``nipreps/fmriprep:25.1.3`` or ``fmriprep-25.1.3.sif``) and can be switched off with
``[execution].fmriprep_patches = false``. Every run record lists the patches it used with their SHA-256.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import re

PATCH_DIR = Path(__file__).resolve().parents[2] / "pipelines" / "fmri" / "patches"
_SITE_25_1 = "/opt/conda/envs/fmriprep/lib/python3.12/site-packages"
_SITE_25_2 = "/app/.pixi/envs/fmriprep/lib/python3.12/site-packages"

# version -> (patch file, path inside the image, routes it applies to, purpose)
PATCHES: dict[str, tuple[tuple[str, str, tuple[str, ...], str], ...]] = {
    "25.1.3": (
        ("sdcflows_2.13.1_utils_tools.py", f"{_SITE_25_1}/sdcflows/utils/tools.py", ("fmri",),
         "replace a degenerate field-map brain mask that shifts distortion correction"),
        ("smriprep_0.18.0_interfaces_freesurfer.py", f"{_SITE_25_1}/smriprep/interfaces/freesurfer.py",
         ("smri", "fmri"), "mris_expand uses the booked threads instead of 1.5 times as many"),
        ("nireports_25.1.3_reportlets_utils.py", f"{_SITE_25_1}/nireports/reportlets/utils.py",
         ("smri", "fmri"), "report cuts on strongly oblique grids no longer crash report generation"),
    ),
    "25.2.7": (
        ("smriprep_0.19.5_interfaces_freesurfer.py", f"{_SITE_25_2}/smriprep/interfaces/freesurfer.py",
         ("smri", "fmri"), "mris_expand uses the booked threads instead of 1.5 times as many"),
    ),
}


def image_version(image: str) -> str | None:
    """fMRIPrep version written in an image reference, e.g. 'nipreps/fmriprep:25.1.3' -> '25.1.3'."""
    name = Path(image).name if image.endswith((".sif", ".simg")) else image.rsplit("/", 1)[-1]
    found = re.search(r"(\d+\.\d+\.\d+)", name)
    return found.group(1) if found else None


def fmriprep_patches(image: str, modality: str, enabled: bool = True) -> list[dict[str, str]]:
    """Patches for this image and route: host file, container path, purpose and SHA-256."""
    if not enabled or modality not in ("smri", "fmri"):
        return []
    selected = []
    for name, target, routes, purpose in PATCHES.get(image_version(image) or "", ()):
        source = PATCH_DIR / name
        if modality in routes and source.is_file():
            selected.append({"file": str(source), "target": target, "purpose": purpose,
                             "sha256": hashlib.sha256(source.read_bytes()).hexdigest()})
    return selected


# Arguments passed to every sMRI/fMRI fMRIPrep run: a T2w or FLAIR present at only some visits
# must not change how recon-all builds the surfaces, and sub-millimetre recon is not used.
DEFAULT_FMRIPREP_ARGS = ("--ignore", "t2w", "flair", "--no-submm-recon")

