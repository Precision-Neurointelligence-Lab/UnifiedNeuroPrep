# Running UnifiedNeuroPrep on a shared Slurm cluster

This guide is for running a study of hundreds or thousands of visits on a shared Slurm cluster. It builds on [Run on a Slurm cluster](SLURM.md), which explains the mechanics: one job array per route, a dependent finish job, bounded retries and the registry. This guide covers how to operate that at scale without wasting allocation, losing results or annoying the other users of the cluster.

How to read it:

- Every recommendation names the `project.toml` key or `./run.sh` command that implements it, or links the row of [LESSONS.md](LESSONS.md) it comes from. Rows there have no anchors, so a link points to the section and names the row by its first words and source tag, for example [L: memory request far above use (PL 8)](LESSONS.md#scheduling-reruns-and-job-scripts).
- **Manual** marks a step the public code does not do for you. Do it by hand or in your own job scripts.
- Partition names below are placeholders: `normal` for a general partition, "preemptible partition" for an owners-style partition where your jobs can be stopped when the owners need the nodes. Use the names, limits and storage your site documents.
- To see the job scripts and `sbatch` options a project would submit, run `./run.sh run project.toml --dry-run`; it renders them without submitting anything. Partition, account and similar site settings can live in a cluster profile in `project.toml`, so every project on that cluster uses the same ones.

## 1. Before the first big run

| Step | How | Notes |
| --- | --- | --- |
| Check the installation | `./run.sh doctor`, then `./run.sh doctor project.toml` (`--json` for scripts; exit code 1 on a FAIL) | Read-only. Checks the container runtime, every image in `[images]`, the FreeSurfer license, free disk space in the output, `work_dir` and temporary folders, the work path length and whether `sbatch`, `squeue` and `sacct` exist (status and retries need all three). |
| Check what a compute node sees | **Manual:** run the same `./run.sh doctor project.toml` once inside a short interactive allocation (request an explicit time limit) | The doctor runs on the host where you start it. Compute nodes can lack internet access, mount other file systems or load other modules. Inside a job it reports Slurm as INFO. |
| Pilot | **Manual:** run a project with a handful of visits (a small BIDS copy or symlinked subset, with its own output) before the whole study | A pilot shows real time and memory per visit (section 2), confirms that templates and licenses are found on the compute nodes, and costs little when something is wrong. |

### Container images: build once on shared storage

Set every image in `[images]` to a `.sif` file on storage that all compute nodes can read, for example `fmriprep = "<shared-software>/fmriprep-25.1.3.sif"`. Fetch it once with `./run.sh images fetch project.toml --write-config` (on demand: only the images of routes that will run; pulled, verified and named in `[images]`), or build it by hand with `apptainer build fmriprep-25.1.3.sif docker://nipreps/fmriprep:25.1.3`. A `docker://` reference makes each job pull the image into the Apptainer cache on first use. With 50 tasks starting at once, that means 50 concurrent pulls, and it fails on nodes without registry access. The doctor marks such a reference WARN with the exact `images fetch` command when a route that will run needs it.

A local `.sif` file also pins the route. Its SHA-256 goes into the package manifest, which raises the [reproducibility level](REPRODUCIBILITY.md) to 3. Load the runtime in every job with `[slurm].setup`, for example `setup = ["module load apptainer"]`. Jobs also inherit the environment of the shell that ran `./run.sh run`.

### FreeSurfer license

Set `[tools].fs_license` to a file on shared storage that is readable from compute nodes. UNP mounts it read-only into the fMRIPrep and QSIPrep containers. The doctor checks it on the submitting host only. A path under a home folder that compute nodes do not mount fails inside the job.

### Work folders: fast scratch, one per project, never reused across input paths

- **Where.** By default work goes to `<output>/<route>/work`. For a large study, set `[execution].work_dir` to a short path on the cluster's fast scratch file system that every compute node mounts (for example `<fast-scratch>/<user>/unp-work/<project>`). It must persist across jobs: a retry after a time-out or preemption resumes from the visit's work folder.
- **Avoid node-local temporary storage for work.** When the default path is too long for FreeSurfer, the plan can choose a private short folder under the system temporary directory. On compute nodes that folder is often node-local and deleted at job end, so a retry starts over. Check the `work` path that `./run.sh plan` prints, and set `work_dir` on shared scratch instead ([L: "mris_expand midthickness path" plan block](LESSONS.md#scheduling-reruns-and-job-scripts)).
- **One folder per visit.** Visit routes work in `<work_dir>/<route>/<token>/sub-<label>_ses-<label>`; DWI works in one folder per subject. `<token>` is 8 hexadecimal characters derived from the project's output path and name (the `work` path in `./run.sh plan` shows it). Each folder records the input paths it was made for in `.unifiedneuroprep_inputs.json`. When the BIDS folder, the output or a staged input copy moves, the next run clears the stale folder before starting ([L: "must be ... an existing file" after a staged copy vanished](LESSONS.md#scheduling-reruns-and-job-scripts)). Do not work around this by copying work folders between projects.
- **Projects can share a `work_dir`.** Each project works under its own token folder and only creates, reuses and clears folders there, so two projects with the same subject labels no longer clear each other's folders. Folders made by older versions directly under `<work_dir>/<route>/` are not reused; delete them by hand once no job of that project runs.
- **Freeze inputs.** Do not move or edit the BIDS folder while jobs run. A preempted task that restarts would see different inputs ([L: inputs or metadata change after a run starts (PL 2)](LESSONS.md#inputs-and-study-design)). UNP fingerprints the inputs and reruns a visit from scratch when they changed.

### TemplateFlow templates (manual)

fMRIPrep and QSIPrep read standard templates through TemplateFlow and download any template the image does not already contain. On compute nodes without internet access that download fails. When many tasks download at the same time, they can race on one cache. UNP does not manage a TemplateFlow cache:

1. Let the pilot run on a compute node and search its tool logs (`<output>/<route>/logs/`) for TemplateFlow downloads or errors.
2. If templates are fetched, fill one shared TemplateFlow folder once from a host with network access, and make it visible in the container. UNP runs Apptainer with `--cleanenv`, so host variables do not reach the tool ([L: containers started with a clean environment (PL 22)](LESSONS.md#scheduling-reruns-and-job-scripts)). Apptainer still passes `APPTAINERENV_*` variables and honours `APPTAINER_BIND`, for example `setup = ["export APPTAINERENV_TEMPLATEFLOW_HOME=<shared>/templateflow", "export APPTAINER_BIND=<shared>/templateflow"]`. Check your runtime's documentation for the exact variable names of your version.
3. Never substitute a study image for a missing standard template ([ASSETS.md](ASSETS.md)).

### Quotas and file counts (manual)

The doctor reports free space but not quotas or file-count (inode) limits. Check both with your site's quota command before the run:

- An fMRIPrep plus FreeSurfer work folder holds tens of GiB and many thousands of small files per visit. Peak work use is roughly `max_concurrent` x the per-visit size, because each visit's folder stays until you remove it (section 5). Measure one visit in the pilot (`du -sh` and a file count of its work folder) and multiply.
- Outputs grow by the derivatives of every visit. Packages are tar archives under `<output>/packages/`: a few large files instead of many small ones.
- Keep the project output, work folders and packages off home folders. Their I/O is heavy, and home quotas are small.

## 2. Sizing the jobs

### Units, arrays and the job count

`./run.sh run` splits each ready route into units:

| Unit | Routes |
| --- | --- |
| one visit | sMRI, fMRI, FLAIR |
| one subject (all of that subject's visits) | DWI |
| one subject (EEG: `[slurm.eeg].subjects_per_task` subjects per array task, default 8) | EEG |
| the whole route | extensions |

Every pending unit becomes one array task (EEG: a group of subjects). `[slurm].max_array_size` (default 1000) splits longer lists into several arrays. `[slurm].max_concurrent` (default 50) is the `%N` throttle: how many tasks of one array run at a time. Units that are already complete, queued or left out are not submitted again. `./run.sh plan` shows the visits per route and the per-unit request.

**Job caps.** Most clusters limit how many jobs one user or account may have queued, and every array task counts as a job. `max_concurrent` limits running tasks only. It does not reduce how many tasks are submitted. UNP has no automatic batching under a submit limit, so check before `./run.sh run` (**manual**):

- Add up the pending units of all ready routes (each route's visit count in `./run.sh plan`, minus visits already complete) and compare the total with your limit (`sacctmgr show assoc user=$USER` or your site's documentation), counting the jobs you already have queued.
- If the total exceeds the room, submit fewer routes at a time: list only some routes in `[project].modalities`, and add the next route after the finish job reported. Adding a route later never resubmits completed units of the others. A single route larger than the room needs a temporary limit increase or a split into separate projects.
- If `sbatch` refuses an array part-way, UNP keeps the accepted arrays in the registry and still submits their finish job. The refused units are recorded as not submitted: `run` prints a WARNING with sbatch's message and exits with code 1, and `./run.sh status` lists them as pending. Run `./run.sh run project.toml` again when there is room. It submits only those units, with their own finish job, and never the accepted ones again. If the finish job itself was refused, that next `run` also submits a finish job for the queued arrays that have none. Check every submission's result rather than assuming it went through ([L: at the account submit limit, chain-stage `sbatch` calls fail (PL 22)](LESSONS.md#scheduling-reruns-and-job-scripts)).

### Default requests and where to change them

| Route | CPUs | Memory | Time | Key |
| --- | --- | --- | --- | --- |
| sMRI, fMRI (one visit) | 8 | 64 GB | 20 h | `[slurm.smri]`, `[slurm.fmri]` |
| DWI (one subject) | 8 | 32 GB, 64 GB with connectomes | 8 h QSIPrep + 24 h QSIRecon (when configured) + 3 h matrices | `[slurm.dwi]` |
| FLAIR (one visit) | 8 | 24 GB | 16 h | `[slurm.flair]` |
| EEG (one task of `subjects_per_task` subjects, default 8) | 1 | 8 GB, 12 GB with `source = true` | 2 h per 8 subjects | `[slurm.eeg]` |
| Finish job | 1 | 8 GB | 12 h | `[slurm.finish]` |

Each table takes `cpus`, `mem_gb` and `time`; `[slurm.eeg]` also takes `subjects_per_task`. The defaults are deliberately generous. EEG runs as array tasks of a few subjects each, so a task's time (2 h per 8 subjects) no longer grows with the study. Set `[slurm].max_time` to your partition's longest time (a cluster profile is a good place); without it, `run` asks `sinfo` for the configured partitions' limit. Every request is capped at that limit, and an EEG task then holds fewer subjects so that its derived time fits. The output index, settings and manifest are the same as from one whole-route run.

### Right-size from finished jobs

Over-sized requests wait longer in the queue and block backfill. Under-sized ones cost a retry. After the pilot, or after the first 20 or more units of a route have finished:

```bash
sacct -j <array id> --format=JobID,State,Elapsed,MaxRSS,NodeList -P --units=G
```

MaxRSS is reported on the `.batch` step of each task. Use completed tasks only. Then:

- set `mem_gb` to about 1.5 x the largest MaxRSS + 2 GB, and `time` to about 2 x the longest finished task ([L: memory request far above use (PL 8)](LESSONS.md#scheduling-reruns-and-job-scripts));
- set them under `[slurm.<route>]`. New values apply to the next submission. Units already queued keep their request.

An out-of-memory or time-out after lowering is an infrastructure failure, not a data problem. The finish job retries it automatically with 1.5 x the memory and 2 x the time, at most `[slurm].max_retries` times (default 3), capped by `[slurm].max_time` (default 47 h, and never above the partition limit `sinfo` reports) and `[slurm].max_mem_gb`. Set those caps to your partition's limits so an enlarged retry is never refused.

Further rules from the lessons:

- Visits of very different size (for example many BOLD runs, or high-resolution DWI) do not share one good request. Keep the generous default for such a study, or run the large ones as a separate project with their own `[slurm.<route>]` ([L: visits of very different size share one array request (PL 8)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- To lower the request of tasks that are still pending, use `scontrol update` on the pending task range, one field per call, and verify with `squeue` (**manual**; [L: `scontrol update` on a pending array is refused or silently ignores fields (PL 8, 11)](LESSONS.md#scheduling-reruns-and-job-scripts)). Never cancel and resubmit pending jobs to "refresh" them.

### Threads and memory inside a task

UNP sizes the tool from the task's own allocation:

- threads = the CPUs Slurm gives the task (`SLURM_CPUS_PER_TASK`), or `[execution].max_threads` when you set it (an explicit value wins; outside Slurm the default is at most 8);
- fMRIPrep `--omp-nthreads` = half of the threads above 4;
- the memory passed to the tool = 80 % of the job's memory request, with fMRIPrep `--low-mem` below 16 GiB.

Raising `[slurm.<route>].cpus` is enough: the tools use every CPU of the task. Leave `[execution].max_threads` unset on Slurm; a value below `cpus` leaves CPUs idle, and `./run.sh plan` and `./run.sh doctor project.toml` show the threads each route's tasks use and flag that case. Leave `[execution].memory_gb` unset on Slurm, since the job's request is detected. More CPUs per visit shorten a visit less than proportionally. On a fixed core budget, more concurrent visits at 8 CPUs usually finish a study sooner than fewer visits at 16. Confirm with `sacct` on your own pilot.

### Merge tiny jobs

A task that runs for seconds waits in the queue longer than it runs and loads the scheduler. Aim for at least 10-30 minutes of work per task ([L: thousands of tasks ran for seconds (PL 30)](LESSONS.md#scheduling-reruns-and-job-scripts)). UNP's units already follow this rule. One visit task runs the tool, its per-visit features and QC in the same allocation. EEG runs 8 subjects per task by default (`[slurm.eeg].subjects_per_task`), extensions one job per route. Units with nothing left to do are not submitted. If you add your own steps (**manual**), run them over many visits per job, never one job per file.

## 3. Partitions, preemption and sharing

### Choosing partitions

Set `[slurm].partition` (one name, or a comma-separated list such as `normal,<preemptible>` that Slurm may use in any order), plus `account` and `qos` where your site needs them. Other `sbatch` options go into `[slurm].extra_args`. Lessons about multi-partition jobs:

- A submit limit on one listed partition can refuse the whole job although another partition has room. Resend without the limited partition ([L: a submit limit that belongs to one partition (PL 28)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- Slurm can hold a multi-partition job back because of one partition's limit ([L: pending multi-partition jobs do not start for days (PL 99)](LESSONS.md#scheduling-reruns-and-job-scripts)). A partition removed from pending tasks is never added back ([L: pending tasks stay on a secondary partition (PL 54)](LESSONS.md#scheduling-reruns-and-job-scripts)).

### Pending too long (manual)

UNP never moves or resubmits pending jobs. Waiting in the queue is normal ([L: an assistant spends hours polling the queue (PL 73)](LESSONS.md#scheduling-reruns-and-job-scripts)). Act only when `squeue -j <array id> -o "%i %P %r"` shows a limit as the reason for many hours, for example a partition or account limit while another partition has room:

1. Move the pending task range with `scontrol update jobid='<array>_[<range>]' partition=<other>`, in small ranges. Verify with `squeue`.
2. Give the original partition back later in the same way, without cancelling.
3. Never cancel and resubmit to jump the queue. Never run `./run.sh run` again because jobs are pending: it submits nothing new.

### Preemption and requeue-safe outputs

Array and finish jobs are submitted with `--requeue` by default (`[slurm].requeue = true`). A task stopped by preemption or a node failure goes back to the queue. If it ends as `PREEMPTED` or `NODE_FAIL`, the finish job retries it. This is safe because:

- each task takes a per-unit lock and exits at once when a live job already owns the unit or the unit is complete;
- files a later run trusts are written to a temporary name and renamed, so a kill never leaves a half-written file that looks finished ([L: a later run trusts a file because it exists (PL 31)](LESSONS.md#scheduling-reruns-and-job-scripts));
- a unit counts as complete only from its run records with the current input fingerprints. The tool resumes from the visit's work folder, so keep `work_dir` persistent (section 1).

Two manual rules:

- Never edit or `git pull` the UnifiedNeuroPrep checkout that queued or running jobs use. Each task loads the code when it starts, so one study would mix versions. Update between studies, or use a separate checkout for the next study ([L: a running job dies with "unexpected EOF" after its script was edited (PL 22)](LESSONS.md#scheduling-reruns-and-job-scripts)). UNP regenerates its own job scripts under `<output>/.unifiedneuroprep/slurm/jobs/` atomically at every submission.
- Start each project's `./run.sh run` from a clean shell with only that project's modules and variables. Jobs inherit the submitting environment ([L: a relay job carries one study's environment into the others (PL 100)](LESSONS.md#scheduling-reruns-and-job-scripts)).

### Slow or faulty nodes (manual)

Each task log in `<output>/logs/slurm/` starts with `host=<node> job=<id> unit=<unit>`, and `sacct ... --format=JobID,NodeList,Elapsed,State` gives the same per task.

- **Find them.** Group `Elapsed` and failures by node or node class. Act only on clear evidence, for example about 2 x the median time over many tasks, or many tasks failing on one node while the same visits succeed elsewhere.
- **Steer away.** Use the scheduler's supported mechanism through `[slurm].extra_args`. A hardware constraint (`["--constraint=<feature expression>"]`) works where nodes advertise features. `--exclude` works only where the site allows it.
- **Report broken nodes.** Report a broken node (container mount failures, hangs at container start) to your cluster's support with job ids, node names and times ([L: many tasks of one step fail on a single machine (PL Reruns 14)](LESSONS.md#scheduling-reruns-and-job-scripts)). Time-outs on slow nodes are infrastructure, and the automatic retry handles them ([L: about 1 % of visits time out on slow machines (PL 11)](LESSONS.md#scheduling-reruns-and-job-scripts)).

### Fair share on shared and lab partitions (manual)

- Your footprint is `max_concurrent` x `cpus` per route that runs at the same time. On a partition shared with your group, agree on a core share and set `max_concurrent` to stay inside it, for example 4 concurrent 8-CPU visits for a 32-core share.
- Check your standing with `sshare` and the queue with `squeue`. A burst of first jobs on a slow file system also raises file-system errors, so start with a modest `max_concurrent` ([L: a burst of file-system errors (PL 82)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- Right-size before scaling up (section 2). Accurate requests are the most effective courtesy to other users.

## 4. Failures, retries and left-out units

### What the finish job decides

The finish job (`--dependency=afterany` on the arrays) classifies every ended task from `sacct` and its logs:

| Kind | Examples | What UNP does |
| --- | --- | --- |
| Infrastructure | `TIMEOUT`, `OUT_OF_MEMORY`, `PREEMPTED`, `NODE_FAIL`, `BOOT_FAIL`, `DEADLINE`, `CANCELLED`, no accounting record. Also a `FAILED` task whose logs show out of memory, the time limit, "resource temporarily unavailable" or a FreeSurfer stats file cut short by a kill. | Retries automatically in a new array with 2 x time and 1.5 x memory, at most `[slurm].max_retries` times |
| File-system error | `Input/output error`, `disk I/O error`, `Errno 108`/transport endpoint, `Stale file handle` | Drops that unit's work folders, then retries the same way |
| Data or workflow error | anything else, including a task that exited 0 without complete results | Never retried automatically. The unit goes to `<output>/<route>/left_out.tsv` with the reason and the log path, and stays out until its inputs change or you pass `--retry-failed` |
| Retries used up | still infrastructure after `max_retries` | Left out with "still failing after N automatic retries" |

When nothing is left to retry, the finish job writes indexes, left-out tables, QC, packages and `<output>/logs/status_report.txt`.

### Data problem or infrastructure?

Exclude a unit only when the evidence shows the data cause the failure: a truncated or empty file, too few volumes, a crash that the data reproduce, or a FreeSurfer failure on a poor T1w that a person has looked at. Time-outs, slow nodes, preemption, hangs and out-of-memory are infrastructure. Give them more time or memory and retry. Never exclude them ([L: a failure is excluded although the data are fine (PL 7)](LESSONS.md#scheduling-reruns-and-job-scripts)).

The automatic rule never excludes for infrastructure, but a `left_out.tsv` row still needs a person:

1. Read the reason. Use `./run.sh status project.toml` (reasons grouped per route), `<output>/<route>/left_out.tsv`, the log path in its evidence column, or ask the project assistant (`./run.sh ask project.toml "Why did sub-01 fail in fmri?" ...` uses its `explain_failure` tool).
2. **"Still failing after N automatic retries"** is infrastructure that outgrew the caps. Raise `[slurm.<route>]` or `max_time`/`max_mem_gb`, then run `./run.sh run project.toml --retry-failed`.
3. **"retry not submitted: sbatch refused"** means the retry hit a submit limit. Run `--retry-failed` when there is room.
4. **A data or workflow error.** Check the inputs (section 1 of [LESSONS.md](LESSONS.md#inputs-and-study-design)). If the cause is fixable (a header fix in a working copy, a pre-flight code you accept with `[execution].accept_preflight`), fix it, and changed inputs are picked up automatically. If the cause looks like an unrecognised infrastructure problem, retry once with `--retry-failed`. A failure that repeats the same way stays left out with its evidence. Record the decision with `./run.sh review project.toml --modality <route> --target <visit label> --decision exclude --note "<cause and evidence>"`.

`--retry-failed` alone resubmits every left-out unit of the ready routes. To retry only the rows you have checked, add `--retry-route <route>`, `--retry-unit <label>` (both repeatable; `sub-01`, `sub-01_ses-1` or `fmri:sub-01:ses-1`) or `--retry-file <file>` (one label per line, or a copy of `left_out.tsv` with only the chosen rows). The other left-out units stay out. Problems found after processing (motion, a failed registration in an otherwise complete visit) are not exclusions. The visit stays in the outputs, and the QC review records the problem ([L: a problem found after processing is handled by deleting the data (PL rule 0)](LESSONS.md#review-packaging-and-delivery)).

### Cleaning before a resubmit

What UNP cleans by itself:

- When a visit's inputs changed, its run folder is removed: FreeSurfer is never resumed from other images.
- After a file-system error, the unit's work folders are dropped before the retry.
- A work folder made for other input paths is cleared.

**Manual:**

- A unit that hangs (CPU idle, log silent) or fails the same way on resume because of a damaged tool cache: remove its work folder `<work_dir>/<route>/<token>/sub-<label>_ses-<label>` (DWI: `<work_dir>/dwi/<token>/sub-<label>` and its `_recon` folders) before `--retry-failed`.
- Never clean a unit whose job is still queued or running. Check `./run.sh status` first.
- Save results you want to keep before cleaning ([L: reusable results are lost when a failed attempt is cleaned (PL 6)](LESSONS.md#review-packaging-and-delivery)).
- Resume after time-out, out of memory, preemption or node failure. Start from scratch when inputs changed after the visit started ([L: a rerun resumes when it should start over (PL Reruns 1, 3, 7)](LESSONS.md#review-packaging-and-delivery)).

### Never submit twice

- `./run.sh run` checks the registry `<output>/.unifiedneuroprep/slurm/state.json` against `squeue` and submits only units that are neither complete, queued, running nor waiting for the finish job. Running it again is safe, and it prints "Nothing new to submit" when that is the case.
- Never `sbatch` the generated `task.sh` or `finish.sh` by hand, and never start a second copy of a project from another checkout or output folder with the same input. Before any manual submission, check `./run.sh status project.toml` and `squeue -u $USER`.
- The per-unit lock stops two tasks from processing one unit at once ([L: two tasks process the same item at once (PL 123)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- `./run.sh cancel project.toml` cancels this project's queued and running jobs. After a bulk cancel, confirm with `sacct` that everything stopped ([L: bulk Slurm commands act only partly (PL 22)](LESSONS.md#scheduling-reruns-and-job-scripts)).

### No busy polling

Nothing in UNP polls the queue. The finish job waits through a dependency, and each retry round submits new arrays with a new finish job. After `./run.sh run`:

- Note the job ids it prints and stop. Check `./run.sh status project.toml` when you need to know, at most every few minutes and never in a loop. Read `<output>/logs/status_report.txt` and `<output>/logs/processing_log.md` after the finish job ([L: an assistant spends hours polling the queue (PL 73)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- **Manual:** to run your own step after the study, chain it with `--dependency` on the project's last finish job, not on the first. A retry round submits a new finish job, so a step chained on the first one starts before the retries end. `./run.sh status` lists the current jobs. A step that starts by checking that no job of the project is queued or running is safest ([L: post-processing starts while later-submitted arrays are still running (PL 60)](LESSONS.md#scheduling-reruns-and-job-scripts)).

## 5. Storage, packages and transfer

### Packages and checksums

The finish job, or `./run.sh package project.toml`, writes one archive per route under `<output>/packages/<route>/`. Each comes with a `manifest.json` holding the archive's SHA-256, provenance and reproducibility level. Add `--shareable` to rewrite local paths, user and host names in text records before handing a package outside your group ([REPRODUCIBILITY.md](REPRODUCIBILITY.md#shareable-packages)). UNP never uploads anything. Transfer is **manual**:

- Copy packages with a resumable tool inside a job with an explicit time limit, and continue in a follow-up job when the copy outlasts it ([L: uploads or long transfers exceed the job time limit (PL 21)](LESSONS.md#scheduling-reruns-and-job-scripts)). Do not run long transfers on login nodes.
- After the copy, verify by checksum, not size: recompute SHA-256 at the destination and compare it with `manifest.json`. A size-only check passes a replaced file of the same size ([L: a replaced file of the same size passes the upload check (PL 41)](LESSONS.md#scheduling-reruns-and-job-scripts)). Treat an absurd transfer rate as a failed read ([L: a transfer reports success but the data are wrong (PL 23)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- Do not change files while their upload runs. Start the upload only after the finish job has written the packages ([L: a delivery upload runs while a later step still rewrites the staging (PL 110b)](LESSONS.md#scheduling-reruns-and-job-scripts)).
- After downloading raw data, test every compressed image (`gzip -t`) before processing ([L: a source file is 0 bytes or truncated (PL 11)](LESSONS.md#inputs-and-study-design)).

### Freeing space (manual)

Delete in this order, and only after the step before it is verified:

1. **Work folders of complete units.** `<work_dir>/<route>/<token>/sub-<label>_ses-<label>` is not read again once `./run.sh status` reports the unit complete; completion comes from the run records, not the work folder. Remove the work folders of complete units to free quota and file counts. Keep those of units that are left out or still running, because a retry resumes from them. UNP already removes each fMRIPrep visit's temporary run folder after merging it into the derivatives.
2. **Local copies of delivered packages.** Remove these only after the destination copy passed the checksum check and the index paths resolve in the delivered copy. Never delete while a check fails ([L: the index lists image paths that are not in the delivered package (PL 59)](LESSONS.md#review-packaging-and-delivery)). After replacing single visits in a delivery, also update and verify the local copy ([L: after replacing a visit in the delivered copy (PL 128)](LESSONS.md#review-packaging-and-delivery)).
3. **Raw input.** Raw data may go only when every route has processed it, the outputs are delivered and verified, and a copy stays at the source or on non-purged storage. Scratch file systems often purge by age. Keep the original elsewhere, and never refresh file times to dodge a purge policy ([L: downloads keep the source modification times (PL 23)](LESSONS.md#scheduling-reruns-and-job-scripts)).

When adding visits to a study that was already delivered, rebuild tables from the delivered ones and only add rows. A rebuild from files still on disk loses visits whose local copies were freed ([L: a combined summary loses previously processed sessions (PL 24)](LESSONS.md#inputs-and-study-design)).

## 6. Checklist

| When | Check | Setting, command or source | Automated? |
| --- | --- | --- | --- |
| Before | Installation and project checks pass | `./run.sh doctor`, `./run.sh doctor project.toml` | yes |
| Before | Doctor also passes inside a compute-node allocation | `./run.sh doctor project.toml` in a short interactive job | manual |
| Before | Images are `.sif` files on shared storage, not `docker://` | `[images]`; doctor WARN | manual (doctor warns) |
| Before | Runtime loaded in every job | `[slurm].setup` | yes, once set |
| Before | FreeSurfer license readable from compute nodes | `[tools].fs_license` | manual (doctor checks submit host) |
| Before | `work_dir` on persistent fast scratch and short; each project uses its own token folder in it | `[execution].work_dir`; work path in `./run.sh plan` | manual (token folder: yes) |
| Before | Stale work folders cleared when input paths change | `.unifiedneuroprep_inputs.json` | yes |
| Before | TemplateFlow templates available offline | pilot logs; `APPTAINERENV_*` in `[slurm].setup` | manual |
| Before | Quota and file-count room for `max_concurrent` work folders plus outputs | site quota command; pilot `du` | manual |
| Before | Pilot of a few visits finished | small project | manual |
| Sizing | Pending units plus queued jobs below the submit limit; refused units submitted by the next `run` | `./run.sh plan`; `[project].modalities` per submission; `./run.sh status` | manual (recovery: yes) |
| Sizing | Requests right-sized from finished tasks | `sacct ... Elapsed,MaxRSS`; `[slurm.<route>]` | manual |
| Sizing | Requests and retry caps within partition limits; EEG tasks sized to fit | `[slurm].max_time` (else `sinfo`), `max_mem_gb`, `max_retries`, `[slurm.eeg].subjects_per_task` | yes |
| Sizing | Tasks use all their CPUs; `max_threads` and `memory_gb` unset | `[execution]`; threads per route in `./run.sh doctor project.toml` | yes |
| Sizing | Own steps run at least 10-30 min per job | [PL 30 row](LESSONS.md#scheduling-reruns-and-job-scripts) | manual |
| Running | Partition, account, QoS set; core share agreed | `[slurm].partition`, `account`, `qos`, `max_concurrent` | manual |
| Running | Preempted tasks requeue and resume | `[slurm].requeue` (default true) | yes |
| Running | Checkout not edited while jobs run; clean submit shell | [PL 22](LESSONS.md#scheduling-reruns-and-job-scripts), [PL 100](LESSONS.md#scheduling-reruns-and-job-scripts) rows | manual |
| Running | Slow or faulty nodes avoided and reported | `[slurm].extra_args` constraint; task log `host=` | manual |
| Running | No polling; status checked at most every few minutes | `./run.sh status`; `logs/status_report.txt` | yes (no polling built in) |
| Running | No duplicate submissions | registry `state.json` plus `squeue`; per-unit lock | yes |
| After | Infrastructure failures retried with more time and memory | finish job, `[slurm].max_retries` | yes |
| After | Every `left_out.tsv` row read; data problems confirmed; one `--retry-failed` (optionally `--retry-route`/`--retry-unit`/`--retry-file`) after a fix | `./run.sh status`, `left_out.tsv`, `./run.sh run --retry-failed`, `./run.sh review --decision exclude` | manual |
| After | Damaged work folders removed before a retry; nothing running cleaned | `<work_dir>/<route>/<token>/<visit>` | manual (file-system errors: yes) |
| After | Packages written with SHA-256 manifests | finish job or `./run.sh package` | yes |
| After | Transfer verified by checksum against `manifest.json` | resumable copy in a job | manual |
| After | Work folders of complete units removed | `./run.sh status` says complete | manual |
| After | Local packages and raw input deleted only after verification | [PL 59](LESSONS.md#review-packaging-and-delivery), [PL 23](LESSONS.md#scheduling-reruns-and-job-scripts) rows | manual |
