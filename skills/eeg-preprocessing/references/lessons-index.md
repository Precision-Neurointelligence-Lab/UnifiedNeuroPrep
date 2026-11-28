# Lessons index for eeg-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

147 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 5 | 27 35 38 44 46 |
| BIDS layout, sidecars, inventory | 21 | 11 15 17 18 19 26 28 30 31 32 36 38 44 47 48 49 52 58 85 91 167 |
| Image headers and orientation | 9 | 11 12 13 16 17 37 39 40 63 |
| Field maps and distortion correction | 6 | 19 36 37 43 47 48 |
| fMRIPrep | 5 | 11 37 39 46 155 |
| FreeSurfer (recon-all, aseg, surfaces) | 7 | 13 16 17 27 99 109 168 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 1 | 98 |
| Registration, templates, MNI space | 11 | 12 13 17 37 40 63 68 75 78 87 138 |
| Slice timing, TR, BOLD metadata | 3 | 32 39 49 |
| Confounds, motion, denoising, scrubbing | 1 | 46 |
| Atlases, ROI time series, FC matrices | 5 | 64 76 80 83 133 |
| QSIPrep / DWI preprocessing | 7 | 11 17 36 94 148 149 150 |
| EEG and MNE (ICA, ICLabel, montage, events) | 30 | 58 59 60 61 68 69 70 71 72 73 74 78 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 96 111 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 13 | 11 17 62 63 64 75 76 95 97 98 99 100 101 |
| QC review, flags, exclusion | 20 | 20 21 25 58 65 66 67 68 69 77 79 80 82 90 93 96 97 98 109 149 |
| Slurm, job arrays, time limits, reruns | 49 | 12 13 16 17 20 24 52 59 66 67 80 83 90 93 101 109 112 113 114 115 116 117 118 119 120 121 122 124 125 130 131 135 137 139 140 141 142 143 145 147 148 151 153 154 155 160 166 167 169 |
| Containers and environments (Apptainer, Python) | 13 | 69 82 92 111 117 126 131 133 142 161 162 163 166 |
| Disk space, work folders, cleanup | 13 | 13 17 20 24 72 83 126 127 128 155 161 167 168 |
| Packaging, manifests, delivery | 25 | 24 25 26 34 38 45 59 61 65 79 95 96 110 125 128 130 136 137 138 149 152 156 158 159 164 |
| Phenotypes, ages, IDs, sessions | 10 | 23 26 33 34 35 41 45 50 51 168 |
| Data transfer (download, upload) | 15 | 38 125 127 128 130 136 137 138 139 153 156 157 158 159 164 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 11-52 |
| EEG, FLAIR and review | 44 | 58-101 |
| Scheduling, reruns and job scripts | 61 | 109-169 |
