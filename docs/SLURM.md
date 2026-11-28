# Run on a Slurm cluster

This page explains how UnifiedNeuroPrep submits, retries and reports Slurm jobs, and how to configure them. For operating a large study on a shared cluster (images, work folders, job caps, right-sizing, partitions, failures, transfers, a checklist), see the [HPC operations guide](HPC.md).

## Backend

`[execution].backend` is `"auto"` by default: when `sbatch` is on `PATH` and the command is not already running inside a Slurm job, `./run.sh run` (and `all`) submits jobs; otherwise routes run on this computer one after the other, as before. Set `"local"` or `"slurm"` to choose explicitly.

## How a submission works

1. The plan runs on the submitting host (pre-flight, left-out visits, blocked routes), then every ready route is split into units: one visit for sMRI, fMRI and FLAIR, one subject for DWI (QSIPrep processes a subject's visits together) and for EEG, the whole route for extensions. Complete units (run records with the current input fingerprints and no unfinished step) are skipped.
2. One job array per route (at most `max_concurrent` tasks at a time) runs the same local code for one unit per task inside its allocation; an EEG task runs `[slurm.eeg].subjects_per_task` subjects (default 8) in one call, and the finish job writes the EEG route index from their results, the same index, settings and manifest a whole-route run writes. Each task takes a per-unit lock, exits at once when its unit is complete or another running job owns it (an owner that only waits in the queue, such as a task requeued after preemption, does not keep the lock; its own requeue takes the lock back), and writes its outcome for the finish job. Files that a later run trusts are written to a temporary name and renamed.
3. A finish job (`--dependency=afterany`) classifies each task from its `sacct` state and logs. A failed task whose logs match the [failure-signature catalog](../src/unifiedneuroprep/data/failure_signatures.toml) (see [Failure triage](#failure-triage)) follows that signature's retry class; other tasks follow the rule in this item. Causes a rerun fixes are resubmitted automatically, at most 3 times per unit, each retry with 2 x the time (at most 47 h, or `[slurm].max_time`) and 1.5 x the memory: `TIMEOUT`, `OUT_OF_MEMORY`, `PREEMPTED`, `NODE_FAIL`, `BOOT_FAIL`, `CANCELLED` or no accounting record, and file-system errors (`Input/output error`, `Stale file handle`) after the unit's work folders are dropped. Tasks are submitted with `--requeue` (set `requeue = false` under `[slurm]` to turn it off). Data and workflow errors are never resubmitted; the unit goes to `<output>/<route>/left_out.tsv` with the reason and stays out of later runs until its input files change or you pass `./run.sh run project.toml --retry-failed`. When nothing is left to retry, the finish job writes the route indexes and left-out tables, collects QC, writes the packages and `<output>/logs/status_report.txt`. One run at a time writes these per project (a second finish job, `./run.sh qc` or `./run.sh package` waits for the lock files `<output>/.unifiedneuroprep/collect.lock` and `package.lock`, up to 3 h, then rebuilds from what is on disk; a finish job that times out leaves them to the other run and logs a warning).
4. Running `./run.sh run` again while jobs are queued submits nothing twice (the registry `<output>/.unifiedneuroprep/slurm/state.json` is checked against `squeue`). Nothing polls the queue; the finish job's bounded retry rounds are the only resubmissions.
5. If `sbatch` refuses an array part-way (for example a submit limit), the arrays it accepted stay in the registry and still get a finish job; the refused units are recorded as not submitted (`./run.sh status` lists them), a WARNING says so and `run` exits with code 1. Run `./run.sh run project.toml` again when there is room: it submits only those units, with their own finish job. If the finish job itself was refused, the next `run` submits one for the queued arrays that have none.

## Status and cancel

`./run.sh status project.toml` prints per route the units that are complete, queued, running, retrying, left out (with reasons) and not yet submitted, plus the job ids, and groups the failed units by cause with the suggested action; `./run.sh cancel project.toml` cancels this project's queued and running jobs. Job outputs are in `<output>/logs/slurm/`, the tool logs stay in `<output>/<route>/logs/`, and every submission, retry round, left-out unit and cancellation is summarised in `<output>/logs/processing_log.md` (see [Logs](RUNNING.md#logs)).

## Failure triage

`./run.sh triage project.toml` (`--json` for scripts) lists every failed unit (Slurm units retrying or left out, and visits whose run record says failed, also from local runs) grouped by signature, with the count, cause, recommended fix, retry class, the matching [docs/LESSONS.md](LESSONS.md) row and the log path.

The catalog holds about 50 known causes taken from the lessons and the tools' own messages: Slurm time, memory, preemption and node failures, file-system errors, container and job-environment problems, refused submissions, FreeSurfer, fMRIPrep / Nipype, QSIPrep / QSIRecon and MNE errors. Each has a retry class: `retry`, `retry-clean` (work folders dropped first), `retry-with-more-memory`, `retry-with-more-time` (all three retried with the usual larger request), `do-not-retry-data-problem` or `user-decision` (left out with the cause and the fix; fix it, then `./run.sh run project.toml --retry-failed`).

`--retry-failed` resubmits every left-out unit of the ready routes. To resubmit only some, add `--retry-route <route>`, `--retry-unit <label>` (both repeatable; a label is `sub-01`, `sub-01_ses-1` or `fmri:sub-01:ses-1`) or `--retry-file <file>` (one label per line; a `left_out.tsv` or a copy with only the rows you chose works too). Other left-out units stay out; units that were never submitted are submitted as usual.

Rows are tried in order and the first match wins, with one exception: a data failure the run ended with (a FreeSurfer Talairach failure; catalog key `overrides`) wins over log lines a plain rerun would answer ("Killed", memory, time limit), so it is never retried; recon-all's own second try inside the run, followed by the next steps, does not count (`cleared_by`). A task Slurm stopped itself (time, memory, preemption, node) is always retried, and a failure no signature matches keeps the rule in [How a submission works](#how-a-submission-works). `python -m unifiedneuroprep.triage --log <file>` matches one log by hand. The assistant's `explain_failure` tool reports the same signature.

## Dry run

`./run.sh run project.toml --dry-run` writes the job scripts, task lists, a `submit.sh` with every `sbatch` command and a `summary.json` into `<output>/.unifiedneuroprep/slurm/dry_run/`, and prints the arrays (tasks, CPUs, memory, time), the finish job's dependency and the account, partition, QOS and constraint they use. Nothing is submitted and the registry is not changed; it works without Slurm too (queued jobs are then not checked).

## Cluster profiles

A profile is a reusable set of `[slurm]` keys: account, a partition or list of partitions, QOS, constraint, setup lines, retry caps and per-route `cpus` / `mem_gb` / `time`. Define profiles under `[slurm.profiles.<name>]` or in one shared file per cluster (`profiles_file = "cluster-profiles.toml"` with `[profiles.<name>]` tables; see [the example](../examples/cluster-profiles.toml)) and select one with `profile = "<name>"`; keys set directly under `[slurm]` override the profile's.

With a project, `./run.sh doctor project.toml` checks the configured partitions and constraint features with `sinfo` and the account and QOS with `sacctmgr` (read-only, 15 s timeout each) and reports FAIL with the names you may use instead; a missing command or a slow scheduler is a WARN.

## Default requests per unit

Per-unit requests (from the source HPC pipelines; override any value under `[slurm.<route>]`):

| Unit | CPU | Memory | Time |
| --- | --- | --- | --- |
| sMRI or fMRI visit (fMRIPrep) | 8 | 64 GB | 20 h |
| DWI subject | 8 | 32 GB, 64 GB with connectomes | QSIPrep 8 h + QSIRecon 24 h when configured + atlas matrices 3 h |
| FLAIR visit (LST-AI) | 8 | 24 GB | 16 h |
| EEG task (`subjects_per_task` subjects, default 8) | 1 | 8 GB (12 GB with `source = true`) | 2 h per 8 subjects |
| Extension route | 4 | 16 GB | 24 h |
| Finish job (retries, QC, packages) | 1 | 8 GB | 12 h |

## `[slurm]` keys

Nothing in `[slurm]` is required. Optional keys:

- `account`, `partition` (a name or a list), `qos`, `constraint`
- `profile`, `profiles`, `profiles_file` ([Cluster profiles](#cluster-profiles))
- `max_concurrent` (default 50), `max_array_size` (default 1000; longer lists become several arrays)
- `max_retries` (0-3, default 3), `max_mem_gb` (cap for enlarged retries)
- `max_time`: the longest time a job may request (your partition's limit; a good cluster-profile key). Every request is capped at it, an EEG task holds fewer subjects so its derived time fits, and enlarged retries stay at or below it (and below 47 h). Without it, `run` asks `sinfo` once for the time limit of the configured partitions (the smallest) or of the default partition.
- `extra_args` (other `sbatch` options, e.g. `["--requeue"]` or a constraint)
- `setup` (shell lines run first in every job, e.g. `["module load apptainer"]`)
- per-route tables `[slurm.smri]`, `[slurm.fmri]`, `[slurm.dwi]`, `[slurm.flair]`, `[slurm.eeg]`, `[slurm.finish]` with `cpus`, `mem_gb` and `time`; `[slurm.eeg]` also takes `subjects_per_task` (default 8)

Inside a task the tools use every CPU the task requested (`SLURM_CPUS_PER_TASK`), so raising `cpus` is enough; an explicit `[execution].max_threads` still wins. `./run.sh plan` and `./run.sh doctor project.toml` show the threads each route's tasks use.

Jobs inherit the submitting shell's environment, so load the container runtime before `./run.sh run` or list it in `setup`. Compute nodes may have no internet access even when the login node has it: with Apptainer, build each image once as a `.sif` and set its path in `[images]`.

## Work folders

With `[execution].work_dir`, each route works in `<work_dir>/<route>/<token>/`, where the token is 8 hexadecimal characters from the project's output path and name. Two projects that share a `work_dir` therefore never use or clear each other's folders, even with the same subject labels. Folders made by older versions directly under `<work_dir>/<route>/` are not reused; remove them by hand when no job of the project runs. Work folders record the input paths they were made for (`.unifiedneuroprep_inputs.json`). When the BIDS folder, the output or a staged input copy moves, the next run of that visit or subject clears its stale work folder before starting, so tool caches never point at a vanished path.
