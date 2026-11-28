# Agent workflow

Codex and Antigravity can read `AGENTS.md`; Claude Code can read `CLAUDE.md`. A user may ask an agent to inventory a BIDS folder, show the plan, run ready modalities and review the resulting reports. The agent should cite actual output paths and make a clear distinction between completed execution and acceptable image quality.

All built-in modalities use the same local `unifiedneuroprep` entry. The launcher checks input presence, available memory and CPU affinity, runtime and configured images, then runs ready routes sequentially. The agent should report each blocked reason and continue with other ready routes when the user requested all of them. Processing does not need a persistent bot or a scheduler.

For QC, read the numerical summaries and count reasons across sessions before selecting figures. An unusually broad flag may point to a rule or table that needs correction. Prioritize numerical outliers and a few representative cases for image review, and record which findings were image based. The researcher decides whether to accept, rerun or exclude data.
