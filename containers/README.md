# Runtime setup

The `./run.sh` entry uses Python 3.11+ with no mandatory third-party packages. On the first local EEG run, configured fMRI atlas route, or DICOM probe/conversion when local tools are unavailable, the launcher builds the included `unifiedneuroprep:0.1` image automatically with Docker. Later runs reuse it. The image includes MNE, Nilearn, nibabel and dcm2niix, so those routes share one prepared environment.

For MRI, DWI and FLAIR, set `[images]` in `project.toml` to separately distributed fMRIPrep, QSIPrep, optional QSIRecon and LST-AI container images. Docker tags run through Docker. Local `.sif` images and `docker://` URIs run through Apptainer. `container_runtime = "auto"` chooses an installed compatible runtime; `plan` reports a missing executable or incompatible image reference. Image versions in the example are starting points to verify with the upstream projects; record the exact image digest used for a study. Imaging containers are large and are not included in this repository.

The FreeSurfer license path is configured under `[tools].fs_license`, mounted read only, and kept outside the repository. Each route writes under its own output directory. The CLI limits threads and memory per route and executes them sequentially. A runtime and sufficient physical memory are still required.

For an Apptainer-only machine, set `[eeg].image` to a compatible SIF path. The EEG route can also use an existing Python environment containing `containers/eeg-requirements.lock.txt`; set `[eeg].runtime = "python"` and `[eeg].python` to that interpreter.
