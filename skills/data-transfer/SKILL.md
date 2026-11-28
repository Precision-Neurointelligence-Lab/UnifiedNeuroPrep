---
name: data-transfer
description: Moving neuroimaging data reliably - inventory and size of a remote before downloading, filters (only the modalities needed, always with phenotype files), resumable downloads from public S3 buckets, OpenNeuro, DataLad / git-annex datasets, rclone cloud remotes, HTTPS and Aspera portals, IP-locked or key-limited download links, partial extraction of selected members from huge remote zip files without downloading them, network probing to pick fast nodes, verification (checksums, CRC32, gzip -t, rclone check) and safe uploads. Use for any download, upload, copy or verification of datasets before or after preprocessing (works with the plain tools; the optional UnifiedNeuroPrep CLI takes over once the data are local). Processing is the mri-preprocessing skill; organizing results is mri-data-organization.
---

# Data transfer: inventory, filter, probe, download, verify

Neither preprocessing nor organization downloads or uploads on its own: when they find something missing, they report
it, and the transfer happens here after the user agrees (size, source, destination, time). Files in this skill:
- `references/sources.md`: methods and lessons per source (rclone remotes, huge remote zips, S3 / OpenNeuro,
  DataLad, access-controlled archives, Aspera portals, shell and scheduler pitfalls).
- `references/lessons-index.md` + `references/lessons.md`: the shared lesson rows about transfers; open the index,
  pick the topic and read only the listed lines of `references/lessons.md`.

## Before you start: ask the user

Ask ONLY for what cannot be detected, once, and record the answers (in the study's config as the BIDS input /
output paths, and in a short transfer note next to the data):
1. **Source**: the dataset location (bucket / accession / remote / portal) and, for access-controlled data, that the
   user has the approval. The user logs in or creates tokens themselves; never ask for, store or print passwords,
   cookies or tokens.
2. **Destination**: a folder outside any existing BIDS input and outside the repository, on storage with enough space.
   For data to preprocess this becomes the BIDS (or DICOM) input; results go to a separate output folder.
3. **Container images** only if the machine cannot pull them later (offline cluster).
Detect, do not ask: free space (`df -h`, the site's quota tool), tools available (`rclone`, `aws`, `datalad`,
`git-annex`, `curl`, `ascp`), whether you are on a login node or in a batch job (`$SLURM_JOB_ID`), network speed
(probe below), the remote's file list and size.

## Rules

- On a shared cluster every bulk transfer runs in a batch job with an explicit time limit, never on a login node; a
  listing, a few-MB inspection or a 150 MB probe is fine interactively. Anything server-like (e.g. `rclone serve`)
  only inside a job, on a unix socket in a private (mode 700) temporary folder, stopped by the job's EXIT trap; never
  on a network port.
- Prefer preemptible / requeueable resources only for resumable transfers; uploads run where they are not preempted.
- One writer per destination: never run two copies into the same folder (transient checksum / object-not-found
  errors). One transfer job per cloud account at a time when the provider uses single-use refresh tokens (two jobs
  refreshing concurrently invalidate each other).
- Do not watch the queue in a loop: put check + next step into the job (or chain with dependencies), give the user the
  job id and log path.
- Destinations are not the only copy: everything downloaded must be re-downloadable from the source; purged scratch
  space is fine for that, not for unique results.

## Before any download

1. **Inventory the remote once and save the listing**: counts and total size. For longitudinal needs, check session
   labels across the WHOLE listing (a dataset was once called cross-sectional from its alphabetically first files).
   Fast listings: `rclone lsf -R --files-only --format sp --fast-list <remote>` (size + path; seconds for ~15k files);
   `rclone lsl` reads every modification time and took > 10 min for the same listing. `rclone size --filter-from <f>`
   gives the filtered size; for buckets with millions of objects sum the saved listing instead.
2. **Filter** to what is needed: T1w, the rest BOLD, field maps, DWI or FLAIR as requested, plus phenotypes; skip
   task BOLD, CIFTI, derivatives and archives that duplicate content. For huge zips read the central directory first
   and fetch only the needed members (below).
3. **Phenotype files with every download**: `participants.tsv/json` at any depth (some datasets have one per site or
   under `rawdata/`), `phenotype/**`, `*_sessions.tsv/json` (per-session age), `*_scans.tsv/json` (acquisition dates)
   and the top-level files (README, CHANGES, extra CSVs). Exclude `derivatives/**` first so derivative copies of
   participants.tsv are not mixed in. Look for demographics outside the BIDS tree too (project pages, separate
   behavioural folders, ID-mapping files, harmonized-phenotype repositories). Report where age, sex and diagnosis
   live, whether age is per session or baseline only, binned or not, and what needs an application. No participants
   file at all: say so; demographics then come from the paper or the authors.
4. **Space and approval**: check free space; tell the user size, source, destination and an ETA from the probe;
   multi-TB transfers need the user's explicit OK.
5. **Record the version**: OpenNeuro snapshot tag, DataLad commit, release name, download date.

## Network probe and node choice

Per-node throughput varies a lot (the same 150 MB read: ~3 s from one node, 7 s through `rclone serve` + curl on
another, ~30 s with plain `rclone cat` there). So every large download probes first:
- `scripts/net_probe.sh --socket <sock> <file>`, `--rclone <remote:file>` or `--url <https://...>` reads 150 MB,
  prints MB/s and appends to a probe history (`$NET_PROBE_LOG`).
- A probe above ~1000 MB/s means the read FAILED; always compare bytes received with bytes requested (an IP-lock or
  error page arrives in 0.0 s and once logged as ~98 MB/s). The script reports 0 in both cases.
- Submit a small array (4-8 tasks) on different nodes; a task below `MIN_MBPS` exits without resubmitting; the rest
  drain a shared claim queue (one item at a time, `O_EXCL` claim files, `.done` / `.err` markers), so fast nodes do
  more. Never auto-resubmit slow tasks in a loop; if every task is slow, stop and tell the user.
- Tune `--transfers` / workers from the probe; check the aggregate rate once after ~10 min and extrapolate the ETA.
  BIDS trees with many small files need more parallel transfers than a few big archives.

## Methods by source (details and lessons: `references/sources.md`)

| Source | Method |
| --- | --- |
| Public S3 (anonymous) | `rclone copy ":s3,provider=AWS,env_auth=false,region=us-east-1:<bucket>/<prefix>" <dest> --s3-chunk-size 64M --multi-thread-streams 4 --filter-from <f>` or `aws s3 sync --no-sign-request` |
| OpenNeuro | S3 `openneuro.org/<accession>` = latest snapshot; first compare the S3 file counts with the snapshot file list (GraphQL); on a mismatch download the snapshot's versioned URLs |
| DataLad / git-annex | `datalad clone` (metadata only: sizes from the annex keys, no download) -> `git annex get --jobs N` -> `git annex fsck` |
| rclone cloud remote | `rclone copy <remote:path> <dest> --transfers 8 --checkers 16 --retries 10 --low-level-retries 20 --multi-thread-streams 4 --stats 10m --stats-one-line --log-file <log>`; resumable |
| Members of huge remote zips | `scripts/zip_members_job.sh` (private `rclone serve http` + `remote_zip_members.py`) or `remote_zip_members.py --base-url` for HTTPS servers with Range support |
| Access-controlled archives | the user logs in; data-use approval first; tools such as `nda-tools`; IP-locked and key-limited links (see references) |
| Aspera-only portals | `scripts/aspera_spec_from_har.py` -> `scripts/aspera_download.sh` -> `scripts/check_aspera_download.py` |
Ask before starting any access-controlled transfer.

## Verification (always, before handing over)

- `rclone check <src> <dst> --one-way --checksum --missing-on-dst <list> --differ <list>` (`--size-only` for
  multi-TB folders whose remote has no common hash, then a hash check of a sample); feed the lists to
  `rclone copy --files-from` for the retry.
- `.md5` sidecars when whole files are copied; CRC32 per zip member; `git annex fsck` for DataLad.
- `gzip -t` every `.nii.gz` that will be preprocessed (in a job). Files truncated AT THE SOURCE are source defects:
  report and exclude them, do not re-download forever.
- Report: files, size, missing / differ, defects at source, destination, probe rates, version.
Then hand the destination to the next step: the inventory and pre-flight of the mri-preprocessing skill (BIDS), or
DICOM-to-BIDS conversion with dcm2niix into a new BIDS folder.

## Uploads (sharing results)

Packaging writes local archives with SHA-256 manifests; nothing uploads on its own. For any upload: list exactly what will go where (paths, sizes, target) and get the user's explicit OK; check the target for
existing different versions; copy INTO the target folder, never `sync` (which deletes); delete nothing remote unless
the user asked for that specific removal; verify with a checksum check afterwards; check that every path an index
lists exists at the target. For very large uploads send results first (tables, matrices, index, QC), check them, then
the bulky per-session archives. A copy whose statistics show no progress for ~30 min is restarted (token refresh
errors can leave a copy at 0 B/s for hours); a listing refused by a rate limit can make rclone re-upload a whole folder,
so keep the transaction rate moderate (`--tpslimit` ~4) and avoid extra listings while uploads run. When an upload
runs far below its own earlier rate, probe other transfer nodes and resume from the fastest; before that, show that
nothing at the target is partial.

## Scripts (`scripts/`)

| Script | Purpose |
| --- | --- |
| `net_probe.sh` | 150 MB range read through a socket, rclone or HTTPS; MB/s + history row; failed reads -> 0 |
| `remote_zip_members.py` | fetch selected members of remote zips by HTTP Range (CRC32 + size checked, claim queue, retries) |
| `zip_members_job.sh` | job wrapper: private `rclone serve http` on a unix socket, probe, slow nodes exit, run the fetcher |
| `aspera_spec_from_har.py` | full Aspera transfer spec from a portal request saved in a HAR (secrets never printed, mode 600) |
| `aspera_download.sh` | multi-session resumable `ascp` download of the whole spec, then the check |
| `check_aspera_download.py` | progress + md5 check that ignores in-progress / stale partial files; writes the missing list |
All need only bash, Python 3.6+ standard library, curl and the transfer tool itself (rclone / ascp).

## Optional: with the UnifiedNeuroPrep CLI

After a download, point the study config at the destination and continue there:
```bash
./run.sh init <work>/project.toml --input <destination> --output <out> --yes   # BIDS input
./run.sh dicom scan ...                                  # DICOM input: scan, probe, convert, classify, assemble
./run.sh inventory <work>/project.toml                  # subjects, sessions, phenotype files found
./run.sh images fetch <work>/project.toml --dry-run     # container images of the planned routes; fetch after the user agrees, never inside a job
./run.sh package <work>/project.toml                    # local archives + SHA-256 manifests; nothing is uploaded
./run.sh verify <package folder, .tar or packages/>     # check a package (also after an upload/download round trip)
```
Upload the archives from `<out>/packages/` with the upload rules above; the archive's own `verify.py` lets the
recipient check every member without the CLI.
