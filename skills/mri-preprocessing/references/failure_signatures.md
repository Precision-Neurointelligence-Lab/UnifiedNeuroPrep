# Failure signatures: log message -> cause -> retry class -> fix

Search the task log (scheduler output, fMRIPrep log, crash files, `recon-all.log`) for these messages, first match
wins (except a Talairach failure the run ended with: data, even when another line looks rerun-fixable). Retry classes:
- `retry`: rerun as is (resume keeps finished work);
- `retry-clean`: drop the visit's work folder, then rerun;
- `retry-with-more-memory`: rerun with 1.5 x the memory (measure the peak: `sacct -j <job> -o JobID,MaxRSS,Elapsed`;
  set about 1.5 x peak + 2 GB);
- `retry-with-more-time`: rerun with 2 x the time, within the partition limit;
- `do-not-retry-data-problem`: the data cause it; a plain rerun fails the same way (FreeSurfer uses a fixed seed);
- `user-decision`: a setting, environment or data decision is needed first.
Automatic retries: at most 3 per visit. Unmatched message: read the log, say "no earlier case", and add a new lesson
once the cause is understood.

## Scheduler and environment (any step)

| Message (regex-like) | Cause | Class | Fix |
| --- | --- | --- | --- |
| `DUE TO TIME LIMIT` | time limit reached | more-time | 2 x the time; if most visits need longer, raise the default; a topology fix timing out on every attempt usually means a poor T1w: look at the image |
| `oom-kill event`, `Exceeded job memory limit`, `cgroup out-of-memory handler` | memory above request | more-memory | 1.5 x memory |
| `MemoryError`, `Cannot allocate memory`, `std::bad_alloc` | allocation failed inside the limit | more-memory | 1.5 x memory; at the cap give the run more |
| `BrokenProcessPool`, `process in the process pool was terminated abruptly` | a nipype worker was killed, almost always memory | more-memory | 1.5 x memory |
| `DUE TO PREEMPTION` | preempted | retry | nothing to do; if it repeats, use a non-preemptible partition |
| `DUE TO NODE FAILURE` | node failed | retry | if one node keeps failing, tell the site's support (node, job ids, times) |
| `Resource temporarily unavailable`, `unable to lock file` | a busy lock (e.g. HDF5) | retry | if it repeats, check that no second run of the study is active; lower concurrency |
| `User defined signal 1` | a `--signal=USR1` option killed the script after its main work | user | remove the option or trap the signal |
| `Input/output error`, `[Errno 5]`, `disk I/O error` | file-system I/O error | clean | many at once = overloaded file system: lower concurrency |
| `Stale file handle`, `[Errno 116]` | a file changed under an open handle | clean | do not move or edit inputs while jobs run |
| `Transport endpoint is not connected`, `[Errno 107/108]` | network / FUSE mount dropped | clean | one node repeatedly: tell support |
| `No space left on device`, `Disk quota exceeded`, `[Errno 28/122]` | full disk or quota | user | free space or move the work dir |
| `squashfuse ... failed`, `no loop devices available` | image could not be mounted on this node | retry | usually fine on another node; never exclude data for it |
| `could not open image`, `manifest unknown`, `pull access denied` | image missing or wrong tag | user | fix the image path / tag |
| `pinging container registry`, `error fetching image to cache` | a node without registry access tried to pull | user | fetch the image once where the registry is reachable, use the `.sif` path |
| `Cannot connect to the Docker daemon` | daemon not running / no access | user | start Docker, join the docker group, or use Apptainer |
| `apptainer: command not found` (or docker / singularity) | no runtime on the job's PATH | user | load it in the job script's setup lines |
| `libpython*.so: cannot open shared object file` | Python module not loaded in the job | user | load the same module as the submitting shell |
| `module: command not found` | module system not initialised in the job shell | user | initialise it first (site documentation) |
| `version GLIBC_x not found` | host too old for a compiled library | user | run in a container |
| bash `unexpected EOF` after a script edit | a running script was overwritten in place | retry | install changes with `cp f f.new && mv -f f.new f` |
| `[@]: unbound variable` | empty array under `set -u`, bash < 4.4 | user | `${a[@]+"${a[@]}"}` |
| `QOSMaxSubmitJob`, `AssocMaxSubmitJobLimit` | submit limit reached | user | wait, then submit the rest; smaller arrays |
| `Job violates accounting/QOS policy`, `Requested time limit is invalid` | request above a partition / QOS limit (often an enlarged retry) | user | cap retries at the limits (`sinfo -o "%P %l %m"`) |
| `Invalid partition name`, `Invalid account`, `Invalid qos`, `Invalid feature` | unknown scheduler setting | user | correct it |

## FreeSurfer

| Message | Cause | Class | Fix |
| --- | --- | --- | --- |
| `valid (FreeSurfer) license file is required` | license missing or unreadable in the container | user | mount a readable license |
| `*** buffer overflow detected ***` | `mris_expand` on a work path longer than ~210 characters | user | short work dir |
| `talairach.xfm ***FAILED`, `Talairach Transform ... FAILED`, `mpr2mni305 failed`, `no voxels in register` (the run ended with it: recon-all's own second try, followed by `#@# Nu Intensity Correction` etc., does not count) | missing / wrong header orientation, negative or offset intensities, MP2RAGE background, large field of view with the neck, poor T1w | data (also when another line says `Killed` or names memory / time) | check in this order: header (qform/sform, voxel size, RAS view), negative or offset intensities, then crop the neck; fix a working copy (never `-notal-check`); a person may decide to process without FreeSurfer |
| `final distance error` | surface inflation failed on this anatomy | data | review T1w and surfaces; record for review |
| `surface must have annotation` | empty annotation left by an interrupted attempt | retry | remove empty surf / label / transform files first |
| `mghRead ... read error` | `.mgz` cut short by a kill | retry | `gzip -t` every `mri/*.mgz`, delete broken ones |
| `recon-all is already running` | stale `IsRunning` file | retry | remove `IsRunning*` in the subject's `scripts` folder |
| `no run data found` | interrupted during the first import | retry | delete the subject folder |
| `fsaverage/surf/?h.sphere.reg` | partial fsaverage copy | retry | delete it (private folder) or seed a complete copy |
| `damaged stats file` | stats table cut short | retry | delete damaged `.stats` before resuming |
| `cannot find ?h.white.H` | race in `recon-all -parallel` | retry | if it repeats, move the subject aside and run once without `-parallel` |

## fMRIPrep and nipype

| Message | Cause | Class | Fix |
| --- | --- | --- | --- |
| `not aligned with spline grids` | tiny obliquity (~0.005 degrees) in a BOLD or field-map header | data | header-only deoblique (axis-aligned affine) in a working copy; LAS->RAS reorientation did not help |
| `reportlet.py ... IndexError: list index out of range` | transient report assembly crash after the data nodes | retry | a resume finishes almost every case |
| `KeyError: <Axes:` | report-only crash on oblique grids (25.1.3) | retry | the release fix in `references/fmriprep_per_visit.md`; in `fmap_rpt` check the field-map mask |
| `EOFError: Ran out of input`, missing `result_*.pklz` | empty / missing nipype result from a killed attempt; fMRIPrep may hang with no child process | clean | `find <work>/<subject> -name 'result_*.pklz' -size 0`; move that run's `bold_..._wf` aside (keep FreeSurfer and other runs' caches) or drop the work folder |
| `representing an existing file, but a value of`, `must be an existing file name` | nipype cache points at a moved input | clean | fresh work folder; inputs moved under a running study -> rerun affected visits from scratch |
| `must be greater than padlen` (FC step) | BOLD too short for the band-pass after dropping non-steady-state volumes | data | leave the run out (BIDS view without it) |
| `bet ...` followed by `Segmentation fault` | the bias-corrected BOLD reference became inf/NaN; raw BOLD intact | user | when it repeats, leave out that run only and keep the rest of the visit; record the decision |
