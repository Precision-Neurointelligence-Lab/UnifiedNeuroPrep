# UnifiedNeuroPrep: Unified Agentic Brain Neuroimaging Preprocessing Pipeline

UnifiedNeuroPrep is a command-line toolkit that takes a BIDS (or DICOM) study through preprocessing, QC review and packaging, on one computer or a Slurm cluster. It runs established tools (fMRIPrep, QSIPrep, LST-AI, MNE-Python) for sMRI, fMRI, DWI, EEG and FLAIR, and keeps every derivative, report and QC record in a local package. It is for researchers who process whole datasets; coding agents can run the same commands, and a researcher makes every QC decision.

[Project page](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/) · [Datasets](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/datasets.html) · [Modalities](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/modalities.html) · [Interactive case study](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/case-study.html) · [AI + QC](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/quality.html) · [Questions](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/questions.html)

[![UnifiedNeuroPrep home page: dataset atlas](website/assets/screenshots/home-20261217-1324.png)](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/)

<!-- datasets:start --><b>132 datasets · 62,486 subjects</b> in the lab's research data atlas, and growing.<!-- datasets:end -->

<table>
<tr><th width="33%">Processing routes</th><th width="33%">Interactive case study</th><th width="33%">AI + QC review</th></tr>
<tr><td>Each route with inputs, tools and QC views</td><td>Step through one multimodal session</td><td>Automated checks, AI help, researcher decides</td></tr>
<tr>
<td><a href="https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/modalities.html"><img src="website/assets/screenshots/modalities.png" width="100%" alt="Modalities page"></a></td>
<td><a href="https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/case-study.html"><img src="website/assets/screenshots/case-study.png" width="100%" alt="Case study page with functional connectivity"></a></td>
<td><a href="https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/quality.html"><img src="website/assets/screenshots/quality.png" width="100%" alt="Quality review page"></a></td>
</tr>
</table>

## Install

```bash
git clone https://github.com/Precision-Neurointelligence-Lab/UnifiedNeuroPrep.git
cd UnifiedNeuroPrep
./run.sh doctor                           # read-only check of this computer
./run.sh skills install --target claude   # optional: agent skills (codex, cursor, all)
```

| You need | For |
| --- | --- |
| Python 3.11+ (standard library only) | the CLI `./run.sh`; nothing is installed system-wide |
| Docker or Apptainer | all imaging routes; tool images are pulled or built on first use |
| FreeSurfer license (free) | sMRI, fMRI, DWI |

Details: [docs/SETUP.md](docs/SETUP.md).

### Agent skills only

The [agent skills](skills/README.md) (data transfer; sMRI/fMRI, DWI, EEG and FLAIR preprocessing; QC review; data
organization) also work without the CLI: each folder in `skills/` is self-contained and written for the public tools.
1. Copy a folder, e.g. `cp -r skills/qc-review ~/.claude/skills/` (Codex: `~/.agents/skills/`, Cursor:
   `~/.cursor/skills/`).
2. Or, in Claude Code: `/plugin marketplace add Precision-Neurointelligence-Lab/UnifiedNeuroPrep`, then
   `/plugin install unifiedneuroprep-skills@unifiedneuroprep` (all skills) or `/plugin install <skill>@unifiedneuroprep`.
3. Optional, from a clone: `./run.sh skills install --target claude|codex|cursor|all` (`--dry-run` first).

## Quick start

```bash
./run.sh init project.toml       # asks input, output, license; writes config
./run.sh doctor project.toml     # checks images, license and folders
./run.sh images fetch project.toml --write-config   # optional: pulls and verifies the images the planned routes need
./run.sh plan project.toml       # shows ready, skipped and blocked routes
./run.sh run project.toml        # processes ready routes (local or Slurm)
./run.sh status project.toml     # Slurm progress and left-out units
./run.sh qc project.toml         # collects QC evidence into qc_summary.json
./run.sh review project.toml --modality fmri --target sub-01 --decision accept   # records a researcher decision
./run.sh package project.toml    # writes local packages with checksums
```

`./run.sh all project.toml` does plan, run, qc and package in one step. `./run.sh web` opens the same steps in a local browser workbench. Nothing is uploaded.

## Routes

| Route | Tool | Main outputs |
| --- | --- | --- |
| sMRI | fMRIPrep (anatomy only), FreeSurfer | Native and MNI T1w, FreeSurfer tables, atlas volumes |
| Resting fMRI | fMRIPrep, Nilearn | Preprocessed BOLD, confounds, ROI time series and FC for 13 atlases |
| Task fMRI | fMRIPrep (`[fmri].task` set to the task label) | Preprocessed BOLD and confounds; no GLM |
| DWI | QSIPrep, QSIRecon, DSI Studio or MRtrix | Corrected DWI, structural connectivity matrices |
| EEG | MNE-Python, PyPREP, ICLabel | Cleaned FIF, channel power, optional source ROI connectivity |
| FLAIR / WMH | LST-AI | Lesion masks and volumes, optional regional measures |

DICOM input is converted to BIDS first (`./run.sh dicom`). Not covered: ASL, MEG, PET. Details: [docs/ROUTES.md](docs/ROUTES.md).

## Documentation

- [Setup](docs/SETUP.md): what gets installed, `doctor`, `init`, DICOM input, local workbench
- [Running a project](docs/RUNNING.md): pre-flight checks, left-out visits, QC review, packages, logs
- [Routes](docs/ROUTES.md): inputs, tools, outputs, atlases and spaces per route
- [Slurm](docs/SLURM.md): job arrays, retries, status, triage, dry run, cluster profiles, default requests
- [HPC operations guide](docs/HPC.md): running a large study on a shared cluster
- [Coding agents, Q&A and MCP](docs/AGENTS_AND_MCP.md): agent skills, project assistant, MCP client setup
- [Agent skills](skills/README.md) and [AGENTS.md](AGENTS.md): instructions for coding agents
- [Reproducibility](docs/REPRODUCIBILITY.md): reproducibility levels, integrity check, methods text, shareable packages
- [Lessons](docs/LESSONS.md) and the searchable [known problems page](https://precision-neurointelligence-lab.github.io/UnifiedNeuroPrep/lessons.html): problems met in real studies and their fixes
- [Threat model and data flows](docs/THREAT_MODEL.md): what is read and written, what can leave the computer, controlled-data checklist
- [Security policy](SECURITY.md): report vulnerabilities privately through GitHub's **Report a vulnerability**
- [Stability tiers](docs/STABILITY.md): which commands, routes and MCP tools are stable or experimental

## Cite

Cite UnifiedNeuroPrep with [CITATION.cff](CITATION.cff), and cite the tools your routes used: each package's `METHODS.md` lists them with the versions that ran.

Keep raw data, phenotypes, licenses, secrets and processed derivatives outside this repository. [MIT license](LICENSE).
