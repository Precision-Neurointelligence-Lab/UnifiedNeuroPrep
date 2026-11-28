# Lessons index for dwi-preprocessing

Generated from docs/LESSONS.md by tools/build_skill_refs.py - do not edit.

Use it to open only the lesson rows that matter for a task instead of reading all of `references/lessons.md`: pick the topic, then read the listed line numbers of `references/lessons.md` (for example `sed -n '12p;40p' references/lessons.md` from the skill folder; each row is one line). A row can appear under several topics. Topics are keyword matches, so also skim the section list below when a topic is missing.

142 lesson rows.

## By tool or topic

| Topic | Rows | Lines in references/lessons.md |
| --- | --- | --- |
| DICOM conversion (dcm2niix) | 7 | 27 35 38 44 46 64 76 |
| BIDS layout, sidecars, inventory | 22 | 11 15 17 18 19 26 28 30 31 32 36 38 44 47 48 49 52 58 74 78 80 162 |
| Image headers and orientation | 13 | 11 12 13 16 17 37 39 40 58 68 73 83 89 |
| Field maps and distortion correction | 10 | 19 36 37 43 47 48 61 63 74 79 |
| fMRIPrep | 6 | 11 37 39 46 58 150 |
| FreeSurfer (recon-all, aseg, surfaces) | 12 | 13 16 17 27 81 82 84 86 88 92 104 163 |
| FSL (BET, FAST, FIRST, FLIRT, FNIRT, eddy, BIANCA) | 3 | 65 79 95 |
| Registration, templates, MNI space | 11 | 12 13 17 37 40 58 68 83 85 89 133 |
| Slice timing, TR, BOLD metadata | 3 | 32 39 49 |
| Confounds, motion, denoising, scrubbing | 4 | 46 65 66 95 |
| Atlases, ROI time series, FC matrices | 12 | 59 68 69 72 76 77 83 85 87 91 94 128 |
| QSIPrep / DWI preprocessing | 39 | 11 17 36 58 59 60 61 62 63 64 65 66 67 68 69 73 74 77 78 79 80 81 82 83 84 85 86 87 88 89 90 91 92 93 94 95 143 144 145 |
| QSIRecon, tractography, structural connectomes | 17 | 58 59 62 65 67 70 71 75 82 84 85 87 90 91 94 95 96 |
| EEG and MNE (ICA, ICLabel, montage, events) | 1 | 106 |
| FLAIR and white-matter lesions (LST-AI, WMH) | 2 | 11 17 |
| QC review, flags, exclusion | 8 | 20 21 25 62 90 93 104 144 |
| Slurm, job arrays, time limits, reruns | 43 | 12 13 16 17 20 24 52 91 92 104 107 108 109 110 111 112 113 114 115 116 117 119 120 125 126 130 132 134 135 136 137 138 140 142 143 146 148 149 150 155 161 162 164 |
| Containers and environments (Apptainer, Python) | 11 | 58 106 112 121 126 128 137 156 157 158 161 |
| Disk space, work folders, cleanup | 16 | 13 17 20 24 83 88 91 92 94 121 122 123 150 156 162 163 |
| Packaging, manifests, delivery | 19 | 24 25 26 34 38 45 105 120 123 125 131 132 133 144 147 151 153 154 159 |
| Phenotypes, ages, IDs, sessions | 10 | 23 26 33 34 35 41 45 50 51 163 |
| Data transfer (download, upload) | 15 | 38 120 122 123 125 131 132 133 134 148 151 152 153 154 159 |

## By section

| Section | Rows | Lines |
| --- | --- | --- |
| Inputs and study design | 42 | 11-52 |
| DWI and structural connectivity | 39 | 58-96 |
| Scheduling, reruns and job scripts | 61 | 104-164 |
