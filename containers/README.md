# Runtime setup

The `./run.sh` entry uses Python 3.11+ with no mandatory third-party packages. On the first local EEG run, configured fMRI atlas route, or DICOM probe/conversion when local tools are unavailable, the launcher builds the included `unifiedneuroprep:0.1` image automatically with Docker. Later runs reuse it. The image includes MNE, Nilearn, nibabel and dcm2niix, so those routes share one prepared environment.

For MRI, DWI and FLAIR, set `[images]` in `project.toml` to separately distributed fMRIPrep, QSIPrep, optional QSIRecon and LST-AI container images. Docker tags run through Docker. Local `.sif` images and `docker://` URIs run through Apptainer. `container_runtime = "auto"` chooses an installed compatible runtime; `plan` reports a missing executable or incompatible image reference. Image versions in the example are starting points to verify with the upstream projects; record the exact image digest used for a study. Imaging containers are large and are not included in this repository.

The FreeSurfer license path is configured under `[tools].fs_license`, mounted read only, and kept outside the repository. Each route writes under its own output directory. The CLI limits threads and memory per route and executes them sequentially. A runtime and sufficient physical memory are still required.

For an Apptainer-only machine, set `[eeg].image` to a compatible SIF path.

## EEG in a host Python

The EEG route can also use a host Python environment built from `containers/eeg-requirements.lock.txt`; set `[eeg].runtime = "python"` and `[eeg].python` to that interpreter. Install it into a fresh virtual environment with

```bash
python3 -m venv /path/to/eeg-venv
./run.sh eeg-env /path/to/eeg-venv/bin/python      # --dry-run prints the pip commands
```

`eeg-env` installs every pin with `pip install --no-deps --only-binary=:all:`. The lock is the complete pinned closure, so no dependency resolution is needed; resolving again would let `mne-connectivity` pull in `netCDF4` and try a source build where no wheel exists. Two pins, `netCDF4` and its dependency `cftime`, are optional: `mne-connectivity` declares `netCDF4` only for saving connectivity objects to netCDF files, and the EEG route saves `.npz` files and never imports either package. They are installed when a wheel exists and otherwise skipped with a message (for example `netCDF4` on macOS 13 and 14); results do not change, and `pip check` then lists `netCDF4` as missing for `mne-connectivity`, which is expected. `xarray` stays required because `mne_connectivity` imports it. After installing, `eeg-env` imports the route's modules (mne, numpy, scipy, matplotlib, scikit-learn, pyprep, mne-icalabel, onnxruntime, pymatreader, mne-connectivity, xarray) in the target interpreter; `./run.sh doctor <project.toml>` repeats this check and reports each module that does not import as a FAIL. A missing PyPREP or ICLabel would otherwise switch the route to its fallback detectors and change results.

On Linux the locked wheels need glibc 2.28 or newer (h5py and netCDF4 are built for manylinux_2_28; numpy, scipy, scikit-learn, pillow, contourpy and onnxruntime for manylinux_2_27, and onnxruntime has no source distribution). On older hosts, such as CentOS 7 with glibc 2.17, `eeg-env` stops before installing anything; run EEG through the container route instead (`[eeg].runtime = "apptainer"` with a SIF of the included image), which installs the same lock on Debian 12. `--no-host-check` skips this check, for example with a local wheel index built for that host.

The container build (`Dockerfile`) installs the whole lock, `netCDF4` and `cftime` included, so the image environment is unchanged.
