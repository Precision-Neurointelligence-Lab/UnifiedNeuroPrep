# fromNLin6_* atlases

NLin6 atlases (the files used by the fMRI pipeline) converted to MNI152NLin2009cAsym, 2026-10-27.

- Transform: TemplateFlow `tpl-MNI152NLin2009cAsym_from-MNI152NLin6Asym_mode-image_xfm.h5` (sha256 `2e3869a07b96aec4`)
- Command: QSIRecon ConformAtlas (qform/sform check, LPS), then `antsApplyTransforms -n NearestNeighbor -t <transform>`
  onto the 2 mm MNI152NLin2009cAsym grid of `AAL116_2mm_space-MNI152NLin2009cAsym_res-2.nii.gz` (97 x 115 x 97, same as TemplateFlow res-02)
- Same grid and interpolation as the other `*_space-MNI152NLin2009cAsym_res-2` files in this folder
- Labels lost in the conversion: `fromNLin6_lost_labels.csv`
- Conversion provenance: transformed with QSIRecon ConformAtlas and `antsApplyTransforms` as described above.

| File | Source (NLin6) | Source sha256 | Labels kept |
|---|---|---|---|
| `fromNLin6_Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S1_MNI152NLin6Asym_2mm_space-MNI152NLin2009cAsym_res-2.nii.gz` | `assets/Parcellation/Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S1_MNI152NLin6Asym_2mm.nii.gz` | `c569d92097f389e6` | 116/116 |
| `fromNLin6_Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S2_MNI152NLin6Asym_2mm_space-MNI152NLin2009cAsym_res-2.nii.gz` | `assets/Parcellation/Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S2_MNI152NLin6Asym_2mm.nii.gz` | `2105ee857cd8af60` | 132/132 |
| `fromNLin6_Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S3_MNI152NLin6Asym_2mm_space-MNI152NLin2009cAsym_res-2.nii.gz` | `assets/Parcellation/Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S3_MNI152NLin6Asym_2mm.nii.gz` | `cab826dd22e51e4d` | 150/150 |
| `fromNLin6_Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S4_MNI152NLin6Asym_2mm_space-MNI152NLin2009cAsym_res-2.nii.gz` | `assets/Parcellation/Schaefer2018_100Parcels_7Networks_order_Tian_Subcortex_S4_MNI152NLin6Asym_2mm.nii.gz` | `9687d91238556c90` | 154/154 |
| `fromNLin6_Power264_4mmSpheres_space-MNI152NLin2009cAsym_res-2.nii.gz` | `assets/Parcellation/Power264_4mmSpheres.nii.gz` | `3f5d262c0f39fe68` | 264/264 |
