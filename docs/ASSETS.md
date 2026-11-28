# Template assets

The repository includes volumetric parcellations in `assets/Parcellation/`, Schaefer fsaverage annotations in `pipelines/fmri/08_smri_mni/fsaverage_annots/`, and EEG atlas caches in `pipelines/eeg/templates/eeg_atlases/`. Modality `templates/` folders link to the shared parcellations, so a checkout of this folder retains those small templates. Source and checksum notes accompany assets where available.

Large TemplateFlow assets, MNE fsaverage anatomy, container images and FreeSurfer licenses are not included in the Git repository. The portable local routes use the templates supplied by their configured upstream tool images; advanced legacy scripts may need additional templates and should be configured separately. Never substitute a study image for a missing standard template.
