# Lessons index for mri-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

208 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 28 31 39 42 48 50 |
| BIDS layout, sidecars, inventory | 29 | 11 15 17 18 19 24 27 29 32 33 34 37 38 40 42 48 51 52 53 56 66 91 126 143 149 151 153 161 233 |
| Image headers and orientation | 31 | 11 12 13 16 17 41 43 44 63 65 71 78 84 85 86 87 88 89 90 94 99 115 125 128 132 137 157 159 160 161 172 |
| Field maps and distortion correction | 22 | 19 31 40 41 47 51 52 119 124 125 126 127 128 129 141 142 143 144 148 149 160 161 |
| fMRIPrep | 35 | 11 31 41 43 50 64 66 67 72 92 93 98 103 104 106 115 122 126 127 128 130 135 137 142 143 144 147 148 149 153 158 160 161 172 221 |
| FreeSurfer (recon-all, aseg, surfaces) | 40 | 13 16 17 28 62 64 65 66 69 72 73 74 76 79 80 81 82 83 84 85 86 89 90 92 93 94 96 98 99 100 102 105 106 107 126 146 159 170 172 234 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 3 | 84 101 148 |
| Registration, templates, MNI space | 31 | 12 13 17 41 44 62 67 71 78 84 85 88 90 91 92 93 94 95 98 102 104 113 125 128 129 134 137 146 159 172 203 |
| Slice timing, TR, BOLD metadata | 6 | 34 43 53 115 153 158 |
| Confounds, motion, denoising, scrubbing | 20 | 31 50 115 116 119 123 128 130 132 134 137 147 152 154 155 156 157 158 162 172 |
| Atlases, ROI time series, FC matrices | 21 | 31 76 80 84 85 91 98 116 117 118 123 131 132 134 138 139 145 156 157 175 198 |
| QSIPrep / DWI preprocessing | 10 | 11 17 31 40 107 172 213 214 215 218 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 173 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 6 | 11 17 68 73 105 218 |
| QC review, flags, exclusion | 34 | 20 21 24 26 31 38 62 66 68 69 72 77 89 94 95 98 103 113 124 128 129 133 140 141 149 151 153 154 155 157 158 170 214 218 |
| Slurm, job arrays, time limits, reruns | 73 | 12 13 16 17 20 25 56 62 64 66 68 81 82 83 84 85 91 92 98 100 120 121 122 133 135 137 139 142 144 148 150 151 156 157 159 160 170 172 174 176 177 178 179 180 181 182 183 184 185 186 187 189 190 195 196 200 202 204 205 206 207 208 210 212 213 216 219 220 221 226 232 233 235 |
| Containers and environments (Apptainer, Python) | 11 | 173 180 181 191 196 198 207 227 228 229 232 |
| Disk space, work folders, cleanup | 24 | 13 17 20 25 65 66 71 84 90 91 98 117 122 144 148 180 191 192 193 218 221 227 233 234 |
| Packaging, manifests, delivery | 42 | 25 26 27 31 36 37 38 42 49 71 78 90 92 96 97 98 121 131 132 133 146 152 154 155 156 157 171 172 180 190 193 195 201 202 203 214 217 218 222 224 225 230 |
| Phenotypes, ages, IDs, sessions | 14 | 23 24 27 35 36 37 39 45 49 54 55 66 128 234 |
| Data transfer (download, upload) | 16 | 31 42 190 192 193 195 201 202 203 204 219 222 223 224 225 230 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 11-56 |
| sMRI and FreeSurfer | 46 | 62-107 |
| Resting fMRI and functional connectivity | 50 | 113-162 |
| Scheduling, reruns and job scripts | 66 | 170-235 |
