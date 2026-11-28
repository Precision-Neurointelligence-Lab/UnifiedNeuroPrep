# EEG method details

## Inputs and conventions (resolved once per run, in this order)

| What | From |
| --- | --- |
| files, sessions | `sub-*/[ses-*/]eeg/*_eeg.<ext>` of the chosen tasks; one recording unit per subject or subject + session; a condition takes its intervals from every file of the unit that has them (for example `task-eyesopen` + `task-eyesclosed`) |
| conditions | explicit setting; else (1) task names with eyes open / closed (whole file = one condition), (2) events.tsv values with eyes open / closed (durations all >= 4 s = blocks; otherwise cues: a block ends at the next eye-state cue or the file end), (3) else one continuous condition (pre-flight warning when events.tsv has markers) |
| event column | explicit setting (for example `trial_type`), else `value`; labels matched exactly first, then values worded as eyes open / eyes closed |
| channel types | `channels.tsv` (BIDS types; only EEG channels are processed), else the file header |
| line frequency | explicit setting, else `PowerLineFrequency` of `*_eeg.json` (BIDS inheritance), else pre-flight ERROR |
| reference | explicit setting, else `EEGReference`: one channel name not in the data = added back after the bad-channel search; in the data and stored flat = dropped and added back; in the data with signal, or not one channel name (average, mastoids) = nothing added |
| montage | explicit setting, else the first MNE template containing every EEG channel (standard_1005, GSN-HydroCel-129 / 128 / 257 / 256 / 65 / 64 / 32, EGI_256, BioSemi, EasyCap, ...), labels normalised to the template spelling; for a template forward model, template positions are used even when digitized positions exist |
| block edges | 2 s cut at both edges; blocks shorter than 2 s after the cut dropped |
| minimum duration | 60 s usable per condition; a short condition is skipped while the other is processed |

Settings that differ from results already in the output folder stop the run. Recordings with another channel set
than the first get their own template forward model.

## Steps per condition

1. Condition blocks (times kept in a table with the outputs).
2. Resample to 250 Hz; notch at the line frequency (0 = none); band-pass 1-50 Hz.
3. PyPREP noisy channels (RANSAC); robust log-SD fallback; reject the condition when > 30 % of channels are bad;
   interpolate; restore the online reference; average reference.
4. ICA: number of components reaching 99.9 % variance; extended Infomax (then Picard, then FastICA); seed fixed;
   ICLabel; remove when brain < 0.30 and an artifact class is top or >= 0.30; reject the condition when > 90 % are
   removed. Run ICA when at least 4 channels and 1 minute are available.
5. Channel band power: theta 4-7, alpha 8-12, beta 13-30, gamma 31-50 Hz band-mean PSD; relative = band / 4-50 Hz mean.
6. Optional source model: fsaverage ico5, 3-layer BEM, template electrodes, MNE inverse (OAS noise covariance per
   condition with rank from the data, loose 0.2, depth 0.8, SNR 3), 2 s epochs, Schaefer 100 / 7 networks ROI time
   series (`mean_flip`).
7. Source ROI band power and relative power (4-50 Hz) and connectivity per band: imaginary coherence, wPLI,
   orthogonalized power-envelope correlation (undefined envelope edges stay NaN).
8. Report with figures (blocks, EEG before / after ICA, ICA topographies, PSD, power maps, source FC) and the summary
   JSON.

Measured cost on one CPU: about 100 s per condition, about 4 GB peak per subject with the source model.

## Outputs per condition

| File | Content |
| --- | --- |
| `preprocessed_eeg_raw.fif` | cleaned EEG, average reference |
| ICA file | decomposition with excluded components marked |
| `artifact_qc.json` | bad channels, removed components with labels and probabilities |
| `channel_power_features.csv` | per channel: band power and relative power |
| summary JSON | blocks, usable seconds, line frequency, reference, montage, every decision and warning, status |
| figures | before / after signal, spectra, component plots |
| source (optional) | epochs, noise covariance + inverse, ROI time series (`epochs x ROIs x samples`, with `sfreq` and ROI names), ROI power CSV, connectivity per band and measure (`ROIs x ROIs`) |

Statuses: success, skipped (below the minimum duration, a rule), rejected (a gate), failed (an error). Skipped and
rejected are data outcomes; they are finished and never rerun automatically.

## More atlases on the template source space (optional)

Further cortical atlases can be added later from the saved epochs and inverse operator without preprocessing again:
ROI signals = R x per epoch, where R is the `mean_flip` average of the inverse kernel rows of each parcel. Schaefer
200 / 300 / 400 (fsaverage annotations) keep all parcels; volume atlases mapped to the surface lose subcortical,
cerebellar and very small parcels (fewer than 3 source vertices). Template-head EEG resolves a few centimetres:
Schaefer 100 / 200 are recommended for analysis. EEG has no subcortical sources.

## Reproducibility notes

- Same code, same CPU class: identical results. Different CPU vendor or OS: cleaned EEG differs by about 1e-8, source
  connectivity up to 3e-4 relative; recordings with many interpolated channels amplify it (nearly singular noise
  covariance).
- Infomax with few samples per component (well below 30 x n^2) can converge to another solution: compare decisions.
- Never resume source analysis from a float32 checkpoint (noise covariance rank error); restart the condition.
- `Raw.compute_psd()` defaults to Welch with `n_fft = min(n_samples, 2048)`; `Epochs.compute_psd()` to multitaper;
  bad channels stay in unless `exclude="bads"`.
- `set_eeg_reference("average")` excludes bads from the mean and does not re-reference them.
- Template source localization is not subject anatomy: record whether head model and electrode positions are measured
  or template based.
