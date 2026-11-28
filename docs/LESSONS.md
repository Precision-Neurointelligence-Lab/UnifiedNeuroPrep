# Lessons from multimodal preprocessing

These are reusable checks for a new study. They describe failure patterns and review decisions without identifying any source dataset. A check listed here is guidance unless the route documentation explicitly says the local launcher performs it automatically.

## Inputs and study design

| What can go wrong | What to check or do |
| --- | --- |
| A file is named T1w, BOLD or DWI but contains a derived map, phantom, localizer or another acquisition. | Inspect headers, dimensions, representative images and BIDS sidecars before including it. |
| NIfTI qform and sform are absent or disagree. | Resolve orientation against acquisition records or a same-person image with trusted orientation; do not accept a successful run as proof that left and right are correct. |
| A compressed image is present but truncated. | Test compressed integrity before a costly run and check expected dimensions and volumes. |
| Dataset-level and run-level JSON sidecars disagree, or a JSON file is invalid. | Validate JSON and confirm BIDS inheritance for each run. Make repairs in a working BIDS copy, preserving the source. |
| A field map names a missing or different-session target. | Check `IntendedFor` against actual BIDS images and compare the correction reported by the processing tool with the intended source. |
| Inputs or metadata change after a run starts. | Freeze the input view for each run; changed inputs require a new attempt and refreshed QC. |
| A session has several structural scans or visits. | Decide whether anatomy is session-specific or shared, and record that choice. Check that each modality uses the intended visit. |
| Sex, diagnosis or age is missing from the inventory. | Check the participant and session join keys, column names, units and coded missing values; never infer a phenotype from image names. |
| A combined summary loses previously processed sessions after a partial rerun. | Build from a stable manifest and compare row keys and counts before replacing a prior table or package. |
| A conversion puts a scan in the wrong subject or visit folder. | Compare acquisition metadata and scan lists before processing; image similarity can support identity review but should not assign identity alone. |
| A folder says one session while its filenames say another. | Stop on conflicting BIDS entities and repair names in a copy before running either visit. |
| A later visit is a byte-identical copy of an earlier image. | Detect duplicate content and record whether both visits really contain independent acquisitions. |
| A hard-linked or symlinked BIDS view is edited in place. | Write a replacement file and rename it into the working view; in-place edits can alter the raw source. |
| A sidecar records acquisition time but no date. | Use an authorized visit table or acquisition record for chronology; do not infer dates from folder names. |
| Slice timing values exceed the repetition time or appear to be milliseconds. | Check units and source metadata; correct verified units in the working copy, or omit unreliable timing with a recorded limitation. |
| Longitudinal age repeats baseline age at every visit. | Reconcile age against visit dates or intervals, then verify that within-person age differences match elapsed time. |
| Phenotype rows are duplicated, malformed, or use different ID padding. | Normalize join keys carefully, flag conflicting duplicates, detect delimiter and encoding, and inspect missingness before publishing an index. |
| A valid looking phenotype value is a coded privacy category or age bin. | Preserve it as a category or lower bound rather than converting it to a precise age. |

## sMRI and FreeSurfer

| What can go wrong | What to check or do |
| --- | --- |
| `recon-all.done` exists after a failed reconstruction. | Check the log for successful completion, error records, segmentation images and expected regional statistics. |
| A restart leaves empty surface files, partial statistics or stale locks. | Treat such outputs as incomplete; review the failed attempt before resuming or cleaning only its work area. |
| fMRIPrep's FreeSurfer `mris_expand` reports a buffer overflow and the `midthickness` node fails. | This is a confirmed path-length failure in FreeSurfer 7.3.2: with the same surfaces, a 210-character output path succeeded and a 220-character path crashed. The plan automatically selects a short system temporary work directory when the default path is too long and there is enough free space; it blocks when no safe path is available. For persistent native work across machines or jobs, set `[execution].work_dir` to a short, writable path outside the BIDS input tree. Verify surfaces, statistics, report and QC afterward. The same anatomical node can run in the fMRI route. |
| Topology repair runs for an unusually long time. | Inspect the T1w image and reconstruction log. Contrast, lesions or anatomy may explain the failure; a timeout alone does not justify exclusion. |
| A low-contrast or noisy T1w produces plausible-looking tables. | Inspect white-matter boundaries and surface overlays, and flag unreliable regional measures. |
| An anatomy-only visit is skipped because no BOLD run exists. | Check sMRI completion independently of fMRI. |
| Native, affine and nonlinear structural images are mixed in a package. | Keep space and transform names explicit; verify that each image and numerical table belongs to the same subject and processing attempt. |
| An MP2RAGE UNI image is treated like ordinary T1w anatomy. | Inspect background and brain mask; select a validated inversion image or masking method before FreeSurfer. |
| A large lesion, implant, or ventricle confuses FreeSurfer. | Review anatomy and aseg; repeated identical failures call for a documented structural limitation, while other modalities may still be usable. |
| A FreeSurfer `.mgz` file was interrupted mid-write. | Verify compressed integrity and expected statistics before a resume trusts the partial file. |
| A report is present but regional stats or segmentation is absent. | Require each intended sMRI product separately and record missing measurements rather than treating the HTML report as completion. |
| A T1w sequence was intentionally excluded, but QC compares the report against every raw T1w. | Compare the reported T1w count with the images actually selected for preprocessing. Record the selection rule alongside the QC result; otherwise a valid selection looks like a missing image. |
| An affine and nonlinear MNI image have similar names. | Check the transform chain and reference grid explicitly before comparing or packaging them. |
| A preprocessed T1w becomes very dark after intensity correction while FreeSurfer and other outputs still look plausible. | Compare raw and preprocessed image intensity and GM/WM contrast; review the anatomical report before using that T1w derivative. |
| A cortical atlas annotation maps to too few parcels on one hemisphere. | Count the mapped surface statistics for each hemisphere and atlas; keep the incomplete atlas out of regional analyses until the surface mapping is repaired. |

## Resting fMRI and functional connectivity

| What can go wrong | What to check or do |
| --- | --- |
| BOLD mask Dice is low across most runs, even though the BOLD reference aligns with the T1w. | Check how much of the anatomical brain mask the BOLD mask covers and whether the BOLD mask is simply too large. The automatic QC records Dice, anatomical coverage and mask size ratio separately. An oversized mask with high anatomical coverage is reported as such, rather than called a registration failure solely from Dice. Review signal outside the brain and the native figures before using mask-dependent measures. |
| A short run from an unselected task blocks a valid resting-state run in the same session. | Apply run-level preflight blocking only to runs selected for the current processing route. Keep issues in other task runs visible as advisory information. |
| NIfTI header TR disagrees with BIDS or fMRIPrep JSON. | Resolve the correct repetition time before filtering; downstream FC should use the verified value. |
| A BOLD run has too few usable time points after trimming and confound regression. | Check volume count, nonsteady-state volumes, regression rank and finite regional signals before FC. |
| Multiple output spaces are present. | Pair an atlas with BOLD in the intended space and resolution; do not silently resample a wrong-space image. |
| One ROI falls outside brain coverage or has no valid signal. | Mark its whole FC row and column missing and report the affected region, rather than interpreting zero as no connection. |
| A field map was applied in the wrong place or no correction was applied. | Review BOLD to anatomy alignment, the field-map reference and native report; a low motion value does not rule this out. |
| A single bad run makes a whole session fail. | Keep the completed anatomy and unaffected runs, record the failed run, and retry it separately after identifying the cause. |
| A processing tool exits successfully while a nested node crashed or a derivative is absent. | Check crash files and every required output, not only the exit code. |
| Mean motion alone looks acceptable but individual frames are badly displaced. | Review both mean and maximum displacement, the time series and the image; choose thresholds for the study and analysis. |
| A reverse phase encoding reference is mislabeled as a short resting BOLD run. | Check acquisition purpose and metadata; use it as a field map only after verifying its relationship to the actual BOLD run. |
| A BOLD image and its field map have slightly inconsistent affines. | Inspect orientation and obliquity before changing the working copy; an interpolation or registration failure may come from header geometry. |
| Several field maps target one run and the wrong one is selected. | Check the tool report and image alignment; choose the verified acquisition for a new attempt and preserve the decision. |
| A field map reference mask is empty or shifted. | Review field map to BOLD registration and correction direction, not just framewise displacement. |
| A confounds table comes from another fMRIPrep generation. | Inspect column definitions and provenance before pooling regressors from different versions. |
| A run has valid ROI CSV files but is absent from an aggregate table. | Compare per-run products with the summary manifest and rebuild the summary after a partial attempt. |
| A retried BOLD run reaches FC but its confounds or transforms are missing from the package. | Compare delivered members against every retained run, then package from the current derivative view. |
| Boundary-based BOLD-to-anatomy registration falls back or a CompCor mask is misplaced. | Review the native registration and component-mask figures; motion and FC matrix checks alone cannot confirm these steps. |

## DWI and structural connectivity

| What can go wrong | What to check or do |
| --- | --- |
| `.bval` or `.bvec` is missing, malformed or mismatched to image volumes. | Check counts, three vector rows, b0 volumes and plausible b-vector lengths before QSIPrep. |
| Phase encoding, readout time or distortion-correction targets are absent. | Check per-run metadata and the actual correction reported by QSIPrep. |
| Derived FA or trace maps are treated as raw diffusion series. | Exclude derived maps from the processing input while retaining them as source records where needed. |
| A split acquisition has no b0 in each part. | Review whether parts belong to one acquisition before treating each part as an independent run. |
| A nominally multi-shell series has a different b-value for nearly every direction. | Inspect the gradient distribution and choose a reconstruction model with a researcher; do not round b-values to manufacture shells. |
| A template atlas is used as though it were on the DWI grid. | Register with the matching transforms and nearest-neighbor labels, then check orientation, coverage and lost regions. |
| An atlas region is outside the DWI field of view. | Record missing coverage separately from a measured zero connection; inspect the mask and affected labels. |
| Tractogram and SIFT2 weights come from different attempts. | Check streamline and weight counts, matching session, and provenance before computing MRtrix matrices. |
| DSI Studio GFA matrices contain non-finite edges despite valid tracking. | Inspect the FIB GFA map for non-finite voxels and validate every output matrix after a local-copy repair. |
| A structural matrix is incomplete or malformed. | Require the expected atlas and metric files; check shape, finite values, nonnegative weights, symmetry and node ordering. |
| A DWI series contains gradients with implausible norms or axes. | Review gradient directions against image orientation and acquisition records before QSIPrep. |
| A DWI field map refers to a missing run after a BIDS view is rebuilt. | Recheck every `IntendedFor` link in the final working view; silent loss of distortion correction can follow a broken link. |
| A QSIRecon route completes but the tractogram, weights or FIB is missing. | Verify the specific reconstruction outputs required by the selected matrix route before calling it complete. |
| Template conversion drops a tiny atlas region. | Keep the source atlas label list; represent the lost region as missing in the structural matrix so node order stays comparable to FC. |
| A matrix has zeros where an atlas node lies outside DWI coverage. | Use a separate missing value for that row and column and keep a coverage record. |
| A processor accepts inherited BIDS DWI metadata in one version but requires a run-level JSON in another. | Check the installed QSIPrep version and its input report; if needed, materialize the inherited metadata into a run sidecar in a working BIDS copy. |

## EEG, FLAIR and review

| What can go wrong | What to check or do |
| --- | --- |
| EEG channel types or eye-state labels differ from the example configuration. | Review the BIDS channels and events files, map labels explicitly, and inspect flagged channels and spectra. |
| EEG conditions change between an original run and a rerun. | Keep the resolved condition settings with the derivatives and rebuild the affected local package so its index and files agree. |
| A study has EEG sessions or an empty EEG result table. | Use the session identifier when present and retain the `session_id` column even when a table has no rows. |
| An EEG recording is marked processed but artifact or source analysis was not run. | Read the route manifest and distinguish sensor-level output from the specialized downstream route. |
| FLAIR and T1w are mismatched or a lesion mask misses anatomy. | Inspect alignment and lesion overlays, plus regional measures when generated. |
| WMH output changes between identical runs because an upstream registration is stochastic. | Record software and settings, compare repeated runs when reproducibility matters, and review material mask differences. |
| An old table or QC record remains beside a newly processed image. | Use input and method fingerprints or timestamps to detect stale products before packaging. |
| A transient I/O, memory or time failure is mistaken for a data failure. | Read logs, preserve reusable derivatives, and retry only after the cause is understood. |
| Automated flags are treated as a final quality verdict. | Review native reports and images, record keep, rerun or exclude with a reason, and retain the evidence. |
| One QC rule flags most sessions across any modality. | Summarize flag counts and the underlying numerical distribution first. Check a small set of outliers and representative native figures; correct and rerun the rule if it reflects a systematic measurement issue. Keep image-reviewed and number-reviewed conclusions distinguishable. |
| An EEG montage is inferred only from channel names. | Check electrode positions and coordinate system before source reconstruction; sensor-level features can remain available without a verified montage. |
| Eye-state event intervals overlap or end beyond the recording. | Validate onset and duration and stop before concatenating mislabeled conditions. |
| An ICA component is removed without evidence or a stable policy. | Retain component labels, topographies and before/after spectra for review. |
| An EEG recording has less usable time than expected after cleaning. | Report retained duration by condition and avoid comparing features from unequal or too-short segments without review. |
| A lesion mask is on a different FLAIR grid. | Require the same shape and affine before calculating lesion volume or overlaying images. |
| WMH region volumes sum to less than the total lesion volume. | Check atlas coverage and report the uncovered lesion amount separately. |
| A QC decision is made from a numeric threshold alone. | Inspect the image and native report, keep the rule and measurement in the record, and allow a documented reviewer decision. |
| Source EEG features are interpreted as precise individual anatomy. | Record whether the head model and electrode coordinates are measured or template based; template source localization has limited spatial precision and should not be treated as subject-specific anatomy. |
| A refreshed local archive silently loses a previously retained run or QC file. | Compare member names and the product inventory with the prior archive before replacing it; investigate any lost member. |

Run `./run.sh qc project.toml` to build the local evidence index. The index summarizes the checks currently implemented in the code; it does not replace the visual and study-specific checks above.
