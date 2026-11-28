---
name: using-neuro-skills
description: "This skill should be used at the start of EVERY neuroimaging task (MRI, fMRI, DWI, EEG, FLAIR/WMH, BIDS; planning, commands or code; even a single command) - it asks the agent to open the matching tool skill before answering and lists which UnifiedNeuroPrep skill covers which tool."
when_to_use: "Any request that mentions a neuroimaging tool, file type or processing step."
---

# using-neuro-skills

If a skill below may apply, open it before answering. Tested defaults, version pitfalls and output checks are in the
skills, not in general knowledge.

| task mentions | open |
|---|---|
| bet, fast, first, flirt, fnirt, mcflirt, feat, melodic, fix, randomise, topup, eddy, dtifit, bedpostx, probtrackx, xtract, TBSS | `fsl-tool` |
| recon-all, FastSurfer, SynthSeg, SAMSEG, aseg/aparc stats | `freesurfer-tool` |
| nilearn, confounds, maskers, ROI time series, connectome, seed map, GLM in Python | `nilearn-tool` |
| DIPY, median_otsu, TensorModel, patch2self | `dipy-tool` |
| DICOM, dcm2niix, heudiconv, BIDS, sidecars | `dcm2niix-bids` |
| fMRIPrep, sMRIPrep, XCP-D | `fmriprep-tool` |
| HCP Pipelines, MSMAll, CIFTI, HCP diffusion | `hcp-pipelines` |
| QSIPrep, QSIRecon | `qsiprep-tool` |
| MRtrix3, CSD, tckgen, SIFT2, connectome | `mrtrix3-tool` |
| DSI Studio, GQI | `dsi-studio-tool` |
| EEG, MNE, EEGLAB, FieldTrip, ERP, ICA | `mne-eeg-tool` |
| WMH, FLAIR lesions, LST, BIANCA, nnU-Net WMH | `wmh-segmentation` |
| AFNI, SPM, CAT12, CONN, DCM, group level | `afni-spm-conn` |
| whole-dataset planning, pre-flight, reruns | `mri-preprocessing`, `dwi-preprocessing`, `eeg-preprocessing`, `flair-wmh` |
| downloads, uploads, verification of transfers | `data-transfer` |
| reviewing the QC of a finished dataset | `qc-review` |
| subject/visit tables, IDs, long/cross, packages | `mri-data-organization` |

## Thoughts that mean: open the skill
| thought | reality |
|---|---|
| "This is a single standard command" | Single commands carry the flags, output names and checks that decide whether the result is usable. Open the tool skill. |
| "I know this tool well" | The skill has tested defaults and version pitfalls. Open it. |
| "The task already lists the key points" | The skill turns each key point into code and adds the output checks. Open it. |
| "Reading costs time" | One short file. Open it. |
| "Another tool or route does this better" | Stay with the tool the task names; propose a switch, do not make it silently. |
| "I will regenerate that input to be safe" | Use the file the task gives (aparc+aseg, mask, confounds, transform). |

After opening a tool skill, follow its checklist: every step as code, the given inputs used, a missing input reported
as `Missing required input: <name>` with exit 1, outputs in the requested folder, checks that fail loudly, a metadata
JSON and a verification after the run finishes.

## Lessons

`references/lessons-index.md` lists the shared input lessons of `references/lessons.md` per tool and topic; each
tool skill carries the rows for its own modality.

## Optional: with the UnifiedNeuroPrep CLI

When the task leaves the tool open, the UnifiedNeuroPrep CLI runs whole routes (DICOM to BIDS, sMRI, fMRI, DWI, EEG,
FLAIR) on a BIDS dataset:

```bash
./run.sh doctor                      # machine check, read-only
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml           # ready, skipped and blocked routes
./run.sh skills list                 # the skills in this repository
```
