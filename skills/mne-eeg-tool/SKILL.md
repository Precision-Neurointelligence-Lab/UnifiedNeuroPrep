---
name: mne-eeg-tool
description: "This skill should be used for ANY EEG task with MNE-Python, EEGLAB or FieldTrip, even one step: reading EDF/BDF/BrainVision/EGI files, montages, filtering and line noise, re-referencing, bad channels, ICA and ICLabel, epochs and autoreject, ERPs, PSD/spectra, time-frequency, connectivity, source localization, mne.Report. It contains UnifiedNeuroPrep's tested EEG settings and checks, so open it before writing EEG code."
when_to_use: "Example requests: preprocess resting-state EEG; ICA artifact removal; compute ERPs; power spectra; EEG source localization; full EEG pipeline with a report."
---

# mne-eeg-tool

Tested MNE-Python (EEG) knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Canonical steps
```python
import json, mne, numpy as np
from mne_bids import BIDSPath, read_raw_bids
from mne_icalabel import label_components
from autoreject import AutoReject
from pyprep import NoisyChannels

bp = BIDSPath(subject='01', session='01', task='rest', datatype='eeg', root=bids_root)
raw = read_raw_bids(bp).load_data()                        # 1 read
raw.set_channel_types({'VEOG': 'eog', 'ECG': 'ecg'})       # 2 types + montage
raw.set_montage('standard_1005', match_case=False, on_missing='warn')
line = raw.info['line_freq'] or 60                          # from BIDS PowerLineFrequency
raw.notch_filter(np.arange(line, raw.info['sfreq'] / 2, line))   # 3 line noise (or Zapline)
raw.filter(0.5, 45.)                                        # 4 band for spectra
nc = NoisyChannels(raw, random_state=42)                    # 5 bad channels
nc.find_all_bads(ransac=True)
raw.info['bads'] = nc.get_bads()
n_interp = len(raw.info['bads'])
raw.interpolate_bads(reset_bads=True, mode='accurate')
raw.set_eeg_reference('average')                            # 6 reference
ica_raw = raw.copy().filter(1., 100. if raw.info['sfreq'] > 250 else None)  # ICLabel wants 1-100 Hz
n_eeg = len(mne.pick_types(raw.info, eeg=True))
ica = mne.preprocessing.ICA(n_components=n_eeg - 1 - n_interp, method='infomax',
                            fit_params=dict(extended=True), random_state=97, max_iter='auto')
ica.fit(ica_raw, reject_by_annotation=True)                 # 7 ICA + ICLabel
lab = label_components(ica_raw, ica, method='iclabel')
ica.exclude = [i for i, (l, p) in enumerate(zip(lab['labels'], lab['y_pred_proba']))
               if l not in ('brain', 'other') and p >= 0.8]
ica.apply(raw)
epochs = mne.make_fixed_length_epochs(raw, duration=2.0, preload=True,
                                      reject_by_annotation=True)  # 8 epochs
ar = AutoReject(random_state=42)                            # 9 autoreject
epochs, log = ar.fit_transform(epochs, return_log=True)
spec = epochs.compute_psd(method='welch', fmin=1., fmax=45.,
                          n_fft=int(2 * raw.info['sfreq']))  # 10 PSD
report = mne.Report(title=str(bp.basename))                 # 11 report
report.add_raw(raw, title='clean raw', psd=True)
report.add_ica(ica, title='ICA', inst=ica_raw)
report.add_epochs(epochs, title='epochs')
```

## Outputs and validation
- Derivative names: `out = bp.copy().update(root=deriv_root, processing='clean', check=False)`; `raw.save(out.update(suffix='eeg', extension='.fif'))`; `ica.save(... suffix='ica' ...)`; `epochs.save(... suffix='epo' ...)` (`_epo.fif`).
- Spectra: `spec.to_data_frame().to_csv(...)`; band power and specparam parameters to one CSV row per channel x band.
- Report: `report.save(f'{bp.basename}_report.html', overwrite=True)`.
- Parameter log: `json.dump({'bads': nc.get_bads(), 'ica_exclude': ica.exclude, 'labels': lab['labels'], 'n_epochs': len(epochs), 'line_freq': line, 'mne': mne.__version__}, fp)`.
- Validate: PSD shows alpha peak, no line peak; >= preset minimum clean epochs (e.g., 20-40 x 2 s); ICs removed within dataset norms; bads and rejected percent below exclusion thresholds.

## More commands and options
- Non-BIDS files: `mne.io.read_raw_edf`, `read_raw_bdf`, `read_raw_brainvision` (`.vhdr`), `read_raw_eeglab` (`.set`), `read_raw_egi`, `read_raw_fif`; `mne.io.read_raw` dispatches by extension. Log sfreq, channel count, duration and annotations after loading.
- Events: `events, ev_id = mne.events_from_annotations(raw)` (BIDS, BrainVision, EEGLAB) or `mne.find_events(raw, stim_channel=...)` for a trigger channel. ERP epochs: `mne.Epochs(raw, events, ev_id, tmin=-0.2, tmax=0.8, baseline=(None, 0), preload=True)`, then autoreject as above.
- Downsampling: `raw.resample(sfreq_new)` after filtering (low-pass below the new Nyquist), or resample epochs so event timing stays exact.
- With EOG/ECG channels, ICLabel can be cross-checked with `ica.find_bads_eog(raw)`, `ica.find_bads_ecg(raw)`, `ica.find_bads_muscle(raw)`.
- Band power: `psd, f = spec.get_data(return_freqs=True)`, mean within delta 1-4, theta 4-8, alpha 8-13, beta 13-30, gamma 30-45 Hz (inside the filter band); relative power = band / total.
- Frontal alpha asymmetry = ln(alpha power F4) - ln(alpha power F3), taken from the PSD, not from filtered amplitudes.
- Connectivity: `mne_connectivity.spectral_connectivity_epochs(epochs, method=['wpli', 'imcoh', 'plv', 'coh'], mode='multitaper', fmin=8, fmax=13, faverage=True)`; `con.get_data(output='dense')` gives a lower-triangular n x n; wPLI/imcoh are less affected by volume conduction.
- ERP measures: `evoked.get_peak(ch_type='eeg', tmin=..., tmax=..., mode='pos', return_amplitude=True)`; mean amplitude in a window is more robust than peaks.
- Time-frequency: `epochs.compute_tfr('morlet', freqs, n_cycles=freqs / 2)` or `mne.time_frequency.tfr_array_morlet` (`scipy.signal.cwt` is gone from current SciPy).
- Microstates: `pycrostates` `ModKMeans(n_clusters=4, random_state=42).fit(raw)`, then `.predict(raw).compute_parameters()`.
- Deep-learning input: `torchaudio.transforms.MelSpectrogram(sample_rate=sfreq, f_max<=sfreq/2, ...)` on a (channels, time) float tensor.
- Extra checks: no NaN/Inf, no flat or clipped channels, amplitudes in a plausible microvolt range, epoch count per condition logged.

## Lessons from UnifiedNeuroPrep runs
- The same recording stored under another run, session or subject (byte copy) -> compare data files by bytes across the whole dataset; a later copy of the same person is left out and recorded; a copy under another subject waits for a person's decision.
- Channel types or eye-state labels differ from the example configuration -> read `channels.tsv`/`events.tsv`, map labels explicitly, inspect flagged channels and spectra.
- Eye-state blocks overlap or end after the recording -> labels cannot be trusted: stop that recording; never cut or concatenate automatically.
- Markers exist but none match the labels -> one continuous condition only with a visible warning (else eye states merge silently).
- Block edges contain eye-state transitions -> cut ~2 s at both edges, drop blocks < 2 s, then apply the minimum-duration gate; keep block times.
- One condition too short -> skip only that condition with its measured seconds; the recording is skipped only when no condition remains.
- Missing `PowerLineFrequency` -> the notch is skipped silently: take it from a setting or the sidecar (inheritance), else stop in pre-flight.
- Online reference not in the data, or stored flat -> add it back after the bad-channel search (drop the flat one first); nothing for average/mastoid references.
- EDF-style labels (`EEG Fp1-REF`) or case differences -> normalise labels before matching a template montage.
- Montage inferred only from channel names -> record the template used and check it matches the cap before source work; without a match keep sensor features and flag `no_montage`.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `eeg-preprocessing` skill.

## Checklist before answering
1. Read the task for non-default details (acquisition, metadata, versions, population, sites, missing inputs) and
   state the 2-4 that change the plan most as "detail -> decision".
2. Every requested step becomes a concrete command or line of code; never describe a step the code does not do.
   Use the tool the task names.
3. Every required output gets an exact file name (images, tables, JSON, HTML/PNG QC, logs, BIDS derivatives +
   `dataset_description.json`) inside the requested output folder, and one final check verifies that each exists and
   is plausible.
4. Inputs: take every given input as an explicit argument and use it (a given aparc+aseg, mask, confounds TSV or
   transform): never regenerate, derive or swap it for another route. In code, check every argument and file first;
   if one is absent print exactly `Missing required input: <name>` and exit 1 (no bare exception or argv
   IndexError). Check geometry, units and counts and stop on a mismatch; never overwrite a header to force a match.
   Name the 1-3 options that change the result and the default chosen.
5. Coded, not described: every check, log, branch, export, QC page and fallback you mention is in the code; no `...`
   placeholders in commands. Background or Slurm runs: checks run after completion (`sbatch --wait`, a dependent job
   or a separate check script), never right after the submission. Checks fail loudly (assert / exit 1), not with a
   print. Metadata JSON: tool + version, parameters, inputs, output list, timestamp. Float results from an
   integer-typed header: `set_data_dtype(np.float32)`.

Tool choice: use exactly the tool the task names; the UnifiedNeuroPrep route is the default only when the task leaves
the tool open.

## Optional: with the UnifiedNeuroPrep CLI

The EEG route of the UnifiedNeuroPrep repository runs MNE-Python, PyPREP and ICLabel on any BIDS EEG dataset, per eye-state condition, with QC figures and optional source features:

```bash
./run.sh init project.toml --input <bids> --output <out> --yes
./run.sh plan project.toml
./run.sh run project.toml
./run.sh qc project.toml
```
