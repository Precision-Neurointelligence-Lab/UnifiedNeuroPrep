# Lessons index for data-transfer

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

138 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 39 42 48 50 |
| BIDS layout, sidecars, inventory | 24 | 11 15 17 18 19 24 27 29 32 33 34 37 38 40 42 48 51 52 53 56 127 140 157 160 |
| Image headers and orientation | 12 | 11 12 13 16 17 41 43 44 66 136 141 160 |
| Field maps and distortion correction | 8 | 19 31 40 41 47 51 52 138 |
| fMRIPrep | 7 | 11 31 41 43 50 66 115 |
| FreeSurfer (recon-all, aseg, surfaces) | 7 | 13 16 17 28 64 66 128 |
| Registration, templates, MNI space | 9 | 12 13 17 41 44 66 97 138 158 |
| Slice timing, TR, BOLD metadata | 4 | 34 43 53 135 |
| Confounds, motion, denoising, scrubbing | 5 | 31 50 66 138 158 |
| Atlases, ROI time series, FC matrices | 5 | 31 69 92 136 142 |
| QSIPrep / DWI preprocessing | 11 | 11 17 31 40 66 107 108 109 112 138 147 |
| EEG and MNE (ICA, ICLabel, montage, events) | 3 | 67 144 147 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 3 | 11 17 112 |
| QC review, flags, exclusion | 20 | 20 21 24 26 31 38 64 108 112 135 138 140 143 144 149 151 155 157 158 159 |
| Slurm, job arrays, time limits, reruns | 49 | 12 13 16 17 20 25 56 64 66 68 70 71 72 73 74 75 76 77 78 79 80 81 83 84 89 90 94 96 98 99 100 101 102 104 106 107 110 113 114 115 120 126 127 129 136 143 158 159 160 |
| Containers and environments (Apptainer, Python) | 12 | 67 74 75 85 90 92 101 121 122 123 126 137 |
| Disk space, work folders, cleanup | 17 | 13 17 20 25 74 85 86 87 112 115 121 127 128 139 140 156 160 |
| Packaging, manifests, delivery | 42 | 25 26 27 31 36 37 38 42 49 65 66 74 84 87 89 95 96 97 108 111 112 116 118 119 124 135 137 141 143 144 145 148 149 150 151 152 153 154 156 157 158 159 |
| Phenotypes, ages, IDs, sessions | 12 | 23 24 27 35 36 37 39 45 49 54 55 128 |
| Data transfer (download, upload) | 19 | 31 42 84 86 87 89 95 96 97 98 113 116 117 118 119 124 143 153 154 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 11-56 |
| Scheduling, reruns and job scripts | 66 | 64-129 |
| Review, packaging and delivery | 26 | 135-160 |
