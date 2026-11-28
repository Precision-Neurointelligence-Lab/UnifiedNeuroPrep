# DWI method details: QSIPrep, QSIRecon, tracking, atlases, matrices

Versions: QSIPrep 1.1.1, QSIRecon 1.2.0 (MRtrix3 3.0.4 and DSI Studio inside), FreeSurfer 7.x for HSVS. Keep the
versions fixed within a study and record them with the outputs.

## QSIPrep

| Option | Value and reason |
| --- | --- |
| `--output-resolution` | 1.2 mm; pass the same value to QSIRecon |
| `--subject-anatomical-reference` | `sessionwise` (or one call per visit with `--session-id`): one anatomical space per visit; the default `first-lex` averages the T1w of all visits |
| `--hmc-model` | eddy for shelled schemes; `tensor` or `3dSHORE` (SHORELine) when the scheme has no shells (>= 80 % of b > 50 volumes on b-values rounded to 100 with >= 6 volumes each = shelled) |
| `--denoise-after-combining` | off by default; changes the dwidenoise window (cube-root rule) |
| `--fs-license-file` | required |
| `--nprocs`, `--omp-nthreads`, `--mem` | allocated CPUs, CPUs - 1, memory in MB |
| `--skip-bids-validation` | after your own pre-flight |
| `-w` | a short, writable work path, not reused across different input paths |

Readout time: QSIPrep 1.1.1 writes the eddy / TOPUP acqp lines from `TotalReadoutTime` (derived from
`EffectiveEchoSpacing` when present) and has no default. A run without either field fails in eddy.

Run-level sidecar: QSIPrep 1.1.1 reads the run's own JSON while gathering the eddy / TOPUP inputs; a run that only
inherits a dataset-level `dwi.json` stops ("No corresponding json file found").

Outputs a later step reads (the completion test): preprocessed DWI `.nii.gz` with its gradient files, the DWI brain
mask, the ACPC T1w and its brain mask, the T1w-to-template transform, and `desc-image_qc.tsv` / confounds for QC.

## QSIRecon

Common arguments: `<qsiprep_out> <recon_out> participant --participant-label <id> --session-id <ses>
--input-type qsiprep --recon-spec <spec> --output-resolution 1.2 --fs-license-file <license>
--fs-subjects-dir <freesurfer> --atlases <list> --nprocs <n> --omp-nthreads <n-1> -w <work>`.

- `--atlases`: none by default in 1.2.0; connectivity nodes need it. If you build matrices yourself from registered
  atlases, still pass a list for specs that keep a connectivity node (for example `4S156Parcels 4S256Parcels
  4S456Parcels AAL116 Gordon333Ext Brainnetome246Ext`), or use specs with the node removed.
- DSI Studio GQI: built-in spec `dsi_studio_gqi`. Its connectivity node can reject a `plot_reports` input when
  `--skip-odf-reports` is used; either keep ODF reports or patch that hand-over.
- MRtrix: built-in `mrtrix_singleshell_ss3t_ACT-hsvs` (single-shell) and `mrtrix_multishell_msmt_ACT-hsvs`
  (multi-shell). The `-fast` variants never build a five-tissue image; map them to HSVS. Removing the connectivity
  node from a copy of the spec (YAML) leaves tracking and SIFT2 unchanged.
- Five-tissue image: built once per session (`5ttgen hsvs <subject_dir> 5tt.mif`), checked with `mrinfo` for more
  than 100 voxels per axis. Repair only in a copy of the FreeSurfer subject: zero vessel labels 30 and 62 with fewer
  than 50 voxels, verify voxel by voxel that nothing else changed, rebuild, check again.
- Non-shelled schemes: the 1.2.0 shell classifier (silhouette score over KMeans clusters) fails when every volume is
  its own cluster; a read-only patched copy that returns "non-shelled" when clusters >= volumes (or < 2) lets the
  workflow build.

Tracking parameters (QSIRecon defaults, keep them unless the study decides otherwise):
- DSI Studio: 5,000,000 deterministic streamlines, angle 35 degrees, step 1 mm, length 30-250 mm.
- MRtrix: 10,000,000 iFOD2 streamlines, length 30-250 mm, power 0.33, `-backtrack`, `-crop_at_gmwmi`, `-act`, then
  `tcksift2` weights.

Completion: DSI Studio = FIB + tractogram; MRtrix = tractogram + SIFT2 weights + `tckgen ... -act` in the recorded
commands. A non-zero exit from a report node is acceptable when those outputs exist.

## Atlas registration

1. Atlases in MNI152NLin2009cAsym (QSIPrep's template). Convert MNI152NLin6Asym atlases with the template-to-template
   transform and nearest-neighbour labels; some published 2009c versions differ from the NLin6 originals by about
   1.5 mm, so check Dice against existing conversions (median 0.82-0.88 for AAL / Schaefer between unconverted and
   converted, about 0.71-0.73 for Gordon333 / Power264 - the shift you avoid).
2. Apply QSIPrep's template-to-ACPC transform to the DWI grid with MultiLabel (or nearest-neighbour) interpolation.
3. Check orientation, the fraction of the atlas inside the DWI brain mask (< 85 % = CHECK) and labels lost on the grid.
4. Keep the full label list; lost or uncovered labels become NaN nodes.

## MRtrix matrices (per atlas)

```bash
labelconvert / renumber labels to consecutive 1..N   # keep a table original label -> node index
tck2connectome tracks.tck atlas_dwi.nii.gz count.csv            -assignment_radial_search 2 -symmetric
tck2connectome tracks.tck atlas_dwi.nii.gz sift2.csv            -assignment_radial_search 2 -symmetric -tck_weights_in sift2.txt
tck2connectome tracks.tck atlas_dwi.nii.gz sift2_invnodevol.csv -assignment_radial_search 2 -symmetric -tck_weights_in sift2.txt -scale_invnodevol
tck2connectome tracks.tck atlas_dwi.nii.gz mean_length.csv      -assignment_radial_search 2 -symmetric -scale_length -stat_edge mean
```

The diagonal is kept (as QSIRecon's own measures). Nodes with < 10 % coverage in the DWI brain mask get NaN rows and
columns, distinct from measured zero edges.

## DSI Studio matrices (per atlas)

From the GQI FIB and tractogram: `count`, `ncount`, `mean_length`, `gfa`, each for streamline endpoints (`end`) and
passages (`pass`) = eight matrices. Store the atlas labels, the coverage-related missing nodes, and any thresholded
version with its rule (0.1 % of the native matrix maximum = DSI Studio default). Repair non-finite GFA voxels in a
local FIB copy (set to 0) and record the count.

## Validation of every matrix

Expected node count and order; NaN only as whole rows and columns of uncovered nodes; no Inf; nonnegative;
symmetric; streamline and SIFT2 weight counts equal; atlas present for every requested name. Readers using h5py on
MATLAB v7.3 files get transposed arrays: apply `.T` to every cell, never decide by shape.
