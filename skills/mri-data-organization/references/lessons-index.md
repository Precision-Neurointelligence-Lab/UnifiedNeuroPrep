# Lessons index for mri-data-organization

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

72 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 39 42 48 50 |
| BIDS layout, sidecars, inventory | 23 | 11 15 17 18 19 24 27 29 32 33 34 37 38 40 42 48 51 52 53 56 67 84 87 |
| Image headers and orientation | 11 | 11 12 13 16 17 41 43 44 63 68 87 |
| Field maps and distortion correction | 8 | 19 31 40 41 47 51 52 65 |
| fMRIPrep | 5 | 11 31 41 43 50 |
| FreeSurfer (recon-all, aseg, surfaces) | 4 | 13 16 17 28 |
| Registration, templates, MNI space | 7 | 12 13 17 41 44 65 85 |
| Slice timing, TR, BOLD metadata | 4 | 34 43 53 62 |
| Confounds, motion, denoising, scrubbing | 4 | 31 50 65 85 |
| Atlases, ROI time series, FC matrices | 3 | 31 63 69 |
| QSIPrep / DWI preprocessing | 6 | 11 17 31 40 65 74 |
| EEG and MNE (ICA, ICLabel, montage, events) | 2 | 71 74 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 2 | 11 17 |
| QC review, flags, exclusion | 17 | 20 21 24 26 31 38 62 65 67 70 71 76 78 82 84 85 86 |
| Slurm, job arrays, time limits, reruns | 12 | 12 13 16 17 20 25 56 63 70 85 86 87 |
| Containers and environments (Apptainer, Python) | 1 | 64 |
| Disk space, work folders, cleanup | 8 | 13 17 20 25 66 67 83 87 |
| Packaging, manifests, delivery | 26 | 25 26 27 31 36 37 38 42 49 62 64 68 70 71 72 75 76 77 78 79 80 81 83 84 85 86 |
| Phenotypes, ages, IDs, sessions | 11 | 23 24 27 35 36 37 39 45 49 54 55 |
| Data transfer (download, upload) | 5 | 31 42 70 80 81 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 11-56 |
| Review, packaging and delivery | 26 | 62-87 |
