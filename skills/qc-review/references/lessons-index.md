# Lessons index for qc-review

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

304 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 7 | 27 35 38 44 46 167 179 |
| BIDS layout, sidecars, inventory | 35 | 11 15 17 18 19 26 28 30 31 32 36 38 44 47 48 49 52 62 86 121 137 144 146 154 161 177 181 183 205 232 238 314 327 343 346 |
| Image headers and orientation | 38 | 11 12 13 16 17 37 39 40 59 61 67 74 80 81 82 83 84 85 89 94 110 120 123 126 131 150 152 153 154 161 171 176 186 192 210 323 328 346 |
| Field maps and distortion correction | 24 | 19 36 37 43 47 48 114 119 120 121 122 123 135 136 137 138 142 153 154 164 166 177 182 325 |
| fMRIPrep | 33 | 11 37 39 46 60 62 63 68 87 88 93 98 99 101 110 117 121 122 123 124 129 131 136 137 138 141 142 146 151 153 154 161 302 |
| FreeSurfer (recon-all, aseg, surfaces) | 45 | 13 16 17 27 58 60 61 62 65 68 69 70 72 75 76 77 78 79 80 81 84 85 87 88 89 91 93 94 95 97 100 101 102 121 140 152 184 185 187 189 191 195 246 256 315 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 7 | 80 96 142 168 182 198 245 |
| Registration, templates, MNI space | 40 | 12 13 17 37 40 58 63 67 74 80 83 85 86 87 88 89 90 93 97 99 108 120 123 128 131 140 152 161 171 186 188 192 210 215 222 225 234 285 325 344 |
| Slice timing, TR, BOLD metadata | 7 | 32 39 49 110 146 151 322 |
| Confounds, motion, denoising, scrubbing | 23 | 46 110 111 114 118 123 124 126 128 131 141 145 147 148 149 150 151 155 168 169 198 325 344 |
| Atlases, ROI time series, FC matrices | 35 | 72 76 80 86 93 111 112 113 118 125 126 128 132 133 139 149 150 162 171 172 175 179 180 186 188 190 194 197 211 223 227 230 280 323 329 |
| QSIPrep / DWI preprocessing | 43 | 11 17 36 102 161 162 163 164 165 166 167 168 169 170 171 172 176 177 180 181 182 183 184 185 186 187 188 189 190 191 192 193 194 195 196 197 198 241 295 296 297 325 333 |
| QSIRecon, tractography, structural connectomes | 17 | 161 162 165 168 170 173 174 178 185 187 188 190 193 194 197 198 199 |
| EEG and MNE (ICA, ICLabel, montage, events) | 31 | 205 206 207 208 215 216 217 218 219 220 221 225 227 228 229 230 231 232 233 234 235 236 237 238 239 240 241 242 243 258 333 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 16 | 11 17 64 69 100 209 210 211 222 223 242 244 245 246 247 248 |
| QC review, flags, exclusion | 56 | 20 21 25 58 62 64 65 68 73 84 89 90 93 98 108 119 123 127 134 135 144 146 147 148 150 151 165 193 196 205 212 213 214 215 216 224 226 227 229 237 240 243 244 245 256 296 322 325 327 330 335 337 341 343 344 345 |
| Slurm, job arrays, time limits, reruns | 84 | 12 13 16 17 20 24 52 58 60 62 64 77 78 79 80 86 87 93 95 115 116 117 127 129 131 133 136 138 142 143 144 149 150 152 153 194 195 206 213 214 227 230 237 240 248 256 259 260 261 262 263 264 265 266 267 268 269 271 272 277 278 282 284 286 287 288 289 290 292 294 295 298 300 301 302 307 313 314 316 323 330 344 345 346 |
| Containers and environments (Apptainer, Python) | 15 | 161 216 229 239 258 264 273 278 280 289 308 309 310 313 324 |
| Disk space, work folders, cleanup | 33 | 13 17 20 24 61 62 67 80 85 86 93 112 117 138 142 186 191 194 195 197 219 230 273 274 275 302 308 314 315 326 327 342 346 |
| Packaging, manifests, delivery | 58 | 24 25 26 34 38 45 67 74 85 87 91 92 93 116 125 126 127 140 145 147 148 149 150 206 208 212 226 242 243 257 272 275 277 283 284 285 296 299 303 305 306 311 322 324 328 330 331 334 335 336 337 338 339 340 342 343 344 345 |
| Phenotypes, ages, IDs, sessions | 12 | 23 26 33 34 35 41 45 50 51 62 123 315 |
| Data transfer (download, upload) | 18 | 38 272 274 275 277 283 284 285 286 300 303 304 305 306 311 330 339 340 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 11-52 |
| sMRI and FreeSurfer | 45 | 58-102 |
| Resting fMRI and functional connectivity | 48 | 108-155 |
| DWI and structural connectivity | 39 | 161-199 |
| EEG, FLAIR and review | 44 | 205-248 |
| Scheduling, reruns and job scripts | 61 | 256-316 |
| Review, packaging and delivery | 25 | 322-346 |
