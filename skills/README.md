# Agent skills for neuroimaging preprocessing

Skills that teach a coding agent (Claude Code, Codex, Cursor, or any agent that reads Markdown instructions) how to
move, preprocess, review and organize neuroimaging data. They hold the checks, decision tables and lessons collected
while preprocessing many public and clinical datasets. Each skill is written for the public tools (fMRIPrep,
FreeSurfer, nilearn, QSIPrep, QSIRecon, MRtrix3, FSL, MNE-Python, LST-AI, dcm2niix, rclone, ...); its last section,
`Optional: with the UnifiedNeuroPrep CLI`, adds the `./run.sh` commands of this repository that automate the steps.

| Skill | Use it for |
| --- | --- |
| [`data-transfer`](data-transfer/SKILL.md) | downloads (S3, OpenNeuro, DataLad, rclone remotes, Aspera portals, access-controlled archives), partial extraction of huge remote zips, network probing, verification, safe uploads |
| [`mri-preprocessing`](mri-preprocessing/SKILL.md) | sMRI and resting fMRI: pre-flight of raw BIDS, deciding what still needs processing, fMRIPrep + FreeSurfer, atlas ROI time series and connectivity, FreeSurfer tables, failures and reruns |
| [`dwi-preprocessing`](dwi-preprocessing/SKILL.md) | diffusion MRI: gradient and metadata pre-flight, QSIPrep, QSIRecon / MRtrix3 / DSI Studio reconstruction and structural connectomes, distortion-correction checks, QC |
| [`eeg-preprocessing`](eeg-preprocessing/SKILL.md) | EEG with MNE-Python and mne-bids: montage, events, filtering, ICA / ICLabel, epochs and features, QC |
| [`flair-wmh`](flair-wmh/SKILL.md) | FLAIR white-matter hyperintensities with LST-AI: inputs, registration, lesion masks, regional volumes, QC |
| [`qc-review`](qc-review/SKILL.md) | reviewing a finished dataset's QC for sMRI, fMRI, DWI, FLAIR and EEG: numbers before pictures with a picture budget, dataset-wide misfiring rules, verdicts recorded with how they were reached, NaN/Inf checks of delivered arrays, a reason for every left-out unit |
| [`mri-data-organization`](mri-data-organization/SKILL.md) | dataset overview, identity and visit checks, persistent IDs and indices, long/cross per modality, age and diagnosis at scan, checks of ROI data someone else processed, package completeness |

Tool skills cover single commands and short scripts with one named tool: a core recipe, exact output names, the
checks that verify them, known pitfalls, the lessons for that tool and a short checklist (use the given inputs, report
a missing one as `Missing required input: <name>`, write outputs to the requested folder, fail loudly, record a
metadata JSON, verify after the run). [`using-neuro-skills`](using-neuro-skills/SKILL.md) routes a request to the
matching skill.

| Skill | Use it for |
| --- | --- |
| [`using-neuro-skills`](using-neuro-skills/SKILL.md) | which skill covers which tool; open it at the start of any neuroimaging task |
| [`dcm2niix-bids`](dcm2niix-bids/SKILL.md) | DICOM to NIfTI with dcm2niix or heudiconv, BIDS naming, sidecar fields, field-map links, bids-validator |
| [`fmriprep-tool`](fmriprep-tool/SKILL.md) | fMRIPrep / sMRIPrep command lines per visit, completion checks, resume clean-up, XCP-D |
| [`freesurfer-tool`](freesurfer-tool/SKILL.md) | recon-all, SynthSeg, SAMSEG, stats tables, completion checks, longitudinal runs |
| [`nilearn-tool`](nilearn-tool/SKILL.md) | confounds, maskers, ROI time series, connectivity, seed maps, GLM with nilearn |
| [`fsl-tool`](fsl-tool/SKILL.md) | BET, FAST, FIRST, FLIRT/FNIRT, MCFLIRT, FEAT, MELODIC/FIX, topup, eddy, dtifit, bedpostx, probtrackx2, XTRACT |
| [`afni-spm-conn`](afni-spm-conn/SKILL.md) | AFNI, SPM, CAT12 and CONN batches, DCM, MNI normalization, group statistics |
| [`hcp-pipelines`](hcp-pipelines/SKILL.md) | HCP Pipelines stages, inputs and outputs, ICA-FIX, MSMAll, CIFTI, HCP diffusion and probtrackx |
| [`qsiprep-tool`](qsiprep-tool/SKILL.md) | QSIPrep runs (head-motion model, SDC, denoising) and QSIRecon specs per scan |
| [`mrtrix3-tool`](mrtrix3-tool/SKILL.md) | MRtrix3 preprocessing, CSD, ACT tractography with SIFT2, connectomes |
| [`dsi-studio-tool`](dsi-studio-tool/SKILL.md) | DSI Studio SRC/FIB, GQI, tracking, connectivity export |
| [`dipy-tool`](dipy-tool/SKILL.md) | DIPY gradient tables, denoising, masks, DTI/DKI maps, ROI statistics |
| [`mne-eeg-tool`](mne-eeg-tool/SKILL.md) | MNE-Python / EEGLAB / FieldTrip steps: reading, filtering, bad channels, ICA/ICLabel, epochs, spectra, ERPs, reports |
| [`wmh-segmentation`](wmh-segmentation/SKILL.md) | LST-AI, LST-LPA/LGA, BIANCA, nnU-Net WMH models, lesion masks and volumes |

## What a skill folder holds

Every folder is complete on its own; a skill names only files inside its own folder:
- `SKILL.md`: YAML front matter (`name`, `description`: when to use the skill), then the workflow (inventory,
  pre-flight checks, configure, run, QC, diagnose and recover) and, last, the optional CLI section;
- `references/`: details the agent reads when `SKILL.md` points to them, including
  `references/lessons.md` (the lesson rows for this skill's modalities, from the repository's shared lessons) and
  `references/lessons-index.md` (the rows per tool and topic by line number, so the agent opens only the rows it
  needs). Both are generated; do not edit them in a skill folder (see [Maintainers](#maintainers));
- `scripts/`: small standalone tools; the header of each script lists its usage and dependencies (most need only the
  Python standard library, the rest numpy / pandas / scipy / nibabel).

## Install

Pick one of the three ways. Start a new agent session afterwards. Keep the folder names unchanged (they must match
the `name` field).

### 1. Copy a skill folder

Copy one or more folders into the skills folder of your agent; nothing else from this repository is needed.

```bash
git clone --depth 1 https://github.com/Precision-Neurointelligence-Lab/UnifiedNeuroPrep.git unp-src
mkdir -p ~/.claude/skills
cp -r unp-src/skills/mri-preprocessing unp-src/skills/qc-review ~/.claude/skills/
```

| Agent | For you (all projects) | For one project |
| --- | --- | --- |
| Claude Code | `~/.claude/skills/<name>/` | `<project>/.claude/skills/<name>/` |
| Codex (CLI and IDE extension) | `~/.agents/skills/<name>/` | `<project>/.agents/skills/<name>/` |
| Cursor | `~/.cursor/skills/<name>/` (also reads `~/.agents/skills/`) | `<project>/.cursor/skills/<name>/` |

Cursor also reads `.claude/skills/` and `.codex/skills/` for compatibility ([Agent Skills](https://cursor.com/docs/skills),
checked 2026-12), so one copy can serve several agents; two copies of the same skill appear twice in Cursor's list.

### 2. Claude Code plugin

This repository is a Claude Code plugin marketplace (`.claude-plugin/marketplace.json`). In Claude Code:

```text
/plugin marketplace add Precision-Neurointelligence-Lab/UnifiedNeuroPrep
/plugin install unifiedneuroprep-skills@unifiedneuroprep     # all skills
/plugin install qc-review@unifiedneuroprep                   # or single skills, by folder name
```

From a shell: `claude plugin marketplace add Precision-Neurointelligence-Lab/UnifiedNeuroPrep`, then
`claude plugin install <plugin>@unifiedneuroprep`. Install either the bundle or single skills, not both (the skill
would load twice). Plugin skills are namespaced by the plugin (for example `/qc-review:qc-review`). Updates arrive
with `/plugin marketplace update unifiedneuroprep`.

### 3. With the UnifiedNeuroPrep CLI (optional)

From a clone of the repository (Python 3.11+, standard library only; Linux and macOS, Windows best effort):
```bash
./run.sh skills list                                   # the skills in this repository and their checks
./run.sh skills install --target all --dry-run         # show the plan, write nothing
./run.sh skills install --target claude                # or codex, cursor, all
./run.sh skills install --target cursor --scope user   # Cursor for all your projects (no rules)
./run.sh skills install --target all --scope project --project-dir /path/to/project
./run.sh skills check [--project-dir /path/to/project] # installed? up to date?
```

- It writes to the folders of the table above (`--scope user` is the default, except for `--target cursor`).
  Each skill folder is copied as it is (`--link` makes a symbolic link to this repository instead, so a `git pull`
  updates it; Windows always copies). A copy carries `.unifiedneuroprep-skill.json` with the version and a SHA-256
  hash of its files. Re-run `install` after a `git pull`.
- `--target codex --scope project` also writes a block between `<!-- unifiedneuroprep:start -->` and
  `<!-- unifiedneuroprep:end -->` in `<project>/AGENTS.md` that lists each skill with its `SKILL.md` path; text
  outside the markers is never changed. `--target cursor --scope project` also writes one rule per skill in
  `<project>/.cursor/rules/unifiedneuroprep-<name>.mdc` (`description` = the skill description,
  `alwaysApply: false`) for Cursor versions that read only rules.
- Duplicates: at user scope no Cursor copy is written when `~/.agents/skills/<name>/` already holds an identical copy
  (`duplicate ... not written`); `install` prints a `note:` line for each other pair that Cursor would list twice,
  and `check` shows it next to the Cursor row.
- An existing file or folder that differs is skipped (`SKIP`, exit code 1) unless you pass `--force`; an earlier
  copy written by the installer and not edited since is updated. `check` reports per target and skill `up to date`,
  `OUTDATED`, `MODIFIED` (edited after install), `DIFFERS` (not installed by this tool) or `not installed`.
- From inside this repository, `--scope project` needs an explicit `--project-dir` (`--project-dir .` installs into
  the repository itself).

## Use

Claude Code, Codex and Cursor discover a skill by its `description` and load it when a request matches (e.g.
"preprocess this BIDS folder", "download this OpenNeuro dataset", "review the QC flags of this run", "organize the
results into long and cross tables"); you can also name a skill (`/name` in Claude Code and Cursor, `$name` in Codex).
The agent asks you once for what it cannot detect: the input folder (for downloads: the source and the destination),
the output folder outside the input, the FreeSurfer license file when sMRI, fMRI, DWI or FLAIR regional analysis is
selected (free: https://surfer.nmr.mgh.harvard.edu/registration.html), and container image paths if the machine
cannot pull images.

Agents without a skill system read the same files as plain instructions: add a line such as `Before data transfer,
preprocessing, QC review or organization work, read skills/<name>/SKILL.md and follow it; read its references/ files
when the SKILL.md points to them.` to your `AGENTS.md`, or paste the relevant `SKILL.md` into the conversation and
keep `references/` and `scripts/` next to it. The scripts are ordinary command-line tools and work without any agent.

## Boundaries

The skills never upload data without your agreement, never send images to a model without your explicit selection,
and never treat a finished run as accepted quality: a researcher records accept / rerun / exclude. On a shared
cluster they follow the site's rules (heavy work in batch jobs, explicit time limits, nothing server-like on login
nodes). Keep raw data, phenotypes, licenses and derivatives outside the skill folders and the repository.

## Maintainers

`docs/LESSONS.md` is the single source of the lessons. After changing it, a skill's `description`, or the set of
skill folders, regenerate the lesson references of every skill and the plugin marketplace:
```bash
python3 tools/build_skill_refs.py           # writes skills/*/references/lessons.md, lessons-index.md, .claude-plugin/marketplace.json
python3 tools/build_skill_refs.py --check   # exit 1 when stale (also run by the tests)
```
Which lesson sections each skill receives is set in `SKILL_SECTIONS` in `tools/build_skill_refs.py`; add a new skill
folder there. `PYTHONPATH=src python3 -m unittest tests.test_skills_selfcontained` checks that every skill is
self-contained: generated files current, every relative path inside the skill folder, no repository path, `./run.sh`
only in the optional section, valid front matter.
