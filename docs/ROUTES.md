# Processing routes

Each route turns one modality of a BIDS study into derivatives, QC evidence and a package. The per-route guides list files and settings: [sMRI](../pipelines/smri/README.md), [fMRI](../pipelines/fmri/README.md), [DWI](../pipelines/dwi/README.md), [EEG](../pipelines/eeg/generic/README.md), [FLAIR](../pipelines/flair/README.md).

| Route | Input | Tools | Output and QC |
| --- | --- | --- | --- |
| DICOM to BIDS | DICOM series | dcm2niix, nibabel | Images, sidecars and a mapping for review |
| sMRI | T1w BIDS | fMRIPrep anatomy-only mode, FreeSurfer, ANTs | Native and MNI images, FreeSurfer tables, atlas volumes, brain-mask/Jacobian QC and report |
| Resting fMRI | T1w and task-matched BOLD | fMRIPrep; Nilearn when an atlas is configured | Preprocessed BOLD, confounds, motion/tSNR/overlap/SDC QC, ROI signals and FC matrices |
| DWI | T1w, DWI, `.bval` and `.bvec` | QSIPrep; QSIRecon and either MRtrix or DSI Studio when configured | Corrected DWI, motion/registration/tractography QC, reconstruction and structural matrices |
| EEG | BIDS EEG | MNE-Python, PyPREP, ICLabel; MNE source model when enabled | Cleaned FIF, ICA and condition-level QC, channel power; optional source ROI time series, power and connectivity |
| FLAIR / WMH | T1w and FLAIR | LST-AI; optional FSL and FreeSurfer regional environment | Native lesion images, total volume and overlay QC; optional PV/deep, JHU, lobar and bullseye measures |

## Task fMRI

The fMRI route processes the BOLD runs of one task label, `[fmri].task` (default `rest`). Set it to another BIDS task label to preprocess task BOLD with the same steps. BOLD of other tasks is not processed; `plan` lists it as a pre-flight warning. No task model (GLM) is fitted.

## Atlases and connectivity

The example project enables the **13 included atlases** for both resting fMRI and DWI. In a single `run`, fMRIPrep prepares BOLD, the FC stage denoises each run, extracts all 13 regional time series and writes an FC matrix for each atlas. QSIPrep prepares DWI, QSIRecon reconstructs it, and the selected connectivity backend makes structural matrices for the same atlas set. The example selects **DSI Studio**; set `connectomes = ["mrtrix"]` with an appropriate MRtrix QSIRecon spec to run the MRtrix extraction, or select both when a spec supplies both input types. MRtrix writes streamline count, SIFT2-weighted count, inverse-volume-weighted count and mean-length matrices per atlas, with atlas and tracking QC. These stages run automatically after their required inputs and tools pass `plan`; no separate atlas command is needed.

The 13 original bundled atlas definitions use **MNI152NLin6Asym**. sMRI regional volumes and resting fMRI FC use those definitions in that reference space; fMRIPrep requests 2 mm BOLD for FC. DWI uses a matching converted MNI152NLin2009cAsym atlas set as an intermediate, then registers each atlas to the session's QSIPrep diffusion grid for SC. The three routes therefore share atlas names and intended region definitions, while their image grids differ. Review DWI registration, coverage and missing-region QC before comparing FC and SC. See the [sMRI](../pipelines/smri/README.md), [fMRI](../pipelines/fmri/README.md) and [DWI](../pipelines/dwi/README.md) route guides for files and settings.

## EEG

The EEG route reads EDF, BDF, BrainVision, EEGLAB, FIF, CNT, GDF and MFF from any BIDS study. Eye-state labels are optional; a condition with less than 60 s usable is skipped while the other is processed. The notch frequency comes from BIDS `PowerLineFrequency` (or `[eeg].line_freq`); see the [EEG route guide](../pipelines/eeg/generic/README.md). EEG can run in a container or in a host Python ([SETUP.md](SETUP.md#eeg-in-a-host-python)).

## FLAIR / WMH

FLAIR runs native lesion segmentation by default. The [FLAIR route guide](../pipelines/flair/README.md) explains how to enable the optional FreeSurfer/FSL regional analysis and its QC.

## Inventory and phenotype

The shared inventory records subject, session and visit structure. A user-supplied phenotype CSV can add sex, diagnosis and age. Subject-level sex and diagnosis carry across visits; baseline age is not copied to later visits unless a visit-specific age is supplied.

[Lessons from preprocessing](LESSONS.md) covers input traps, modality-specific failures and what a reviewer should check; its manual checks are not presented as automatic QC.

## Not covered

ASL, MEG and PET have no route. Other modalities can be added as extension routes, each described by a TOML manifest in `extensions/` (see `src/unifiedneuroprep/extensions.py`).
