# Install and set up a project

This page covers what gets installed, the installation check, getting the container images, creating `project.toml` with `init`, DICOM input and the local workbench. For the short version, see [Install](../README.md#install) and [Quick start](../README.md#quick-start) in the README.

## What gets installed

```bash
git clone https://github.com/Precision-Neurointelligence-Lab/UnifiedNeuroPrep.git
cd UnifiedNeuroPrep
./run.sh doctor                           # read-only check of this computer (seconds)
./run.sh skills install --target claude   # optional: agent skills (or codex, cursor, all; --dry-run to preview)
```

Nothing is installed system-wide by the CLI itself. What each part is and where it goes:

| Part | Where it goes | Needed for |
| --- | --- | --- |
| The CLI `./run.sh` (Python 3.11+, standard library only) | stays in the cloned folder | everything |
| Docker or Apptainer | you install it once | all imaging routes; EEG and FC without a local Python environment |
| Tool images: fMRIPrep 25.1.3, QSIPrep 1.1.1, QSIRecon 1.2.0, LST-AI 1.2.0, and the included environment (EEG, FC, DICOM) | pulled or built on first use, fetched on demand with `./run.sh images fetch project.toml`, or local `.sif` files named in `project.toml` | the routes that use them |
| FreeSurfer license (free) | a file you point to (`--fs-license`, `$FS_LICENSE`) | sMRI, fMRI, DWI |
| Agent skills (optional): `data-transfer`, `mri-preprocessing`, `qc-review`, `mri-data-organization`, each with its rules, scripts and lessons, plus the shared [lessons](LESSONS.md) for all modalities | `~/.claude/skills/`, `~/.agents/skills/` (Codex), `~/.cursor/skills/` (Cursor), or the same folders in a project (Cursor adds per-project rules) | coding agents that should know the checks and the problems met before ([details](../skills/README.md)) |
| MCP server (optional) | nothing to install; your MCP client starts `./run.sh mcp project.toml` | read-only project access from Claude Code, Claude Desktop, Codex or Cursor ([setup](AGENTS_AND_MCP.md#use-from-your-mcp-client)) |

`./run.sh doctor` reports each of these as OK, WARN or FAIL with a one-line fix; `./run.sh skills check` tells whether installed skills are up to date (re-run `install` after a `git pull`).

## Requirements

Use Python 3.11 or newer and Docker or Apptainer. Where only SingularityCE is installed, its `singularity` command is used for the Apptainer runtime (same command syntax; `container_runtime = "apptainer"` covers both, and `doctor` reports it as OK). For imaging routes, provide the corresponding tool images in `project.toml`; fMRIPrep and QSIPrep also need a FreeSurfer license. The launcher reports missing tools and memory before processing. On a computer with Docker, its included environment is prepared automatically when an EEG or configured fMRI connectivity route first needs it.

### EEG in a host Python

EEG can also run in a host Python instead of a container: create a fresh virtual environment, run `./run.sh eeg-env /path/to/venv/bin/python` (installs `containers/eeg-requirements.lock.txt` from wheels only), then set `[eeg].runtime = "python"` and `[eeg].python`. `./run.sh doctor <project.toml>` then checks that every module the EEG route imports loads in that interpreter. On Linux the locked wheels need glibc 2.28 or newer; on older hosts (for example CentOS 7, glibc 2.17) run EEG through the container route, which uses the same lock. See [containers/README.md](../containers/README.md).

### Short work path

For sMRI and fMRI, the plan automatically uses a private short directory under the system temporary folder when the normal work path risks FreeSurfer's known path-length failure and at least 16 GiB is free there. The selected path appears in the plan. Temporary work can disappear between machines or jobs; set `[execution].work_dir` to a short persistent path in `project.toml` when native work must be reused later. Final derivatives and packages remain under the project output.

## Check the installation first

On a new laptop, workstation or cluster, run `./run.sh doctor` before the first project. It is read-only and takes seconds: it never pulls or builds images and never writes into input or output folders (a temporary file is created and deleted to test that a folder is writable). It reports OK, WARN, FAIL or INFO with a one-line fix for: the Python version and the CLI modules (only the standard library is required), the container runtime and its version (and whether the Docker daemon answers), each image the project would use (local `.sif` present and readable, image in the local Docker cache, or a registry reference whose offline availability is not checked, which is a warning), registry access from this host, the FreeSurfer license, CPU threads, usable memory against each route's minimum, free disk space, Slurm commands, and optional tools such as `dcm2niix`.

With a project, `./run.sh doctor project.toml` also checks the input (a `sub-*` folder and `dataset_description.json`), that the output and work folders are writable and outside the input, the FreeSurfer work-path length, the configured Slurm partitions, constraint, account and QOS (see [Cluster profiles](SLURM.md#cluster-profiles)), and notes paths containing a folder named like a BIDS datatype (mounted at a neutral path automatically). `--json` prints the same report for scripts; the exit code is 1 when any check FAILs, else 0.

## Get the container images (`images`)

Images are fetched on demand: only the images of routes that the project's plan will actually run (enabled, with input, not blocked, and with unfinished units) are needed. A route that needs no container, such as EEG on a host Python, needs nothing.

```bash
./run.sh images list project.toml                 # read-only: each image, needed or not (and why), present?, size, sha256, fetch path
./run.sh images fetch project.toml --dry-run      # exact commands, target paths, free space, size estimate; changes nothing
./run.sh images fetch project.toml --write-config # pull and verify the needed images; set [images] to the local .sif files
./run.sh images fetch project.toml --route dwi    # one route's images, needed now or not
./run.sh images build eeg project.toml            # Apptainer: build the included environment (EEG, fMRI FC) as a SIF
```

With Apptainer, `fetch` runs `apptainer pull` into the image cache (`[execution].image_cache`, default `<output>/images`, never inside the input), under a temporary name that is renamed only when complete, and writes `<file>.sif.sha256` and a JSON record (source, tag, digest when the registry reports it, size, date, Apptainer version). A verified copy is not pulled again (`--verify` rehashes it, `--force` pulls again). Without `--write-config` it prints the `[images]` lines to paste; `--write-config` changes only those lines and keeps comments (the earlier file is kept as `project.toml.bak`). Switching `[images]` from `docker://<image>` to its fetched copy does not make finished units look changed. With Docker, `fetch` runs `docker pull` (or builds the included environment) and records the image ID. Each failure is explained (no space, no network or registry, Apptainer missing, permission) with one fix; the exit code is 1 when an image failed. Apptainer also needs room for its layer cache and temporary folder while it converts an image (2-3 times the download). When you have not set them (or the `SINGULARITY_` names), `images fetch` and `images build` put the layer cache in `<image cache>/.apptainer/cache` (never your home quota) and keep the system temporary folder (`TMPDIR`, else `/tmp`) when it has at least 40 GB free, because unpacking an image on shared storage is slow; with less room (e.g. a login node) the temporary folder moves to `<image cache>/.apptainer/tmp` for that call. Variables you set are used unchanged. `--dry-run` shows both folders and their free space.

`images build eeg` translates `containers/Dockerfile` into a temporary Apptainer definition file and runs `apptainer build`, then `apptainer build --fakeroot` if the plain build is not allowed. When neither is allowed, build the image on a computer with Docker, `docker save` it, and convert the archive with `apptainer build <name>.sif docker-archive://<archive>.tar`. It then prints the `[eeg]` lines to use (`runtime = "apptainer"`, `image = "<sif>"`).

`./run.sh doctor project.toml` and `./run.sh plan project.toml` name only the missing images that routes about to run still need, with the exact command, for example `./run.sh images fetch project.toml --route dwi`; images of skipped, blocked or finished routes are reported as not needed. Downloads stay an explicit command by default. To have `run` download them first, set `[execution].auto_fetch_images = true` (or pass `run --fetch-images` once): before anything runs or is submitted, `run` fetches the missing images of the routes it will process on the machine where it is called, prints what it downloads, writes the fetched Apptainer files into `[images]`, and stops with exit code 1 (nothing submitted) when a download fails or space is short; `run --dry-run` only lists what it would fetch. It never fetches inside a Slurm job. On a cluster, fetch on a login or data-transfer node where your site allows downloads: compute nodes often have no internet.

## Create a project with `init`

For the CLI, check the computer, create the project with `init`, then run it:

```bash
./run.sh doctor
./run.sh init /path/to/work/project.toml
./run.sh doctor /path/to/work/project.toml   # optional: the project's images, license and folders
./run.sh run /path/to/work/project.toml
```

`init` asks only what it cannot detect:

1. the input folder (a DICOM input is sent to `./run.sh dicom` first),
2. the output folder, which must be outside the input,
3. the FreeSurfer license file, only when an sMRI, fMRI, DWI or FLAIR-regional route will run and no license is found in `$FS_LICENSE` or `$FREESURFER_HOME` ([free registration](https://surfer.nmr.mgh.harvard.edu/registration.html)),
4. container image paths, only when an image cannot be pulled (no registry access, or the included environment under Apptainer).

The resting-state task label is asked only when several rest-like BOLD tasks exist. Modalities and visits, the container runtime, CPU and memory, Slurm and the work directory are detected and shown. `init` writes a commented `project.toml` and prints the plan; running it again keeps the answers and asks nothing already answered (an earlier file is kept as `project.toml.bak`).

Without a terminal, pass the answers as flags:

```bash
./run.sh init project.toml --input /data/bids --output /data/out --fs-license ~/license.txt [--image fmriprep=/images/fmriprep.sif] --yes
```

[The example project](../examples/project.toml) lists every optional setting.

## DICOM input

For DICOM input, use the workbench or `./run.sh dicom --help`. Review the proposed `mapping.tsv` before assembling a new BIDS folder. Use pseudonym subject labels and keep conversion work outside the repository.

## Local workbench

Run `./run.sh web` on your own computer; it starts a loopback-only workbench and opens the same interface shown on GitHub Pages at `http://127.0.0.1:8765/`. The public Pages copy is a preview and cannot read local files or call your local processing tools.

In the local workbench, enter a BIDS folder or follow the DICOM import conversation; the guided setup asks the same questions as `./run.sh init`. A project created there enables the bundled fMRI FC and DWI DSI Studio atlas routes for the detected modalities. The workbench always processes on its own computer (no Slurm submission).

After reviewing the plan, **Process, collect QC and package** starts a local job. The page shows modality progress, recent logs, failures and package paths; you can close the page and return while the workbench process stays running. If that process stops, the recorded job is marked interrupted when you reopen it, so inspect outputs and logs before starting another run.

Next: [Running a project](RUNNING.md) (plan, QC, review, logs, packages) and, on a cluster, [Slurm](SLURM.md).
