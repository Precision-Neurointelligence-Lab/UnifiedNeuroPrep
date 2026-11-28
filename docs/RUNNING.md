# Running a project: plan, QC, review, logs and packages

This page explains what happens after `init`: the commands that inventory, plan, process, collect QC and package a study, the pre-flight checks and left-out visits, researcher review, the log files and the packages. Setup is in [SETUP.md](SETUP.md); Slurm execution in [SLURM.md](SLURM.md).

## The workflow

`all` inventories the BIDS study, explains which modalities are **ready**, **skipped** or **blocked**, processes ready routes (sequentially here, or as Slurm job arrays; see [SLURM.md](SLURM.md)), collects QC evidence and writes local packages. You can also run `inventory`, `plan`, `run`, `qc` or `package` separately. Nothing is uploaded.

## Pre-flight checks and left-out visits

Before processing, `plan` checks every visit a route would process (NIfTI headers, orientation and intensity scaling, TR, slice timing, slice and volume counts, field-map links, invalid sidecars, T2w/FLAIR that FreeSurfer would use) and writes the findings to `<output>/<route>/preflight.tsv`. A visit with an ERROR is left out and the other visits still run; only a dataset-level ERROR blocks a route.

**Duplicate scans.** The same check also looks for one scan stored twice anywhere in the dataset, across runs, sessions and subjects, in the files each route reads (BOLD and T1w for fMRI, DWI and T1w for DWI, the chosen FLAIR and T1w for FLAIR, the EEG data files: BrainVision `.eeg`, EEGLAB `.fdt` or `.set`, MFF `signal1.bin`, else the recording file). Images are compared by header (dimensions, data type, voxel size), then by the first 4 MB of voxel data after leading zeros, then by all bytes; EEG files by their bytes. Symbolic links to one file are one file, and images without any non-zero voxel are not compared. Digests are cached in `<output>/<route>/preflight_digest_cache.jsonl`, so a rerun reads only new or changed files. Every hit is printed by `plan` (action, code, file, kept file, with counts) and written to `<output>/<route>/duplicates.tsv`; the processing log gets the counts.

| Code | Level | Meaning | What happens |
| --- | --- | --- | --- |
| `duplicate_run` | WARN | a run equals an earlier run of the same visit | the copy is left out automatically (fMRI: BIDS filter run list of the visit; DWI: QSIPrep `--bids-filter-file` run list; FLAIR: the visit is left out when its chosen FLAIR is the copy; EEG: the recording is not processed); its outputs are never made and never reach the tables |
| `duplicate_scan_session` | WARN | a run equals a run of an earlier session of the same person | as `duplicate_run`, the copy is left out |
| `duplicate_session` | WARN | every file a route reads in a visit is a copy of an earlier visit | the whole visit is left out (`left_out.tsv` category `duplicate_run`) |
| `duplicate_t1w_run` | WARN | two T1w runs of a visit are identical | note only |
| `duplicate_t1w_session` | ERROR | the T1w of a visit equals the T1w of another session while its other data differ | the route stops until a person decides (see below) |
| `duplicate_scan_subject` | ERROR | a scan of one person equals a scan of another person | the route stops until a person decides |
| `duplicate_run_unfilterable` | ERROR | a copy cannot be left out by a run filter (no `run` entity, or DWI copies in several sessions of one subject) | the route stops until a person decides |
| `duplicate_not_read` | INFO | a stopping duplicate concerns files this route does not read | note only |
| `same_acquisition` | WARN | two runs share SeriesNumber and AcquisitionTime but hold different data | look at both |

A person decides in a decisions table, `<output>/duplicate_decisions.tsv` by default (`duplicate_decisions = "..."` under `[execution]` names another file): tab-separated columns `file`, `decision` (`exclude` or `keep`), `reason`, `decided_by`, `date`, one row per file (a BIDS file name or a path to it; the name is matched). An excluded file is left out like an automatic copy; a stop is resolved when every file of the group but at most one has a decision. `accept_preflight = ["duplicate_scan_subject", ...]` still processes both copies after review, and `duplicate_check = false` under `[execution]` turns the whole duplicate check off. When an earlier run already produced outputs from a file now found to be a copy, they are moved to `<output>/fmri/duplicates_set_aside/` before the visit runs again.

DWI is the exception: QSIPrep processes all visits of a subject in one run (one anatomy per session), so a left-out DWI visit leaves out that subject's other visits too, while QSIRecon and the matrices run and are judged per visit.

After inspecting a finding you can process such visits anyway with `accept_preflight = ["<code>", ...]` under `[execution]`.

For fMRI and DWI the pre-flight also decides distortion correction (SDC) per site before any visit is processed (`<output>/<route>/sdc_plan.tsv`, with a WARNING block in `sdc_plan_notice.md` and the processing log when a site is mixed): SDC wherever the data allow, every visit of a subject processed the same way (a subject with a visit without a usable field map has no visit with SDC), and a whole site without SDC only when you choose it with `[fmri]` / `[dwi]` `sdc_site_nosdc = "all"` or `["<site>", ...]` (the notice recommends it from `sdc_max_fraction`, default 0.50, of a mixed site's visits without a field map). `sdc_mixed = "keep"` or `sdc_keep_sites = [...]` keep SDC where it works without the subject rule. Decide before processing starts: the plan is replaced by every `plan` until a visit has a run record and kept afterwards (see pipelines/fmri/README.md).

Every visit a route does not process is listed with its reason in `<output>/<route>/left_out.tsv` (no T1w in the visit, pre-flight ERROR, duplicate scan, excluded by a researcher's QC decision, failed or not run yet); a researcher's note replaces the automatic reason. Excluded visits are not processed. These tables, `duplicates.tsv` and the source phenotype files (`participants.tsv` / `.json`, `phenotype/`, `sessions.json`, per-subject sessions tables and the configured `[phenotype].file`, under `metadata/phenotype/`) go into every package.

## QC evidence and researcher review

QC review items are indexed at `<output>/qc_summary.json`; the workbench offers the same **Collect QC evidence** action. Review the native reports and images, then record an accept, rerun or exclude decision in the workbench. These decisions and any explicitly requested AI image observations are linked to local evidence in `<output>/qc_reviews.json`.

CLI users can record the same researcher decision with `./run.sh review --help`, for example:

```bash
./run.sh review project.toml --modality fmri --target sub-01 --decision exclude --note "severe motion"
```

## Packages

Packages and SHA-256 manifests are written under `<output>/packages/`, including EEG FIF signals, atlas products, available cross/long and phenotype inventory, QC records and `<output>/provenance.json`. The provenance file records settings, software and image references, atlas checksums, and whether available derivative descriptions include `GeneratedBy`; it does not certify BIDS compliance. Nothing is uploaded.

**Shareable packages.** To hand a package to people outside your group, add `--shareable` (`./run.sh package project.toml --shareable`, or `./run.sh all ... --shareable`, also honoured by the Slurm finish job of that submission). Text members (`.json`, `.txt`, `.log`, `.tsv`, `.csv`, `.md`, `.html`, `.toml`: run records, commands, tool logs, reports) are rewritten as they are added: the input BIDS root becomes `<bids>`, the output root `<output>`, the work folder `<work>`, the home folder `~`, the user name `<user>` and the host name `<host>`; owner names are dropped from the archive headers. Imaging data, binary files and the source phenotype files are copied unchanged, and your project folder is not modified. The manifest then records `"shareable": true`, the number of rewritten members and the SHA-256 of each rewritten member, and `package` prints how many were rewritten. Without the option packages are written as before. Details: [Shareable packages](REPRODUCIBILITY.md#shareable-packages).

**Integrity check.** Every package can be checked file by file, also by a collaborator without UnifiedNeuroPrep. The archive holds `checksums.json` (size and SHA-256 of every file, computed while packing) and `verify.py`, a script that needs only Python 3.8+ and its standard library; a copy sits beside the archive. Run `python3 verify.py` inside the unpacked package or `python3 verify.py <project>_<route>.tar` (read once, nothing extracted), or `./run.sh verify <package folder, .tar or packages/>` (`--json` for machines). It lists changed, missing and extra files and exits 0 when everything matches, 1 on a mismatch and 2 when the check is incomplete (missing files, no checksums). Packages are re-read after writing, and the manifest records `"integrity": {"verified": true, ...}`; see [Integrity check](REPRODUCIBILITY.md#integrity-check).

**Reproducibility level.** Each package manifest and each route in `qc_summary.json` also carry a **reproducibility level** (0-5: inspectable, versioned, pinned, rerunnable, reproduced) with what the next level still needs; `qc` and `package` print it as one line per route. The manifest records the images each route used (SHA-256 of local image files, Docker digests when available), runtime and code versions, applied patches, result-relevant settings and the run time range, without user, host or home-folder names. See [Run provenance and reproducibility levels](REPRODUCIBILITY.md).

**Methods draft.** Every package also carries a methods draft, `<route>/METHODS.md` and `METHODS.txt` (a copy sits beside `manifest.json`): the steps that have complete run records, the tool versions, images and settings in the provenance record, pointers to the citation boilerplate the tools wrote themselves (fMRIPrep, QSIPrep, QSIRecon), and the references each tool asks users to cite. `./run.sh methods <package folder, archive or extracted package>` prints it again (`--text` for plain text, `--regenerate` to rebuild it from the package records). See [Methods text and citations](REPRODUCIBILITY.md#methods-text-and-citations).

## Logs

Project-wide logs are in `<output>/logs/`; files of one route stay in its folder.

| File | For | What it holds |
| --- | --- | --- |
| `logs/processing_log.md` | people | Plain-language processing log: one short entry per stage (time, step, event, counts, where the details are), and the first time a step appears, its notes: why it is there, what it does, output, what it changes in the signal, its main limitation (from `pipelines/common/step_notes.txt`) |
| `logs/status_report.txt` | people | Slurm: per route complete / queued / running / retrying / left out with reasons, written by the finish job (`./run.sh status` prints the same) |
| `logs/assistant_log.jsonl` | machine | Every project-assistant question, tool call, proposal, confirmation and answer (no API keys) |
| `logs/slurm/` | machine | Slurm job outputs of the arrays and finish jobs |
| `<route>/qc/*.json`, `<route>/logs/` | machine | Run records (status, inputs, command) and tool logs of every unit |
| `<route>/preflight.tsv`, `<route>/left_out.tsv` | both | Pre-flight findings, and every visit a route did not process with its reason |
| `<route>/duplicates.tsv` | both | Every duplicate scan found by the pre-flight: action, code, file, kept file, whether the visit is left out |

The processing log is written by `inventory`, `plan`, `run`, `qc`, `package`, `review`, the Slurm submission, the finish job, `cancel` and confirmed assistant actions; writing it never stops processing.

Outputs of earlier versions kept `assistant_log.jsonl` and `status_report.txt` directly in `<output>/` and the Slurm job outputs in `<output>/.unifiedneuroprep/slurm/logs/`; those files stay where they are (job outputs recorded there are still found by `status`, the finish job and the assistant), and new lines and files go to `<output>/logs/`.
