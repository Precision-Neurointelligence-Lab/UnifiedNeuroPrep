# Run provenance and reproducibility levels

Every package (`<output>/packages/<route>/manifest.json`), the `provenance.json` inside it and every route in `qc_summary.json` carry a **reproducibility level** from 0 to 5. The level is computed from what is recorded, never from image quality: a level-5 package can still contain derivatives a researcher excludes. `./run.sh qc` and `./run.sh package` print it as one line per route, for example `fmri   reproducibility 3/5 pinned; next: 2 main run record(s) without the exact command`.

## Levels

| Level | Label | Conditions (each level includes the ones above) |
| --- | --- | --- |
| 0 | no records | Nothing has run for the route yet |
| 1 | inspectable | Outputs and the QC summary exist |
| 2 | versioned | UnifiedNeuroPrep version and code fingerprint, every container image reference with a version (tag or file name), the container runtime version and the result-relevant settings are recorded |
| 3 | pinned | Every container image is pinned: SHA-256 of a local `.sif`/`.simg` file, a `name@sha256:...` reference, or a Docker image ID / registry digest from `docker image inspect`; every applied source patch has a SHA-256; the run records used no image other than the configured one |
| 4 | rerunnable | Pinned, and every main tool run record (and every record that ran a command) fingerprints its inputs and keeps the exact command |
| 5 | reproduced | A researcher recorded that an independent rerun matched |

The manifest and QC summary give the level, a one-line reason and `missing_for_next`, the list of what the next level still needs. EEG run in host Python (`[eeg].runtime = "python"`) stays at level 2, because the Python environment is listed but not pinned; run EEG in a container image to reach level 3. Routes added by extensions stay at level 1, since their images are not described.

Level 5 is a manual flag that uses the existing QC review record. After rerunning a route from the package's recorded images, settings and inputs and comparing the results, record:

```
./run.sh review <project.toml> --modality <route> --target reproduced --decision accept --note "what was compared"
```

A later `rerun` or `exclude` decision for the target `reproduced` removes the flag.

## Integrity check

The reproducibility level says how well a route's run is described; the **integrity** flag says whether a package copy still holds exactly the files that were written. It is a separate flag next to the level, not a level of its own, so the 0-5 numbering is unchanged: a level-1 package can be integrity verified, and a level-4 package whose copy was damaged in transfer fails the check.

Every archive written by `./run.sh package` (default or `--shareable`) contains:

- `checksums.json`: path, size in bytes and SHA-256 of every file in the archive, and the target of every symbolic link. The hashes are computed while each file is streamed into the archive, so no file is read twice; with `--shareable` they are the hashes of the rewritten text as stored (the same values as `rewritten_sha256`).
- `verify.py`: a checker that uses only the Python standard library (Python 3.8 or newer). A copy is also written beside the archive, in `<output>/packages/<route>/`.

After writing, the archive is read once more (the read that also gives the archive SHA-256) and every file is compared with `checksums.json`; a difference stops packaging with an error. The manifest then records

```json
"integrity": {"verified": true, "algorithm": "sha256", "checksums": "checksums.json",
              "checksums_sha256": "...", "verify_script": "verify.py", "files": 412, "links": 0,
              "bytes": 123456789, "verified_at": "2026-01-01T00:00:00+00:00", "note": "..."}
```

and `"integrity_verified": true` inside `reproducibility`; `package` prints it on the level line (`fmri   reproducibility 3/5 pinned, integrity verified`). `qc_summary.json` does not carry the flag, because it describes routes, not package copies.

To check a copy, with or without UnifiedNeuroPrep:

```
python3 verify.py                          # inside the unpacked package, or next to <project>_<route>.tar
python3 verify.py <project>_<route>.tar    # the archive itself: read once as a stream, nothing extracted
./run.sh verify <package folder | .tar | <output>/packages> [--json]
```

| Exit code | Status | Meaning |
|---|---|---|
| 0 | match | Every file has the recorded size and SHA-256, every link its target; for a `.tar` with `manifest.json` beside it, the archive SHA-256 and the SHA-256 of `checksums.json` match too |
| 1 | mismatch | A changed file (size or SHA-256), a changed or replaced link, an extra file, or an archive / `checksums.json` hash that differs from `manifest.json` |
| 2 | incomplete | Missing files, no `checksums.json` (and no archive hash to compare), entries that carry only a size (size-only check), or an unreadable target |

A mismatch takes precedence when a copy is both changed and incomplete. The report lists each changed, missing and extra file (`--json` gives the same as one object; a `packages/` folder gives one report per route and the worst exit code). Unpack into an empty folder: other files there count as extra, except the archive and `manifest.json` themselves when the package was unpacked next to them. Empty folders are not checked. `checksums.json` cannot list its own hash; its SHA-256 is `checksums_sha256` in `manifest.json`, and the archive SHA-256 covers it too.

**Older packages** (written before `checksums.json` existed) stay readable. For a `.tar` with its `manifest.json` beside it, the whole-archive SHA-256 is compared: a match exits 0 with the note "older package without checksums.json: whole-archive SHA-256 matched, no per-file check", a difference exits 1. An unpacked older package, or an older `.tar` without its manifest, has nothing to compare against and exits 2; repackage with `./run.sh package` to add the per-file list.

## What is recorded

`manifest.json` holds `reproducibility`, `integrity` (above) and `provenance`; `provenance.json` holds the same under `environment` and `modalities.<route>`:

- `environment`: UnifiedNeuroPrep version; code fingerprint (git commit and whether the checkout has local changes, when it is a git checkout, plus a SHA-256 over `src/unifiedneuroprep` and `pipelines/`); Python version; operating system, release and architecture; the container runtime setting and the `docker` / `apptainer` versions found; the FreeSurfer license as `present`, `absent` or `not configured`.
- `images`: per image the route uses, its role, reference (file name only for local files), runtime (taken from the run records when they show it), version found in the reference, SHA-256 and size of a local image file, Docker image ID and registry digests when `docker image inspect` works (skipped quietly otherwise), and whether it is pinned.
- `patches`: fMRIPrep source patches from the run records (name, path inside the image, purpose, SHA-256) and QSIRecon module patches (SHA-256 of the edit, and of the patched module while the work folder keeps it).
- `settings`: the project settings that change the route's results, such as accepted pre-flight codes, fMRIPrep arguments and patches, fMRI task, atlas space and FC denoising defaults, DWI output resolution, unshelled motion model, reconstruction spec and its SHA-256, connectome backends, FLAIR regional analysis and the EEG options.
- `runs`: counts of run records, complete records, records with an input fingerprint and with a command, where the commands are (`<route>/qc/*.json`), and the time range of the runs (`started_at` / `finished_at` of the run records, or the record file times for older records).

Local image files are hashed once; the digest is cached in `<output>/metadata/image_digests.json` by path, size and modification time (the cache stores a hash of the path, not the path), and is not packaged.

## Methods text and citations

`./run.sh package` writes `<route>/METHODS.md` and `<route>/METHODS.txt` (same text without Markdown) into every archive and beside its `manifest.json`; the manifest lists them under `methods`. The text is a draft for a paper's methods section, built only from the records inside the package:

- A step is described only when it has complete run records (`<route>/qc/*.json` with `"status": "complete"`; for EEG, `processing_manifest.json`), with the number of units complete; failed or running records are counted but not described. Options are read from the recorded commands (for example `--anat-only`, `--output-spaces`, `--task-id`, `--fs-no-reconall`, `--output-resolution`, the LST-AI threshold), never from the current configuration.
- Versions come, in this order, from the tool's own `GeneratedBy` entry in the derivatives `dataset_description.json`, the run records (for example the fMRIPrep version of per-visit runs), or the version in the container image reference, and the source is named. EEG package versions come from `processing_manifest.json`; a package recorded as unavailable (PyPREP, mne-icalabel) is not cited. Without `provenance.json`, the text says that versions are not recorded.
- Images with their SHA-256 or digest, the container runtime version, UnifiedNeuroPrep's version, commit and source SHA-256, applied source patches and the result-relevant settings are listed as recorded; atlas files are listed by name with a reminder to cite each atlas's source.
- fMRIPrep, QSIPrep and QSIRecon write their own citation boilerplate (`logs/CITATION.md`, `.html`, `.bib`, `.tex`); the text points to these files in the package instead of rewriting them. With one fMRIPrep run per visit, the first visit's boilerplate is kept in `<route>/derivatives/logs/`.
- References are given for UnifiedNeuroPrep and only for the tools of the steps that ran (fMRIPrep, FreeSurfer, nilearn, QSIPrep/QSIRecon, MRtrix3, DSI Studio, LST-AI with the tools its authors ask to credit, FSL, MNE-Python, PyPREP, mne-icalabel/ICLabel), as the tools' own citation pages give them, with a link to each page.

`./run.sh methods <package>` prints the stored text of a package folder (with `manifest.json`), an archive, an extracted package or `<output>/packages` (all routes); `--route` selects one route, `--text` prints the plain-text version and `--regenerate` rebuilds the text from the package records (packages written before this feature get it this way). With `--shareable`, the methods text goes through the same replacements as the other text records.

The repository's `CITATION.cff` and `.zenodo.json` hold the same software metadata. A DOI is added to `CITATION.cff` once the maintainers have minted one (for example by enabling the repository in Zenodo's GitHub integration, which then archives each release; Zenodo takes the version from the release tag).

## Privacy

The provenance record names no user, host, home folder or e-mail address and never copies license contents. Paths appear as file names only, and a final pass replaces any remaining home folder, user name or host name with `~`, `<user>` or `<host>`. By default the run records inside a package (`<route>/qc/*.json`), the tool logs and native reports still contain the commands with local paths, the user and the host name, because they are what makes a route rerunnable on the same system.

### Shareable packages

`./run.sh package project.toml --shareable` (also `./run.sh all ... --shareable`; with Slurm the finish job of that submission writes shareable packages) rewrites every text member as it is added to the archive, with the same replacement code as the provenance record:

| Found in a text member | Written as |
|---|---|
| input BIDS root (as configured and resolved) | `<bids>` |
| output root | `<output>` |
| `[execution].work_dir`, or the automatic short work folder | `<work>` |
| home folder | `~` |
| user name | `<user>` |
| host name (full and short) | `<host>` |

Text members are files ending in `.json`, `.txt`, `.log`, `.tsv`, `.csv`, `.md`, `.html` or `.toml`; a file that is not valid UTF-8 is copied unchanged. Imaging data and every other binary file, and the source phenotype files under `metadata/phenotype/`, are never modified. Owner names are removed from the archive headers and symbolic-link targets are rewritten the same way. The files in the project output are not changed; only the archive copy is.

The manifest records `"shareable": true`, `rewritten_members` (count) and `rewritten_sha256` (the SHA-256 of each rewritten member as stored in the archive), next to the SHA-256 of the archive itself, so both still verify. Commands keep their structure with placeholders: to rerun on another system, substitute your own folders for `<bids>`, `<output>` and `<work>`. Replacement is by exact text, so a path written in another form (for example inside a container as `/data`) is left as it is, and other private details a tool may log (subject names in free text, e-mail addresses) are not detected; skim the rewritten records before publishing.
