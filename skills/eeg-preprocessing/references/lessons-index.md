# Lessons index for eeg-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

160 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 40 46 52 54 |
| BIDS layout, sidecars, inventory | 29 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 66 93 99 180 |
| Image headers and orientation | 12 | 11 12 13 16 17 32 43 45 47 48 71 119 |
| Field maps and distortion correction | 11 | 19 31 32 41 42 43 44 45 51 55 56 |
| fMRIPrep | 8 | 11 31 44 45 47 54 119 168 |
| FreeSurfer (recon-all, aseg, surfaces) | 8 | 13 16 17 28 107 117 119 181 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 1 | 106 |
| Registration, templates, MNI space | 12 | 12 13 17 45 48 71 76 83 86 95 119 150 |
| Slice timing, TR, BOLD metadata | 3 | 35 47 57 |
| Confounds, motion, denoising, scrubbing | 3 | 31 54 119 |
| Atlases, ROI time series, FC matrices | 7 | 31 72 84 88 91 122 145 |
| QSIPrep / DWI preprocessing | 13 | 11 17 31 32 41 42 44 102 119 160 161 162 165 |
| EEG and MNE (ICA, ICLabel, montage, events) | 31 | 32 66 67 68 69 76 77 78 79 80 81 82 86 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 120 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 14 | 11 17 70 71 72 83 84 103 105 106 107 108 109 165 |
| QC review, flags, exclusion | 26 | 20 21 24 26 31 32 39 44 66 73 74 75 76 77 85 87 88 90 98 101 104 105 106 117 161 165 |
| Slurm, job arrays, time limits, reruns | 53 | 12 13 16 17 20 25 42 60 67 74 75 88 91 98 101 109 117 119 121 123 124 125 126 127 128 129 130 131 132 133 134 136 137 142 143 147 149 151 152 153 154 155 157 159 160 163 166 167 168 173 179 180 182 |
| Containers and environments (Apptainer, Python) | 14 | 77 90 100 120 127 128 138 143 145 154 174 175 176 179 |
| Disk space, work folders, cleanup | 15 | 13 17 20 25 80 91 127 138 139 140 165 168 174 180 181 |
| Packaging, manifests, delivery | 31 | 25 26 27 31 37 38 39 46 53 67 69 73 87 103 104 118 119 127 137 140 142 148 149 150 161 164 165 169 171 172 177 |
| Phenotypes, ages, IDs, sessions | 12 | 23 24 27 36 37 38 40 49 53 58 59 181 |
| Data transfer (download, upload) | 16 | 31 46 137 139 140 142 148 149 150 151 166 169 170 171 172 177 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| EEG, FLAIR and review | 44 | 66-109 |
| Scheduling, reruns and job scripts | 66 | 117-182 |
