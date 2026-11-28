# Running a project: plan, QC, review, logs and packages

This page explains what happens after `init`: the commands that inventory, plan, process, collect QC and package a study, the pre-flight checks and left-out visits, researcher review, the log files and the packages. Setup is in [SETUP.md](SETUP.md); Slurm execution in [SLURM.md](SLURM.md).

## The workflow

`all` inventories the BIDS study, explains which modalities are **ready**, **skipped** or **blocked**, processes ready routes (sequentially here, or as Slurm job arrays; see [SLURM.md](SLURM.md)), collects QC evidence and writes local packages. You can also run `inventory`, `plan`, `run`, `qc` or `package` separately. Nothing is uploaded.

## Pre-flight checks and left-out visits

Before processing, `plan` checks every visit a route would process (NIfTI headers, orientation and intensity scaling, TR, slice timing, slice and volume counts, field-map links, invalid sidecars, T2w/FLAIR that FreeSurfer would use) and writes the findings to `<output>/<route>/preflight.tsv`. A visit with an ERROR is left out and the other visits still run; only a dataset-level ERROR blocks a route, and so does `duplicate_run` (a BOLD or DWI run whose voxel data equal an earlier run of the same visit: one scan stored twice). Leaving that visit out would lose its real run, so the route stops until a person keeps the earlier run, removes the copy in a working copy of the input (repointing field-map `IntendedFor` entries that name it), points `[project].bids` at it and runs again; `same_acquisition` (same SeriesNumber and AcquisitionTime, different data) is a warning to look at both.

DWI is the exception: QSIPrep processes all visits of a subject in one run (one anatomy per session), so a left-out DWI visit leaves out that subject's other visits too, while QSIRecon and the matrices run and are judged per visit.

After inspecting a finding you can process such visits anyway with `accept_preflight = ["<code>", ...]` under `[execution]`.

Every visit a route does not process is listed with its reason in `<output>/<route>/left_out.tsv` (no T1w in the visit, pre-flight ERROR, excluded by a researcher's QC decision, failed or not run yet); a researcher's note replaces the automatic reason. Excluded visits are not processed. Both tables and the source phenotype files (`participants.tsv` / `.json`, `phenotype/`, `sessions.json`, per-subject sessions tables and the configured `[phenotype].file`, under `metadata/phenotype/`) go into every package.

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

The processing log is written by `inventory`, `plan`, `run`, `qc`, `package`, `review`, the Slurm submission, the finish job, `cancel` and confirmed assistant actions; writing it never stops processing.

Outputs of earlier versions kept `assistant_log.jsonl` and `status_report.txt` directly in `<output>/` and the Slurm job outputs in `<output>/.unifiedneuroprep/slurm/logs/`; those files stay where they are (job outputs recorded there are still found by `status`, the finish job and the assistant), and new lines and files go to `<output>/logs/`.
