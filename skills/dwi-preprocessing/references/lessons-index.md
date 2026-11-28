# Lessons index for dwi-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

154 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 28 31 39 42 48 50 70 82 |
| BIDS layout, sidecars, inventory | 25 | 11 15 17 18 19 24 27 29 32 33 34 37 38 40 42 48 51 52 53 56 62 80 84 86 174 |
| Image headers and orientation | 15 | 11 12 13 16 17 41 43 44 62 74 79 89 93 96 113 |
| Field maps and distortion correction | 12 | 19 31 40 41 47 51 52 65 66 69 80 85 |
| fMRIPrep | 8 | 11 31 41 43 50 62 113 162 |
| FreeSurfer (recon-all, aseg, surfaces) | 14 | 13 16 17 28 87 88 90 92 93 95 99 111 113 175 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 3 | 71 85 102 |
| Registration, templates, MNI space | 13 | 12 13 17 41 44 62 74 89 91 93 96 113 144 |
| Slice timing, TR, BOLD metadata | 3 | 34 43 53 |
| Confounds, motion, denoising, scrubbing | 6 | 31 50 71 72 102 113 |
| Atlases, ROI time series, FC matrices | 14 | 31 63 74 75 78 82 83 89 91 94 98 101 116 139 |
| QSIPrep / DWI preprocessing | 45 | 11 17 31 40 62 63 64 65 66 67 68 69 70 71 72 73 74 75 79 80 83 84 85 86 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 113 154 155 156 159 |
| QSIRecon, tractography, structural connectomes | 18 | 62 63 67 68 71 73 76 77 81 88 90 91 94 97 98 101 102 103 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 114 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 3 | 11 17 159 |
| QC review, flags, exclusion | 14 | 20 21 24 26 31 38 67 68 93 97 100 111 155 159 |
| Slurm, job arrays, time limits, reruns | 47 | 12 13 16 17 20 25 56 68 98 99 111 113 115 117 118 119 120 121 122 123 124 125 126 127 128 130 131 136 137 141 143 145 146 147 148 149 151 153 154 157 160 161 162 167 173 174 176 |
| Containers and environments (Apptainer, Python) | 12 | 62 114 121 122 132 137 139 148 168 169 170 173 |
| Disk space, work folders, cleanup | 18 | 13 17 20 25 89 95 98 99 101 121 132 133 134 159 162 168 174 175 |
| Packaging, manifests, delivery | 25 | 25 26 27 31 36 37 38 42 49 112 113 121 131 134 136 142 143 144 155 158 159 163 165 166 171 |
| Phenotypes, ages, IDs, sessions | 12 | 23 24 27 35 36 37 39 45 49 54 55 175 |
| Data transfer (download, upload) | 16 | 31 42 131 133 134 136 142 143 144 145 160 163 164 165 166 171 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 11-56 |
| DWI and structural connectivity | 42 | 62-103 |
| Scheduling, reruns and job scripts | 66 | 111-176 |
