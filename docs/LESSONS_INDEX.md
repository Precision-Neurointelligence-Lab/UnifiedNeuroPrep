# Lessons index

Generated from `docs/LESSONS.md` by `tools/build_lessons_index.py`; do not edit by hand. Use it to open only
the lesson rows that matter for a task instead of reading the whole file: pick the topic, then read the
listed line numbers of `docs/LESSONS.md` (for example `sed -n '57p;102p' docs/LESSONS.md`; each row is one line). Each
skill folder carries its own sections as `references/lessons.md` with a matching `references/lessons-index.md`
(written by `tools/build_skill_refs.py`). A row can appear under several topics. Topics are keyword matches, so
also skim the section list below when a topic is missing.

320 lesson rows.

## By tool or topic

| Topic | Rows | Lines in docs/LESSONS.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 26 29 37 40 46 48 174 186 |
| BIDS layout, sidecars, inventory | 39 | 9 13 15 16 17 22 25 27 30 31 32 35 36 38 40 46 49 50 51 54 64 89 124 141 147 149 151 159 166 184 188 190 213 240 246 327 340 357 360 |
| Image headers and orientation | 41 | 9 10 11 14 15 39 41 42 61 63 69 76 82 83 84 85 86 87 88 92 97 113 123 126 130 135 155 157 158 159 166 178 183 193 197 200 218 266 336 341 360 |
| Field maps and distortion correction | 28 | 17 29 38 39 45 49 50 117 122 123 124 125 126 127 139 140 141 142 146 147 158 159 169 170 173 184 189 338 |
| fMRIPrep | 36 | 9 29 39 41 48 62 64 65 70 90 91 96 101 102 104 113 120 124 125 126 128 133 135 140 141 142 145 146 147 151 156 158 159 166 266 315 |
| FreeSurfer (recon-all, aseg, surfaces) | 48 | 11 14 15 26 60 62 63 64 67 70 71 72 74 77 78 79 80 81 82 83 84 87 88 90 91 92 94 96 97 98 100 103 104 105 124 144 157 191 192 194 196 197 199 203 254 264 266 328 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 7 | 82 99 146 175 189 206 253 |
| Registration, templates, MNI space | 44 | 10 11 15 39 42 60 65 69 76 82 83 86 88 89 90 91 92 93 96 100 102 111 123 126 127 132 135 144 157 166 178 193 195 197 200 218 223 230 233 242 266 297 338 358 |
| Slice timing, TR, BOLD metadata | 7 | 32 41 51 113 151 156 335 |
| Confounds, motion, denoising, scrubbing | 25 | 29 48 113 114 117 121 126 128 130 132 135 145 150 152 153 154 155 156 160 175 176 206 266 338 358 |
| Atlases, ROI time series, FC matrices | 38 | 29 74 78 82 83 89 96 114 115 116 121 129 130 132 136 137 143 154 155 167 178 179 182 186 187 193 195 198 202 205 219 231 235 238 269 292 336 342 |
| QSIPrep / DWI preprocessing | 49 | 9 15 29 38 105 166 167 168 169 170 171 172 173 174 175 176 177 178 179 183 184 187 188 189 190 191 192 193 194 195 196 197 198 199 200 201 202 203 204 205 206 249 266 307 308 309 312 338 347 |
| QSIRecon, tractography, structural connectomes | 18 | 166 167 171 172 175 177 180 181 185 192 194 195 198 201 202 205 206 207 |
| EEG and MNE (ICA, ICLabel, montage, events) | 32 | 213 214 215 216 223 224 225 226 227 228 229 233 235 236 237 238 239 240 241 242 243 244 245 246 247 248 249 250 251 267 344 347 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 17 | 9 15 66 71 103 217 218 219 230 231 250 252 253 254 255 256 312 |
| QC review, flags, exclusion | 65 | 18 19 22 24 29 36 60 64 66 67 70 75 87 92 93 96 101 111 122 126 127 131 138 139 147 149 151 152 153 155 156 171 172 197 201 204 213 220 221 222 223 224 232 234 235 237 245 248 251 252 253 264 308 312 335 338 340 343 344 349 351 355 357 358 359 |
| Slurm, job arrays, time limits, reruns | 89 | 10 11 14 15 18 23 54 60 62 64 66 79 80 81 82 83 89 90 96 98 118 119 120 131 133 135 137 140 142 146 148 149 154 155 157 158 172 202 203 214 221 222 235 238 245 248 256 264 266 268 270 271 272 273 274 275 276 277 278 279 280 281 283 284 289 290 294 296 298 299 300 301 302 304 306 307 310 313 314 315 320 326 327 329 336 343 358 359 360 |
| Containers and environments (Apptainer, Python) | 16 | 166 224 237 247 267 274 275 285 290 292 301 321 322 323 326 337 |
| Disk space, work folders, cleanup | 35 | 11 15 18 23 63 64 69 82 88 89 96 115 120 142 146 193 199 202 203 205 227 238 274 285 286 287 312 315 321 327 328 339 340 356 360 |
| Packaging, manifests, delivery | 65 | 23 24 25 29 34 35 36 40 47 69 76 88 90 94 95 96 119 129 130 131 144 150 152 153 154 155 214 216 220 234 250 251 265 266 274 284 287 289 295 296 297 308 311 312 316 318 319 324 335 337 341 343 344 345 348 349 350 351 352 353 354 356 357 358 359 |
| Phenotypes, ages, IDs, sessions | 14 | 21 22 25 33 34 35 37 43 47 52 53 64 126 328 |
| Data transfer (download, upload) | 19 | 29 40 284 286 287 289 295 296 297 298 313 316 317 318 319 324 343 353 354 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 9-54 |
| sMRI and FreeSurfer | 46 | 60-105 |
| Resting fMRI and functional connectivity | 50 | 111-160 |
| DWI and structural connectivity | 42 | 166-207 |
| EEG, FLAIR and review | 44 | 213-256 |
| Scheduling, reruns and job scripts | 66 | 264-329 |
| Review, packaging and delivery | 26 | 335-360 |
