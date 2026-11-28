# Lessons index for qc-review

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

332 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 28 31 40 46 52 54 184 196 |
| BIDS layout, sidecars, inventory | 46 | 11 15 17 18 19 24 27 29 31 32 33 34 35 38 39 41 42 43 44 46 52 55 56 57 60 70 96 131 149 155 156 157 159 161 169 176 194 198 200 223 250 256 337 353 371 374 |
| Image headers and orientation | 44 | 11 12 13 16 17 32 43 45 47 48 67 69 75 82 88 89 90 91 92 93 94 95 99 104 120 130 133 137 142 165 167 168 169 176 188 193 203 207 210 228 276 346 354 374 |
| Field maps and distortion correction | 36 | 19 31 32 41 42 43 44 45 51 55 56 124 129 130 131 132 133 134 147 148 149 150 154 155 156 157 168 169 179 180 183 194 199 350 351 358 |
| fMRIPrep | 39 | 11 31 44 45 47 54 68 70 71 76 89 97 98 103 108 109 111 120 127 131 132 133 135 140 142 148 149 150 153 154 155 156 161 166 168 169 176 276 325 |
| FreeSurfer (recon-all, aseg, surfaces) | 50 | 13 16 17 28 66 68 69 70 73 76 77 78 80 83 84 85 86 87 88 89 90 91 94 95 97 98 99 101 103 104 105 107 110 111 112 131 152 157 167 201 202 204 206 207 209 213 264 274 276 338 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 7 | 88 106 154 185 199 216 263 |
| Registration, templates, MNI space | 45 | 12 13 17 45 48 66 71 75 82 88 90 93 95 96 97 98 99 100 103 107 109 118 130 133 134 139 142 152 167 176 188 203 205 207 210 228 233 240 243 252 276 307 350 351 372 |
| Slice timing, TR, BOLD metadata | 7 | 35 47 57 120 161 166 345 |
| Confounds, motion, denoising, scrubbing | 26 | 31 54 120 121 124 128 133 135 137 139 142 144 153 160 162 163 164 165 166 170 185 186 216 276 350 372 |
| Atlases, ROI time series, FC matrices | 38 | 31 80 84 88 90 96 103 121 122 123 128 136 137 139 143 145 151 164 165 177 188 189 192 196 197 203 205 208 212 215 229 241 245 248 279 302 346 355 |
| QSIPrep / DWI preprocessing | 54 | 11 17 31 32 41 42 44 112 156 157 176 177 178 179 180 181 182 183 184 185 186 187 188 189 193 194 197 198 199 200 201 202 203 204 205 206 207 208 209 210 211 212 213 214 215 216 259 276 317 318 319 322 350 361 |
| QSIRecon, tractography, structural connectomes | 18 | 176 177 181 182 185 187 190 191 195 202 204 205 208 211 212 215 216 217 |
| EEG and MNE (ICA, ICLabel, montage, events) | 33 | 32 223 224 225 226 233 234 235 236 237 238 239 243 245 246 247 248 249 250 251 252 253 254 255 256 257 258 259 260 261 277 357 361 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 17 | 11 17 72 77 110 227 228 229 240 241 260 262 263 264 265 266 322 |
| QC review, flags, exclusion | 68 | 20 21 24 26 31 32 39 44 66 70 72 73 76 81 94 99 100 103 108 118 129 133 134 138 144 146 147 155 159 161 162 163 165 166 181 182 207 211 214 223 230 231 232 233 234 242 244 245 247 255 258 261 262 263 274 318 322 345 350 353 356 357 363 365 369 371 372 373 |
| Slurm, job arrays, time limits, reruns | 92 | 12 13 16 17 20 25 42 60 66 68 70 72 85 86 87 88 90 96 97 103 105 125 126 127 138 140 142 145 148 150 154 157 158 159 164 165 167 168 182 212 213 224 231 232 245 248 255 258 266 274 276 278 280 281 282 283 284 285 286 287 288 289 290 291 293 294 299 300 304 306 308 309 310 311 312 314 316 317 320 323 324 325 330 336 337 339 346 348 356 372 373 374 |
| Containers and environments (Apptainer, Python) | 16 | 176 234 247 257 277 284 285 295 300 302 311 331 332 333 336 349 |
| Disk space, work folders, cleanup | 36 | 13 17 20 25 69 70 75 88 95 96 103 122 127 144 150 154 203 209 212 213 215 237 248 284 295 296 297 322 325 331 337 338 352 353 370 374 |
| Packaging, manifests, delivery | 70 | 25 26 27 31 37 38 39 46 53 75 82 95 97 101 102 103 126 136 137 138 152 157 160 162 163 164 165 224 226 230 244 260 261 275 276 284 294 297 299 305 306 307 318 321 322 326 328 329 334 345 347 348 349 351 354 356 357 358 359 362 363 364 365 366 367 368 370 371 372 373 |
| Phenotypes, ages, IDs, sessions | 14 | 23 24 27 36 37 38 40 49 53 58 59 70 133 338 |
| Data transfer (download, upload) | 19 | 31 46 294 296 297 299 305 306 307 308 323 326 327 328 329 334 356 367 368 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 50 | 11-60 |
| sMRI and FreeSurfer | 47 | 66-112 |
| Resting fMRI and functional connectivity | 53 | 118-170 |
| DWI and structural connectivity | 42 | 176-217 |
| EEG, FLAIR and review | 44 | 223-266 |
| Scheduling, reruns and job scripts | 66 | 274-339 |
| Review, packaging and delivery | 30 | 345-374 |
