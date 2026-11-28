---
name: dwi-preprocessing
description: Diffusion MRI preprocessing and structural connectivity of a BIDS dataset with QSIPrep 1.1.1, QSIRecon 1.2.0, MRtrix3 3.0.4 and DSI Studio - pre-flight of gradients and metadata (bval/bvec, b0, shells or no shells, phase encoding, readout time, run sidecars, field-map links), choosing head-motion model and reconstruction per scan (single-shell SS3T-CSD, multi-shell MSMT-CSD, GQI for schemes without shells), HSVS anatomically constrained tractography with SIFT2, registering template atlases to each DWI session, structural matrices with missing-coverage nodes, numeric QC (motion, DWI-T1w Dice distance, dropout, coverage, SC density) and recovery from known failures. Use when asked to preprocess DWI, run QSIPrep or QSIRecon, build structural connectomes, check DWI inputs, or diagnose a failed DWI session. sMRI/fMRI are the mri-preprocessing skill; reviewing finished QC is qc-review.
---

# DWI preprocessing and structural connectivity

The workflow below uses the public tools directly: QSIPrep 1.1.1 (preprocessing), QSIRecon 1.2.0 (reconstruction
and tracking), MRtrix3 3.0.4 and DSI Studio (inside the QSIRecon image), FreeSurfer (for anatomically constrained
tracking) and the Python standard library for the checks. The order is always: inventory -> pre-flight -> configure
-> pilot -> run -> completion check -> QC -> diagnose and recover. The last section shows how the optional
UnifiedNeuroPrep CLI automates the same steps. Single-tool commands: the `qsiprep-tool`, `mrtrix3-tool`,
`dsi-studio-tool`, `dipy-tool`, `fsl-tool` and `hcp-pipelines` skills.

Reference files in this folder:
- `references/method.md`: QSIPrep / QSIRecon options, reconstruction per scan, tracking parameters, atlas
  registration, the matrices and their files.
- `references/qc_checklist.md`: pre-flight table, automatic QC numbers with first thresholds and their distribution,
  review order and picture budget.
- `references/lessons.md` (generated): the lessons collected while processing many datasets. Open
  `references/lessons-index.md` first and read only the lines it lists for "QSIPrep / DWI preprocessing",
  "QSIRecon, tractography, structural connectomes", "Field maps and distortion correction", "Atlases" and
  "BIDS layout, sidecars"; the sections "DWI and structural connectivity", "Inputs and study design" and
  "Scheduling, reruns and job scripts" hold the DWI rows. Before recommending a rerun, a fix or an exclusion, name the
  lesson row you follow or write "no earlier case".
- `scripts/check_dwi_inputs.py`: the pre-flight (standard library only; usage in its header), with its helper
  `scripts/duplicate_runs.py` (one scan stored twice over runs, sessions and subjects).
- `scripts/check_partial_files.py`: files cut short by a kill (`.h5` end of file, `.gz` stream, `.nii` size, `.gii`
  XML, `.json`); `--remove` deletes them (standard library only; usage in its header).
- `scripts/fs_reuse_check.py`: is a FreeSurfer made elsewhere usable for this session (identity with the T1w,
  eTIV, Talairach scale; numpy + nibabel).

## Before you start: ask only what cannot be detected

1. Input BIDS folder (raw data stay read-only; every repair goes into a working copy, a "view" of symlinks plus
   fixed sidecars).
2. Output folder, outside the input.
3. FreeSurfer license file (QSIPrep and QSIRecon each need `--fs-license-file`, even after QSIPrep finished).
4. Container images, only if the machine cannot pull `pennlinc/qsiprep:1.1.1` and `pennlinc/qsirecon:1.2.0`.
Detect the rest: subjects, sessions, DWI runs per visit, shells, field maps, CPUs and memory, scheduler.

## 1. Inventory

List per visit: T1w images, DWI runs with their `.bval` / `.bvec` / JSON, field maps (`fmap/*_epi`, phase
difference) and their `IntendedFor`, reverse phase-encoded DWI runs. Decide the unit of work: one session (one
anatomical space per session) is the default for longitudinal data. Note derived maps (FA, ADC, TRACEW, ColFA) and
1-2 volume clinical trace series inside `dwi/`: they are not raw diffusion series and stay out of the view.

## 2. Pre-flight (before anything is submitted)

`python3 scripts/check_dwi_inputs.py <bids> --report preflight.tsv [--gzip-test]` (the gzip test reads every byte:
run it inside a batch job on a cluster). Leave ERROR visits out and list them with the reason; if more than about
20 % of the visits have an ERROR, stop: one cause (a wrong view, a dataset-level sidecar) is likely. Full table in
`references/qc_checklist.md`. The decisions that matter most:

| Finding | Do |
| --- | --- |
| bval / bvec missing | Gradient vectors are relative to that acquisition's image axes: never copy another session's table, a vendor table or "all b=0". Ask for the source DICOMs (convert with dcm2niix) or the provider's table; hold the visit until answered. |
| No orientation in the header (qform_code = sform_code = 0; DWI or T1w) | ERROR. Fix only with a header-fixed copy in the view when the orientation is known (same protocol with a valid header; left-right against the same subject's image with a valid header); never guess. The b-vectors follow the voxel axes, so check a DWI header fix with a tensor fit (principal directions along known tracts) before use. |
| bval count != volumes, bvec not 3 rows, no b <= 50 | ERROR. A split acquisition (`..._1_of_3`): treat the parts as runs of one acquisition; a standalone reverse-PE b0 series goes to `fmap/*_acq-dwi_epi` with `IntendedFor`. |
| No run-level JSON (only inherited) | QSIPrep 1.1.1 stops after ~40 min: write the merged metadata as the run's own sidecar in the view. |
| No `PhaseEncodingDirection` | eddy cannot run: ERROR. |
| No `TotalReadoutTime` and no `EffectiveEchoSpacing` | QSIPrep 1.1.1 has no default readout time: ERROR, unless the value can be filled from `Estimated*` fields or a documented protocol rule (record it). A repair failure is fatal only when phase encoding and readout time are really missing. |
| A field map names a missing DWI file, or names other runs but not this one | Distortion correction is silently skipped: rebuild the `IntendedFor` links in the final view. |
| Sidecar not valid JSON | Tools drop it silently: write a valid copy in the view. |
| Header voxel size > 1.5 x the sidecar slice thickness with a > 250 mm extent | Stretched head: header-fixed copy in the view. |
| No shells (b differs per direction) | Never round b-values to invent shells; use SHORELine head motion and GQI only (section 3). |
| Several T1w | QSIPrep averages them; give recon-all the same images. |
| A DWI run with the same voxel data as an earlier run of the visit or of an earlier session (`duplicate_run`, `duplicate_scan_session`; the whole dataset is checked) | One scan listed twice in the archive; QSIPrep would concatenate the copy. Keep the earlier run and leave the copy out automatically with a per-subject `--bids-filter-file` `{"dwi": {"run": [kept runs]}}` (QSIPrep runs all visits of a subject, so one run list must fit them all); a visit whose every DWI is a copy is left out (`duplicate_session`). A copy no run list can leave out (no `run` entity, or a kept run with the same number) is `duplicate_run_unfilterable` (ERROR): a working view without the copy, repoint `IntendedFor`. The same scan under two subjects (`duplicate_scan_subject`) or one T1w in two sessions (`duplicate_t1w_session`) stops until a person writes the decisions table (`--dup-decisions`). Same SeriesNumber and AcquisitionTime with different data (`same_acquisition`): look at both. |

Count shells with `mrinfo -shell_bvalues -shell_sizes` on the real table: MRtrix3 3.0.4 treats b <= 10 as b=0 and
links non-zero b-values within 80 s/mm^2 with at least 3 volumes per shell, so b=700 and b=760 are ONE shell and a
pair of b=40 volumes is unassigned.

## 3. Configure QSIPrep

| Decision | Rule |
| --- | --- |
| Head-motion model | Shelled scans: eddy (default). A scheme is shelled when >= 80 % of the b > 50 volumes lie on b-values (rounded to 100) with >= 6 volumes each; otherwise `--hmc-model tensor` (or `3dSHORE`, SHORELine), because eddy stops. The model applies to every session of that QSIPrep call. |
| Anatomy per visit | QSIPrep's default merges the T1w of all visits (`first-lex`). Use `--subject-anatomical-reference sessionwise` or one call per visit with `--session-id`, and check the T1w count it used. |
| Output grid | `--output-resolution 1.2` (also pass it to QSIRecon). |
| Field-map-less distortion correction | Only for sessions without a field map or reverse phase-encoded DWI, and only with `--force-syn`: QSIPrep 1.1.1 parses `--use-syn-sdc` but never reads it (nothing is corrected, the report says "Susceptibility distortion correction: None"). `--force-syn` replaces any field map, so refuse a listed session that has one; it applies to every session of the call, so list all sessions of a subject or none. After the run the report must name a correction for each listed session. |
| Denoising window | `auto` = closest odd number to ceil(cube root of the volumes denoised together): per run without `--denoise-after-combining` (70 -> 5), on the merged series with it (140 -> 7). Record it when comparing protocols. |
| Threads | `--nprocs` = allocated CPUs, `--omp-nthreads` = CPUs - 1; a program that starts more threads than requested cores gets flagged on shared clusters. |
| Paths | PyBIDS takes a file's datatype from the first folder named like a datatype (`anat`, `func`, `dwi`, ...) anywhere in the absolute path: never put the BIDS input, output or work folder under such a folder name; mount at a neutral path. With `apptainer --cleanenv`, pass and bind every path explicitly. |

Template (Apptainer; Docker is analogous):

```bash
apptainer run --cleanenv -B <bids>:/data:ro -B <out>:/out -B <work>:/work -B <license>:/opt/license.txt \
  qsiprep-1.1.1.sif /data /out participant --participant-label 01 --session-id 1 \
  --output-resolution 1.2 --subject-anatomical-reference sessionwise \
  --fs-license-file /opt/license.txt -w /work --nprocs 8 --omp-nthreads 7 --mem 32000 --skip-bids-validation
```

Run a pilot of 2-3 visits (one per protocol) and size time and memory from it; budget roughly 50 GB of scratch per
scan while the work folders exist.

## 4. QSIPrep completion check

Do not trust the exit code alone in either direction:
- QSIPrep can exit 1 in its HTML report step with every output complete: count it done when every file later steps
  read exists (preprocessed DWI, `.bval` / `.bvec` (or `.b`), brain mask, ACPC T1w, template transform) and list it
  as a report failure.
- It can exit 0 although a nipype node crashed: look for crash files of this attempt under
  `<out>/sub-<label>/log/`.
- A kill while writing leaves non-empty, cut-short files: `gzip -t` every `.nii.gz` and compare bval / bvec counts
  with the volumes before accepting an existing output. `gzip -t` cannot test the template transform (HDF5 `.h5`):
  before resuming or packaging a run that was preempted or requeued, run `scripts/check_partial_files.py` over its
  outputs; a broken file (e.g. the `.h5` shorter than its stored end of file) = output incomplete, remove it and rerun
  QSIPrep.
- Take the output file prefix from what QSIPrep wrote (`acq-` / `run-` entities survive); stop a visit with several
  preprocessed DWI outputs and keep one series per visit in the view.
- Compare the distortion correction QSIPrep reports with the pre-flight's SDC source: a source that exists but was
  not used = FAIL. QSIPrep 1.1.1 uses a field map only through `IntendedFor` (never `B0FieldIdentifier` /
  `B0FieldSource`: pre-flight WARN `dwi_b0field_only_link`, no source) or a reverse phase-encoded DWI run of the
  session; linked EPI field maps with the run's own phase encoding cannot correct (`fmap_same_pe_as_dwi`): decide on
  both before submitting.
- SDC is decided per site before processing, as for fMRI (`<output>/dwi/sdc_plan.tsv`, keys `[dwi].sdc_mixed`,
  `sdc_keep_sites`, `sdc_site_nosdc`, `sdc_max_fraction`): `nosdc` visits run with `--ignore fieldmaps`, their report
  must say None (a correction = FAIL). `--ignore fieldmaps` does not stop TOPUP / DRBUDDI from a reverse-PE DWI run,
  so such a `nosdc` visit blocks the route (`sdc_plan_reverse_pe`): keep SDC at the site (`sdc_keep_sites`) or
  exclude the visit; never drop the run. A subject whose visits the plan treats two ways (`sdc_plan_partial_subject`)
  or a `nosdc` visit listed for SyN (`sdc_plan_syn_conflict`) blocks too.
- For sessions run with `--force-syn`, the report's "Susceptibility distortion correction:" must not be None:
  otherwise the task failed (FAIL), whatever the exit code.

## 5. Reconstruction with QSIRecon (choice per scan)

| Scan (from its preprocessed b-values) | Reconstructions |
| --- | --- |
| single-shell | DSI Studio GQI; MRtrix SS3T-CSD + iFOD2 + HSVS ACT + SIFT2 |
| multi-shell (>= 2 non-zero shells) | DSI Studio GQI; MRtrix MSMT-CSD + iFOD2 + HSVS ACT + SIFT2 |
| without shells | DSI Studio GQI only (CSD needs shells) |

Rules (details and parameters in `references/method.md`):
- QSIRecon 1.2.0 `--atlases` defaults to none and any spec with a connectivity node stops while building
  (`Connectivity estimation requires atlases`): always pass an atlas list, or remove the connectivity node and build
  matrices yourself (section 6). Commands copied from QSIPrep-integrated recon fail here.
- The built-in `*_ACT-fast` specs never build a five-tissue image, so `tckgen` runs without `-act`. Use the HSVS
  variants (need FreeSurfer through `--fs-subjects-dir`) or a separate `5ttgen fsl` route with the same `tckgen` /
  `tcksift2` options. Require `tckgen -act` in the recorded commands before calling a reconstruction complete.
- Check the HSVS five-tissue image before tracking: it must be brain-sized (more than 100 voxels per axis). A tiny
  FreeSurfer vessel label (30 / 62, fewer than 50 voxels) can turn the whole image into a few voxels of CSF; set such
  labels to 0 in a copy of the subject folder (never the original), verify, and rebuild.
- Reuse a FreeSurfer made elsewhere only when it is usable for THIS session: its input `mri/rawavg.mgz` is the
  session's raw T1w (same grid after reorientation, affine within 1 mm, voxel correlation >= 0.95; a neck-cropped
  copy or another session's scan is another image), eTIV (`aseg.stats`) 700-2200 mL and Talairach scale
  det(talairach.xfm)^(1/3) 0.75-1.35 (a failed Talairach registration gave 434 mL). Record the numbers; otherwise run
  recon-all on the session's T1w. `scripts/fs_reuse_check.py --fs <subject folder> --t1 <T1w>` (numpy + nibabel)
  prints the decision with the numbers.
- When every volume has its own b-value, QSIRecon 1.2.0's shell classifier gives every volume its own cluster and
  stops (`ValueError: Number of labels is N`): treat the scheme as non-shelled (a patched classifier that returns
  "non-shelled" when clusters equal volumes).
- QSIRecon may exit non-zero from an ODF / peak report node (needs a display): judge completion by the required
  outputs (FIB and tractogram for DSI Studio; tractogram, SIFT2 weights and `tckgen -act` for MRtrix);
  `--skip-odf-reports` avoids most of these.
- Several visits starting recon-all in one `SUBJECTS_DIR`: create the `fsaverage` link once before the parallel
  start. A recon-all `-parallel` race ("Cannot find ?h.white.H") is software, not data: move the failed folder aside
  and run once more without `-parallel`.

## 6. Atlases and structural matrices

- Register template atlases to each DWI session with QSIPrep's template transform and nearest-neighbour /
  MultiLabel interpolation. QSIPrep's template is MNI152NLin2009cAsym: atlases defined in MNI152NLin6Asym must be
  converted first (nodes shift 1.1-1.5 mm otherwise); keep the source label list so lost regions stay as missing
  nodes and node order matches the functional matrices.
- QSIRecon 1.2.0's own MRtrix connectomes use the unregistered template atlas (about 31 % of it outside the brain)
  and its DSI Studio connectomes use built-in atlases: recount the existing streamlines on the registered atlas, no
  re-tracking needed.
- MRtrix: renumber labels to 1..N, then `tck2connectome -assignment_radial_search 2 -symmetric` with and without
  `-tck_weights_in <sift2 weights>`, plus `-scale_invnodevol` and `-scale_length -stat_edge mean` variants.
- DSI Studio: `count`, `ncount`, `mean_length`, `gfa` for end and pass; the 0.1 % threshold inside QSIRecon is
  DSI Studio's default; recompute with threshold 0 and label which matrix uses which. Set non-finite GFA voxels of a
  local FIB copy to 0 first and record how many.
- A node with less than 10 % of its voxels inside the DWI brain mask (outside the field of view) or lost on the DWI
  grid gets NaN for its whole row and column; a measured zero stays 0. Every matrix: expected shape, finite outside
  those rows, nonnegative, symmetric, node order = the atlas label list.
- Tractogram and SIFT2 weights must come from the same attempt (same streamline count).

## 7. QC (numbers first, few pictures)

Collect QSIPrep's `desc-image_qc.tsv` per session (mean / max FD, `t1_dice_distance`, dropout slices before and
after correction, neighbouring-volume correlation, CNR, directions, max b) plus coverage, SIFT2 and SC density. First
rules (from a young-adult single-shell study; recalibrate on the first aging or multi-shell dataset):

| Metric | FAIL | CHECK |
| --- | --- | --- |
| DWI-T1w Dice distance | > 0.20 (registration failed) | > 0.10, or a dataset outlier |
| mean / max FD | - | > 0.5 mm / > 3 mm (threshold: report counts, the analysis decides) |
| dropout slices | - | > 5 before, any after correction |
| distortion correction | source present but not done; listed for SyN but the report says none | done without a source; SyN done (look at the frontal / temporal edges) |
| raw diffusion weighting (`raw_dw_b0_ratio`: median brain mean(b > 500) / mean(b0), ~0.3-0.6 at b = 1000) | > 0.90: no diffusion weighting, unusable (data failure, no rerun) | - |
| MRtrix | no ACT; SIFT2 weight count != streamline count | SIFT2 mu outlier |
| matrices | NaN between covered nodes, Inf, negative, asymmetric, atlas missing | atlas < 85 % inside the mask; > 50 nodes outside the field of view |
| dataset outliers (>= 8 sessions) | - | robust z > 3.5 in the bad direction AND beyond a floor (Dice distance > 0.07, neighbour corr < 0.90, MRtrix SC density < 0.70, DSI Studio SC density < 0.15) |

Review figure: the b0 reference with the T1w brain-mask outline in three planes (registration and field of view at
a glance). If one rule flags more than about 10 % of a dataset, look at its distribution before changing it. View
at most a few dozen figures per dataset: FAILs and numeric outliers first, a stratified sample of about 20 for motion.
Record every verdict with how it was reached (picture reviewed / ok by numbers). A researcher decides exclusions;
details in `references/qc_checklist.md`.

## 8. Diagnose and recover

| Symptom | Cause | Action |
| --- | --- | --- |
| Time limit, preemption, node failure, out of memory | infrastructure | rerun with more time (x2) / memory (x1.5); never exclude |
| `Input/output error` on many tasks within an hour | file-system incident | stop, tell the user; afterwards rerun those sessions with their work folder and unfinished FreeSurfer folder removed (a half-written cache can be resumed silently) |
| "No corresponding json file found" in `gather_inputs` | inherited-only sidecar | run-level sidecar in the view |
| eddy / acqp error about readout time | no readout time | fill from documented fields or leave the visit out |
| QSIRecon: "requires a T1w/ACPC-to-template transform" with all anatomy null | datatype folder name in the path | move or mount the folder at a neutral path |
| QSIRecon: "A valid FreeSurfer license file is required" | license not passed to QSIRecon | add `--fs-license-file` |
| One step (MRtrix) fails every retry, the others finish | step-specific | exclude only that step for the visit, keep and list the other results |
| Node-local copies of streamlines skipped after a requeue | half copy | empty the local folder at task start; copy through a temporary name + rename |

Retry each failure at most a few times and only when the cause is one a rerun fixes; read the log before calling a
failure a data problem. Remove work folders after a complete connectivity step (two copies of streamlines cost tens
of GB per scan), keeping one compressed tractogram the matrix step can read again. Every visit with DWI that is not
in the deliverable needs a listed reason (no T1w, pre-flight ERROR, excluded by a person, failed, step excluded).

## Optional: with the UnifiedNeuroPrep CLI

The UnifiedNeuroPrep repository automates every step above (pre-flight, QSIPrep per session with the rules of
section 3, per-scan reconstruction choice, five-tissue check and vessel fix, atlas registration of 13 bundled
atlases, MRtrix and DSI Studio matrices, QC collection, packaging):

```bash
./run.sh init project.toml --input <bids> --output <out> --fs-license <license.txt> --yes
./run.sh doctor project.toml           # images, license, paths
./run.sh plan project.toml             # pre-flight findings in <out>/dwi/preflight.tsv
./run.sh run project.toml --dry-run    # Slurm: job scripts and arrays, nothing submitted
./run.sh run project.toml
./run.sh status project.toml           # at most every few minutes
./run.sh triage project.toml           # failures grouped by known cause, with the fix
./run.sh qc project.toml               # <out>/qc_summary.json, <out>/dwi/qc/auto/
./run.sh package project.toml
```

`project.toml` settings for this route (list `smri` before `dwi` so MRtrix ACT reuses the sMRI FreeSurfer):

```toml
[dwi]
recon_spec = "auto"                    # per scan, as in section 5
atlas_dir = "bundled"                  # 13 atlases registered to each DWI session
connectomes = ["dsi_studio", "mrtrix"]
# output_resolution = 1.2
# fs_subjects_dir = "/path/to/freesurfer/subjects"
# unshelled_hmc_model = "tensor"
# syn_sdc_sessions = ["sub-01"]       # field-map-less SyN (--force-syn), sessions without a field map only
# fs_reuse_check = true                # identity + eTIV / Talairach check of an external FreeSurfer
```

Each session's reconstruction choice and reasons are in `<out>/dwi/qc/<sub>_<ses>_dwi_recon_plan.json`;
`./run.sh dwi-matrix project.toml --tractogram ... --atlas ... --participant ... --label ...` recomputes one MRtrix
matrix; `./run.sh review project.toml --modality dwi ...` records a researcher's decision.
