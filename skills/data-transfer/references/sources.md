# Transfer methods by source: details and lessons

## rclone cloud remotes

- Every `rclone cat` / `lsf` on a path re-resolves it; in a folder with thousands of files one call took ~30 s on one
  provider. Do not loop over thousands of small `rclone cat` calls: list once, or serve the folder
  (`rclone serve http <remote:folder> --addr unix://<private dir>/rclone.sock --read-only --vfs-cache-mode off`
  inside the job) and read with curl.
- `--vfs-read-chunk-streams 4` on serve made ranged reads slower and logged "context canceled": keep the defaults.
- Python `http.client` reading from the serve socket reached 3.5-6 MB/s, curl 21 MB/s on the same node.
- OAuth providers with single-use refresh tokens: several rclone processes sharing one token refresh concurrently
  and invalidate each other (`couldn't fetch token: invalid_grant`), together with rate limits (HTTP 429). In-flight
  reads fail with curl rc=18 and 0 bytes. Retry in the script (old curl versions do not retry rc=18), keep concurrency
  moderate (~8 tasks x 4 streams was at one provider's limit), run one transfer job per account at a time, and check
  afterwards that `rclone lsf <remote>:` still works; a dead token needs the user to re-authorize
  (`rclone config reconnect <remote>:`, interactive).
- A refused destination listing (rate limit) can make rclone re-upload that whole folder: keep `--tpslimit` low,
  restart a copy whose log shows `error reading destination directory`, repeat a check with refused listings.
- A big remote download (~4 TB + ~0.9 TB) took about a day with one `rclone copy --transfers 8`.
- Shared links of some providers cannot be opened by path; they may need a provider-specific header and the shared
  folder's id (resolve the link once through the provider's API, then set them for every rclone command of the job).
- Other users' folders can be owner-only: use what was shared with you, never work around permissions.

## Members of huge remote zips (no full download)

A release with one multi-GB zip per session (e.g. ~2800 zips, 12 TB) where only the cleaned rest volumes and motion
files are needed (~1.6 of ~4.4 GB per zip):
1. Save the listing (`rclone lsl <remote:folder> > zips.txt`).
2. Test on 2 zips: `REMOTE=... ZIP_LIST=zips.txt OUT=<dest>/members KEEP='<regex>' REQUIRE='<regex>' LIMIT=2 bash
   scripts/zip_members_job.sh` inside a short job; check CRC results in the log TSV.
3. Run as an array (e.g. 8 tasks x 4 workers): measured 34-38 MB/s per node, ~167 MB/s aggregate, ~4.3 TB in 6.6 h,
   0 CRC errors; ~1 % of zips failed twice from provider rate limits before in-script retries were added. Rerun
   failures with one task after moving the `.err` markers aside.
4. Sessions with fewer runs than expected can be complete: the zip holds only those runs (`REQUIRE` defines "done").
How it works: the zip tail (end-of-central-directory, ZIP64 locator / record, central directory) is read by HTTP
Range, then each selected member's local header and compressed bytes, decompressed with zlib (method 8) or copied
(method 0), checked against the central-directory CRC32 and size before `.part` is renamed.

## Public S3 and OpenNeuro

- Anonymous S3 with rclone: `":s3,provider=AWS,env_auth=false,region=us-east-1:<bucket>/<prefix>"` with
  `--s3-chunk-size 64M --multi-thread-streams 4`; per-subject filters generated from a subject list keep it small.
  Some buckets hold both a BIDS tree and tar copies of it: download only one.
- **The OpenNeuro S3 listing can hide snapshot files**: in one dataset every anatomical NIfTI carried an S3 delete
  marker (an export glitch), so rclone / aws listings showed 0 T1w while the snapshot had hundreds. Before any
  OpenNeuro download compare the S3 counts with the snapshot file list from the GraphQL API
  (`snapshot(datasetId: "<accession>", tag: "<version>") { files(recursive: true) { filename size urls } }`); on a
  mismatch download through the snapshot's versioned URLs (`?versionId=`), with size checks and `gzip -t`.
- Record the snapshot version (CHANGES file or the API).

## DataLad / git-annex datasets

- `datalad clone <url> <dest>` fetches metadata only: every file (including JSON sidecars and participants.tsv in some
  datasets) is an annexed symlink whose key holds the size (`MD5E-s<bytes>--...`), so inventory and size estimate come
  from `git ls-files` + the keys without any download. `git annex whereis --json <file>` gives the content URLs.
- Download job: probe = a 150 MB range of the largest selected file; `git annex get --jobs N` on the selected paths;
  `git annex fsck` (MD5 of every fetched file); `gzip -t`; a done marker. git-annex writes its location log into the
  local git-annex branch, so set a local git identity in the job (nothing is pushed).
- Slow or overloaded content servers answered "502 Bad Gateway" / short bodies under load: with `--jobs 8` about 20 %
  of files failed; `--jobs 2` with `-c annex.retry=5 -c annex.retry-delay=30` and up to 3 passes over the missing
  files worked. Annex content on an S3 special remote is readable anonymously and fast: more jobs are fine there.
- `git annex get` resumes; if your job uses claim files, move the finished job's claims aside before resubmitting.
- Deleting a clone: the content lives in `.git/annex/objects` with read-only directories, so `rm -rf` leaves it
  ("Permission denied") and frees nothing. `chmod -R u+w <clone>/.git` first (or `datalad drop` /
  `git annex uninit`), then delete, in a job.

## Access-controlled archives

- Approval first (data use agreement / certification); the user logs in; never store, print or share credentials.
- Interactive password prompts: the user runs that command themselves.
- `nda-tools`: needs a recent Python (old system Pythons fail); on old Linux distributions pin wheels that exist for
  the system glibc (`--only-binary` for numpy / pandas) instead of building from source; always pass a download
  directory (`-d`) on large storage and a log directory, not the home default.
- **IP-locked download links**: some archives generate links that work only from the IP address that created them.
  From another IP the server can answer HEAD with the real Content-Length, yet every GET returns a tiny zip with only
  a README ("different from the IP address you used"). Generate the link from a browser whose traffic leaves through
  the downloading host (e.g. a SOCKS tunnel to that node with proxy DNS), check the egress IP inside the job before
  the download (abort when it differs), and test with a 1 KB range read first, unless the link limits requests.
- **Key-limited links**: some keys allow only a few requests; every probe, test read, extra connection and retry
  counts, and a key was invalidated after ~10 min / 11 GB of parallel reads. For such sources: no probe, no test
  reads, no multi-connection downloader, ONE plain `curl` GET per key, a time limit that covers the slowest rate seen
  (a timeout burns the key), and never resume a file across keys (archives are rebuilt per key).
- One connection per account at a time on some archives (a second download gets 503, also from another session of
  the same user): run the files one after another, chained with dependencies; check for other running downloads from
  the same account first.

## Aspera-only portals (no HTTPS link)

The page asks the portal for an Aspera transfer spec and hands it to Aspera Connect on the user's computer. With the
`ascp` CLI the data can go straight to the server:
User side (give these steps; the user logs in):
1. Open a browser whose traffic leaves through the download host (tunnel as above); confirm the IP.
2. Log in, accept the data use terms, open devtools Network BEFORE clicking download, select the packages, click
   download, CANCEL Aspera Connect when it pops up (it does not use the browser proxy and would download locally).
3. Network panel -> "Save All As HAR"; upload the HAR to the server as a file (pasting into an editor can drop the
   first characters). Stay logged in until the download is done.
Agent side:
1. `chmod 600` the HAR at once (it holds the session cookie).
2. Devtools truncate bodies at ~1 MB, so the token / host after a long path list are lost: replay the request with
   `scripts/aspera_spec_from_har.py <har>` on the download host (with the user's OK) -> spec JSON (mode 600).
3. The token accepts ONLY the exact full path list ("Authorization refused: token doesn't match file list" for a
   subset): always pass the whole list; split work with multi-session `-C i:N` (every session sends the same list);
   resume with `-k 2`.
4. Speed: portals cap per user (1 session ~35 MB/s, 2-4 sessions 39-70 MB/s at different times of day): use 2.
5. While multi-session ascp runs, the final name exists as a 0-byte / sparse file beside `<name>.aspera-ckpt`
   (single session: `<name>.partial`): never count those as finished (a naive md5 check once reported ~90 false BAD).
   A `.partial` left by an earlier single-session test can sit beside a file a later run finished:
   `check_aspera_download.py` md5-verifies such files and only then removes the stale `.partial`. Run speed tests
   with the same `-C i:N` as the real job.
6. A restarted ascp first compares every listed file with the server (`-k 2`); with ~11,000 files that took about an
   hour with no data flowing.
7. Token expired mid-way: replay the HAR again (works while the user stays logged in) or ask for a new HAR. After the
   download, ask the user, then delete the HAR, the spec and the file lists.

## Shell and scheduler pitfalls

- `echo "$(date) rc $?"` prints the exit code of `date`: save `rc=$?` first.
- `sbatch --export` splits values at commas: an S3 remote string `":s3,provider=AWS,..."` arrived as `":s3"` and five
  downloads failed at once (the probe printed an absurd rate because the read failed in 0 s). Pass parameters
  through an env file that the job sources.
- The scheduler executes a spooled copy of the batch script: resolve helper scripts from a fixed path (e.g. a
  `SCRIPTS` variable), never from `$0`.
- A partition list that contains a partition whose per-user submit limit is reached can make the whole submission
  fail; submit to the partitions that have room.
- Site shells may wrap scheduler commands with caching functions: after an update, verify with the real binary
  (`command squeue`, `/usr/bin/scontrol show job <id>`) before repeating the update.
