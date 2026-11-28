# Lessons index

Generated from `docs/LESSONS.md` by `tools/build_lessons_index.py`; do not edit by hand. Use it to open only
the lesson rows that matter for a task instead of reading the whole file: pick the topic, then read the
listed line numbers of `docs/LESSONS.md` (for example `sed -n '57p;102p' docs/LESSONS.md`; each row is one line). Each
skill folder carries its own sections as `references/lessons.md` with a matching `references/lessons-index.md`
(written by `tools/build_skill_refs.py`). A row can appear under several topics. Topics are keyword matches, so
also skim the section list below when a topic is missing.

304 lesson rows.

## By tool or topic

| Topic | Rows | Lines in docs/LESSONS.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 7 | 25 33 36 42 44 165 177 |
| BIDS layout, sidecars, inventory | 35 | 9 13 15 16 17 24 26 28 29 30 34 36 42 45 46 47 50 60 84 119 135 142 144 152 159 175 179 181 203 230 236 312 325 341 344 |
| Image headers and orientation | 38 | 9 10 11 14 15 35 37 38 57 59 65 72 78 79 80 81 82 83 87 92 108 118 121 124 129 148 150 151 152 159 169 174 184 190 208 321 326 344 |
| Field maps and distortion correction | 24 | 17 34 35 41 45 46 112 117 118 119 120 121 133 134 135 136 140 151 152 162 164 175 180 323 |
| fMRIPrep | 33 | 9 35 37 44 58 60 61 66 85 86 91 96 97 99 108 115 119 120 121 122 127 129 134 135 136 139 140 144 149 151 152 159 300 |
| FreeSurfer (recon-all, aseg, surfaces) | 45 | 11 14 15 25 56 58 59 60 63 66 67 68 70 73 74 75 76 77 78 79 82 83 85 86 87 89 91 92 93 95 98 99 100 119 138 150 182 183 185 187 189 193 244 254 313 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 7 | 78 94 140 166 180 196 243 |
| Registration, templates, MNI space | 40 | 10 11 15 35 38 56 61 65 72 78 81 83 84 85 86 87 88 91 95 97 106 118 121 126 129 138 150 159 169 184 186 190 208 213 220 223 232 283 323 342 |
| Slice timing, TR, BOLD metadata | 7 | 30 37 47 108 144 149 320 |
| Confounds, motion, denoising, scrubbing | 23 | 44 108 109 112 116 121 122 124 126 129 139 143 145 146 147 148 149 153 166 167 196 323 342 |
| Atlases, ROI time series, FC matrices | 35 | 70 74 78 84 91 109 110 111 116 123 124 126 130 131 137 147 148 160 169 170 173 177 178 184 186 188 192 195 209 221 225 228 278 321 327 |
| QSIPrep / DWI preprocessing | 43 | 9 15 34 100 159 160 161 162 163 164 165 166 167 168 169 170 174 175 178 179 180 181 182 183 184 185 186 187 188 189 190 191 192 193 194 195 196 239 293 294 295 323 331 |
| QSIRecon, tractography, structural connectomes | 17 | 159 160 163 166 168 171 172 176 183 185 186 188 191 192 195 196 197 |
| EEG and MNE (ICA, ICLabel, montage, events) | 31 | 203 204 205 206 213 214 215 216 217 218 219 223 225 226 227 228 229 230 231 232 233 234 235 236 237 238 239 240 241 256 331 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 16 | 9 15 62 67 98 207 208 209 220 221 240 242 243 244 245 246 |
| QC review, flags, exclusion | 56 | 18 19 23 56 60 62 63 66 71 82 87 88 91 96 106 117 121 125 132 133 142 144 145 146 148 149 163 191 194 203 210 211 212 213 214 222 224 225 227 235 238 241 242 243 254 294 320 323 325 328 333 335 339 341 342 343 |
| Slurm, job arrays, time limits, reruns | 84 | 10 11 14 15 18 22 50 56 58 60 62 75 76 77 78 84 85 91 93 113 114 115 125 127 129 131 134 136 140 141 142 147 148 150 151 192 193 204 211 212 225 228 235 238 246 254 257 258 259 260 261 262 263 264 265 266 267 269 270 275 276 280 282 284 285 286 287 288 290 292 293 296 298 299 300 305 311 312 314 321 328 342 343 344 |
| Containers and environments (Apptainer, Python) | 15 | 159 214 227 237 256 262 271 276 278 287 306 307 308 311 322 |
| Disk space, work folders, cleanup | 33 | 11 15 18 22 59 60 65 78 83 84 91 110 115 136 140 184 189 192 193 195 217 228 271 272 273 300 306 312 313 324 325 340 344 |
| Packaging, manifests, delivery | 58 | 22 23 24 32 36 43 65 72 83 85 89 90 91 114 123 124 125 138 143 145 146 147 148 204 206 210 224 240 241 255 270 273 275 281 282 283 294 297 301 303 304 309 320 322 326 328 329 332 333 334 335 336 337 338 340 341 342 343 |
| Phenotypes, ages, IDs, sessions | 12 | 21 24 31 32 33 39 43 48 49 60 121 313 |
| Data transfer (download, upload) | 18 | 36 270 272 273 275 281 282 283 284 298 301 302 303 304 309 328 337 338 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 9-50 |
| sMRI and FreeSurfer | 45 | 56-100 |
| Resting fMRI and functional connectivity | 48 | 106-153 |
| DWI and structural connectivity | 39 | 159-197 |
| EEG, FLAIR and review | 44 | 203-246 |
| Scheduling, reruns and job scripts | 61 | 254-314 |
| Review, packaging and delivery | 25 | 320-344 |
