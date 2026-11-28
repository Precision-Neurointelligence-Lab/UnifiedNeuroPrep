---
name: eeg-preprocessing
description: Resting-state EEG preprocessing of any BIDS EEG dataset with MNE-Python, PyPREP and ICLabel - pre-flight of headers, sidecars and events (line frequency, online reference, montage, truncated files, eye-state conditions), eyes-open / eyes-closed condition blocks with a per-condition minimum duration, resampling, notch and band-pass, noisy-channel detection and interpolation, average reference, ICA with ICLabel component removal, channel band power, optional template (fsaverage) source ROI time series, power and connectivity, condition-level QC and recovery from known failures. Use when asked to preprocess or clean EEG, run ICA / ICLabel, compute EEG band power or source connectivity, check a BIDS EEG dataset, or diagnose a failed or rejected EEG recording. MRI modalities are the mri-preprocessing, dwi-preprocessing and flair-wmh skills; reviewing finished QC is qc-review.
---

# Resting-state EEG preprocessing

The workflow uses the public tools directly: MNE-Python (with mne-bids conventions), PyPREP for noisy channels,
mne-icalabel for component labels, mne-connectivity for source connectivity. A reference environment pins
`mne==1.13.2`, `mne-icalabel==0.10.0`, `pyprep==0.10.0`, `mne-connectivity==0.9.0` (Python 3.11); keep the versions
fixed within a study. The order is: inventory -> pre-flight -> resolve settings once -> pilot -> run per condition
-> QC -> diagnose and recover. The last section shows how the optional UnifiedNeuroPrep CLI automates it. Single-tool commands (MNE, EEGLAB, FieldTrip): the `mne-eeg-tool` skill.

Reference files in this folder:
- `references/method.md`: every processing step with its parameters, conditions from events, montage and reference
  rules, outputs, source model, reproducibility.
- `references/qc_rules.md`: QC status rules, left-out categories, what to review.
- `references/lessons.md` (generated): lessons collected while processing many datasets. Open
  `references/lessons-index.md` first and read only the lines it lists for "EEG and MNE"; the sections "EEG, FLAIR and
  review", "Inputs and study design" and "Scheduling, reruns and job scripts" hold the rows. Before recommending a
  rerun, a fix or an exclusion, name the lesson row you follow or write "no earlier case".
- `scripts/check_eeg_bids.py`: the pre-flight (standard library only; usage in its header), with its helper
  `scripts/duplicate_runs.py`: the same recording stored twice over runs, sessions and subjects, compared by the
  bytes of the data file (BrainVision `.eeg`, EEGLAB `.fdt` or `.set`, MFF `signal1.bin`, else the file). A copy of
  an earlier recording of the same person is left out (not processed, absent from the feature tables); the same
  recording under two subjects stops until a person writes the decisions table (`--dup-decisions`).

## Before you start: ask only what cannot be detected

1. Input BIDS folder (read-only) and output folder (outside it).
2. Only if the files do not say it: the line frequency, the eye-state event labels, the cap / montage.
Detect the rest: formats, sessions, tasks, channel types (`channels.tsv`), sampling rates, `PowerLineFrequency`,
`EEGReference`, event values.

## 1. Inventory

Recordings are `sub-*/[ses-*/]eeg/*_eeg.<ext>` (EDF, BDF, BrainVision, EEGLAB, FIF, CNT, GDF, MFF); one data file per
stem (prefer `.vhdr`, `.set`, `.edf`, `.bdf`, `.fif`, `.cnt`, `.gdf`, `.mff` in that order). One recording unit =
subject, or subject + session. Decide which tasks are resting state; EEG of other tasks is left out with a listed
reason.

## 2. Pre-flight

`python3 scripts/check_eeg_bids.py <bids> --report preflight.tsv [--line-freq 50] [--event-column trial_type]
[--open-labels ...] [--closed-labels ...]`. Leave ERROR recordings out with their reason; stop when more than about
20 % have an ERROR (likely one wrong setting for the whole dataset).

| Finding | Do |
| --- | --- |
| No `PowerLineFrequency` (with inheritance) | The notch would be skipped silently: set it explicitly (`0` = no notch) or stop. |
| Truncated EDF / BDF, BrainVision header naming missing files | ERROR: ask for the file again. |
| Eye-state blocks overlap or end after the recording (more than 0.5 s; onsets are often rounded) | The labels cannot be trusted: stop that recording for a person, never cut or concatenate automatically. |
| Markers exist but none match the eye-state labels | Process as one continuous condition only after a person confirms, otherwise eye states merge. |
| One condition below 60 s usable | Skip only that condition (record the measured seconds); process the other. |
| Every condition below 60 s | Skip the recording by rule (not a failure). |
| Sampling rate or channel count differs from most recordings | Review; a different channel set needs its own forward model. |

## 3. Resolve the settings once per run

Write the resolved conventions (tasks, conditions and labels, event column, line frequency, reference, montage,
thresholds) into one settings file before any recording runs, keep it with the outputs, and stop when a later run's
settings differ from the results already in the folder (use a new output folder). New dataset conventions become a
setting, never code written for one dataset. Record per recording which montage, reference, line frequency and files
were used.

## 4. Processing per condition (details in `references/method.md`)

1. **Conditions.** Task names that say eyes open / eyes closed: each whole file is one condition. Otherwise
   events.tsv rows matching the labels: if all durations are >= 4 s they are blocks, else cues whose block ends at the
   next eye-state cue or the recording end. Without eye-state information: one `continuous` condition. Cut 2 s at
   both edges of every block, drop blocks shorter than 2 s, then apply the 60 s minimum per condition.
2. **Channels.** Types from `channels.tsv` (inherited sidecars apply), EEG channels only; keep BAD and boundary
   annotations.
3. **Filtering.** Resample to 250 Hz; notch at the line frequency; band-pass 1-50 Hz.
4. **Montage.** An explicit setting, else the first MNE template that holds every EEG channel (`standard_1005`, EGI
   GSN-HydroCel, BioSemi, EasyCap, ...) after normalising labels (`EEG Fp1-REF` -> `Fp1`, case); else embedded or
   `electrodes.tsv` positions; else none (sensor features only, QC flag).
5. **Bad channels.** PyPREP `NoisyChannels` with RANSAC; robust log-SD fallback if PyPREP fails (QC flag). More than
   30 % bad channels rejects the condition. Interpolate bad channels.
6. **Reference.** Restore the online reference after the bad-channel search: a channel named in `EEGReference` that
   is not recorded is added back as a zero channel; one stored flat is dropped and added back; nothing for average or
   mastoid references. Then average reference. MNE `set_eeg_reference('average')` leaves channels in `info['bads']`
   on the old reference: interpolate first.
7. **ICA.** Components reaching 99.9 % variance, extended Infomax (fallback Picard, then FastICA), fixed seed (for
   example 97); ICLabel; remove a component when brain < 0.30 and an artifact class is the top label or >= 0.30. More
   than 90 % removed rejects the condition. Run ICA only with at least 4 channels and 1 minute of data. Limit
   onnxruntime (ICLabel) threads explicitly; it ignores `OMP_NUM_THREADS`.
8. **Channel power.** Welch PSD with explicit method and `n_fft` (MNE defaults differ between `Raw` and `Epochs`);
   theta 4-7, alpha 8-12, beta 13-30, gamma 31-50 Hz band means and relative power = band / 4-50 Hz mean.
9. **Optional source model** (template head, not subject anatomy): fsaverage ico5, 3-layer BEM, template electrode
   positions, OAS noise covariance (rank estimated from the data), MNE inverse (loose 0.2, depth 0.8, SNR 3), 2 s
   epochs, Schaefer 100 / 7-network ROI time series (`mean_flip`), ROI band power, and connectivity per band
   (imaginary coherence, wPLI, orthogonalized power-envelope correlation). Needs >= 8 GiB memory and a one-time
   template download (fetch on a machine with internet; jobs only read it).
10. **Write outputs atomically** (temporary name + rename): cleaned FIF (average reference), ICA, `artifact_qc.json`,
   channel power CSV, a per-condition summary JSON with every step, setting, decision and warning, and before / after
   signal, spectrum and component figures.

Minimal plain-MNE skeleton for one condition:

```python
import mne
from pyprep.find_noisy_channels import NoisyChannels
from mne_icalabel import label_components

raw = mne.io.read_raw("sub-01_task-rest_eeg.vhdr", preload=True)   # crop to the condition's blocks first
raw.pick("eeg").resample(250).notch_filter(50).filter(1, 50)
raw.set_montage("standard_1005", match_case=False)
nc = NoisyChannels(raw, random_state=97); nc.find_all_bads(ransac=True)
raw.info["bads"] = nc.get_bads(); raw.interpolate_bads()
raw.set_eeg_reference("average")
ica = mne.preprocessing.ICA(n_components=0.999, method="infomax", fit_params=dict(extended=True), random_state=97)
ica.fit(raw)
labels = label_components(raw, ica, method="iclabel")
# exclude: brain prob < 0.30 and (an artifact class is top label or >= 0.30); then ica.apply(raw)
psd = raw.compute_psd(method="welch", n_fft=500, fmin=1, fmax=50)
```

## 5. QC (summary; rules in `references/qc_rules.md`)

Per condition: FAIL = rejected by a gate (< 60 s, > 30 % bad channels, > 90 % components removed), failed or
missing; CHECK = > 20 % bad channels interpolated, > 60 % components removed, < 75 % of the usable time kept as
source epochs, PyPREP fallback, no electrode positions, recorded warnings, eyes-closed posterior alpha not above eyes
open, source-scale outlier (log10 SD of ROI time series beyond robust z 3.5 with >= 10 conditions); SKIPPED = below
the minimum duration (a rule, not a failure, and not counted against an automatic-delivery QC limit). Judge picture
flags from the spectra, channel and component figures; view a few dozen at most. Nothing is excluded automatically;
a researcher decides.

## 6. Diagnose and recover

| Symptom | Cause | Action |
| --- | --- | --- |
| One condition's ROI signals ~70 x smaller, FC unlike the others | resumed from a float32 checkpoint: noise in ICA-removed directions makes the noise covariance full rank | rerun unfinished conditions from the raw recording, never from float32 data |
| Every retry crashes parsing a summary JSON | summary cut short by a kill | write through temporary name + rename; set an unparsable one aside and rerun the condition |
| Results differ by ~1e-8 (up to 3e-4 relative in source FC) between machines | CPU-specific numerical kernels | compare on the same CPU class; compare decisions (bad channels, components, epochs), not exact numbers |
| ICA removes a different number of components between platforms | too few samples for the component count (rule of thumb 30 x n^2) | fix the seed; accept decision-level agreement; consider fewer components |
| Logs full of `pthread_setaffinity_np failed` | onnxruntime threads | explicit session thread count |
| Spectra from two code paths disagree | different PSD defaults / bads kept | pass method, `n_fft` and `exclude` explicitly |
| Packages missing wheels on an old host glibc | binary wheels need a newer glibc | run a Python container plus a virtual environment; do not downgrade libraries |
| Time limit, preemption, node failure, out of memory | infrastructure | rerun the recording (twice the time, 1.5 x memory), at most a few times |

Method and data errors (unreadable file, refused condition intervals) are not retried automatically: a person reviews
them. Every recording with EEG that is not in the deliverable needs a listed reason (other task only, no readable
file, every condition too short, pre-flight error, excluded by a person, failed, not processed).

## Optional: with the UnifiedNeuroPrep CLI

The UnifiedNeuroPrep repository automates the pre-flight, settings resolution, per-condition processing, QC and
packaging above, in a container or a host Python:

```bash
./run.sh init project.toml --input <bids> --output <out> --yes
./run.sh doctor project.toml              # runtime and EEG module imports
./run.sh plan project.toml                # pre-flight (headers, sidecars, events)
./run.sh run project.toml
./run.sh qc project.toml                  # <out>/qc_summary.json
./run.sh package project.toml
./run.sh eeg-env /path/to/venv/bin/python # build the locked host-Python environment (Linux glibc >= 2.28)
```

```toml
[eeg]
event_column = "trial_type"
open_labels = ["EO", "eyes_open", "eyes open"]
closed_labels = ["EC", "eyes_closed", "eyes closed"]
ica = true
source = false               # true: fsaverage ROI power and connectivity (>= 8 GiB)
# line_freq = 50             # when *_eeg.json lacks PowerLineFrequency (0 = no notch)
# reference = "auto"         # "none" or a channel name overrides EEGReference
# montage = "standard_1020"
# source_atlas = "Schaefer2018_200Parcels_7Networks_order"
# runtime = "python"; python = "/path/to/venv/bin/python"
```

Per run it writes `index.csv` (status success / skipped / rejected / failed, `duration_sec`, reason),
`eeg_settings.json` and `processing_manifest.json`; reruns reuse unchanged conditions. `./run.sh triage project.toml`
groups failures by known cause; `./run.sh review project.toml --modality eeg ...` records a researcher's decision.
