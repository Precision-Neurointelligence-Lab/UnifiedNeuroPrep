# Lessons index for dwi-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

158 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 28 31 40 46 52 54 74 86 |
| BIDS layout, sidecars, inventory | 30 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 66 84 88 90 178 |
| Image headers and orientation | 17 | 11 12 13 16 17 32 43 45 47 48 66 78 83 93 97 100 117 |
| Field maps and distortion correction | 16 | 19 31 32 41 42 43 44 45 51 55 56 69 70 73 84 89 |
| fMRIPrep | 9 | 11 31 44 45 47 54 66 117 166 |
| FreeSurfer (recon-all, aseg, surfaces) | 14 | 13 16 17 28 91 92 94 96 97 99 103 115 117 179 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 3 | 75 89 106 |
| Registration, templates, MNI space | 13 | 12 13 17 45 48 66 78 93 95 97 100 117 148 |
| Slice timing, TR, BOLD metadata | 3 | 35 47 57 |
| Confounds, motion, denoising, scrubbing | 6 | 31 54 75 76 106 117 |
| Atlases, ROI time series, FC matrices | 14 | 31 67 78 79 82 86 87 93 95 98 102 105 120 143 |
| QSIPrep / DWI preprocessing | 48 | 11 17 31 32 41 42 44 66 67 68 69 70 71 72 73 74 75 76 77 78 79 83 84 87 88 89 90 91 92 93 94 95 96 97 98 99 100 101 102 103 104 105 106 117 158 159 160 163 |
| QSIRecon, tractography, structural connectomes | 18 | 66 67 71 72 75 77 80 81 85 92 94 95 98 101 102 105 106 107 |
| EEG and MNE (ICA, ICLabel, montage, events) | 2 | 32 118 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 3 | 11 17 163 |
| QC review, flags, exclusion | 16 | 20 21 24 26 31 32 39 44 71 72 97 101 104 115 159 163 |
| Slurm, job arrays, time limits, reruns | 48 | 12 13 16 17 20 25 42 60 72 102 103 115 117 119 121 122 123 124 125 126 127 128 129 130 131 132 134 135 140 141 145 147 149 150 151 152 153 155 157 158 161 164 165 166 171 177 178 180 |
| Containers and environments (Apptainer, Python) | 12 | 66 118 125 126 136 141 143 152 172 173 174 177 |
| Disk space, work folders, cleanup | 18 | 13 17 20 25 93 99 102 103 105 125 136 137 138 163 166 172 178 179 |
| Packaging, manifests, delivery | 25 | 25 26 27 31 37 38 39 46 53 116 117 125 135 138 140 146 147 148 159 162 163 167 169 170 175 |
| Phenotypes, ages, IDs, sessions | 12 | 23 24 27 36 37 38 40 49 53 58 59 179 |
| Data transfer (download, upload) | 16 | 31 46 135 137 138 140 146 147 148 149 164 167 168 169 170 175 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| DWI and structural connectivity | 42 | 66-107 |
| Scheduling, reruns and job scripts | 66 | 115-180 |
