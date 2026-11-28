# Lessons index for freesurfer-tool

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

163 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 40 46 52 54 |
| BIDS layout, sidecars, inventory | 28 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 70 96 183 |
| Image headers and orientation | 25 | 11 12 13 16 17 32 43 45 47 48 67 69 75 82 88 89 90 91 92 93 94 95 99 104 122 |
| Field maps and distortion correction | 11 | 19 31 32 41 42 43 44 45 51 55 56 |
| fMRIPrep | 19 | 11 31 44 45 47 54 68 70 71 76 89 97 98 103 108 109 111 122 171 |
| FreeSurfer (recon-all, aseg, surfaces) | 38 | 13 16 17 28 66 68 69 70 73 76 77 78 80 83 84 85 86 87 88 89 90 91 94 95 97 98 99 101 103 104 105 107 110 111 112 120 122 184 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 2 | 88 106 |
| Registration, templates, MNI space | 23 | 12 13 17 45 48 66 71 75 82 88 90 93 95 96 97 98 99 100 103 107 109 122 153 |
| Slice timing, TR, BOLD metadata | 3 | 35 47 57 |
| Confounds, motion, denoising, scrubbing | 3 | 31 54 122 |
| Atlases, ROI time series, FC matrices | 9 | 31 80 84 88 90 96 103 125 148 |
| QSIPrep / DWI preprocessing | 13 | 11 17 31 32 41 42 44 112 122 163 164 165 168 |
| EEG and MNE (ICA, ICLabel, montage, events) | 2 | 32 123 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 6 | 11 17 72 77 110 168 |
| QC review, flags, exclusion | 22 | 20 21 24 26 31 32 39 44 66 70 72 73 76 81 94 99 100 103 108 120 164 168 |
| Slurm, job arrays, time limits, reruns | 58 | 12 13 16 17 20 25 42 60 66 68 70 72 85 86 87 88 90 96 97 103 105 120 122 124 126 127 128 129 130 131 132 133 134 135 136 137 139 140 145 146 150 152 154 155 156 157 158 160 162 163 166 169 170 171 176 182 183 185 |
| Containers and environments (Apptainer, Python) | 11 | 123 130 131 141 146 148 157 177 178 179 182 |
| Disk space, work folders, cleanup | 20 | 13 17 20 25 69 70 75 88 95 96 103 130 141 142 143 168 171 177 183 184 |
| Packaging, manifests, delivery | 32 | 25 26 27 31 37 38 39 46 53 75 82 95 97 101 102 103 121 122 130 140 143 145 151 152 153 164 167 168 172 174 175 180 |
| Phenotypes, ages, IDs, sessions | 13 | 23 24 27 36 37 38 40 49 53 58 59 70 184 |
| Data transfer (download, upload) | 16 | 31 46 140 142 143 145 151 152 153 154 169 172 173 174 175 180 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| sMRI and FreeSurfer | 47 | 66-112 |
| Scheduling, reruns and job scripts | 66 | 120-185 |
