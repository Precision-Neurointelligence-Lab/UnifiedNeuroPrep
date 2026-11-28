# Lessons index for eeg-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

156 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 39 42 48 50 |
| BIDS layout, sidecars, inventory | 24 | 11 15 17 18 19 24 27 29 32 33 34 37 38 40 42 48 51 52 53 56 62 89 95 176 |
| Image headers and orientation | 10 | 11 12 13 16 17 41 43 44 67 115 |
| Field maps and distortion correction | 7 | 19 31 40 41 47 51 52 |
| fMRIPrep | 7 | 11 31 41 43 50 115 164 |
| FreeSurfer (recon-all, aseg, surfaces) | 8 | 13 16 17 28 103 113 115 177 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 1 | 102 |
| Registration, templates, MNI space | 12 | 12 13 17 41 44 67 72 79 82 91 115 146 |
| Slice timing, TR, BOLD metadata | 3 | 34 43 53 |
| Confounds, motion, denoising, scrubbing | 3 | 31 50 115 |
| Atlases, ROI time series, FC matrices | 7 | 31 68 80 84 87 118 141 |
| QSIPrep / DWI preprocessing | 10 | 11 17 31 40 98 115 156 157 158 161 |
| EEG and MNE (ICA, ICLabel, montage, events) | 30 | 62 63 64 65 72 73 74 75 76 77 78 82 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 116 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 14 | 11 17 66 67 68 79 80 99 101 102 103 104 105 161 |
| QC review, flags, exclusion | 24 | 20 21 24 26 31 38 62 69 70 71 72 73 81 83 84 86 94 97 100 101 102 113 157 161 |
| Slurm, job arrays, time limits, reruns | 52 | 12 13 16 17 20 25 56 63 70 71 84 87 94 97 105 113 115 117 119 120 121 122 123 124 125 126 127 128 129 130 132 133 138 139 143 145 147 148 149 150 151 153 155 156 159 162 163 164 169 175 176 178 |
| Containers and environments (Apptainer, Python) | 14 | 73 86 96 116 123 124 134 139 141 150 170 171 172 175 |
| Disk space, work folders, cleanup | 15 | 13 17 20 25 76 87 123 134 135 136 161 164 170 176 177 |
| Packaging, manifests, delivery | 31 | 25 26 27 31 36 37 38 42 49 63 65 69 83 99 100 114 115 123 133 136 138 144 145 146 157 160 161 165 167 168 173 |
| Phenotypes, ages, IDs, sessions | 12 | 23 24 27 35 36 37 39 45 49 54 55 177 |
| Data transfer (download, upload) | 16 | 31 42 133 135 136 138 144 145 146 147 162 165 166 167 168 173 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 11-56 |
| EEG, FLAIR and review | 44 | 62-105 |
| Scheduling, reruns and job scripts | 66 | 113-178 |
