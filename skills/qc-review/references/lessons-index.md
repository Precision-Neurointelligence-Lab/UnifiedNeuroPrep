# Lessons index for qc-review

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

320 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 8 | 28 31 39 42 48 50 176 188 |
| BIDS layout, sidecars, inventory | 39 | 11 15 17 18 19 24 27 29 32 33 34 37 38 40 42 48 51 52 53 56 66 91 126 143 149 151 153 161 168 186 190 192 215 242 248 329 342 359 362 |
| Image headers and orientation | 41 | 11 12 13 16 17 41 43 44 63 65 71 78 84 85 86 87 88 89 90 94 99 115 125 128 132 137 157 159 160 161 168 180 185 195 199 202 220 268 338 343 362 |
| Field maps and distortion correction | 28 | 19 31 40 41 47 51 52 119 124 125 126 127 128 129 141 142 143 144 148 149 160 161 171 172 175 186 191 340 |
| fMRIPrep | 36 | 11 31 41 43 50 64 66 67 72 92 93 98 103 104 106 115 122 126 127 128 130 135 137 142 143 144 147 148 149 153 158 160 161 168 268 317 |
| FreeSurfer (recon-all, aseg, surfaces) | 48 | 13 16 17 28 62 64 65 66 69 72 73 74 76 79 80 81 82 83 84 85 86 89 90 92 93 94 96 98 99 100 102 105 106 107 126 146 159 193 194 196 198 199 201 205 256 266 268 330 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 7 | 84 101 148 177 191 208 255 |
| Registration, templates, MNI space | 44 | 12 13 17 41 44 62 67 71 78 84 85 88 90 91 92 93 94 95 98 102 104 113 125 128 129 134 137 146 159 168 180 195 197 199 202 220 225 232 235 244 268 299 340 360 |
| Slice timing, TR, BOLD metadata | 7 | 34 43 53 115 153 158 337 |
| Confounds, motion, denoising, scrubbing | 25 | 31 50 115 116 119 123 128 130 132 134 137 147 152 154 155 156 157 158 162 177 178 208 268 340 360 |
| Atlases, ROI time series, FC matrices | 38 | 31 76 80 84 85 91 98 116 117 118 123 131 132 134 138 139 145 156 157 169 180 181 184 188 189 195 197 200 204 207 221 233 237 240 271 294 338 344 |
| QSIPrep / DWI preprocessing | 49 | 11 17 31 40 107 168 169 170 171 172 173 174 175 176 177 178 179 180 181 185 186 189 190 191 192 193 194 195 196 197 198 199 200 201 202 203 204 205 206 207 208 251 268 309 310 311 314 340 349 |
| QSIRecon, tractography, structural connectomes | 18 | 168 169 173 174 177 179 182 183 187 194 196 197 200 203 204 207 208 209 |
| EEG and MNE (ICA, ICLabel, montage, events) | 32 | 215 216 217 218 225 226 227 228 229 230 231 235 237 238 239 240 241 242 243 244 245 246 247 248 249 250 251 252 253 269 346 349 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 17 | 11 17 68 73 105 219 220 221 232 233 252 254 255 256 257 258 314 |
| QC review, flags, exclusion | 65 | 20 21 24 26 31 38 62 66 68 69 72 77 89 94 95 98 103 113 124 128 129 133 140 141 149 151 153 154 155 157 158 173 174 199 203 206 215 222 223 224 225 226 234 236 237 239 247 250 253 254 255 266 310 314 337 340 342 345 346 351 353 357 359 360 361 |
| Slurm, job arrays, time limits, reruns | 89 | 12 13 16 17 20 25 56 62 64 66 68 81 82 83 84 85 91 92 98 100 120 121 122 133 135 137 139 142 144 148 150 151 156 157 159 160 174 204 205 216 223 224 237 240 247 250 258 266 268 270 272 273 274 275 276 277 278 279 280 281 282 283 285 286 291 292 296 298 300 301 302 303 304 306 308 309 312 315 316 317 322 328 329 331 338 345 360 361 362 |
| Containers and environments (Apptainer, Python) | 16 | 168 226 239 249 269 276 277 287 292 294 303 323 324 325 328 339 |
| Disk space, work folders, cleanup | 35 | 13 17 20 25 65 66 71 84 90 91 98 117 122 144 148 195 201 204 205 207 229 240 276 287 288 289 314 317 323 329 330 341 342 358 362 |
| Packaging, manifests, delivery | 65 | 25 26 27 31 36 37 38 42 49 71 78 90 92 96 97 98 121 131 132 133 146 152 154 155 156 157 216 218 222 236 252 253 267 268 276 286 289 291 297 298 299 310 313 314 318 320 321 326 337 339 343 345 346 347 350 351 352 353 354 355 356 358 359 360 361 |
| Phenotypes, ages, IDs, sessions | 14 | 23 24 27 35 36 37 39 45 49 54 55 66 128 330 |
| Data transfer (download, upload) | 19 | 31 42 286 288 289 291 297 298 299 300 315 318 319 320 321 326 345 355 356 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 46 | 11-56 |
| sMRI and FreeSurfer | 46 | 62-107 |
| Resting fMRI and functional connectivity | 50 | 113-162 |
| DWI and structural connectivity | 42 | 168-209 |
| EEG, FLAIR and review | 44 | 215-258 |
| Scheduling, reruns and job scripts | 66 | 266-331 |
| Review, packaging and delivery | 26 | 337-362 |
