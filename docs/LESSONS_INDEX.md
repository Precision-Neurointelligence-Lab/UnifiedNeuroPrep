# Lessons index

Generated from `docs/LESSONS.md` by `tools/build_lessons_index.py`; do not edit by hand. Use it to open only
the lesson rows that matter for a task instead of reading the whole file: pick the topic, then read the
listed line numbers of `docs/LESSONS.md` (for example `sed -n '57p;102p' docs/LESSONS.md`; each row is one line). Each
skill folder carries its own sections as `references/lessons.md` with a matching `references/lessons-index.md`
(written by `tools/build_skill_refs.py`). A row can appear under several topics. Topics are keyword matches, so
also skim the section list below when a topic is missing.

332 lesson rows.

## By tool or topic

| Topic | Rows | Lines in docs/LESSONS.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 26 29 38 44 50 52 182 194 |
| BIDS layout, sidecars, inventory | 46 | 9 13 15 16 17 22 25 27 29 30 31 32 33 36 37 39 40 41 42 44 50 53 54 55 58 68 94 129 147 153 154 155 157 159 167 174 192 196 198 221 248 254 335 351 369 372 |
| Image headers and orientation | 44 | 9 10 11 14 15 30 41 43 45 46 65 67 73 80 86 87 88 89 90 91 92 93 97 102 118 128 131 135 140 163 165 166 167 174 186 191 201 205 208 226 274 344 352 372 |
| Field maps and distortion correction | 36 | 17 29 30 39 40 41 42 43 49 53 54 122 127 128 129 130 131 132 145 146 147 148 152 153 154 155 166 167 177 178 181 192 197 348 349 356 |
| fMRIPrep | 39 | 9 29 42 43 45 52 66 68 69 74 87 95 96 101 106 107 109 118 125 129 130 131 133 138 140 146 147 148 151 152 153 154 159 164 166 167 174 274 323 |
| FreeSurfer (recon-all, aseg, surfaces) | 50 | 11 14 15 26 64 66 67 68 71 74 75 76 78 81 82 83 84 85 86 87 88 89 92 93 95 96 97 99 101 102 103 105 108 109 110 129 150 155 165 199 200 202 204 205 207 211 262 272 274 336 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 7 | 86 104 152 183 197 214 261 |
| Registration, templates, MNI space | 45 | 10 11 15 43 46 64 69 73 80 86 88 91 93 94 95 96 97 98 101 105 107 116 128 131 132 137 140 150 165 174 186 201 203 205 208 226 231 238 241 250 274 305 348 349 370 |
| Slice timing, TR, BOLD metadata | 7 | 33 45 55 118 159 164 343 |
| Confounds, motion, denoising, scrubbing | 26 | 29 52 118 119 122 126 131 133 135 137 140 142 151 158 160 161 162 163 164 168 183 184 214 274 348 370 |
| Atlases, ROI time series, FC matrices | 38 | 29 78 82 86 88 94 101 119 120 121 126 134 135 137 141 143 149 162 163 175 186 187 190 194 195 201 203 206 210 213 227 239 243 246 277 300 344 353 |
| QSIPrep / DWI preprocessing | 54 | 9 15 29 30 39 40 42 110 154 155 174 175 176 177 178 179 180 181 182 183 184 185 186 187 191 192 195 196 197 198 199 200 201 202 203 204 205 206 207 208 209 210 211 212 213 214 257 274 315 316 317 320 348 359 |
| QSIRecon, tractography, structural connectomes | 18 | 174 175 179 180 183 185 188 189 193 200 202 203 206 209 210 213 214 215 |
| EEG and MNE (ICA, ICLabel, montage, events) | 33 | 30 221 222 223 224 231 232 233 234 235 236 237 241 243 244 245 246 247 248 249 250 251 252 253 254 255 256 257 258 259 275 355 359 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 17 | 9 15 70 75 108 225 226 227 238 239 258 260 261 262 263 264 320 |
| QC review, flags, exclusion | 68 | 18 19 22 24 29 30 37 42 64 68 70 71 74 79 92 97 98 101 106 116 127 131 132 136 142 144 145 153 157 159 160 161 163 164 179 180 205 209 212 221 228 229 230 231 232 240 242 243 245 253 256 259 260 261 272 316 320 343 348 351 354 355 361 363 367 369 370 371 |
| Slurm, job arrays, time limits, reruns | 92 | 10 11 14 15 18 23 40 58 64 66 68 70 83 84 85 86 88 94 95 101 103 123 124 125 136 138 140 143 146 148 152 155 156 157 162 163 165 166 180 210 211 222 229 230 243 246 253 256 264 272 274 276 278 279 280 281 282 283 284 285 286 287 288 289 291 292 297 298 302 304 306 307 308 309 310 312 314 315 318 321 322 323 328 334 335 337 344 346 354 370 371 372 |
| Containers and environments (Apptainer, Python) | 16 | 174 232 245 255 275 282 283 293 298 300 309 329 330 331 334 347 |
| Disk space, work folders, cleanup | 36 | 11 15 18 23 67 68 73 86 93 94 101 120 125 142 148 152 201 207 210 211 213 235 246 282 293 294 295 320 323 329 335 336 350 351 368 372 |
| Packaging, manifests, delivery | 70 | 23 24 25 29 35 36 37 44 51 73 80 93 95 99 100 101 124 134 135 136 150 155 158 160 161 162 163 222 224 228 242 258 259 273 274 282 292 295 297 303 304 305 316 319 320 324 326 327 332 343 345 346 347 349 352 354 355 356 357 360 361 362 363 364 365 366 368 369 370 371 |
| Phenotypes, ages, IDs, sessions | 14 | 21 22 25 34 35 36 38 47 51 56 57 68 131 336 |
| Data transfer (download, upload) | 19 | 29 44 292 294 295 297 303 304 305 306 321 324 325 326 327 332 354 365 366 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 9-58 |
| sMRI and FreeSurfer | 47 | 64-110 |
| Resting fMRI and functional connectivity | 53 | 116-168 |
| DWI and structural connectivity | 42 | 174-215 |
| EEG, FLAIR and review | 44 | 221-264 |
| Scheduling, reruns and job scripts | 66 | 272-337 |
| Review, packaging and delivery | 30 | 343-372 |
