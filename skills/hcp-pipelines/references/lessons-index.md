# Lessons index for hcp-pipelines

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

192 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 28 31 40 46 52 54 184 196 |
| BIDS layout, sidecars, inventory | 39 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 70 96 131 149 155 156 157 159 161 169 176 194 198 200 |
| Image headers and orientation | 39 | 11 12 13 16 17 32 43 45 47 48 67 69 75 82 88 89 90 91 92 93 94 95 99 104 120 130 133 137 142 165 167 168 169 176 188 193 203 207 210 |
| Field maps and distortion correction | 33 | 19 31 32 41 42 43 44 45 51 55 56 124 129 130 131 132 133 134 147 148 149 150 154 155 156 157 168 169 179 180 183 194 199 |
| fMRIPrep | 37 | 11 31 44 45 47 54 68 70 71 76 89 97 98 103 108 109 111 120 127 131 132 133 135 140 142 148 149 150 153 154 155 156 161 166 168 169 176 |
| FreeSurfer (recon-all, aseg, surfaces) | 46 | 13 16 17 28 66 68 69 70 73 76 77 78 80 83 84 85 86 87 88 89 90 91 94 95 97 98 99 101 103 104 105 107 110 111 112 131 152 157 167 201 202 204 206 207 209 213 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 6 | 88 106 154 185 199 216 |
| Registration, templates, MNI space | 35 | 12 13 17 45 48 66 71 75 82 88 90 93 95 96 97 98 99 100 103 107 109 118 130 133 134 139 142 152 167 176 188 203 205 207 210 |
| Slice timing, TR, BOLD metadata | 6 | 35 47 57 120 161 166 |
| Confounds, motion, denoising, scrubbing | 23 | 31 54 120 121 124 128 133 135 137 139 142 144 153 160 162 163 164 165 166 170 185 186 216 |
| Atlases, ROI time series, FC matrices | 30 | 31 80 84 88 90 96 103 121 122 123 128 136 137 139 143 145 151 164 165 177 188 189 192 196 197 203 205 208 212 215 |
| QSIPrep / DWI preprocessing | 46 | 11 17 31 32 41 42 44 112 156 157 176 177 178 179 180 181 182 183 184 185 186 187 188 189 193 194 197 198 199 200 201 202 203 204 205 206 207 208 209 210 211 212 213 214 215 216 |
| QSIRecon, tractography, structural connectomes | 18 | 176 177 181 182 185 187 190 191 195 202 204 205 208 211 212 215 216 217 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 32 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 5 | 11 17 72 77 110 |
| QC review, flags, exclusion | 39 | 20 21 24 26 31 32 39 44 66 70 72 73 76 81 94 99 100 103 108 118 129 133 134 138 144 146 147 155 159 161 162 163 165 166 181 182 207 211 214 |
| Slurm, job arrays, time limits, reruns | 41 | 12 13 16 17 20 25 42 60 66 68 70 72 85 86 87 88 90 96 97 103 105 125 126 127 138 140 142 145 148 150 154 157 158 159 164 165 167 168 182 212 213 |
| Containers and environments (Apptainer, Python) | 1 | 176 |
| Disk space, work folders, cleanup | 21 | 13 17 20 25 69 70 75 88 95 96 103 122 127 144 150 154 203 209 212 213 215 |
| Packaging, manifests, delivery | 27 | 25 26 27 31 37 38 39 46 53 75 82 95 97 101 102 103 126 136 137 138 152 157 160 162 163 164 165 |
| Phenotypes, ages, IDs, sessions | 13 | 23 24 27 36 37 38 40 49 53 58 59 70 133 |
| Data transfer (download, upload) | 2 | 31 46 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| sMRI and FreeSurfer | 47 | 66-112 |
| Resting fMRI and functional connectivity | 53 | 118-170 |
| DWI and structural connectivity | 42 | 176-217 |
