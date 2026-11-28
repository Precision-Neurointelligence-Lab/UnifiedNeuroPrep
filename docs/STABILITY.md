# Stability tiers

<!-- Generated from src/unifiedneuroprep/data/stability.toml by `PYTHONPATH=src python3 -m unifiedneuroprep.stability --write`; edit the TOML, not this file. -->

Every public interface of UnifiedNeuroPrep has one of two tiers. The machine-readable list is `src/unifiedneuroprep/data/stability.toml`; a test fails when a CLI command, processing route, workbench action or MCP tool is missing from it, or when this page is out of date.

| Tier | Meaning |
| --- | --- |
| **stable** | Name, options and output layout are kept compatible. A breaking change is made only on purpose and described in the change that makes it; for MCP tools it also raises the tool version, and for a stable tool the contract version. Stable describes the interface; it is not a claim that results are valid for your data, which still need QC review. |
| **experimental** | Works and is tested, but options, outputs or results may change in any release without a deprecation period. Pin the release and check outputs carefully before relying on it for a study. |

Experimental CLI commands are marked `[experimental]` in `./run.sh --help`; experimental MCP tools say so at the start of their description and in their `_meta` (below). Hidden options used internally by Slurm jobs (`run --unit`, `run --finish`, `run --clean-work`) are not a public interface.

## CLI commands

| Command | Tier | What | Evidence |
| --- | --- | --- | --- |
| `doctor` | stable | Read-only install and project self-check | tests/test_doctor.py; docs/SETUP.md 'Check the installation first' |
| `init` | stable | Create or complete project.toml | tests/test_init.py; same writer as the workbench setup |
| `inventory` | stable | Index BIDS sessions into metadata/sessions.csv | tests/test_cli_all.py, tests/test_visits.py |
| `plan` | stable | Pre-flight checks and ready / skip / blocked routes | tests/test_workflow.py, tests/test_preflight.py, tests/test_preflight_parity.py |
| `run` | stable | Process ready routes locally or as Slurm job arrays | tests/test_local.py, tests/test_scheduler.py; validated fMRI and DWI end-to-end examples |
| `qc` | stable | Collect QC evidence into qc_summary.json | tests/test_qc.py, tests/test_mri_auto_qc.py |
| `package` | stable | Write local archives with SHA-256 manifests | tests/test_package.py (the --shareable option is listed under features) |
| `all` | stable | inventory, plan, run, qc and package in one call | tests/test_cli_all.py |
| `review` | stable | Record a researcher QC decision | tests/test_jobs_reviews.py |
| `status` | stable | Slurm units per route and job ids | tests/test_scheduler.py; Modalities page: scheduler validated (job arrays, automatic retries) |
| `cancel` | stable | Cancel this project's queued and running Slurm jobs | tests/test_scheduler.py |
| `web` | stable | Loopback-only browser workbench | tests/test_web_all.py, tests/test_intake_web.py; individual workbench actions have their own tiers |
| `skills` | stable | Install or check the coding-agent skills | tests/test_skills_install.py |
| `mcp` | stable | Read-only MCP server on stdio | tests/test_mcp.py; contract snapshot tests/test_mcp_contract.py; individual tools have their own tiers |
| `dicom` | experimental | DICOM to BIDS: scan, probe, convert, classify, assemble | tests/test_intake_web.py; series classification is heuristic and mapping.tsv must be reviewed; no validated end-to-end example |
| `eeg-env` | experimental | Install the locked EEG environment into a host Python | tests/test_eeg_env.py; the container route is the reference environment |
| `images` | experimental | List, fetch (Apptainer pull or Docker pull, verified, on demand) or build the container images a project needs | tests/test_images.py (fake apptainer and docker executables; no real pulls); new in this release |
| `methods` | experimental | Print or regenerate the methods text and citations of a package | tests/test_methods.py; new in this release |
| `triage` | experimental | Group failed units by known failure signature with cause, fix and retry class | tests/test_triage.py; signatures from docs/LESSONS.md; new in this release |
| `verify` | experimental | Check a package against its SHA-256 checksums (exit 0 match, 1 mismatch, 2 incomplete) | tests/test_verify.py; new in this release |
| `dwi-matrix` | experimental | One MRtrix matrix from a DWI-space atlas and tractogram | tests/test_dwi_recon.py; low-level helper of the MRtrix backend, which has no validated example |
| `ask` | experimental | One question to the project assistant (LLM provider) | tests/test_assistant.py; answers depend on the provider and model; the tool protocol may change |
| `chat` | experimental | Optional Q&A with an LLM provider | tests/test_chat.py; answers depend on the provider and model |

## Processing routes and optional features

| Route or feature | Tier | What | End-to-end evidence | Evidence in the repository |
| --- | --- | --- | --- | --- |
| `smri` | stable | fMRIPrep anatomy-only + FreeSurfer, feature tables, MNI region volumes | validated end-to-end example (1 subject, 1 visit, fMRIPrep 25.1.3 anatomy + FreeSurfer, feature tables and MNI region volumes) | tests/test_local.py, tests/test_visits.py, tests/test_mri_auto_qc.py; same fMRIPrep + FreeSurfer anatomy as the validated fMRI example |
| `fmri` | stable | fMRIPrep resting fMRI with 13-atlas ROI time series and FC | validated end-to-end example (1 subject, 2 visits, fMRIPrep 25.1.3, FC for 13 atlases) | tests/test_connectivity.py, tests/test_atlas_alignment.py, tests/test_dwi_sdc.py |
| `dwi` | stable | QSIPrep preprocessing | validated end-to-end example (QSIPrep 1.1.1 + QSIRecon 1.2.0) | tests/test_dwi_recon.py, tests/test_dwi_sdc.py |
| `dwi.dsi_studio` | stable | QSIRecon DSI Studio GQI structural matrices for the 13 atlases | validated end-to-end example (DSI Studio GQI, 13 atlases) | tests/test_dwi_recon.py |
| `dwi.mrtrix` | experimental | QSIRecon MRtrix structural matrices (connectomes = ["mrtrix"]) | none | tests/test_dwi_recon.py; not part of the validated example, which selects DSI Studio |
| `dwi.unshelled_hmc` | experimental | Head-motion model for DWI without shells ([dwi].unshelled_hmc_model) | none | tests/test_dwi_recon.py |
| `dwi.syn_sdc` | experimental | Field-map-less SyN distortion correction for listed DWI sessions ([dwi].syn_sdc_sessions, QSIPrep --force-syn) | none | tests/test_dwi_syn_fs_reuse.py; follows the lab pipeline (report check after QSIPrep) |
| `eeg` | stable | Sensor-level EEG: filtering, bad channels, ICA + ICLabel, band power | validated end-to-end example (1 subject, eyes-open + eyes-closed, included Apptainer environment); scheduler validated (job arrays and automatic retries) | tests/test_eeg_pl_port.py, tests/test_eeg_metadata.py |
| `eeg.source` | experimental | Template-head source ROI time series, power and connectivity ([eeg].source = true) | none | tests/test_eeg_metadata.py covers only its QC flags; no unit test of the source model; not covered by a validated example |
| `flair` | stable | LST-AI native lesion segmentation, total volume and overlay QC | validated end-to-end example (1 subject, 1 visit, LST-AI 1.2.0 on CPU) | tests/test_flair_local.py, tests/test_flair_inputs.py; pipelines/flair/README.md (LST-AI 1.2.0, repeatable registration wrapper) |
| `flair.regional` | experimental | FreeSurfer/FSL regional lesion measures (PV/deep, JHU, lobar, bullseye) | none | tests/test_flair_local.py; optional environment, not covered by a validated example |
| `extensions` | experimental | Extension routes from extensions/<name>.toml | none | examples/extensions/*.toml are examples only |
| `backend.slurm` | stable | Slurm job arrays, finish job and bounded automatic retries | scheduler validated (EEG example) | tests/test_scheduler.py |
| `backend.slurm.eeg_tasks` | experimental | EEG on Slurm as array tasks of [slurm.eeg].subjects_per_task subjects (default 8), route index collected by the finish job; requests capped at the partition's time limit ([slurm].max_time or sinfo) | none; the validated scheduler example ran EEG as one job per route | tests/test_scheduler.py (EEGArrayTest), tests/test_eeg_metadata.py (EEGArrayModesTests: same index, settings and manifest as one whole-route run) |
| `run.retry_selection` | experimental | run --retry-failed with --retry-route, --retry-unit or --retry-file: resubmit only the chosen left-out units | none | tests/test_scheduler.py (RetrySelectionTest) |
| `run.auto_fetch_images` | experimental | [execution].auto_fetch_images = true or run --fetch-images: download the missing images of the routes this run will process before anything starts (default off) | none | tests/test_images.py (auto fetch tests: off by default, only needed routes, failure stops before submission, dry run fetches nothing) |
| `package.shareable` | experimental | package --shareable: rewrite local paths, user and host names in text records | none | tests/test_package.py; text records only, imaging data unchanged; review the archive before sharing |

## Local workbench endpoints

| Endpoint or action | Tier | What | Evidence |
| --- | --- | --- | --- |
| `GET /api/health` | stable | Local mode and the per-start request token | website/workbench.js reads it on load |
| `GET pages` | stable | The bundled website pages and case-study images | web.PUBLIC_FILES allow list |
| `project` | stable | Create project.toml (same writer as init) | tests/test_intake_web.py |
| `setup` | stable | Guided setup questions (same as init) | tests/test_init.py |
| `plan` | stable | Readiness plan | same make_plan as ./run.sh plan (tests/test_workflow.py); tests/test_agent.py |
| `inventory` | stable | Write metadata/sessions.csv | same discover/write_index as ./run.sh inventory (tests/test_cli_all.py) |
| `qc` | stable | Collect QC evidence | same write_qc as ./run.sh qc (tests/test_qc.py) |
| `qc_review` | stable | Record a researcher QC decision | same record_human_review as ./run.sh review (tests/test_jobs_reviews.py) |
| `package` | stable | Write local packages | same package_project as ./run.sh package (tests/test_package.py) |
| `run` | stable | Process ready routes (foreground) | same make_plan/submit as ./run.sh run (tests/test_workflow.py, tests/test_local.py) |
| `run_all` | stable | Process, collect QC and package | tests/test_web_all.py |
| `job_start` | stable | Start the background local job | tests/test_jobs_reviews.py |
| `job_status` | stable | Progress, logs and failures of the local job | tests/test_jobs_reviews.py |
| `dicom` | experimental | Run one DICOM stage | tests/test_intake_web.py; same tier as the dicom command |
| `mapping` | experimental | Read mapping.tsv for review | no direct test; same tier as the dicom command |
| `overrides` | experimental | Save mapping.tsv overrides | no direct test; same tier as the dicom command |
| `chat` | experimental | Q&A with the configured provider (no project data) | tests/test_intake_web.py, tests/test_chat.py |
| `agent` | experimental | Provider picks one allow-listed local action (question text only) | tests/test_agent.py |
| `agent_execute` | experimental | Run a confirmed agent action (run_all or package) | tests/test_agent.py |
| `assistant` | experimental | Project assistant question with read-only tools | tests/test_assistant.py |
| `assistant_execute` | experimental | Confirm or cancel one assistant proposal | tests/test_assistant.py |
| `vision_images` | experimental | List QC figures that could be sent for image review | tests/test_vision.py |
| `vision_review` | experimental | Send up to 4 selected QC figures to the provider after confirmation | tests/test_vision.py |

Actions are the `action` field of `POST /api/action`; every POST needs the per-start token and a loopback `Origin` (see [THREAT_MODEL.md](THREAT_MODEL.md)).

## MCP tools

| Tool | Tier | Version | What | Evidence |
| --- | --- | --- | --- | --- |
| `list_projects` | stable | 1 | Configured projects and their routes | tests/test_mcp.py, tests/test_mcp_contract.py |
| `project_summary` | stable | 1 | Inventory counts | tests/test_mcp.py, tests/test_mcp_contract.py |
| `plan` | stable | 1 | Ready / skip / blocked routes (computed without writing tables) | tests/test_mcp_contract.py |
| `status` | stable | 1 | Slurm status, local job and run records | tests/test_mcp.py, tests/test_mcp_contract.py |
| `qc_summary` | stable | 1 | qc_summary.json: attention, flags, review items, decisions | tests/test_mcp_contract.py |
| `left_out` | stable | 1 | left_out.tsv reasons and preflight.tsv findings | tests/test_mcp.py, tests/test_mcp_contract.py |
| `log_tail` | stable | 1 | End of a unit log or text file under the output | tests/test_mcp.py, tests/test_mcp_contract.py |
| `log_search` | stable | 1 | Matching lines in unit logs or a text file | tests/test_mcp.py, tests/test_mcp_contract.py |
| `explain_failure` | stable | 2 | Run records, Slurm attempts and last error lines of a unit | tests/test_mcp_contract.py |
| `processing_log` | stable | 1 | Entries of logs/processing_log.md | tests/test_processing_log.py, tests/test_mcp_contract.py |
| `explain_step` | stable | 1 | Plain-language notes of one processing step | tests/test_mcp.py, tests/test_processing_log.py |
| `doctor` | experimental | 1 | Install self-check (no registry probe, no probe file) | tests/test_mcp_contract.py; the list of checks depends on the host and may grow |
| `draft_qc_note` | experimental | 1 | Draft QC note text (nothing recorded) | tests/test_mcp_contract.py; wording of the draft may change |
| `dataset_catalog` | experimental | 1 | Public dataset catalog of the project page | tests/test_mcp.py; reads website files whose fields may change |
| `propose_action` | stable | 1 | Exact ./run.sh command for run, retry, cancel or review (never executed) | tests/test_mcp.py (nothing executed), tests/test_mcp_contract.py |

## MCP contract

The MCP server publishes contract version **1.0** in the `_meta` of its `initialize` and `server/discover` results (`unifiedneuroprep/contract`), and every tool in `tools/list` carries `_meta.unifiedneuroprep/contract` with its `tier` and integer `version`. `tests/test_mcp_contract.py` compares each tool's name, version, tier, description, input schema and result shape (keys and value types on a fixed test project) with the snapshot `tests/contracts/mcp_contract.json`, and checks that no tool writes project files (other than the audit log) or starts a job.

To change a tool deliberately: raise its `version` in `stability.toml` (and `mcp_contract` for a breaking change to a stable tool), then rewrite the snapshot with `UNIFIEDNEUROPREP_UPDATE_CONTRACT=1 PYTHONPATH=src python3 -m unittest tests.test_mcp_contract` (run from the repository folder) and regenerate this page. The update refuses to write when a tool changed without a new version.
