---
name: dcm2niix-bids
description: "This skill should be used for ANY DICOM-to-NIfTI or BIDS organization step, even one command: dcm2niix flags, heudiconv heuristics, BIDS folder and file naming, bids-validator, sidecar JSON fields (RepetitionTime, SliceTiming, PhaseEncodingDirection, TotalReadoutTime, IntendedFor, B0FieldIdentifier), dataset_description.json, participants.tsv, multi-echo and DWI bval/bvec. It contains tested flags, naming rules and the metadata checks, so open it before converting or organizing data."
when_to_use: "Example requests: convert DICOM to NIfTI; organize a folder into BIDS; fix or validate BIDS sidecars; link field maps with IntendedFor; handle multi-echo or multi-series conversion."
---

# dcm2niix-bids

Tested dcm2niix / BIDS knowledge from UnifiedNeuroPrep runs plus the public documentation.

## Core recipe
```bash
dcm2niix -z y -b y -ba y -f %p_%s -o nifti/ dicom/                       # gzip, JSON sidecar, anonymised
heudiconv -d '/dicom/{subject}/*/*.dcm' -s 01 -ss 1 -f heuristic.py -c dcm2niix -b -o bids/ --overwrite
bids-validator bids/                                                     # fix every ERROR
```
Layout: `sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz`, `func/..._task-rest_bold.nii.gz`, `dwi/..._dwi.nii.gz + .bval/.bvec`,
`fmap/...`; `dataset_description.json` (Name, BIDSVersion), `participants.tsv`, `README`.
Sidecars: RepetitionTime and SliceTiming in seconds (SliceTiming absent for some multiband exports -> recover from DICOM),
PhaseEncodingDirection (i/j/k with sign), TotalReadoutTime, IntendedFor or B0FieldIdentifier/B0FieldSource; multi-echo
`_echo-<n>` with EchoTime each. Checks: volumes and dimensions per series, no duplicate runs, JSON matches the image.

## More commands and options
```bash
dcm2niix --version; bids-validator --version                  # record both
# -f name tokens: %p protocol, %s series number, %d series description, %t date-time, %i patient ID, %n name
# -z y = pigz gzip, -z i = built-in gzip (slower); -w 0 skip / 1 overwrite / 2 add suffix on name clash
for s in dicom/sub-*/ses-*/*/; do o="tmp/${s#dicom/}"; mkdir -p "$o"; dcm2niix -z y -b y -ba y -f %p_%s -o "$o" "$s"; done
# then rename each output into sub-XX/[ses-YY/]<datatype>/ with its BIDS name, moving .nii.gz + .json (+ .bval/.bvec) together
```
```python
import json   # write metadata with json, never str(dict)
json.dump({"Name": "MyStudy", "BIDSVersion": "1.9.0", "DatasetType": "raw"},
          open("bids/dataset_description.json", "w"), indent=2)
```
- `-ba y` is what removes patient fields from the JSON; `-x` crops/reorients and `-t y` writes a private text notes
  file; neither anonymises nor stores slice timing.
- Already-converted data: find complete sets (image + `.json`, DWI also `.bval` + `.bvec` with the same stem), infer
  `sub-`, optional `ses-`, `run-`, and move them as a unit; a DWI without both gradient files is a blocker, not a guess.
- Anatomy suffixes only `T1w`, `T2w`, `FLAIR` (others per spec); never relabel a series to satisfy a suffix.
- EEG (.set/.edf/.bdf/.fif) goes through MNE-BIDS `write_raw_bids`, which also writes `_events.tsv` and channel files.
- dcm2niix does not convert RTSTRUCT / RTDOSE / DICOM-SEG objects.
- Keep the job narrow: only the modalities the task asks for; list every unmapped or ambiguous file in the report
  instead of building catch-all review folders.
- After conversion: each `.nii.gz` has a `.json`; open one image per series type in a viewer to confirm orientation
  and voxel size; use `pydicom` to read a tag when the sidecar lacks it.

## Lessons from UnifiedNeuroPrep runs
- File named T1w/BOLD holds something else (2D FLAIR, reformat, slab, phantom) -> inspect headers/images, leave it out before fMRIPrep averages it in.
- TR header vs JSON disagree -> decide with protocol, volumes x TR = scan length, same person's other visits; a wrong TR shifts the band-pass band (real band = nominal x TR used / true TR).
- SliceTiming too long, > TR or in ms -> repair only from agreeing runs of the same protocol; unrecoverable -> no STC, reported.
- No orientation codes, or valid codes but axes wrong -> Talairach failure or silent left-right swap; fix header against the same subject's trusted image, rerun every started visit; never `-notal-check`.
- Header voxel size vs sidecar slice thickness mismatch -> stretched head (eTIV doubled); header-fixed copy, rerun from scratch.
- `IntendedFor` naming a JSON, DWI or another session's copy -> silently no SDC; link only same-visit BOLD.
- `IntendedFor` next to identifiers, or `bids::` URI without `B0FieldSource` -> silently no SDC; link one way.
- PEPOLAR pair with the same PE in both sidecars -> no SDC; never infer polarity from `dir-`.

## More detail
- Lessons: `references/lessons-index.md` lists the rows of `references/lessons.md` per tool and topic; read only those lines.
- Whole-dataset workflow (inventory, pre-flight, pilot, reruns, QC, packaging): the `mri-preprocessing`, `mri-data-organization` skills.

## Checklist before answering
1. Read the task for non-default details (acquisition, metadata, versions, population, sites, missing inputs) and
   state the 2-4 that change the plan most as "detail -> decision".
2. Every requested step becomes a concrete command or line of code; never describe a step the code does not do.
   Use the tool the task names.
3. Every required output gets an exact file name (images, tables, JSON, HTML/PNG QC, logs, BIDS derivatives +
   `dataset_description.json`) inside the requested output folder, and one final check verifies that each exists and
   is plausible.
4. Inputs: take every given input as an explicit argument and use it (a given aparc+aseg, mask, confounds TSV or
   transform): never regenerate, derive or swap it for another route. In code, check every argument and file first;
   if one is absent print exactly `Missing required input: <name>` and exit 1 (no bare exception or argv
   IndexError). Check geometry, units and counts and stop on a mismatch; never overwrite a header to force a match.
   Name the 1-3 options that change the result and the default chosen.
5. Coded, not described: every check, log, branch, export, QC page and fallback you mention is in the code; no `...`
   placeholders in commands. Background or Slurm runs: checks run after completion (`sbatch --wait`, a dependent job
   or a separate check script), never right after the submission. Checks fail loudly (assert / exit 1), not with a
   print. Metadata JSON: tool + version, parameters, inputs, output list, timestamp. Float results from an
   integer-typed header: `set_data_dtype(np.float32)`.

Tool choice: use exactly the tool the task names; the UnifiedNeuroPrep route is the default only when the task leaves
the tool open.

## Optional: with the UnifiedNeuroPrep CLI

The UnifiedNeuroPrep repository converts DICOM with dcm2niix in a reviewed order (use pseudonym labels, keep the work folder private, assemble into a NEW BIDS folder):

```bash
./run.sh dicom --help
./run.sh dicom scan|probe|convert|classify|assemble ...   # review mapping.tsv before assemble
```
