# One fMRIPrep run per visit: filters, folders, resume, release fixes

## Why per visit

A single fMRIPrep run over several visits averages every T1w of the subject into one anatomy (the default only
chooses which visit is the reference), so longitudinal change vanishes from the anatomy and from everything
registered to it. Run fMRIPrep once per visit instead. This works with every fMRIPrep version, including 25.1.3, which
has no `--subject-anatomical-reference`. Subjects without session folders have one visit and keep one run per subject.
The same applies to an anatomy-only (`--anat-only`) study: every visit with a T1w gets its own run.

## BIDS filter file (one per visit)

```json
{"t1w":   {"session": "1"}, "t2w":  {"session": "1"}, "flair": {"session": "1"},
 "bold":  {"session": "1"}, "sbref": {"session": "1"}, "fmap":  {"session": "1"}}
```
- The session label without `ses-`; every value must be a STRING (fMRIPrep 25.1.3: `"run": [2]` raises
  `TypeError: argument of type 'int' is not iterable` before anything starts; write `"run": ["2"]`).
- fMRIPrep >= 25.2 passes the session to the field-map search itself and stops with sdcflows "Filters include
  session, but session is already defined" when the `fmap` entry names it again: drop `session` from `fmap` for
  >= 25.2; keep it for 25.1.x (it keeps other visits' field maps out). Unknown version: read it from the image
  (`python -c "import fmriprep; print(fmriprep.__version__)"` inside it).
- fMRIPrep still counts the sessions of the whole raw tree: subjects with many sessions get split reports
  (`sub-X_ses-Y_anat.html` + `sub-X_ses-Y_func.html`) instead of one; success = exit 0 and either form.

## Folders

Per visit: its own output folder (`<out>/runs/sub-X_ses-Y/`), its own FreeSurfer subjects folder (fMRIPrep's default
`<run out>/sourcedata/freesurfer/`), its own work folder (`<short work>/sub-X_ses-Y/`). Never share a work or output
folder between two visits or two attempts running at the same time.
Collect a finished visit into one shared tree, moving the report LAST so it can serve as the done marker:
- `derivatives/sub-X/ses-Y/` (anatomy, BOLD, confounds, field maps; anatomy written at subject level belongs to this
  visit), report figures into `derivatives/sub-X/figures/`;
- FreeSurfer subject `sub-X` -> `derivatives/sourcedata/freesurfer/sub-X_ses-Y/`;
- the report as `derivatives/sub-X_ses-Y.html` (or the `_anat.html` / `_func.html` pair).
Replace an existing folder by moving the old one aside, moving the new one in, then deleting the old one (never a
mixed state). Keep a run record per visit (filter, fMRIPrep version, input fingerprint: path, size, mtime of every
input; status) and a log; the steps after fMRIPrep (FC, sMRI tables, automatic QC) also get one record per visit.

## Resume and rerun rules

- Repeat only visits whose inputs changed or whose outputs are incomplete. A visit whose inputs changed restarts from
  an EMPTY run folder, so FreeSurfer is never resumed from other images.
- Before an interrupted visit resumes, clean only that visit's FreeSurfer subject:
  - remove `IsRunning*` in the subject's `scripts` folder (recon-all refuses to start: "recon-all is already running");
  - test every `mri/*.mgz` and `mri/*/*.mgz` with `gzip -t` and delete broken ones (a kill mid-write leaves an empty
    or cut volume that the resumed recon-all trusts: `mghRead ... read error`);
  - delete zero-byte files in `surf/`, `label/`, `mri/transforms/` (empty annotation: "surface must have annotation");
  - delete cut-short `stats/*.stats` (they would go into the feature tables);
  - no `mri/orig/001.mgz` and no `mri/orig.mgz` -> interrupted during the first import: delete the whole subject
    folder ("no run data found" otherwise);
  - delete a partial `fsaverage` copy in a private subjects folder (fMRIPrep copies it once, 312 files / 481 MB, and
    later only checks that the folder exists; a partial copy fails hours later in `parcstats`). In a shared subjects
    folder seed one complete copy yourself (copy to `.part`, completion marker, rename).
- Before an interrupted visit resumes, also check that visit's fMRIPrep outputs outside `sourcedata/` with
  `scripts/check_partial_files.py --remove --exclude-dir sourcedata --exclude-dir logs <run folder>`: fMRIPrep >= 24
  reuses the anatomical and BOLD "fit" outputs it finds there, so a transform `.h5` cut short (stored HDF5 end of file
  beyond the file size) or a surface `.gii` that is not valid XML is trusted, a later step fails and its outputs are
  never written, or the broken file is delivered. Removed files are written again by the resumed run.
- Results from a one-run-per-subject layout are not reused for per-visit trajectories.
- `--omp-nthreads` = half of `--nthreads` above 4 threads, otherwise all of them.

## Default arguments

`--ignore t2w flair --no-submm-recon` on every sMRI and fMRI run: a T2w or FLAIR present at only some visits must not
change how recon-all builds the surfaces. fMRI runs add `--task-id <label> --output-spaces MNI152NLin6Asym:res-2`
(or the space of your atlases at `res-2`); sMRI runs add `--anat-only --output-spaces MNI152NLin6Asym:res-2`. A
visit is complete only with its report, its preprocessed outputs and a finished FreeSurfer run (unless
`--fs-no-reconall` was chosen).

## Known release bugs (fMRIPrep 25.1.3 and 25.2.7)

Small source fixes, each replacing ONE file inside the unchanged container (bind-mount the fixed file over the
original path); record each fix and its SHA-256 in the run record. Without a fix, use the workaround.

| Release | File in the image | Problem | Workaround without the fix |
| --- | --- | --- | --- |
| 25.1.3 (fMRI) | `sdcflows/utils/tools.py` | a degenerate field-map brain mask (1-2 voxels or the whole image, mostly older adults with SE-EPI field maps) shifts distortion correction by 5-40 mm while every other number looks normal | score SDC alignment per run and review flagged runs visually; one second attempt with the other `IntendedFor` field map, else the same field maps and a new `--random-seed`; never switch off field maps automatically |
| 25.1.3, 25.2.7 | `smriprep/interfaces/freesurfer.py` | `mris_expand` uses 1.5 x the booked threads (sites may warn about more processes than cores) | book a little headroom or lower `--nthreads` |
| 25.1.3 (reports) | `nireports/reportlets/utils.py` | report-only crash `KeyError: <Axes: >` in `sdc_report` / `epi_t1_report` on strongly oblique BOLD grids, on every rerun; data outputs complete | the data are usable; report figures for those nodes are missing |
Other versions: run unpatched and check the release notes.

## Easy-to-miss fMRIPrep behaviour

- Every T1w given to one run is registered to the first (lexicographic) and averaged (`mri_robust_template`).
- A failing BOLD node (e.g. 3dTshift on bad SliceTiming) does not stop the anatomy: the job fails only at the end,
  hours later.
- Exit code 0 does not prove completion: check this attempt's crash files and every required output.
- Requeued or resumed jobs reuse the work dir, and nipype re-checks the inputs of cached nodes: moving or renaming any
  input it indexed crashes the restart (`TraitError ... existing file`).
- Long subject / session labels: FreeSurfer `mris_expand` crashes with "buffer overflow" once the midthickness path in
  the work dir passes ~210 characters; keep the work dir short.
