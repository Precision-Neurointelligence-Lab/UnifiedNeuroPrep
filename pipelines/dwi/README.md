# Diffusion MRI and structural connectivity

The QSIPrep route also collects each session's native image-QC metrics, including motion, DWI/T1 overlap, dropout slices, neighboring-volume correlation and contrast-to-noise. A three-plane DWI reference with its brain-mask outline is saved under `<output>/dwi/qc/auto/`; measurements and review flags are indexed by `./run.sh qc` and included in the local package.

The DWI route runs QSIPrep on BIDS T1w, DWI and gradient sidecars. Set `[dwi].recon_spec` and the QSIRecon image to add reconstruction. Set `[dwi].atlas_dir` and `[dwi].connectomes` to calculate structural matrices in the same `run`:

```toml
[dwi]
recon_spec = "dsi_studio_gqi"
atlas_dir = "bundled"
connectomes = ["dsi_studio"]
```

Use `connectomes = ["mrtrix"]` with a matching MRtrix reconstruction spec, or select both with a custom spec that produces both sets of inputs. QSIRecon provides built-in GQI and MRtrix workflows; choose the MRtrix workflow appropriate to the diffusion sampling. `atlas_dir = "bundled"` starts from converted MNI152NLin2009cAsym intermediates corresponding to the 13 original MNI152NLin6Asym atlases used by sMRI and fMRI, then registers them to each DWI session with the QSIPrep transform and MultiLabel interpolation. The label list keeps regions lost during resampling as missing nodes, maintaining the original FC/SC order. A custom MNI2009c atlas folder with `atlas-MyAtlas_space-MNI152NLin2009cAsym_dseg.nii.gz` images works the same way. Alternatively provide DWI-grid images named `sub-01_ses-1_atlas-MyAtlas_dseg.nii.gz`, or `sub-01_atlas-MyAtlas_dseg.nii.gz` for data without sessions. The route checks each registered atlas against the matching QSIPrep brain mask and stops on missing or ambiguous inputs.

**MRtrix** uses the session's iFOD2 tractogram and SIFT2 weights. It renumbers atlas labels to consecutive regions and writes four CSV matrices per atlas: streamline count, SIFT2-weighted count, SIFT2-weighted inverse node volume count, and mean streamline length. Regions with less than 10% coverage in the DWI brain mask have missing rows and columns, distinct from measured zero edges. Each matrix has a run log and numerical QC.

**DSI Studio** uses the GQI FIB and tractogram. It computes eight native `.mat` matrices per atlas: `count`, `ncount`, `mean_length` and `gfa`, each for streamline endpoints and passages. It also writes one aggregate `.mat` with atlas labels, coverage-related missing regions and the two 0.1% thresholded count matrices. A local FIB copy has non-finite GFA voxels set to zero before matrix calculation; the change count is recorded. QC checks every measured matrix for expected nodes, finite nonnegative values and symmetry.

Results and their native inputs remain under `<output>/dwi/`; `./run.sh qc project.toml` indexes them, and `./run.sh package project.toml` includes them in a local DWI archive. Review QSIPrep alignment, distortion correction, atlas coverage and matrix QC before analysis. For a large study, use the numerical flags and coverage values to select outliers and a few representative images for review. See [lessons](../../docs/LESSONS.md) for common input and reconstruction problems.
