# Lessons index for data-transfer

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

146 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 40 46 52 54 |
| BIDS layout, sidecars, inventory | 29 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 131 147 165 168 |
| Image headers and orientation | 14 | 11 12 13 16 17 32 43 45 47 48 70 140 148 168 |
| Field maps and distortion correction | 14 | 19 31 32 41 42 43 44 45 51 55 56 144 145 152 |
| fMRIPrep | 8 | 11 31 44 45 47 54 70 119 |
| FreeSurfer (recon-all, aseg, surfaces) | 7 | 13 16 17 28 68 70 132 |
| Registration, templates, MNI space | 10 | 12 13 17 45 48 70 101 144 145 166 |
| Slice timing, TR, BOLD metadata | 4 | 35 47 57 139 |
| Confounds, motion, denoising, scrubbing | 5 | 31 54 70 144 166 |
| Atlases, ROI time series, FC matrices | 5 | 31 73 96 140 149 |
| QSIPrep / DWI preprocessing | 14 | 11 17 31 32 41 42 44 70 111 112 113 116 144 155 |
| EEG and MNE (ICA, ICLabel, montage, events) | 4 | 32 71 151 155 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 3 | 11 17 116 |
| QC review, flags, exclusion | 22 | 20 21 24 26 31 32 39 44 68 112 116 139 144 147 150 151 157 159 163 165 166 167 |
| Slurm, job arrays, time limits, reruns | 51 | 12 13 16 17 20 25 42 60 68 70 72 74 75 76 77 78 79 80 81 82 83 84 85 87 88 93 94 98 100 102 103 104 105 106 108 110 111 114 117 118 119 124 130 131 133 140 142 150 166 167 168 |
| Containers and environments (Apptainer, Python) | 12 | 71 78 79 89 94 96 105 125 126 127 130 143 |
| Disk space, work folders, cleanup | 17 | 13 17 20 25 78 89 90 91 116 119 125 131 132 146 147 164 168 |
| Packaging, manifests, delivery | 46 | 25 26 27 31 37 38 39 46 53 69 70 78 88 91 93 99 100 101 112 115 116 120 122 123 128 139 141 142 143 145 148 150 151 152 153 156 157 158 159 160 161 162 164 165 166 167 |
| Phenotypes, ages, IDs, sessions | 12 | 23 24 27 36 37 38 40 49 53 58 59 132 |
| Data transfer (download, upload) | 19 | 31 46 88 90 91 93 99 100 101 102 117 120 121 122 123 128 150 161 162 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| Scheduling, reruns and job scripts | 66 | 68-133 |
| Review, packaging and delivery | 30 | 139-168 |
