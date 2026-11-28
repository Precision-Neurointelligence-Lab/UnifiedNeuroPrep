# Lessons index for dsi-studio-tool

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

92 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 28 31 40 46 52 54 74 86 |
| BIDS layout, sidecars, inventory | 29 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 66 84 88 90 |
| Image headers and orientation | 16 | 11 12 13 16 17 32 43 45 47 48 66 78 83 93 97 100 |
| Field maps and distortion correction | 16 | 19 31 32 41 42 43 44 45 51 55 56 69 70 73 84 89 |
| fMRIPrep | 7 | 11 31 44 45 47 54 66 |
| FreeSurfer (recon-all, aseg, surfaces) | 11 | 13 16 17 28 91 92 94 96 97 99 103 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 3 | 75 89 106 |
| Registration, templates, MNI space | 11 | 12 13 17 45 48 66 78 93 95 97 100 |
| Slice timing, TR, BOLD metadata | 3 | 35 47 57 |
| Confounds, motion, denoising, scrubbing | 5 | 31 54 75 76 106 |
| Atlases, ROI time series, FC matrices | 12 | 31 67 78 79 82 86 87 93 95 98 102 105 |
| QSIPrep / DWI preprocessing | 43 | 11 17 31 32 41 42 44 66 67 68 69 70 71 72 73 74 75 76 77 78 79 83 84 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 105 106 |
| QSIRecon, tractography, structural connectomes | 18 | 66 67 71 72 75 77 80 81 85 92 94 95 98 101 102 105 106 107 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 32 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 2 | 11 17 |
| QC review, flags, exclusion | 13 | 20 21 24 26 31 32 39 44 71 72 97 101 104 |
| Slurm, job arrays, time limits, reruns | 11 | 12 13 16 17 20 25 42 60 72 102 103 |
| Containers and environments (Apptainer, Python) | 1 | 66 |
| Disk space, work folders, cleanup | 9 | 13 17 20 25 93 99 102 103 105 |
| Packaging, manifests, delivery | 9 | 25 26 27 31 37 38 39 46 53 |
| Phenotypes, ages, IDs, sessions | 11 | 23 24 27 36 37 38 40 49 53 58 59 |
| Data transfer (download, upload) | 2 | 31 46 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| DWI and structural connectivity | 42 | 66-107 |
