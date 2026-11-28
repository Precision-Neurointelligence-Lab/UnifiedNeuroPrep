# FLAIR / WMH method details

## LST-AI

- Call: `lst --t1 <T1w> --flair <FLAIR> --output <dir> --temp <dir> --threshold 0.5 --probability_map --device cpu
  --threads 1`. Threshold 0.5 on the probability map gives the binary mask.
- Outputs kept per visit: binary WMH mask and probability image in native FLAIR space, the total-volume table.
- Image size about 11 GB; CPU run 20-60 min per visit.
- Reproducibility: greedy affine (`-a`) uses random sample-point jitter (`-jitter`, default 0.5 voxel) without a seed
  option. A wrapper named `greedy` placed first on PATH that adds `-jitter 0` to affine calls makes repeated
  registrations identical. Thread counts were not the cause (single-thread runs also differed). Treat outputs made
  without the wrapper as carrying run-to-run noise (Dice 0.65-0.76 on a low-lesion case).
- Lesion count: LST-AI 1.1.0 `Num_Lesions` = `scipy.ndimage.label(mask > 0)` with the default structure (6-connected).

## Regional stage

| Step | What |
| --- | --- |
| FreeSurfer | `recon-all -all` on the visit's chosen T1w (5-7 h), or reuse a complete FreeSurfer of the same T1w. Bullseye needs `mri/aseg.mgz`, `mri/ribbon.mgz`, `label/?h.aparc.annot`, `surf/?h.white`, `surf/?h.pial` (check before running). |
| Registrations | FLAIR -> T1w rigid (6 dof, FLIRT); wmparc (FreeSurfer conformed space) -> T1w; T1w -> MNI152 FLIRT affine + FNIRT (`T1_2_MNI152_2mm.cnf`) with affine QC, and the inverse warp; T1w -> FLAIR as the inverse of FLAIR -> T1w. The WMH mask is copied to T1w only for QC. |
| Volumes | counted on LST-AI's own FLAIR mask (never resampled): total, periventricular (within 10 mm of the lateral ventricles), deep (the rest). |
| BIANCA sensitivity | FSL `make_bianca_mask` (exclusion mask from the FSL BIANCA data, dilated lateral ventricles): BIANCA-masked total / PV / deep are named sensitivity outcomes; the lesion volume the mask removes is reported. |
| Lobar | MNI structural atlas split left / right, ventricle gaps filled with the nearest lobe, mapped MNI -> T1w -> FLAIR in one resampling (nearest neighbour); unmasked plus BIANCA variants; all / PV / deep. |
| wmparc | FreeSurfer wmparc regions in native FLAIR space (juxtacortical WM). |
| JHU | JHU-ICBM labels (and tract maxprob thr25) mapped MNI -> T1w -> FLAIR. |
| Bullseye | FreeSurfer-based bullseye: four normalised Euclidean distance layers between lateral ventricles and cortex x nine zones (four lobes per hemisphere plus bilateral basal ganglia / thalamus); lobe seeds propagated through unsegmented WM within a hemisphere. Not the GIF / Laplace version of the original bullseye paper. |
| Stamps | inputs, thresholds (lesion 0.5, PV 10 mm), atlas and config checksums recorded; any change recomputes. |

Regional QC metrics per visit: FLAIR -> T1w and T1w -> MNI affine plausibility, folding (non-positive Jacobian)
voxels, brain Dice of the warped T1w against the template mask, share of extreme-Jacobian voxels, atlas coverage of
the lesions, BIANCA mask presence.

## Outputs to keep per visit

Native WMH mask and probability map, transforms, FLAIR-space atlases, per-visit tables (summary, PV / deep, lobar,
JHU, wmparc, bullseye, BIANCA variants), QC metrics JSON and figures (three-plane WMH overlay, registration
snapshots). Dataset tables: one row per visit per table, keyed by the visit label.

## Notes

- 2D FLAIR (slices > 2 mm) and low-resolution T1w (> 1.5 mm) are processed with a note, not left out.
- Validation of a deployment: rerun a few cases twice (repeatability) and compare totals against a reference run
  (within a few percent; registrations identical).
- Calibrate the CHECK thresholds against human registration ratings where available.
