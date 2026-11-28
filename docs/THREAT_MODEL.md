# Threat model and data flows

This page states, for each part of UnifiedNeuroPrep, what it reads, what it writes, what can leave the computer and
when, where API keys come from, and which network ports it opens. It is written from the code in `src/unifiedneuroprep/`
and is meant for researchers, data stewards and review boards who ask where study data go. Report problems as
described in [SECURITY.md](../SECURITY.md).

## Short answer

- **Processing never uploads data.** `inventory`, `plan`, `run`, `qc`, `package` and `all` read the BIDS input and write
  only under the project output, the work folder and a private temporary folder. Packages are local `.tar` files;
  nothing is uploaded.
- **Nothing listens on the network except the optional workbench**, which binds to `127.0.0.1` only (default port
  8765) and accepts requests only from the user's own browser page.
- **No model provider is contacted unless you configure one.** There is no default provider and no telemetry in
  UnifiedNeuroPrep itself. With a provider configured, the Q&A, the project assistant and the image review send the
  data listed in [What can leave the computer](#what-can-leave-the-computer). Choose Ollama on your own computer to keep
  everything local.
- **The MCP server is read-only and local.** It talks to your MCP client over stdin/stdout, opens no port, needs no
  key and writes nothing except its audit log. Your client's model sees the tool results.
- **API keys are read from environment variables or the workbench form, used for one request, and never written** to
  a file, log, package or tool result.

## Assumptions and trust boundary

- One person runs UnifiedNeuroPrep under their own operating-system account, on their own computer or on a shared
  cluster account. Everything that runs under that account (the CLI, the containers it starts, the user's browser and
  MCP client) is trusted to the same degree as the user. Other local accounts, other computers and web pages are not.
- Input folders may hold controlled or clinical data. UnifiedNeuroPrep does not de-identify images (no defacing) and
  does not decide whether data may be processed on a given computer; that is the data steward's decision.
- The processing tools (fMRIPrep, QSIPrep, QSIRecon, LST-AI, FreeSurfer, MNE and the included environment) are
  third-party software run in containers or a host Python. Their own network behaviour is described under
  [Containers and third-party tools](#containers-and-third-party-tools).
- Model providers (OpenAI, Anthropic, Google Gemini, an OpenAI-compatible endpoint, Ollama) handle what they receive
  under their own terms. UnifiedNeuroPrep controls only what it sends.

## Components at a glance

| Component | Reads | Writes | Leaves the computer | Listens | API key |
| --- | --- | --- | --- | --- | --- |
| CLI and pipelines (`doctor`, `init`, `inventory`, `plan`, `run`, `qc`, `package`, `all`, `review`, `status`, `cancel`) | `project.toml`, BIDS input, optional phenotype CSV, FreeSurfer license, images | project output, work folder, private temp folder, `project.toml` (`init` only) | image pulls and builds; a registry reachability probe (`doctor`, `init`); whatever the third-party tools fetch | nothing | not used |
| DICOM import (`dicom`, workbench DICOM steps) | DICOM source folders | a private work folder (mode 700) and a new BIDS folder | the first run builds the included image with Docker | nothing | not used |
| Local workbench (`web`) | the bundled website pages; the same inputs as the CLI | the same outputs as the CLI | only provider requests you trigger (below) | `127.0.0.1:<port>` (default 8765) | form field per request, else environment |
| Q&A (`chat`, workbench chat) | your question and earlier turns | nothing | question, earlier turns, a fixed public guide | nothing | environment or form |
| Project assistant (`ask`, workbench conversation) | inventory, plan, records and text files under the project output | `<output>/logs/assistant_log.jsonl`; confirmed commands write what the CLI writes | question, earlier turns, bounded and redacted tool results | nothing | environment or form |
| Image review (workbench) | up to 4 QC figures you select | `qc_reviews.json` (provider, model, answer, figure names) | the selected figures and your question | nothing | environment or form |
| MCP server (`mcp`) | the same as the assistant's read-only tools | `<output>/logs/assistant_log.jsonl` only | nothing itself; tool results go to your MCP client's model | nothing (stdio) | not used |
| Packages (`package`, `--shareable`) | project output, phenotype files | `<output>/packages/` | nothing | nothing | not used |
| Skills installer (`skills`) | `skills/` in this folder | the agent skill folders it prints (and, with project scope, a marked block in `AGENTS.md` or Cursor rules) | nothing | nothing | not used |
| Container images (`images`, `run` with `auto_fetch_images`) | `project.toml`, the BIDS listing, run records, `containers/` | `.sif` files, `.sha256` and JSON records in the image cache (default `<output>/images`); `[images]` in `project.toml` only with `--write-config` or `auto_fetch_images` | image pulls (`apptainer pull`, `docker pull`) and builds; an anonymous registry manifest query for digest and size (skipped with `--offline`) | nothing | not used |
| EEG host environment (`eeg-env`) | `containers/eeg-requirements.lock.txt` | packages into the Python you name | wheels downloaded by `pip` from your package index | nothing | not used |

## CLI and processing pipelines

**Reads.** `project.toml`; the BIDS input (always read-only: Docker mounts it `readonly`, Apptainer with `:ro`); the
optional phenotype CSV named in `[phenotype].file`; the FreeSurfer license (mounted read-only); container images.

**Writes.** Everything under the project output: derivatives, `metadata/sessions.csv` (with sex, diagnosis and age
when a phenotype CSV is configured), per-route `preflight.tsv`, `left_out.tsv`, run records, tool logs, `logs/`
(`processing_log.md`, `status_report.txt`, Slurm job outputs), `qc_summary.json`, `qc_reviews.json`,
`provenance.json` and `packages/`. Work folders go under `[execution].work_dir` or the output; when the path would be too
long for FreeSurfer, under a private folder `unp-<uid>-<hash>` in the system temporary folder, created with mode 700.
`init` writes `project.toml` (keeping the earlier file as `project.toml.bak`).

**Network.**

- No upload of any kind. There is no telemetry or update check in UnifiedNeuroPrep.
- `doctor` (without a project and with one) and `init` open a TCP connection to the public Docker registry
  (`registry-1.docker.io:443`) to tell whether images can be pulled; nothing is sent over it. The assistant's and MCP
  `doctor` tool skip this probe.
- Docker and Apptainer pull registry images on first use unless you give local `.sif` files in `[images]`. The included
  environment is built from `containers/Dockerfile` on first use (base image and Python packages are downloaded).
- On Slurm, `run` calls `sbatch`, the finish job calls `sacct` and resubmits, `status` calls `squeue`, `cancel` calls
  `scancel`. Nothing polls the queue.

**Logs and keys.** Run records hold the tool command lines (paths, not file contents; the license path, not the
license). No API key is used by processing.

## Containers and third-party tools

UnifiedNeuroPrep starts each tool with `docker run --rm --user <uid>:<gid> --env HOME=/tmp` or
`apptainer run|exec --cleanenv`, the input mounted read-only and the output writable. It does not disable container
networking, and Apptainer mounts the home folder by default. What the tools themselves do:

- fMRIPrep sends anonymous usage information to its developers unless it is run with `--notrack`.
  UnifiedNeuroPrep does not add that flag. To add it, set `[execution].fmriprep_args` in `project.toml`; this list
  replaces the default extra arguments, so repeat them:
  `fmriprep_args = ["--ignore", "t2w", "flair", "--no-submm-recon", "--notrack"]`.
  Check the documentation of QSIPrep, QSIRecon and LST-AI for their own options.
- fMRIPrep, QSIPrep and QSIRecon download TemplateFlow templates that are missing from the image or the template
  cache. On computers without internet access, fill the cache first.
- None of these tools uploads imaging data. If your rules forbid any outbound connection from processing, run on
  nodes without internet access, with local `.sif` images and a filled template cache.

## DICOM import

`./run.sh dicom` (and the workbench DICOM steps) read DICOM sources and write a private work folder created with mode
700. The `probe` step keeps the original header fields, including identifiers, in that work folder. `assemble` writes
a new BIDS folder whose sidecars drop patient, physician, institution, station, date, accession and UID fields
(`PHI_KEYS` and `PRIVATE_SIDE_KEY` in `dicom2bids.py`); subject labels come from the `(?P<sub>...)` group of your ID
pattern, so use pseudonyms. Images are not defaced. When no local converter is found, the stages run in the included
Docker image, built on first use. Keep the work folder private and delete it when the BIDS folder is final.

## Local workbench (`./run.sh web`)

**Listening.** `ThreadingHTTPServer` on `127.0.0.1:<port>` only (default 8765, `--port` to change). It is never bound
to `0.0.0.0` or another interface. It refuses to start on a host whose name marks it as a shared login node
(`-ln<digit>`). To use it from another computer, forward the port over your own SSH session with the same port number
on both ends; the server does not accept other origins.

**Who may send requests.**

- `GET` serves only an allow list of the bundled website files and case-study images, plus `/api/health`, which returns
  a random token made at each start.
- Every request must carry a `Host` header of `127.0.0.1:<port>` or `localhost:<port>`, which stops pages that rebind
  their domain name to `127.0.0.1`.
- Every `POST /api/action` must also carry that token and an `Origin` of `http://127.0.0.1:<port>` or
  `http://localhost:<port>`; bodies are limited to 64 KiB. Responses carry no CORS headers, so other web pages cannot
  read the token.
- On Linux, the server looks up the connecting socket in `/proc/net/tcp` and answers `403` when it belongs to another
  local account. Where that table is not available (other systems, restricted `/proc`), this check is skipped and
  the token and origin checks remain. On a shared computer where this check cannot run, any local account could fetch
  the token; do not run the workbench there.

**What it does.** The actions (listed with their tiers in [STABILITY.md](STABILITY.md)) call the same functions as the
CLI: create a project file, plan, inventory, run locally, collect QC, record decisions, package, DICOM steps. Paths
typed into the page are used as given, with the permissions of the user who started the workbench. The
workbench's own processing button always runs on that computer. A confirmed assistant `run` proposal goes through
the CLI instead and therefore submits Slurm jobs when the project's backend is Slurm.

**Keys.** A key pasted into the AI provider panel stays in the page (it is not saved in browser storage) and is sent
to the local server with each provider request, which uses it for that request only. Without a pasted key the server
uses the environment variables below.

## Model providers: Q&A, project assistant and image review

**Configuration.** A provider is used only when you choose one: `--provider` and `--model` (or
`UNIFIEDNEUROPREP_PROVIDER` and `UNIFIEDNEUROPREP_MODEL`), or the workbench panel. There is no default. Endpoints:
the provider's public HTTPS API, or `--api-url` / `UNIFIEDNEUROPREP_API_URL`. Non-loopback endpoints must use HTTPS;
`http://` is accepted only for `127.0.0.1`, `localhost` and `::1` (Ollama's default is `http://127.0.0.1:11434`). URLs
with embedded credentials are refused.

**API keys** are read, in this order, from the workbench form (per request), `UNIFIEDNEUROPREP_API_KEY`, then
`OPENAI_API_KEY`, `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` for the chosen provider. A key is sent only in the
request header of the chosen provider. It is never written: the assistant log, tool results and MCP results pass
through a redaction that removes the configured key and key-like strings (`sk-...`, `AIza...`, `ghp_...`, `xox?-...`,
`Bearer ...`, `*_API_KEY=` / `*TOKEN=` / `*SECRET=` / `*PASSWORD=` values). A key you set for one provider is sent to
whatever endpoint you configure for that provider, so set `--api-url` only to endpoints you trust.

### What can leave the computer

| Feature | Sent to the provider | Not sent |
| --- | --- | --- |
| Q&A without a project (`chat`, workbench chat) | your question, up to 12 earlier turns, a fixed public guide | any project data |
| Terminal `chat project.toml` | plain questions as above; `/inventory`, `/plan`, `/run`, `/qc` run locally | their results |
| Workbench "agent" request | your request text and a fixed guide (the model picks one allow-listed action) | paths and study data |
| Project assistant (`ask`, workbench conversation) | your question; up to 12 earlier turns; the tool list; each tool call and its result (at most 12,000 characters, 5,000 for Ollama; at most 6 tool calls and 7 model requests per question) | images; phenotype tables; files outside the project output; the assistant log |
| Image review | up to 4 QC figures you select (8 MiB each; SVG overlays converted to PNG locally), their names and your question, after you tick the cost warning | other figures, any figure not selected |

Assistant tool results contain counts, route statuses and reasons, subject and session labels, pre-flight findings,
QC review items and decisions, lines of the processing log, short log excerpts (at most 200 lines of at most 500
characters), install checks and the public dataset catalog. Before sending, the project output, BIDS input,
`project.toml` and home folder paths are replaced by `<output>`, `<bids>`, `<project.toml>` and `~`, and secrets are
removed. File reads are limited to text files (`.log .txt .out .err .json .tsv .csv .md`) under the project output;
images, the assistant log and phenotype tables (`metadata/sessions.csv`, anything in a `phenotype` folder,
`participants.*`, the configured phenotype file) are refused. Log excerpts can still contain whatever a tool printed,
for example file names that include subject labels.

QC figures can show anatomy, and for data that are not defaced a three-dimensional rendering or sagittal slice can show
the face. Select figures with that in mind.

**State changes.** The assistant cannot run shell commands or write files. `run`, `run --retry-failed`, `cancel` and
`review` become a proposal with the exact command; it runs once, through the normal CLI, only after you confirm it
(workbench **Confirm**, terminal `y/N`). Proposals expire after one hour.

**Local record.** Every question, tool call (arguments and a 300-character summary), proposal, confirmation and answer
is appended to `<output>/logs/assistant_log.jsonl`, with keys redacted. This file is local and contains your questions
and the model's answers; treat it like the other project logs.

## MCP server (`./run.sh mcp`)

- **Transport:** newline-delimited JSON-RPC on stdin/stdout of a process your MCP client starts. No port, no network
  access, no API key. It exits when the client closes stdin.
- **Tools:** the assistant's read-only tools plus `list_projects` and `propose_action`. `run`, `cancel` and `review`
  are not tools; `propose_action` only returns the command text. Tool definitions carry a contract version and tier
  ([STABILITY.md](STABILITY.md)).
- **Read-only:** tools write no project file. The plan is computed without refreshing `preflight.tsv` and
  `left_out.tsv`, the `doctor` tool checks folder permissions without creating a probe file and skips the registry
  probe, and `status` reports an interrupted workbench job without rewriting its record. The only subprocesses are
  queries (`squeue` when a Slurm submission is recorded; version, `docker info` and image-inspect queries for `doctor`). The one write is the
  audit log `<output>/logs/assistant_log.jsonl` (source `mcp`). `tests/test_mcp_contract.py` runs every tool on a
  fixture project and fails if any other file changes or a job command is started.
- **Data:** the same limits and redaction as the assistant (paths shortened, secrets removed, no images, no phenotype
  tables, no files outside the output). The results go to the model your MCP client uses; that is the client's data
  flow, not UnifiedNeuroPrep's. With a cloud model in the client, treat MCP results like assistant tool results.

## Packages and `--shareable`

`package` writes `<output>/packages/*.tar` with SHA-256 manifests. Archives contain derivatives, QC records, logs,
`sessions.csv` (with phenotype columns when configured) and copies of the source phenotype files (`participants.tsv` /
`.json`, `phenotype/`, sessions tables, `[phenotype].file`). Nothing is uploaded. `provenance.json` and the
reproducibility record leave out user, host and home-folder names.

`--shareable` rewrites text members (`.json .txt .log .tsv .csv .md .html .toml`): the BIDS root becomes `<bids>`, the
output `<output>`, the work folder `<work>`, the home folder `~`, the user name `<user>` and the host name `<host>`;
owner names in the tar headers are dropped. It does **not** remove subject labels, ages, diagnoses or other phenotype
values, does not deface images and does not change binary files. It is a convenience for removing local identifiers
of the computer, not de-identification of participants.

## Skills installer (`./run.sh skills`)

`list` and `check` only read. `install` copies (or with `--link`, symlinks) the folders in `skills/` (each one
self-contained, including its generated lessons) into the agent folders it prints (`~/.claude/skills/`, `~/.agents/skills/`, `~/.cursor/skills/`, or
the same folders in a project) and writes a `.unifiedneuroprep-skill.json` manifest in each. Project scope also adds a
marked block to `<project>/AGENTS.md` (Codex) or rule files in `<project>/.cursor/rules/` (Cursor). An existing file
that differs is replaced only with `--force`, unless it is an unedited earlier copy from this installer. `--dry-run`
prints the plan. The installer uses no network. The installed skills are instructions for your coding agent; the
data-transfer skill describes downloads and uploads that the agent should run only after you agree to the source,
destination and size.

## Guidance for controlled or clinical data

1. **Confirm the computer is approved** for the data's classification before copying data to it; UnifiedNeuroPrep does
   not check this.
2. **Use pseudonymous BIDS labels**, keep phenotype tables minimal, and keep the input, output, work folder and DICOM
   work folder in storage only your project can read.
3. **Processing:** use local `.sif` images and a filled template cache; add `--notrack` through
   `[execution].fmriprep_args`; run on nodes without internet access if your rules require it.
4. **Model features:** either do not configure a provider, or use Ollama (or another model) running on an approved
   computer. A cloud provider is appropriate only when your agreement with that provider covers the data. Do not
   select QC figures of non-defaced data for image review with a cloud model.
5. **MCP:** connect `./run.sh mcp` only to a client whose model is approved for the data, or to a local model.
6. **Workbench:** run it on your own workstation or a compute allocation of your own, not on a shared login node, and
   do not run it where other people have accounts unless the same-user check works there (Linux with `/proc/net/tcp`).
7. **Sharing:** treat every package as containing participant data. `--shareable` removes computer identifiers only.
8. **Logs:** `assistant_log.jsonl`, `processing_log.md` and run records stay in the output; include them in your data
   retention and deletion plan.

## Residual risks

- The workbench token is handed to anyone who can reach `/api/health` on loopback with the right `Host` header; the
  same-user check closes this only where `/proc/net/tcp` is available.
- Processing containers have network access unless the computer itself has none.
- Log excerpts sent by the assistant may contain identifiers that a tool printed.
- Key redaction recognises the configured key and common key formats; an unusual secret printed into a log under the
  project output could still be sent in a log excerpt.
