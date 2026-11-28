# Lessons index

Generated from `docs/LESSONS.md` by `tools/build_lessons_index.py`; do not edit by hand. Use it to open only
the lesson rows that matter for a task instead of reading the whole file: pick the topic, then read the
listed line numbers of `docs/LESSONS.md` (for example `sed -n '57p;102p' docs/LESSONS.md`; each row is one line). An installed skill
copy carries the same file as `references/repo-lessons.md` with the same line numbers. A row can appear under
several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

284 lesson rows.

## By tool or topic

| Topic | Rows | Lines in docs/LESSONS.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 6 | 24 32 35 41 43 162 |
| BIDS layout, sidecars, inventory | 34 | 9 12 14 15 16 23 25 27 28 29 33 35 41 44 45 46 56 77 110 125 132 134 141 148 160 164 166 188 211 217 292 305 321 324 |
| Image headers and orientation | 33 | 9 10 13 14 34 36 37 55 61 68 74 75 76 79 84 99 109 111 114 119 138 139 140 141 148 154 159 169 175 193 301 306 324 |
| Field maps and distortion correction | 23 | 16 33 34 40 44 45 103 108 109 110 111 123 124 125 126 130 140 141 150 152 160 165 303 |
| fMRIPrep | 30 | 9 34 36 43 54 56 57 62 78 83 87 88 90 99 106 110 111 112 117 119 124 125 126 129 130 134 140 141 148 280 |
| FreeSurfer (recon-all, aseg, surfaces) | 41 | 13 14 24 53 54 55 56 59 62 63 64 66 69 70 71 72 73 75 76 78 79 81 83 84 85 86 89 90 91 110 128 139 167 168 170 172 174 178 225 235 293 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 4 | 130 153 181 224 |
| Registration, templates, MNI space | 36 | 10 14 34 37 53 57 61 68 76 77 78 79 80 83 86 88 97 109 111 116 119 128 139 148 154 169 171 175 193 197 202 205 213 263 303 322 |
| Slice timing, TR, BOLD metadata | 6 | 29 36 46 99 134 300 |
| Confounds, motion, denoising, scrubbing | 21 | 43 99 100 103 107 111 112 114 116 119 129 133 135 136 137 138 142 153 181 303 322 |
| Atlases, ROI time series, FC matrices | 32 | 66 70 77 83 100 101 102 107 113 114 116 120 121 127 137 138 154 155 158 162 163 169 171 173 177 180 203 207 209 258 301 307 |
| QSIPrep / DWI preprocessing | 39 | 9 14 33 91 148 149 150 151 152 153 154 155 159 160 163 164 165 166 167 168 169 170 171 172 173 174 175 176 177 178 179 180 181 220 273 274 275 303 311 |
| QSIRecon, tractography, structural connectomes | 15 | 148 151 153 156 157 161 168 170 171 173 176 177 180 181 182 |
| EEG and MNE (ICA, ICLabel, montage, events) | 28 | 188 189 190 191 197 198 199 200 201 205 207 208 209 210 211 212 213 214 215 216 217 218 219 220 221 222 237 311 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 15 | 9 14 58 63 89 192 193 202 203 221 223 224 225 226 227 |
| QC review, flags, exclusion | 53 | 17 18 22 53 56 58 59 62 67 75 79 80 83 87 97 108 111 115 122 123 132 134 135 136 138 151 176 179 188 194 195 196 197 204 206 207 216 219 222 223 224 235 274 300 303 305 308 313 315 319 321 322 323 |
| Slurm, job arrays, time limits, reruns | 80 | 10 13 14 17 21 53 54 56 58 71 72 73 77 78 83 85 104 105 106 115 117 119 121 124 126 130 131 132 137 138 139 140 177 178 189 195 196 207 209 216 219 227 235 238 239 240 241 242 243 244 245 246 247 249 250 255 256 260 262 264 265 266 267 268 270 272 273 276 278 279 280 285 291 292 294 301 308 322 323 324 |
| Containers and environments (Apptainer, Python) | 13 | 148 218 237 243 251 256 258 267 286 287 288 291 302 |
| Disk space, work folders, cleanup | 31 | 14 17 21 55 56 61 76 77 83 101 106 126 130 169 174 177 178 180 200 209 251 252 253 280 286 292 293 304 305 320 324 |
| Packaging, manifests, delivery | 58 | 21 22 23 31 35 42 61 68 76 78 81 82 83 105 113 114 115 128 133 135 136 137 138 189 191 194 206 221 222 236 250 253 255 261 262 263 274 277 281 283 284 289 300 302 306 308 309 312 313 314 315 316 317 318 320 321 322 323 |
| Phenotypes, ages, IDs, sessions | 11 | 20 23 30 31 32 38 42 47 56 111 293 |
| Data transfer (download, upload) | 18 | 35 250 252 253 255 261 262 263 264 278 281 282 283 284 289 308 317 318 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 39 | 9-47 |
| sMRI and FreeSurfer | 39 | 53-91 |
| Resting fMRI and functional connectivity | 46 | 97-142 |
| DWI and structural connectivity | 35 | 148-182 |
| EEG, FLAIR and review | 40 | 188-227 |
| Scheduling, reruns and job scripts | 60 | 235-294 |
| Review, packaging and delivery | 25 | 300-324 |
