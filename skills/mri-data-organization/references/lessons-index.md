# Lessons index for mri-data-organization

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

67 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 5 | 27 35 38 44 46 |
| BIDS layout, sidecars, inventory | 20 | 11 15 17 18 19 26 28 30 31 32 36 38 44 47 48 49 52 63 79 82 |
| Image headers and orientation | 11 | 11 12 13 16 17 37 39 40 59 64 82 |
| Field maps and distortion correction | 7 | 19 36 37 43 47 48 61 |
| fMRIPrep | 4 | 11 37 39 46 |
| FreeSurfer (recon-all, aseg, surfaces) | 4 | 13 16 17 27 |
| Registration, templates, MNI space | 7 | 12 13 17 37 40 61 80 |
| Slice timing, TR, BOLD metadata | 4 | 32 39 49 58 |
| Confounds, motion, denoising, scrubbing | 3 | 46 61 80 |
| Atlases, ROI time series, FC matrices | 2 | 59 65 |
| QSIPrep / DWI preprocessing | 5 | 11 17 36 61 69 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 69 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 2 | 11 17 |
| QC review, flags, exclusion | 13 | 20 21 25 58 61 63 66 71 73 77 79 80 81 |
| Slurm, job arrays, time limits, reruns | 12 | 12 13 16 17 20 24 52 59 66 80 81 82 |
| Containers and environments (Apptainer, Python) | 1 | 60 |
| Disk space, work folders, cleanup | 8 | 13 17 20 24 62 63 78 82 |
| Packaging, manifests, delivery | 22 | 24 25 26 34 38 45 58 60 64 66 67 70 71 72 73 74 75 76 78 79 80 81 |
| Phenotypes, ages, IDs, sessions | 9 | 23 26 33 34 35 41 45 50 51 |
| Data transfer (download, upload) | 4 | 38 66 75 76 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 11-52 |
| Review, packaging and delivery | 25 | 58-82 |
