"""METHODS.md for a package: the steps that ran, the recorded versions and settings, and the references to cite.

Every statement comes from the records inside the package: ``provenance.json`` (images, versions, settings,
patches, environment, derivative descriptions), the run records ``<route>/qc/*.json`` (a step is described only
when it has complete run records; the counts are those records) and, for EEG, ``eeg/processing_manifest.json``.
Nothing is inferred from the configuration alone. When a tool writes its own citation boilerplate (fMRIPrep,
QSIPrep and QSIRecon write ``logs/CITATION.md``), the text points to that file instead of rewriting it.

``package_project`` writes ``<route>/METHODS.md`` and ``METHODS.txt`` into every archive and beside its
``manifest.json``; ``./run.sh methods <package>`` prints them again or regenerates them from the package records.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile

from . import __version__

# Kept equal to CITATION.cff (tests/test_methods.py checks it).
SOFTWARE_TITLE = "Unified Agentic Brain Neuroimaging Preprocessing Pipeline"
# (given names, family name) in citation order, and their affiliation.
SOFTWARE_AUTHOR_LIST = (("Chenhui", "Wang"), ("Mark Yu", "Zhang"))
SOFTWARE_AFFILIATION = "Stanford Precision Neurointelligence Lab"
SOFTWARE_AUTHORS = ", ".join(family + " " + "".join(part[0] for part in given.split())
                             for given, family in SOFTWARE_AUTHOR_LIST)
SOFTWARE_URL = "https://github.com/Precision-Neurointelligence-Lab/UnifiedNeuroPrep"

ROUTE_LABELS = {"smri": "structural MRI", "fmri": "resting-state functional MRI", "dwi": "diffusion MRI",
                "flair": "FLAIR white-matter hyperintensities", "eeg": "EEG"}
METHODS_NAMES = ("METHODS.md", "METHODS.txt")

# References as the tools' own citation pages give them (checked against those pages; author lists shortened).
REFERENCES = {
    "unifiedneuroprep": f"{SOFTWARE_AUTHORS}. {SOFTWARE_TITLE} (UnifiedNeuroPrep), version {{version}}. "
                        f"{SOFTWARE_URL}",
    "fmriprep2019": "Esteban O, Markiewicz CJ, Blair RW, et al. fMRIPrep: a robust preprocessing pipeline for "
                    "functional MRI. Nat Methods. 2019;16:111-116. doi:10.1038/s41592-018-0235-4",
    "fmriprep2020": "Esteban O, Ciric R, Finc K, et al. Analysis of task-based functional MRI data preprocessed "
                    "with fMRIPrep. Nat Protoc. 2020;15:2186-2202. doi:10.1038/s41596-020-0327-3",
    "dale1999": "Dale AM, Fischl B, Sereno MI. Cortical surface-based analysis. I. Segmentation and surface "
                "reconstruction. NeuroImage. 1999;9(2):179-194. doi:10.1006/nimg.1998.0395",
    "fischl2002": "Fischl B, Salat DH, Busa E, et al. Whole brain segmentation: automated labeling of "
                  "neuroanatomical structures in the human brain. Neuron. 2002;33(3):341-355. "
                  "doi:10.1016/S0896-6273(02)00569-X",
    "nilearn": "Nilearn contributors. Nilearn (software). Zenodo. doi:10.5281/zenodo.8397156. RRID:SCR_001362",
    "abraham2014": "Abraham A, Pedregosa F, Eickenberg M, et al. Machine learning for neuroimaging with "
                   "scikit-learn. Front Neuroinform. 2014;8:14. doi:10.3389/fninf.2014.00014",
    "qsiprep": "Cieslak M, Cook PA, He X, et al. QSIPrep: an integrative platform for preprocessing and "
               "reconstructing diffusion MRI data. Nat Methods. 2021;18(7):775-778. doi:10.1038/s41592-021-01185-5",
    "mrtrix3": "Tournier JD, Smith R, Raffelt D, et al. MRtrix3: A fast, flexible and open software framework for "
               "medical image processing and visualisation. NeuroImage. 2019;202:116137. "
               "doi:10.1016/j.neuroimage.2019.116137",
    "dsistudio": "Yeh FC. DSI Studio: an integrated tractography platform and fiber data hub for accelerating brain "
                 "research. Nat Methods. 2025;22(8):1617-1619. doi:10.1038/s41592-025-02762-8",
    "gqi": "Yeh FC, Wedeen VJ, Tseng WYI. Generalized q-sampling imaging. IEEE Trans Med Imaging. "
           "2010;29(9):1626-1635. doi:10.1109/TMI.2010.2045126",
    "lstai": "Wiltgen T, McGinnis J, Schlaeger S, et al. LST-AI: A deep learning ensemble for accurate MS lesion "
             "segmentation. NeuroImage Clin. 2024;42:103611. doi:10.1016/j.nicl.2024.103611",
    "greedy": "Yushkevich PA, et al. IC-P-174: Fast automatic segmentation of hippocampal subfields and medial "
              "temporal lobe subregions in 3 Tesla and 7 Tesla T2-weighted MRI. Alzheimers Dement. "
              "2016;12:P126-P127",
    "hdbet": "Isensee F, et al. Automated brain extraction of multisequence MRI using artificial neural networks. "
             "Hum Brain Mapp. 2019;40(17):4952-4964",
    "fastsurfer2020": "Henschel L, et al. FastSurfer - A fast and accurate deep learning based neuroimaging "
                      "pipeline. NeuroImage. 2020;219:117012. doi:10.1016/j.neuroimage.2020.117012",
    "fastsurfer2022": "Henschel L, Kügler D, Reuter M. FastSurferVINN: Building resolution-independence into deep "
                      "learning segmentation methods - A solution for HighRes brain MRI. NeuroImage. "
                      "2022;251:118933. doi:10.1016/j.neuroimage.2022.118933",
    "fsl": "Jenkinson M, Beckmann CF, Behrens TE, Woolrich MW, Smith SM. FSL. NeuroImage. 2012;62(2):782-790. "
           "doi:10.1016/j.neuroimage.2011.09.015",
    "mne2013": "Gramfort A, Luessi M, Larson E, et al. MEG and EEG data analysis with MNE-Python. Front Neurosci. "
               "2013;7:267. doi:10.3389/fnins.2013.00267",
    "mne2014": "Gramfort A, Luessi M, Larson E, et al. MNE software for processing MEG and EEG data. NeuroImage. "
               "2014;86:446-460. doi:10.1016/j.neuroimage.2013.10.027",
    "mne_software": "MNE-Python (software). Zenodo. doi:10.5281/zenodo.592483 (project DOI; the documentation "
                    "lists a DOI per version)",
    "prep": "Bigdely-Shamlo N, Mullen T, Kothe C, Su KM, Robbins KA. The PREP pipeline: standardized "
            "preprocessing for large-scale EEG analysis. Front Neuroinform. 2015;9:16. doi:10.3389/fninf.2015.00016",
    "pyprep": "PyPREP (software). Zenodo; the version entry is given in the project's CITATION.cff "
              "(https://pyprep.readthedocs.io)",
    "mne_icalabel": "Li A, Feitelberg J, Saini AP, Höchenberger R, Scheltienne M. MNE-ICALabel: Automatically "
                    "annotating ICA components with ICLabel in Python. J Open Source Softw. 2022;7(76):4484. "
                    "doi:10.21105/joss.04484",
    "iclabel": "Pion-Tonachini L, Kreutz-Delgado K, Makeig S. ICLabel: An automated electroencephalographic "
               "independent component classifier, dataset, and website. NeuroImage. 2019;198:181-197. "
               "doi:10.1016/j.neuroimage.2019.05.026",
}

# Tool -> (references, where the tool says how to cite it, what it asks besides the references).
TOOLS = {
    "UnifiedNeuroPrep": (("unifiedneuroprep",), SOFTWARE_URL,
                         "The repository's CITATION.cff holds the citation metadata (and the DOI once minted)."),
    "fMRIPrep": (("fmriprep2019", "fmriprep2020"), "https://fmriprep.org/en/stable/",
                 "fMRIPrep writes a citation boilerplate (logs/CITATION.md, also in each visual report); its "
                 "authors release it under CC0 and recommend using it verbatim."),
    "FreeSurfer": (("dale1999", "fischl2002"), "https://surfer.nmr.mgh.harvard.edu/fswiki/FreeSurferMethodsCitation",
                   "FreeSurfer's methods citation page lists further references per processing stage."),
    "nilearn": (("nilearn", "abraham2014"), "https://nilearn.github.io/stable/authors.html",
                "Nilearn asks to cite the software DOI; no paper describes Nilearn itself."),
    "QSIPrep": (("qsiprep",), "https://qsiprep.readthedocs.io/",
                "QSIPrep writes a citation boilerplate with its outputs."),
    "QSIRecon": (("qsiprep",), "https://qsirecon.readthedocs.io/",
                 "QSIRecon asks users to cite the QSIPrep paper and to use the boilerplate the workflow generates."),
    "MRtrix3": (("mrtrix3",), "https://mrtrix.readthedocs.io/", None),
    "DSI Studio": (("dsistudio", "gqi"), "https://dsi-studio.labsolver.org/citation.html",
                   "DSI Studio asks to report the exact release (date) used."),
    "LST-AI": (("lstai", "greedy", "hdbet"), "https://github.com/CompImg/LST-AI",
               "LST-AI asks to also credit greedy and HD-BET, and FastSurfer unless --segment_only is used."),
    "FastSurfer": (("fastsurfer2020", "fastsurfer2022"), "https://github.com/CompImg/LST-AI", None),
    "FSL": (("fsl",), None, None),
    "MNE-Python": (("mne2013", "mne_software"), "https://mne.tools/stable/documentation/cite.html", None),
    "MNE inverse methods": (("mne2014",), "https://mne.tools/stable/documentation/cite.html", None),
    "PyPREP": (("prep", "pyprep"), "https://pyprep.readthedocs.io/", None),
    "mne-icalabel": (("mne_icalabel", "iclabel"), "https://mne.tools/mne-icalabel/stable/cite.html", None),
}

# Run records -> step: (route, record name suffix, step key). Matrix records are told apart by their "modality".
RECORD_STEPS = (
    ("smri", "_smri.json", "fmriprep"), ("smri", "_smri_images.json", "images"),
    ("smri", "_smri_surface.json", "features"), ("smri", "_smri_mni.json", "mni"),
    ("smri", "_smri_auto.json", "auto_qc"),
    ("fmri", "_fmri.json", "fmriprep"), ("fmri", "_fmri_fc.json", "connectivity"),
    ("fmri", "_fmri_auto.json", "auto_qc"),
    ("dwi", "_dwi.json", "qsiprep"), ("dwi", "_qsirecon.json", "recon"), ("dwi", "_dwi_auto.json", "auto_qc"),
    ("flair", "_flair.json", "lstai"), ("flair", "_flair_regions.json", "regional"),
)
MATRIX_STEPS = {"dwi_mrtrix": "mrtrix_matrices", "dwi_dsi_studio": "dsi_matrices"}
BOILERPLATE = re.compile(r"^(?P<route>[^/]+)/(?:derivatives|reconstruction)/(?:[^/]+/){0,3}logs/"
                         r"CITATION\.(?:md|html|bib|tex)$")


# ---------------------------------------------------------------- package readers

class FolderSource:
    """Records of a project output or of an extracted package folder."""

    def __init__(self, root: Path):
        self.root = Path(root)

    def json(self, name: str):
        path = self.root / name
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        except (OSError, ValueError):
            return None

    def text(self, name: str) -> str | None:
        path = self.root / name
        try:
            return path.read_text(encoding="utf-8") if path.is_file() else None
        except (OSError, UnicodeDecodeError):
            return None

    def records(self, route: str) -> list[tuple[str, dict]]:
        folder = self.root / route / "qc"
        result = []
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else ():
            data = self.json(f"{route}/qc/{path.name}")
            if isinstance(data, dict):
                result.append((path.name, data))
        return result

    def boilerplate(self, route: str) -> list[str]:
        found = []
        for top in ("derivatives", "reconstruction"):
            base = self.root / route / top
            if not base.is_dir():
                continue
            for depth in range(4):
                pattern = "/".join(["*"] * depth + ["logs", "CITATION.*"])
                found.extend(path.relative_to(self.root).as_posix() for path in base.glob(pattern))
        return sorted(name for name in set(found) if BOILERPLATE.match(name))

    def routes(self) -> list[str]:
        return sorted(path.parent.name for path in self.root.glob("*/qc") if path.is_dir()) or \
            sorted(path.parent.name for path in self.root.glob("*/METHODS.md"))


class ArchiveSource:
    """Records inside a package archive (read without extracting it)."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.bundle = tarfile.open(self.path, "r:*")
        self.members = {self._name(member.name): member for member in self.bundle.getmembers()}

    @staticmethod
    def _name(name: str) -> str:
        return name[2:] if name.startswith("./") else name

    def close(self) -> None:
        self.bundle.close()

    def text(self, name: str) -> str | None:
        member = self.members.get(name)
        if member is None or not member.isfile():
            return None
        stream = self.bundle.extractfile(member)
        try:
            return stream.read().decode("utf-8") if stream else None
        except UnicodeDecodeError:
            return None

    def json(self, name: str):
        text = self.text(name)
        try:
            return json.loads(text) if text is not None else None
        except ValueError:
            return None

    def records(self, route: str) -> list[tuple[str, dict]]:
        result = []
        for name in sorted(self.members):
            path = PurePosixPath(name)
            if len(path.parts) == 3 and path.parts[:2] == (route, "qc") and path.suffix == ".json":
                data = self.json(name)
                if isinstance(data, dict):
                    result.append((path.name, data))
        return result

    def boilerplate(self, route: str) -> list[str]:
        return sorted(name for name in self.members
                      if name.startswith(route + "/") and BOILERPLATE.match(name) and self.members[name].isfile())

    def routes(self) -> list[str]:
        return sorted({PurePosixPath(name).parts[0] for name in self.members
                       if len(PurePosixPath(name).parts) >= 3 and PurePosixPath(name).parts[1] == "qc"})


# ---------------------------------------------------------------- facts

def _step_of(route: str, name: str, record: dict) -> str | None:
    if route == "dwi" and record.get("modality") in MATRIX_STEPS:
        return MATRIX_STEPS[record["modality"]]
    for owner, suffix, step in RECORD_STEPS:
        if owner == route and name.endswith(suffix):
            return step
    return None


def _flag_values(command, flag: str) -> list[str]:
    """Values after a command-line flag, up to the next flag."""
    if not isinstance(command, list):
        return []
    items = [str(item) for item in command]
    if flag not in items:
        return []
    values = []
    for item in items[items.index(flag) + 1:]:
        if item.startswith("-"):
            break
        values.append(item)
    return values


def _has_flag(command, flag: str) -> bool:
    return isinstance(command, list) and flag in [str(item) for item in command]


def collect(source, route: str) -> dict:
    """Everything METHODS.md says about one route, read from the package records."""
    provenance = source.json("provenance.json")
    provenance = provenance if isinstance(provenance, dict) else {}
    section = (provenance.get("modalities") or {}).get(route) or {}
    steps: dict[str, dict] = {}
    for name, record in source.records(route):
        step = _step_of(route, name, record)
        if step is None:
            continue
        entry = steps.setdefault(step, {"status": Counter(), "complete": []})
        entry["status"][str(record.get("status", "unknown"))] += 1
        if record.get("status") == "complete":
            entry["complete"].append(record)
    steps = {key: value for key, value in steps.items() if value["complete"]}
    eeg = source.json(f"{route}/processing_manifest.json") if route == "eeg" else None
    summary = source.json("qc_summary.json")
    qc_route = next((item for item in (summary.get("routes") or []) if isinstance(item, dict) and
                     item.get("modality") == route), {}) if isinstance(summary, dict) else {}
    coverage = qc_route.get("sdc_coverage") if isinstance(qc_route.get("sdc_coverage"), dict) else {}
    plan = qc_route.get("sdc_plan") if isinstance(qc_route.get("sdc_plan"), dict) else {}
    return {"route": route, "provenance": provenance, "section": section, "steps": steps,
            "sdc_coverage": str(coverage.get("text") or ""), "sdc_plan": plan,
            "eeg": eeg if isinstance(eeg, dict) else None, "boilerplate": source.boilerplate(route),
            "descriptions": (provenance.get("derivative_descriptions") or {}).get(route) or [],
            "atlases": provenance.get("atlas_definitions") or {}}


def _image(facts: dict, role: str) -> dict:
    return next((item for item in facts["section"].get("images") or [] if item.get("role") == role), {})


def _generated_by(facts: dict, tool: str) -> str | None:
    for description in facts["descriptions"]:
        for item in description.get("generated_by") or []:
            if isinstance(item, dict) and str(item.get("Name", "")).lower() == tool.lower() and item.get("Version"):
                return str(item["Version"])
    return None


def _version(facts: dict, tool: str, role: str, records: list[dict] = (), record_key: str = "") -> tuple[str, str]:
    """(version, where it was recorded); never a version that no record holds."""
    found = _generated_by(facts, tool)
    if found:
        return found, "GeneratedBy in the derivatives dataset_description.json"
    versions = sorted({str(record[record_key]) for record in records if record_key and record.get(record_key)})
    if versions:
        return ", ".join(versions), "run records"
    hint = _image(facts, role).get("version_hint")
    if hint:
        return str(hint), "container image reference"
    return "version not recorded", ""


def _origin(origin: str) -> str:
    return f" ({origin})" if origin else ""


def _image_text(image: dict) -> str:
    if not image.get("reference"):
        return "not configured"
    parts = [f"`{image['reference']}`"]
    if image.get("runtime"):
        parts.append(str(image["runtime"]))
    if image.get("sha256"):
        parts.append(f"SHA-256 {image['sha256']}")
    elif image.get("immutable_digest"):
        parts.append(f"digest sha256:{image['immutable_digest']}")
    elif image.get("repo_digests"):
        parts.append("digest " + ", ".join(image["repo_digests"]))
    elif image.get("image_id"):
        parts.append(f"image ID {image['image_id']}")
    else:
        parts.append("not pinned by a digest")
    return "; ".join(parts)


def _units(entry: dict, unit: str) -> str:
    done = len(entry["complete"])
    others = {key: value for key, value in entry["status"].items() if key != "complete"}
    text = f"{done} {unit}{'' if done == 1 else 's'} complete"
    if others:
        text += " (" + ", ".join(f"{value} {key}" for key, value in sorted(others.items())) + "; not described)"
    return text


def _plural(values) -> str:
    values = [str(value) for value in values if value]
    return ", ".join(values) if values else ""


def describe(facts: dict) -> tuple[list[str], list[str], list[str]]:
    """(sentences, step lines, tools to cite) for the steps that have complete run records."""
    route, steps = facts["route"], facts["steps"]
    sentences: list[str] = []
    lines: list[str] = []
    tools: list[str] = []

    def cite(*names: str) -> str:
        for name in names:
            if name not in tools:
                tools.append(name)
        return " [" + ", ".join(names) + "]"

    if "fmriprep" in steps:
        entry = steps["fmriprep"]
        records = entry["complete"]
        command = next((item.get("command") for item in records if item.get("command")), None)
        version, origin = _version(facts, "fMRIPrep", "fmriprep", records, "fmriprep_version")
        spaces = _plural(_flag_values(command, "--output-spaces"))
        recon_all = command is not None and not _has_flag(command, "--fs-no-reconall")
        if route == "smri":
            text = f"Anatomical preprocessing used fMRIPrep {version}{cite('fMRIPrep')}"
            text += " in anatomical-only mode" if _has_flag(command, "--anat-only") else ""
        else:
            task = _plural(_flag_values(command, "--task-id"))
            text = f"Anatomical and functional preprocessing used fMRIPrep {version}{cite('fMRIPrep')}"
            text += f" for the BOLD task `{task}`" if task else ""
        text += ", run once per visit" if any(item.get("session") for item in records) else ""
        if spaces:
            text += f", with outputs in {spaces}"
        if recon_all:
            text += f"; FreeSurfer surface reconstruction (recon-all) ran inside fMRIPrep{cite('FreeSurfer')}"
        sentences.append(text + ".")
        lines.append(f"fMRIPrep {version}{_origin(origin)}: {_units(entry, 'visit')}"
                     + ("" if command else "; no command in the run records"))
        patches = [item for item in facts["section"].get("patches") or [] if item.get("tool") == "fMRIPrep"]
        if patches:
            sentences.append(f"{len(patches)} source patch(es) were applied to fMRIPrep; they are listed below "
                             "with their purpose and SHA-256.")
    if "images" in steps:
        sentences.append("The skull-stripped T1 (FreeSurfer brain.mgz) was exported as NIfTI in native space.")
        lines.append(f"Skull-stripped T1 export: {_units(steps['images'], 'visit')}")
    if "features" in steps:
        sentences.append("Cortical thickness, surface area and grey-matter volume per region and subcortical "
                         f"volumes were tabulated from the FreeSurfer outputs{cite('FreeSurfer')}.")
        lines.append(f"FreeSurfer feature tables: {_units(steps['features'], 'visit')}")
    if "mni" in steps:
        sentences.append("Atlas region volumes were measured with the visit's fMRIPrep T1-to-MNI transform.")
        lines.append(f"Region volumes in MNI space: {_units(steps['mni'], 'visit')}")
    if "connectivity" in steps:
        settings = facts["section"].get("settings") or {}
        denoise = settings.get("fc_denoising") or {}
        values = ", ".join(f"{key} = {denoise[key]}" for key in sorted(denoise)
                           if key not in ("note", "script_sha256"))
        text = ("Regional time series and functional connectivity were computed per run and atlas with the "
                f"UnifiedNeuroPrep FC step (nilearn{cite('nilearn')}, inside the image "
                f"{_image_text(_image(facts, 'unifiedneuroprep'))})")
        if settings.get("atlas_space"):
            text += f" in {settings['atlas_space']}"
        sentences.append(text + "." + (f" Denoising defaults recorded: {values}; each run's "
                                       "denoise_settings.json lists the confounds used." if values else ""))
        lines.append(f"Denoising, ROI time series and FC: {_units(steps['connectivity'], 'visit')}")
    if "qsiprep" in steps:
        entry = steps["qsiprep"]
        version, origin = _version(facts, "QSIPrep", "qsiprep")
        command = next((item.get("command") for item in entry["complete"] if item.get("command")), None)
        resolution = _plural(_flag_values(command, "--output-resolution"))
        text = f"Diffusion MRI preprocessing used QSIPrep {version}{cite('QSIPrep')}, run once per subject"
        sentences.append(text + (f", output resolution {resolution} mm" if resolution else "") + ".")
        lines.append(f"QSIPrep {version}{_origin(origin)}: {_units(entry, 'subject')}")
    if "recon" in steps:
        entry = steps["recon"]
        version, origin = _version(facts, "QSIRecon", "qsirecon")
        specs = sorted({PurePosixPath(str(item.get("spec"))).name for item in entry["complete"] if item.get("spec")})
        kinds = {item.get("kind") for item in entry["complete"]}
        text = f"Reconstruction and tractography used QSIRecon {version}{cite('QSIRecon')}"
        text += f" with the reconstruction spec(s) {', '.join(f'`{spec}`' for spec in specs)}" if specs else ""
        if "mrtrix" in kinds:
            text += f"; the MRtrix3 workflow{cite('MRtrix3')}"
        if "dsi_studio" in kinds:
            text += f"; the DSI Studio workflow{cite('DSI Studio')}"
        sentences.append(text + ".")
        lines.append(f"QSIRecon {version}{_origin(origin)}: "
                     f"{_units(entry, 'reconstruction')}")
    for step, tool, verb in (("mrtrix_matrices", "MRtrix3", "MRtrix3 tck2connectome"),
                             ("dsi_matrices", "DSI Studio", "DSI Studio")):
        if step in steps:
            entry = steps[step]
            atlases = sorted({str(item["atlas"]) for item in entry["complete"] if item.get("atlas")})
            metrics = sorted({str(item["metric"]) for item in entry["complete"] if item.get("metric")})
            text = f"Structural connectivity matrices were computed with {verb}{cite(tool)}"
            text += f" for {len(atlases)} atlas(es)" if atlases else ""
            text += f" ({', '.join(metrics)})" if metrics else ""
            sentences.append(text + ".")
            lines.append(f"{verb} matrices: {_units(entry, 'matrix record')}"
                         + (f"; atlases {', '.join(atlases)}" if atlases else ""))
    if "lstai" in steps:
        entry = steps["lstai"]
        version, origin = _version(facts, "LST-AI", "lstai")
        command = next((item.get("command") for item in entry["complete"] if item.get("command")), None)
        threshold = _plural(_flag_values(command, "--threshold"))
        names = ("LST-AI",) if command is None or _has_flag(command, "--segment_only") else ("LST-AI", "FastSurfer")
        text = f"White-matter hyperintensities were segmented with LST-AI {version}{cite(*names)}"
        sentences.append(text + (f", lesion probability threshold {threshold}" if threshold else "") + ".")
        lines.append(f"LST-AI {version}{_origin(origin)}: {_units(entry, 'visit')}")
    if "regional" in steps:
        sentences.append(f"Regional lesion load used FreeSurfer{cite('FreeSurfer')} anatomy and FSL"
                         f"{cite('FSL')} registrations (image {_image_text(_image(facts, 'flair_regional'))}).")
        lines.append(f"Regional lesion load: {_units(steps['regional'], 'visit')}")
    if route == "eeg" and facts["eeg"]:
        data = facts["eeg"]
        packages = data.get("packages") or {}
        results = data.get("results") or {}
        method = data.get("method") or {}
        known = lambda name: packages.get(name) not in (None, "", "unavailable")  # noqa: E731
        if results.get("success"):
            version = packages.get("mne", "version not recorded")
            text = f"EEG was preprocessed with MNE-Python {version}{cite('MNE-Python')}"
            if method.get("resample_hz"):
                text += f", resampled to {method['resample_hz']} Hz"
            if method.get("bandpass_hz"):
                low, high = (list(method["bandpass_hz"]) + [None, None])[:2]
                text += f", band-pass filtered {low}-{high} Hz"
            if known("pyprep"):
                text += f"; bad channels were detected with PyPREP {packages['pyprep']}{cite('PyPREP')}"
            settings = facts["section"].get("settings") or {}
            if settings.get("ica") and known("mne-icalabel"):
                text += (f"; ICA components were labelled with ICLabel (mne-icalabel {packages['mne-icalabel']})"
                         f"{cite('mne-icalabel')}")
            sentences.append(text + ".")
            if settings.get("source"):
                sentences.append("Source estimation was enabled in the recorded settings (MNE inverse methods"
                                 f"{cite('MNE inverse methods')}).")
            lines.append(f"EEG preprocessing: {data.get('recordings', 0)} recording(s); conditions "
                         + ", ".join(f"{value} {key}" for key, value in sorted(results.items())))
    for step, unit in (("auto_qc", "visit"),):
        if step in steps:
            lines.append(f"Automatic QC metrics: {_units(steps[step], unit)} (flags are for review; "
                         "a researcher decides)")
    return sentences, lines, tools


def _settings_lines(settings: dict) -> list[str]:
    lines = []
    for key in sorted(settings):
        value = settings[key]
        if value in (None, "", [], {}) or key == "fc_denoising":
            continue
        if isinstance(value, (list, tuple)):
            value = " ".join(str(item) for item in value)
        elif isinstance(value, dict):
            value = json.dumps(value, sort_keys=True)
        lines.append(f"`{key}`: {value}")
    return lines


def _sdc_plan_lines(plan: dict) -> list[str]:
    """METHODS.md lines of the per-site SDC plan: the rule, one note per site that is not plain SDC, the count of
    visits without SDC by decision (each one is listed in qc_summary.json sdc_plan.records and sdc_plan.tsv)."""
    records = [item for item in plan.get("records") or [] if isinstance(item, dict)]
    notes = [str(item.get("issue", "")) for item in records if item.get("category") == "dataset_note"]
    visits = [item for item in records if item.get("category") in ("no_sdc_site", "no_sdc_longitudinal")]
    mixed = [item for item in records if item.get("category") == "dataset_note" and
             item.get("site_decision") in ("nosdc_mixed", "keep_mixed", "sdc_minority", "sdc_advise_nosdc")]
    if not plan or not (mixed or visits):  # every site plain SDC or plain no SDC: nothing was decided
        return []
    subject_rule = sum(item.get("category") == "no_sdc_longitudinal" for item in visits)
    lines = ["", "Distortion correction was decided before processing (sites from " +
             str(plan.get("site_method") or "the data") + "): SDC wherever the data allow, and every visit of a "
             "subject processed the same way (a subject with a visit without a usable field map has no visit with "
             "SDC); a whole site runs without SDC only by a person's choice."]
    lines += [""] + [f"- {note}" for note in notes]
    if visits:
        lines += ["", f"{len(visits)} visit(s) with a usable field map were processed without SDC on purpose "
                      f"({subject_rule} by the subject rule, {len(visits) - subject_rule} because of their site); "
                      "each is listed in sdc_plan.tsv and in qc_summary.json (sdc_plan)."]
    return lines


def render(facts: dict, project: str | None = None) -> str:
    """METHODS.md text for one route."""
    route = facts["route"]
    provenance, section = facts["provenance"], facts["section"]
    sentences, step_lines, tools = describe(facts)
    environment = section.get("environment") or provenance.get("environment") or {}
    unp = environment.get("unifiedneuroprep") or {}
    version = unp.get("version") or (provenance.get("pipeline") or {}).get("version") or __version__
    code = unp.get("code") or {}
    created = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    title = f"# Methods: {ROUTE_LABELS.get(route, route)}" + (f" ({project})" if project else "")
    out = [title, "",
           f"_Draft written by UnifiedNeuroPrep {__version__} on {created} from the provenance and run records "
           "in this package. Only steps with complete run records are described; edit the wording, keep the "
           "versions and the references. Regenerate with `./run.sh methods <package>`._", "", "## Processing", ""]
    lead = (f"Data were processed with UnifiedNeuroPrep {version} [UnifiedNeuroPrep]" if provenance else
            "Data were processed with UnifiedNeuroPrep [UnifiedNeuroPrep]")
    if code.get("git_commit"):
        lead += f" (git commit {code['git_commit'][:12]}" + (", with local changes" if code.get("git_dirty") else "") + ")"
    lead += f", {ROUTE_LABELS.get(route, route)} route."
    if not provenance:
        out += [lead, "",
                "This package has no provenance.json: tool versions, images and settings are not recorded, "
                "so they are not stated here."]
    else:
        out.append(lead)
    if "UnifiedNeuroPrep" not in tools:
        tools.insert(0, "UnifiedNeuroPrep")
    if sentences:
        out += ["", " ".join(sentences)]
    else:
        out += ["", "No step of this route has a complete run record in this package; nothing is described as run."]
    if step_lines:
        out += ["", "## Steps with complete run records", ""] + [f"- {line}" for line in step_lines]
    sdc_lines = _sdc_plan_lines(facts.get("sdc_plan") or {})
    main_step = {"fmri": "fmriprep", "dwi": "qsiprep"}.get(route)
    if main_step in facts["steps"] and ((route == "fmri" and facts.get("sdc_coverage")) or sdc_lines):
        # how many sessions have no distortion correction, and why (qc_summary.json sdc_coverage), and the
        # per-site SDC plan decided before processing (qc_summary.json sdc_plan)
        out += ["", "## Distortion correction (SDC)"]
        if route == "fmri" and facts.get("sdc_coverage"):
            out += ["", facts["sdc_coverage"]]
        out += sdc_lines
    software = []
    if code:
        software.append(f"UnifiedNeuroPrep {version}; source SHA-256 {code.get('source_sha256', 'not recorded')}"
                        + (f"; git commit {code['git_commit']}" if code.get("git_commit") else ""))
    for image in section.get("images") or []:
        software.append(f"Image `{image.get('role')}`: {_image_text(image)}"
                        + (f" (version {image['version_hint']} from the reference)" if image.get("version_hint")
                           else ""))
    runtime = (environment.get("container_runtime") or {}).get("versions") or {}
    for name, text in sorted(runtime.items()):
        software.append(f"Container runtime {name}: {text}")
    for description in facts["descriptions"]:
        for item in description.get("generated_by") or []:
            if isinstance(item, dict) and item.get("Name"):
                container = item.get("Container") or {}
                tag = container.get("Tag") if isinstance(container, dict) else None
                software.append(f"{item['Name']} {item.get('Version', '')}".strip()
                                + f" (GeneratedBy in {description.get('file')}" + (f", container {tag}" if tag else "")
                                + ")")
    if facts["eeg"] and facts["eeg"].get("packages"):
        software.append("EEG Python packages: " + ", ".join(
            f"{name} {value}" for name, value in sorted(facts["eeg"]["packages"].items())))
    for patch in section.get("patches") or []:
        software.append(f"{patch.get('tool')} patch `{patch.get('name')}`"
                        + (f": {patch['purpose']}" if patch.get("purpose") else "")
                        + f" (SHA-256 {patch.get('sha256') or patch.get('edit_sha256') or 'not recorded'})")
    if software:
        out += ["", "## Software, images and versions as recorded", ""] + [f"- {line}" for line in software]
    settings = _settings_lines(section.get("settings") or {})
    if settings:
        out += ["", "## Result-relevant settings (provenance.json)", ""] + [f"- {line}" for line in settings]
    atlases = []
    for key in ("fmri", "dwi", "flair"):
        entry = facts["atlases"].get(key) or {}
        uses = {"fmri": "connectivity", "dwi": ("mrtrix_matrices", "dsi_matrices"), "flair": "regional"}[key]
        ran = any(step in facts["steps"] for step in ((uses,) if isinstance(uses, str) else uses))
        if key == route and ran and entry.get("atlases"):
            atlases = [item.get("file") for item in entry["atlases"]]
            out += ["", "## Atlases", "",
                    f"{len(atlases)} atlas file(s) in {entry.get('space')}, listed with SHA-256 in provenance.json "
                    "(atlas_definitions): " + ", ".join(f"`{name}`" for name in atlases)
                    + ". Cite the source publication of each atlas you report."]
    if facts["boilerplate"]:
        out += ["", "## Boilerplate written by the tools", "",
                "These files were written by the tools themselves and are part of this package; use them as their "
                "authors ask instead of a paraphrase:", ""]
        out += [f"- `{name}`" for name in facts["boilerplate"]]
        if route in ("smri", "fmri") and any("/derivatives/logs/" in name for name in facts["boilerplate"]) and \
                any(item.get("session") for item in (facts["steps"].get("fmriprep") or {}).get("complete", [])):
            out += ["", "With one fMRIPrep run per visit, the boilerplate kept is the one of the first visit merged; "
                    "counts of runs it mentions refer to that visit."]
    refs = []
    for tool in tools:
        keys, page, note = TOOLS[tool]
        for key in keys:
            text = REFERENCES[key].format(version=version if provenance else
                                          f"{__version__} (the version that wrote this text; the processing "
                                          "version is not recorded)")
            if text not in [item for _, item in refs]:
                refs.append((tool, text))
    out += ["", "## References", ""]
    out += [f"{number}. [{tool}] {text}" for number, (tool, text) in enumerate(refs, 1)]
    notes = [(tool, TOOLS[tool][1], TOOLS[tool][2]) for tool in tools if TOOLS[tool][1] or TOOLS[tool][2]]
    if notes:
        out += ["", "How each tool asks to be cited:", ""]
        out += [f"- {tool}: " + " ".join(part for part in (note, f"See {page}." if page else "") if part)
                for tool, page, note in notes]
    level = section.get("reproducibility") or {}
    if level.get("level") is not None:
        out += ["", "## Reproducibility", "",
                f"Reproducibility level {level['level']}/5 ({level.get('label')}) as recorded when the package was "
                "written; the scale is explained in the UnifiedNeuroPrep documentation (docs/REPRODUCIBILITY.md)."]
    return "\n".join(out).rstrip() + "\n"


def plain_text(markdown: str) -> str:
    """The same text without Markdown markup."""
    lines = []
    for line in markdown.splitlines():
        heading = re.match(r"^(#+)\s+(.*)$", line)
        if heading:
            text = heading.group(2)
            lines += [text, ("=" if len(heading.group(1)) == 1 else "-") * len(text)]
            continue
        line = re.sub(r"`([^`]*)`", r"\1", line)
        line = re.sub(r"^_(.*)_$", r"\1", line)
        lines.append(line.replace("**", ""))
    return "\n".join(lines).rstrip() + "\n"


def methods_for(source, route: str, project: str | None = None) -> tuple[str, str]:
    """(METHODS.md, METHODS.txt) for one route of a package source."""
    if not project:
        summary = source.json("qc_summary.json")
        project = summary.get("project") if isinstance(summary, dict) and isinstance(summary.get("project"), str) \
            else None
    markdown = render(collect(source, route), project)
    return markdown, plain_text(markdown)


# ---------------------------------------------------------------- ./run.sh methods

def _project_name(archive_name: str, route: str) -> str | None:
    suffix = f"_{route}.tar"
    return archive_name[:-len(suffix)] if archive_name.endswith(suffix) else None


def _from_archive(path: Path, route: str | None, regenerate: bool, text: bool) -> list[str]:
    source = ArchiveSource(path)
    try:
        routes = [route] if route else source.routes()
        result = []
        for name in routes:
            stored = None if regenerate else source.text(f"{name}/{METHODS_NAMES[1 if text else 0]}")
            if stored is None:
                markdown, plain = methods_for(source, name, _project_name(path.name, name))
                stored = plain if text else markdown
            result.append(stored)
        return result
    finally:
        source.close()


def texts_for(target: Path, route: str | None = None, regenerate: bool = False, text: bool = False) -> list[str]:
    """METHODS texts of a package folder, a package archive, an extracted package or a folder of packages."""
    target = Path(target).expanduser()
    name = METHODS_NAMES[1 if text else 0]
    if target.is_file() and target.name == "manifest.json":
        target = target.parent
    if target.is_file():
        if not tarfile.is_tarfile(target):
            raise ValueError(f"{target} is not a package archive (.tar)")
        return _from_archive(target, route, regenerate, text)
    if not target.is_dir():
        raise ValueError(f"{target} does not exist")
    manifest_path = target / "manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        modality = route or manifest.get("modality")
        beside = target / name
        if not regenerate and beside.is_file() and (route is None or route == manifest.get("modality")):
            return [beside.read_text(encoding="utf-8")]
        archive = target / str(manifest.get("archive", ""))
        if not archive.is_file():
            raise ValueError(f"the archive named in {manifest_path} is missing")
        return _from_archive(archive, modality, regenerate, text)
    packages = sorted(path.parent for path in target.glob("*/manifest.json"))
    if packages:
        return [item for folder in packages if route in (None, folder.name)
                for item in texts_for(folder, None, regenerate, text)]
    source = FolderSource(target)
    routes = [route] if route else source.routes()
    if not routes:
        raise ValueError(f"no package found in {target} (expected manifest.json, a .tar archive or "
                         "an extracted package with <route>/qc/)")
    result = []
    for item in routes:
        stored = None if regenerate else source.text(f"{item}/{name}")
        if stored is None:
            markdown, plain = methods_for(source, item)
            stored = plain if text else markdown
        result.append(stored)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="unifiedneuroprep methods",
        description="Print the methods text of a package: the steps that ran, recorded versions and settings, "
                    "and the references each tool asks for")
    parser.add_argument("package", type=Path, help="package folder (with manifest.json), .tar archive, extracted "
                                                   "package, or <output>/packages")
    parser.add_argument("--route", help="only this route (smri, fmri, dwi, flair, eeg)")
    parser.add_argument("--text", action="store_true", help="plain text instead of Markdown")
    parser.add_argument("--regenerate", action="store_true",
                        help="rebuild from the package records instead of printing the stored METHODS file")
    args = parser.parse_args(argv)
    try:
        texts = texts_for(args.package, args.route, args.regenerate, args.text)
    except (OSError, ValueError, tarfile.TarError) as exc:
        print(f"unifiedneuroprep methods: {exc}", file=sys.stderr)
        return 2
    if not texts:
        print(f"unifiedneuroprep methods: no route found in {args.package}", file=sys.stderr)
        return 2
    sys.stdout.write("\n".join(texts))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
