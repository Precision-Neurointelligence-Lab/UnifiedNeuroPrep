# Lessons index for mri-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

196 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 5 | 27 35 38 44 46 |
| BIDS layout, sidecars, inventory | 25 | 11 15 17 18 19 26 28 30 31 32 36 38 44 47 48 49 52 62 86 121 137 144 146 154 221 |
| Image headers and orientation | 29 | 11 12 13 16 17 37 39 40 59 61 67 74 80 81 82 83 84 85 89 94 110 120 123 126 131 150 152 153 154 |
| Field maps and distortion correction | 19 | 19 36 37 43 47 48 114 119 120 121 122 123 135 136 137 138 142 153 154 |
| fMRIPrep | 32 | 11 37 39 46 60 62 63 68 87 88 93 98 99 101 110 117 121 122 123 124 129 131 136 137 138 141 142 146 151 153 154 209 |
| FreeSurfer (recon-all, aseg, surfaces) | 38 | 13 16 17 27 58 60 61 62 65 68 69 70 72 75 76 77 78 79 80 81 84 85 87 88 89 91 93 94 95 97 100 101 102 121 140 152 163 222 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 3 | 80 96 142 |
| Registration, templates, MNI space | 28 | 12 13 17 37 40 58 63 67 74 80 83 85 86 87 88 89 90 93 97 99 108 120 123 128 131 140 152 192 |
| Slice timing, TR, BOLD metadata | 6 | 32 39 49 110 146 151 |
| Confounds, motion, denoising, scrubbing | 18 | 46 110 111 114 118 123 124 126 128 131 141 145 147 148 149 150 151 155 |
| Atlases, ROI time series, FC matrices | 18 | 72 76 80 86 93 111 112 113 118 125 126 128 132 133 139 149 150 187 |
| QSIPrep / DWI preprocessing | 7 | 11 17 36 102 202 203 204 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 165 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 5 | 11 17 64 69 100 |
| QC review, flags, exclusion | 28 | 20 21 25 58 62 64 65 68 73 84 89 90 93 98 108 119 123 127 134 135 144 146 147 148 150 151 163 203 |
| Slurm, job arrays, time limits, reruns | 69 | 12 13 16 17 20 24 52 58 60 62 64 77 78 79 80 86 87 93 95 115 116 117 127 129 131 133 136 138 142 143 144 149 150 152 153 163 166 167 168 169 170 171 172 173 174 175 176 178 179 184 185 189 191 193 194 195 196 197 199 201 202 205 207 208 209 214 220 221 223 |
| Containers and environments (Apptainer, Python) | 10 | 165 171 180 185 187 196 215 216 217 220 |
| Disk space, work folders, cleanup | 22 | 13 17 20 24 61 62 67 80 85 86 93 112 117 138 142 180 181 182 209 215 221 222 |
| Packaging, manifests, delivery | 36 | 24 25 26 34 38 45 67 74 85 87 91 92 93 116 125 126 127 140 145 147 148 149 150 164 179 182 184 190 191 192 203 206 210 212 213 218 |
| Phenotypes, ages, IDs, sessions | 12 | 23 26 33 34 35 41 45 50 51 62 123 222 |
| Data transfer (download, upload) | 15 | 38 179 181 182 184 190 191 192 193 207 210 211 212 213 218 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 11-52 |
| sMRI and FreeSurfer | 45 | 58-102 |
| Resting fMRI and functional connectivity | 48 | 108-155 |
| Scheduling, reruns and job scripts | 61 | 163-223 |
