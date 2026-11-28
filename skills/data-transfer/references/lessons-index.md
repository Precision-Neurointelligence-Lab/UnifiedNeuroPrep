# Lessons index for data-transfer

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

128 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 5 | 27 35 38 44 46 |
| BIDS layout, sidecars, inventory | 21 | 11 15 17 18 19 26 28 30 31 32 36 38 44 47 48 49 52 118 131 147 150 |
| Image headers and orientation | 11 | 11 12 13 16 17 37 39 40 127 132 150 |
| Field maps and distortion correction | 7 | 19 36 37 43 47 48 129 |
| fMRIPrep | 5 | 11 37 39 46 106 |
| FreeSurfer (recon-all, aseg, surfaces) | 6 | 13 16 17 27 60 119 |
| Registration, templates, MNI space | 8 | 12 13 17 37 40 89 129 148 |
| Slice timing, TR, BOLD metadata | 4 | 32 39 49 126 |
| Confounds, motion, denoising, scrubbing | 3 | 46 129 148 |
| Atlases, ROI time series, FC matrices | 3 | 84 127 133 |
| QSIPrep / DWI preprocessing | 8 | 11 17 36 99 100 101 129 137 |
| EEG and MNE (ICA, ICLabel, montage, events) | 2 | 62 137 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 2 | 11 17 |
| QC review, flags, exclusion | 15 | 20 21 25 60 100 126 129 131 134 139 141 145 147 148 149 |
| Slurm, job arrays, time limits, reruns | 46 | 12 13 16 17 20 24 52 60 63 64 65 66 67 68 69 70 71 72 73 75 76 81 82 86 88 90 91 92 93 94 96 98 99 102 104 105 106 111 117 118 120 127 134 148 149 150 |
| Containers and environments (Apptainer, Python) | 11 | 62 68 77 82 84 93 112 113 114 117 128 |
| Disk space, work folders, cleanup | 15 | 13 17 20 24 77 78 79 106 112 118 119 130 131 146 150 |
| Packaging, manifests, delivery | 35 | 24 25 26 34 38 45 61 76 79 81 87 88 89 100 103 107 109 110 115 126 128 132 134 135 138 139 140 141 142 143 144 146 147 148 149 |
| Phenotypes, ages, IDs, sessions | 10 | 23 26 33 34 35 41 45 50 51 119 |
| Data transfer (download, upload) | 18 | 38 76 78 79 81 87 88 89 90 104 107 108 109 110 115 134 143 144 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 11-52 |
| Scheduling, reruns and job scripts | 61 | 60-120 |
| Review, packaging and delivery | 25 | 126-150 |
