---
name: flair-wmh
description: White-matter hyperintensity (WMH) segmentation from BIDS T1w + FLAIR with LST-AI on CPU, made repeatable (greedy affine without random jitter), plus optional regional WMH measures with FreeSurfer and FSL - periventricular vs deep, lobar (MNI structural atlas), JHU white-matter labels, FreeSurfer wmparc and bullseye (lobes x four ventricle-to-cortex layers), and BIANCA-mask sensitivity outcomes. Covers input choice when a visit has several T1w or FLAIR images, 2D FLAIR and low-resolution T1w notes, native-grid volume and lesion-count rules, QC triggers (empty mask, WMH above 200 ml, registration Dice and Jacobian, study outliers, lesions outside the atlas), overlays for review and recovery from known failures. Use when asked to segment WMH or lesions, run LST-AI, compute regional WMH, check FLAIR inputs or review WMH QC. sMRI/fMRI are the mri-preprocessing skill; reviewing finished QC across modalities is qc-review.
---

# FLAIR white-matter hyperintensities

The workflow uses the public tools directly: LST-AI (default image `jqmcginnis/lst-ai:v1.2.0`, LST-AI 1.2.0, CPU),
and for the optional regional stage FreeSurfer (recon-all; validated with 7.3.2), FSL (FLIRT, FNIRT,
`make_bianca_mask`, atlases; validated with 6.0.6.2), Python with nibabel, numpy and scipy. Record the versions and
keep them fixed within a study. Order: inventory and input choice -> pre-flight -> pilot -> LST-AI -> (regional
stage) -> QC with overlays -> diagnose and recover. The last section shows the optional UnifiedNeuroPrep CLI.
Single-tool commands (LST, BIANCA, nnU-Net WMH models): the `wmh-segmentation` skill.

Reference files in this folder:
- `references/method.md`: LST-AI call, reproducibility, regional stage step by step (registrations, PV / deep,
  lobar, JHU, wmparc, bullseye, BIANCA), outputs.
- `references/qc_rules.md`: FAIL / CHECK triggers, review of overlays, left-out records.
- `references/lessons.md` (generated): lessons from many datasets. Open `references/lessons-index.md` first and read
  only the lines it lists for "FLAIR and white-matter lesions", "FSL" and "FreeSurfer"; the sections "EEG, FLAIR and
  review", "Inputs and study design" and "Scheduling, reruns and job scripts" hold the rows. Before recommending a
  rerun, a fix or an exclusion, name the lesson row you follow or write "no earlier case".
- `scripts/choose_flair_inputs.py` (stdlib): T1w / FLAIR choice per visit with review notes.
- `scripts/greedy` (POSIX sh): the repeatable-registration wrapper for LST-AI.
- `scripts/wmh_stats.py` (numpy, nibabel, scipy): native-grid WMH volume, lesion count with a stated connectivity,
  regional volumes and uncovered share.

## Before you start: ask only what cannot be detected

1. Input BIDS folder (read-only) and output folder (outside it).
2. Whether regional measures are wanted (then: a FreeSurfer license file, and an environment with FSL + FreeSurfer +
   Python; an existing complete FreeSurfer of the same T1w can be reused).
3. Container image paths only if images cannot be pulled.

## 1. Inventory and input choice

`python3 scripts/choose_flair_inputs.py <bids> --report choices.tsv`. One unit = one visit with T1w + FLAIR.
- Several candidates: smallest voxel volume, then larger field of view, then first name; never a 4D or unreadable
  image. Record the choice and list it for review instead of stopping. To force another image, keep only that image
  in a working copy of the BIDS folder.
- 2D FLAIR (slices > 2 mm) and T1w voxels > 1.5 mm: process with a review note (LST-AI was trained on 3D FLAIR;
  surfaces and bullseye layers are less reliable at low T1w resolution).
- FLAIR without T1w: SKIPPED by rule with a listed reason.

## 2. Pre-flight

Per chosen image: readable header, gzip integrity (`gzip -t`, in a job for large sets), 3D, plausible orientation and
voxel size against the sidecar (a header voxel far larger than the sidecar slice thickness stretches the head),
T1w intensities not mostly negative (missing intercept after conversion: fix the header in a copy). ERROR visits are
left out with the reason; errors of other modalities never block FLAIR.

## 3. LST-AI (segmentation)

LST-AI's first step, greedy's rigid registration (`-a`), jitters its sample points at random (default 0.5 voxel, no
seed): repeated runs of the same images gave masks with Dice 0.65-0.76 (one case +48 % volume). Put `scripts/greedy`
first on the container's PATH so affine calls get `-jitter 0`; run greedy with one thread and limit torch / numpy /
ITK threads to the allocated CPUs. Results made without the wrapper carry run-to-run noise of that size. Another
LST-AI version needs the same check (greedy at `/usr/local/bin/greedy`, called by name).

```bash
apptainer exec --cleanenv -B <bids>:/data:ro -B <out>:/out -B <tmp>:/tmp_lst \
  -B <skill>/scripts:/opt/greedy-wrapper:ro --env PATH=/opt/greedy-wrapper:/usr/local/bin:/usr/bin:/bin \
  --env OMP_NUM_THREADS=4 --env MKL_NUM_THREADS=4 --env ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS=4 \
  lst-ai-1.2.0.sif lst --t1 /data/sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz \
  --flair /data/sub-01/ses-1/anat/sub-01_ses-1_FLAIR.nii.gz --output /out/sub-01_ses-1 --temp /tmp_lst \
  --threshold 0.5 --probability_map --device cpu --threads 1
```

Keep per visit: native-FLAIR binary WMH mask, probability image, total volume table, a three-plane overlay. Then
`python3 scripts/wmh_stats.py --mask <mask> --flair <flair> --connectivity 6 [--atlas NAME=<atlas on FLAIR grid>]`.
Volumes are counted on LST-AI's own FLAIR mask, never resampled. Lesion counts depend on connectivity (LST-AI 1.1.0
`Num_Lesions` = 6-connectivity); use one rule before pooling counts from different tools.

## 4. Regional stage (optional; details in `references/method.md`)

FreeSurfer recon-all of the visit's T1w (5-7 h; can run in parallel with LST-AI), then: FLAIR -> T1w rigid (6 dof),
T1w -> MNI FLIRT + FNIRT (with affine QC) and inverses, masks and atlases brought to native FLAIR in one resampling.
Measures, all in native FLAIR space: total, periventricular (within 10 mm of the ventricles) and deep WMH; lobar WMH
(MNI structural atlas split left / right, ventricle gaps filled with the nearest lobe); JHU white-matter labels;
FreeSurfer wmparc (juxtacortical WM); bullseye (4 lobes per hemisphere + basal ganglia / thalamus x 4 normalised
ventricle-to-cortex layers). BIANCA-masked variants (`make_bianca_mask`) are explicitly named sensitivity outcomes
with the excluded lesion volume quantified; the primary outcomes are unmasked. Budget substantially more time and
storage than segmentation alone.

"Finished" requires the outputs AND current method stamps, with statistics and QC not older than the segmentation:
a visit being recomputed must not count as done with the previous run's tables.

## 5. QC (summary; rules in `references/qc_rules.md`)

FAIL: missing or unreadable image, implausible FLAIR -> T1w or T1w -> MNI affine, folding warp voxels, missing or
unreadable BIANCA mask. CHECK: empty WMH mask, WMH > 200 ml, T1w -> MNI brain Dice < 0.80, > 1 % extreme-Jacobian
voxels, study outliers (|robust z| > 3.5 with >= 10 visits) of Dice and extreme-Jacobian share, total WMH |z| > 3,
> 5 % of the WMH outside the MNI lobar atlas. The share of WMH removed by the BIANCA mask is information, not QC (it
depends on lesion location; a 10 % rule flagged every validation case); a study reporting BIANCA-masked outcomes
chooses its own threshold from its data. Review the overlay of every FAIL and segmentation CHECK (missed lesions,
leakage into cortex, artefacts, registration); a few dozen figures at most, outliers first. None of these is an
exclusion rule: a researcher decides.

## 6. Diagnose and recover

| Symptom | Cause | Action |
| --- | --- | --- |
| Different WMH masks on every run of the same images | greedy affine jitter | `scripts/greedy` first on PATH; rerun affected visits |
| Lesion counts disagree with another tool | different connectivity | recompute with one connectivity |
| Region volumes sum to less than the total | atlas coverage | report the uncovered volume separately |
| Mask and FLAIR differ in shape / affine | wrong grid | stop; never compute volume or overlays across grids |
| Old tables next to a recomputed image | stale outputs | stamps / fingerprints decide "finished"; recompute statistics and QC |
| recon-all fails Talairach (`mpr2mni305 failed`) | missing intensity intercept or wrong header voxel size | header-fixed copy of the T1w, rerun without reused FreeSurfer |
| Time limit, preemption, node failure, out of memory | infrastructure | rerun (twice the time, 1.5 x memory), at most a few times |

An interrupted recon-all cannot continue: restart it with a longer limit. Every visit with FLAIR that is not in the
deliverable gets a listed reason (no T1w, excluded by a person, pre-flight error, failed or not finished).

## Optional: with the UnifiedNeuroPrep CLI

The UnifiedNeuroPrep repository runs LST-AI with the repeatable greedy wrapper, the input choice and notes above,
WMH QC metrics and overlays, and optionally the regional stage in a user-supplied FSL + FreeSurfer image:

```bash
./run.sh init project.toml --input <bids> --output <out> [--fs-license <license.txt>] --yes
./run.sh plan project.toml        # input choice and resolution notes per visit
./run.sh run project.toml
./run.sh qc project.toml          # <out>/qc_summary.json, wmh_overlay.svg per visit
./run.sh package project.toml
```

```toml
[images]
lstai = "jqmcginnis/lst-ai:v1.2.0"
# flair_regional = "<image tag or .sif with FSL, FreeSurfer, Python, nibabel, scipy, numpy, Pillow>"

[flair]
# atlas_dir = "/path/to/native_FLAIR_atlases"   # sub-01_ses-1_atlas-Lobes_space-FLAIR_dseg.nii.gz
# regional = true                               # PV / deep, JHU, lobar, bullseye; needs [tools].fs_license
# bianca_check_percent = 10                     # optional study choice; default: not QC
```

A completed sMRI route lets FLAIR reuse that visit's FreeSurfer. The run record `<out>/flair/qc/<visit>_flair.json`
keeps the input choice; `./run.sh review project.toml --modality flair ...` records a researcher's decision.
