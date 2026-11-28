# UnifiedNeuroPrep: Unified Agentic Brain Neuroimaging Preprocessing Pipeline

**UnifiedNeuroPrep** brings DICOM conversion, BIDS inventory, multimodal preprocessing and QC review into one local workflow. It checks available resources, runs ready modalities in sequence and keeps every derivative, report and QC record in a local package. Researchers can use the CLI or guided workbench; Codex, Claude Code and other coding agents can run the same commands and help review the evidence. An optional Q&A mode accepts several model providers and has no default API service.

[Home](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/) · [Modalities](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/modalities.html) · [Interactive case study](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/case-study.html) · [AI + QC](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/quality.html) · [Questions](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/questions.html)

## Set up a project

Use Python 3.11 or newer and Docker or Apptainer. For imaging routes, provide the corresponding tool images in `project.toml`; fMRIPrep and QSIPrep also need a FreeSurfer license. The launcher reports missing tools and memory before processing. On a computer with Docker, its included environment is prepared automatically when an EEG or configured fMRI connectivity route first needs it.

For sMRI and fMRI, the plan automatically uses a private short directory under the system temporary folder when the normal work path risks FreeSurfer's known path-length failure and at least 16 GiB is free there. The selected path appears in the plan. Temporary work can disappear between machines or jobs; set `[execution].work_dir` to a short persistent path in `project.toml` when native work must be reused later. Final derivatives and packages remain under the project output.

Run `./run.sh web` on your own computer; it starts a loopback-only workbench and opens the same interface shown on GitHub Pages at `http://127.0.0.1:8765/`. The public Pages copy is a preview and cannot read local files or call your local processing tools. In the local workbench, enter a BIDS folder or follow the DICOM import conversation. A project created there enables the bundled fMRI FC and DWI DSI Studio atlas routes for those selected modalities; supply a FreeSurfer license path for MRI and DWI. After reviewing the plan, **Process, collect QC and package** starts a local job. The page shows modality progress, recent logs, failures and package paths; you can close the page and return while the workbench process stays running. If that process stops, the recorded job is marked interrupted when you reopen it, so inspect outputs and logs before starting another run.

For the CLI, copy [the example project](examples/project.toml) outside the repository, set your BIDS and output paths, and select modalities:

```bash
cp examples/project.toml /path/to/work/project.toml
./run.sh all /path/to/work/project.toml
```

For DICOM input, use the workbench or `./run.sh dicom --help`. Review the proposed `mapping.tsv` before assembling a new BIDS folder. Use pseudonym subject labels and keep conversion work outside the repository.

`all` inventories the BIDS study, explains which modalities are **ready**, **skipped** or **blocked**, processes ready routes sequentially, collects QC evidence and writes local packages. You can also run `inventory`, `plan`, `run`, `qc` or `package` separately. QC review items are indexed at `<output>/qc_summary.json`; the workbench offers the same **Collect QC evidence** action. Review the native reports and images, then record an accept, rerun or exclude decision in the workbench. These decisions and any explicitly requested AI image observations are linked to local evidence in `<output>/qc_reviews.json`. Packages and SHA-256 manifests are written under `<output>/packages/`, including EEG FIF signals, atlas products, available cross/long and phenotype inventory, QC records and `<output>/provenance.json`. The provenance file records settings, software and image references, atlas checksums, and whether available derivative descriptions include `GeneratedBy`; it does not certify BIDS compliance. Nothing is uploaded.

CLI users can record the same researcher decision with `./run.sh review --help`.

## Processing routes

| Route | Input | Tools | Output and QC |
| --- | --- | --- | --- |
| DICOM to BIDS | DICOM series | dcm2niix, nibabel | Images, sidecars and a mapping for review |
| sMRI | T1w BIDS | fMRIPrep anatomy-only mode, FreeSurfer, ANTs | Native and MNI images, FreeSurfer tables, atlas volumes, brain-mask/Jacobian QC and report |
| Resting fMRI | T1w and task-matched BOLD | fMRIPrep; Nilearn when an atlas is configured | Preprocessed BOLD, confounds, motion/tSNR/overlap/SDC QC, ROI signals and FC matrices |
| DWI | T1w, DWI, `.bval` and `.bvec` | QSIPrep; QSIRecon and either MRtrix or DSI Studio when configured | Corrected DWI, motion/registration/tractography QC, reconstruction and structural matrices |
| EEG | BIDS EEG | MNE-Python, PyPREP, ICLabel; MNE source model when enabled | Cleaned FIF, ICA and condition-level QC, channel power; optional source ROI time series, power and connectivity |
| FLAIR / WMH | T1w and FLAIR | LST-AI; optional FSL and FreeSurfer regional environment | Native lesion images, total volume and overlay QC; optional PV/deep, JHU, lobar and bullseye measures |

The example project enables the **13 included atlases** for both resting fMRI and DWI. In a single `run`, fMRIPrep prepares BOLD, the FC stage denoises each run, extracts all 13 regional time series and writes an FC matrix for each atlas. QSIPrep prepares DWI, QSIRecon reconstructs it, and the selected connectivity backend makes structural matrices for the same atlas set. The example selects **DSI Studio**; set `connectomes = ["mrtrix"]` with an appropriate MRtrix QSIRecon spec to run the MRtrix extraction, or select both when a spec supplies both input types. MRtrix writes streamline count, SIFT2-weighted count, inverse-volume-weighted count and mean-length matrices per atlas, with atlas and tracking QC. These stages run automatically after their required inputs and tools pass `plan`; no separate atlas command is needed.

The 13 original bundled atlas definitions use **MNI152NLin6Asym**. sMRI regional volumes and resting fMRI FC use those definitions in that reference space; fMRIPrep requests 2 mm BOLD for FC. DWI uses a matching converted MNI152NLin2009cAsym atlas set as an intermediate, then registers each atlas to the session's QSIPrep diffusion grid for SC. The three routes therefore share atlas names and intended region definitions, while their image grids differ. Review DWI registration, coverage and missing-region QC before comparing FC and SC. See the [sMRI](pipelines/smri/README.md), [fMRI](pipelines/fmri/README.md) and [DWI](pipelines/dwi/README.md) route guides for files and settings.

The EEG route reads EDF, BDF, BrainVision, EEGLAB and FIF from any BIDS study. Eye-state labels are optional. Source features need electrode coordinates or an explicitly selected matching montage; see the [EEG route guide](pipelines/eeg/generic/README.md).

FLAIR runs native lesion segmentation by default. The [FLAIR route guide](pipelines/flair/README.md) explains how to enable the optional FreeSurfer/FSL regional analysis and its QC.

The shared inventory records subject, session and visit structure. A user-supplied phenotype CSV can add sex, diagnosis and age. Subject-level sex and diagnosis carry across visits; baseline age is not copied to later visits unless a visit-specific age is supplied. [Lessons from preprocessing](docs/LESSONS.md) covers input traps, modality-specific failures and what a reviewer should check; its manual checks are not presented as automatic QC.

## Use with a coding agent or Q&A

Give your coding agent the repository and your project config. [AGENTS.md](AGENTS.md) describes how to inventory, plan, run, collect QC and package without changing source data. The agent can summarize flags and point to native reports; a researcher records the quality decision.

For optional terminal Q&A, run `./run.sh chat --provider <provider> --model <model>` and add `project.toml` to enable local workflow commands. Supported providers are `openai`, `openai-compatible`, `anthropic`, `gemini` and `ollama`. In the local workbench, paste a key into the optional AI provider panel or set `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `UNIFIEDNEUROPREP_API_KEY` in your shell. Ollama runs locally without a key. The workbench conversation can ask the model to choose a local inventory, plan, processing, job-status, QC or package action. Processing and packaging show a local plan and require confirmation before they run. A confirmed processing request starts the same background job and later presents its local QC summary. The model cannot issue arbitrary shell commands; project paths, results and previous conversation turns are not sent to the provider automatically. Terminal Q&A keeps its explicit `/inventory`, `/plan`, `/run` and `/qc` commands.

The local workbench can list QC figures and send only images you select to the configured vision-capable model after an explicit confirmation. Generated sMRI, DWI and FLAIR SVG overlays are converted to PNG for this review; their text captions are omitted, so inspect the original QC figure too. Image requests may consume many tokens and incur API charges. Collecting QC evidence or asking a text question does not send images.

Keep raw data, phenotypes, licenses, secrets and processed derivatives outside this repository. [MIT license](LICENSE).
