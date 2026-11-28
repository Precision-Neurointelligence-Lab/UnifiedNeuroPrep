# Lessons index for mri-data-organization

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

80 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 40 46 52 54 |
| BIDS layout, sidecars, inventory | 28 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 74 92 95 |
| Image headers and orientation | 13 | 11 12 13 16 17 32 43 45 47 48 67 75 95 |
| Field maps and distortion correction | 14 | 19 31 32 41 42 43 44 45 51 55 56 71 72 79 |
| fMRIPrep | 6 | 11 31 44 45 47 54 |
| FreeSurfer (recon-all, aseg, surfaces) | 4 | 13 16 17 28 |
| Registration, templates, MNI space | 8 | 12 13 17 45 48 71 72 93 |
| Slice timing, TR, BOLD metadata | 4 | 35 47 57 66 |
| Confounds, motion, denoising, scrubbing | 4 | 31 54 71 93 |
| Atlases, ROI time series, FC matrices | 3 | 31 67 76 |
| QSIPrep / DWI preprocessing | 9 | 11 17 31 32 41 42 44 71 82 |
| EEG and MNE (ICA, ICLabel, montage, events) | 3 | 32 78 82 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 2 | 11 17 |
| QC review, flags, exclusion | 19 | 20 21 24 26 31 32 39 44 66 71 74 77 78 84 86 90 92 93 94 |
| Slurm, job arrays, time limits, reruns | 14 | 12 13 16 17 20 25 42 60 67 69 77 93 94 95 |
| Containers and environments (Apptainer, Python) | 1 | 70 |
| Disk space, work folders, cleanup | 8 | 13 17 20 25 73 74 91 95 |
| Packaging, manifests, delivery | 30 | 25 26 27 31 37 38 39 46 53 66 68 69 70 72 75 77 78 79 80 83 84 85 86 87 88 89 91 92 93 94 |
| Phenotypes, ages, IDs, sessions | 11 | 23 24 27 36 37 38 40 49 53 58 59 |
| Data transfer (download, upload) | 5 | 31 46 77 88 89 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| Review, packaging and delivery | 30 | 66-95 |
