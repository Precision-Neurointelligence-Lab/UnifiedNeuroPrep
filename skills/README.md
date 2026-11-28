# Agent skills for UnifiedNeuroPrep

Four skills that teach a coding agent (Claude Code, Codex, Cursor, or any agent that reads Markdown instructions) how to
move, preprocess, review and organize neuroimaging data with the UnifiedNeuroPrep CLI. They hold the checks, decision tables
and lessons collected while preprocessing many public and clinical datasets; the CLI does the processing.

| Skill | Use it for | Drives |
| --- | --- | --- |
| [`data-transfer`](data-transfer/SKILL.md) | downloads (S3, OpenNeuro, DataLad, rclone remotes, Aspera portals, access-controlled archives), partial extraction of huge remote zips, network probing, verification, safe uploads | `rclone`, `aws`, `datalad`, `curl`, `ascp`; hands over to `./run.sh inventory` / `./run.sh dicom` |
| [`mri-preprocessing`](mri-preprocessing/SKILL.md) | sMRI and resting fMRI: pre-flight of raw BIDS, deciding what still needs processing, fMRIPrep + FreeSurfer, 13-atlas ROI/FC, FreeSurfer tables, failures and reruns, QC review | `./run.sh inventory`, `plan`, `run`, `qc`, `review`, `package`, `dicom`, `web` |
| [`qc-review`](qc-review/SKILL.md) | reviewing a finished dataset's QC for sMRI, fMRI, DWI, FLAIR and EEG: review worksheet of FAIL + picture-type CHECK flags, dataset-wide misfiring rules, numbers before pictures with a picture budget, verdicts recorded with how they were reached, NaN/Inf checks of delivered arrays, a reason for every left-out unit | `./run.sh qc`, `./run.sh review`, `<output>/qc_summary.json`, `<modality>/left_out.tsv` |
| [`mri-data-organization`](mri-data-organization/SKILL.md) | dataset overview, identity and visit checks, persistent IDs and indices, long/cross per modality, age and diagnosis at scan, checks of ROI data someone else processed, package completeness | `./run.sh inventory`, `./run.sh package`, `project.toml [phenotype]` |

Each skill folder has a `SKILL.md` (YAML front matter with `name` and `description`, then the instructions),
`references/` (details the agent reads when needed) and `scripts/` (small standalone tools; the header of each script
lists its usage and dependencies; most need only the Python standard library, the rest numpy / pandas / scipy /
nibabel).

## Before you start: the agent asks you only this

Every skill tells the agent to ask, once, for the few locations it cannot detect, and to write them into the study's
`project.toml` so later runs do not ask again:
1. the **input folder** (DICOM or BIDS; for downloads: the source and the destination);
2. the **output folder**, outside the input;
3. the **FreeSurfer license file**, only when sMRI, fMRI, DWI or FLAIR regional analysis is selected (free:
   https://surfer.nmr.mgh.harvard.edu/registration.html);
4. **container image paths**, only if the machine cannot pull images (offline cluster).
Everything else is detected: modalities and sessions (`./run.sh inventory`), the fMRI task label (you are asked only
if several rest-like tasks exist), container runtime, CPU and memory, Slurm availability and a short work directory.

## Install with one command

From the repository folder (Python 3.11+, standard library only; Linux and macOS, Windows best effort):
```bash
./run.sh skills list                                   # the skills in this repository and their checks
./run.sh skills install --target all --dry-run         # show the plan, write nothing
./run.sh skills install --target claude                # or codex, cursor, all
./run.sh skills install --target cursor --scope user   # Cursor for all your projects (no rules)
./run.sh skills install --target all --scope project --project-dir /path/to/project
./run.sh skills check [--project-dir /path/to/project] # installed? up to date?
```

| Target | `--scope user` (default, except `--target cursor`) | `--scope project` (`--project-dir`, default the current folder; default for `--target cursor`) |
| --- | --- | --- |
| `claude` (Claude Code) | `~/.claude/skills/<name>/` | `<project>/.claude/skills/<name>/` |
| `codex` (Codex CLI and IDE extension) | `~/.agents/skills/<name>/` | `<project>/.agents/skills/<name>/` plus a marked block in `<project>/AGENTS.md` |
| `cursor` | `~/.cursor/skills/<name>/`, no rules (Cursor rules are per project); not written when `~/.agents/skills/<name>/` already holds an identical copy | `<project>/.cursor/skills/<name>/` plus `<project>/.cursor/rules/unifiedneuroprep-<name>.mdc` |

- Each skill folder is copied (`--link` makes a symbolic link to this repository instead, so a `git pull` updates it;
  Windows always copies). A copy carries `.unifiedneuroprep-skill.json` with the version and a SHA-256 hash of its
  files.
- **What gets installed:** each skill's `SKILL.md`, its `references/` (rules and the skill's own lessons, e.g.
  `mri-preprocessing/references/lessons.md`) and `scripts/`, plus the repository's shared lessons for all modalities
  (`docs/LESSONS.md`, copied as `references/repo-lessons.md`, and its topic index `docs/LESSONS_INDEX.md`, copied as
  `references/repo-lessons-index.md`), so an agent working outside this repository still
  knows the problems met before. Re-run `install` after a `git pull`; a changed `docs/LESSONS.md` updates the copies.
- The Codex project block sits between `<!-- unifiedneuroprep:start -->` and `<!-- unifiedneuroprep:end -->` and
  lists each skill with its `SKILL.md` path; text outside the markers is never changed, and the block is replaced on
  the next install.
- Each Cursor rule (`description` = the skill description, `alwaysApply: false`, no `globs`) lets the agent attach it
  when a request matches; it points to the copied `SKILL.md`.
- Cursor loads Agent Skills (a folder with `SKILL.md` whose `name` matches the folder) from `.cursor/skills/` and
  `.agents/skills/` in a project and from `~/.cursor/skills/` and `~/.agents/skills/` for the user, and also reads
  `.claude/skills/` and `.codex/skills/` (both scopes) for compatibility, as documented on Cursor's
  [Agent Skills](https://cursor.com/docs/skills) page (checked 2026-12). At project scope the installer also writes
  one rule per skill, for Cursor versions that read only rules; rules are per project, so `--scope user` writes none.
- **Duplicates.** Because Cursor also reads the Codex folder (`.agents/skills/`) and the Claude Code folder
  (`.claude/skills/`), a skill installed for several agents can appear twice in Cursor's list. `install` prints a
  `note:` line for each such pair and `check` shows it next to the Cursor row. At user scope, when
  `~/.agents/skills/<name>/` already holds an identical copy (installed for Codex, also in the same run, e.g.
  `--target all --scope user`), no Cursor copy is written (`duplicate ... not written`), and `check` reports
  `up to date via the identical copy ...`. A differing copy is never replaced for this reason: the Cursor copy is
  then written and the duplicate is noted. Project scope always writes the Cursor copies and rules.
- An existing file or folder that differs is skipped (reported as `SKIP`, exit code 1) unless you pass `--force`.
  The exception is an earlier copy written by the installer and not edited since: it is updated. `check` reports
  per target and skill `up to date`, `OUTDATED` (earlier version), `MODIFIED` (edited after install), `DIFFERS`
  (not installed by this tool) or `not installed`.
- When you run it from inside this repository, `--scope project` needs an explicit `--project-dir` (use
  `--project-dir .` to install into the repository itself).

Claude Code, Codex and Cursor discover a skill by its `description` and load it when a request matches (e.g.
"preprocess this BIDS folder", "download this OpenNeuro dataset", "review the QC flags of this run", "organize the results into long and cross tables");
you can also name a skill explicitly (`/name` in Claude Code and Cursor, `$name` in Codex). Start a new agent session
after installing. Keep the folder names unchanged (they must match the `name` field).

## Use with other agents

Agents without a skill system read the same files as plain instructions:
- add a line to your `AGENTS.md` (many agents read it), for example:
  `Before data transfer, preprocessing, QC review or organization work, read skills/<name>/SKILL.md and follow it;
  read its references/ files when the SKILL.md points to them.`
- or paste the relevant `SKILL.md` into the conversation and keep `references/` and `scripts/` next to the repository.
The scripts are ordinary command-line tools (`python3 skills/mri-preprocessing/scripts/check_raw_bids.py --help`
style usage in each header) and work without any agent.

## Boundaries

The skills never upload data, never send images to a model without your explicit selection, and never treat a
finished run as accepted quality: a researcher records accept / rerun / exclude (`./run.sh review`). On a shared
cluster they follow the site's rules (heavy work in batch jobs, explicit time limits, nothing server-like on login
nodes). Keep raw data, phenotypes, licenses and derivatives outside the repository.
