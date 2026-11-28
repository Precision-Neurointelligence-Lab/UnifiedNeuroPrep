# Security policy

## Reporting a vulnerability

Please report security problems privately through GitHub: open the repository's **Security** tab and choose
**Report a vulnerability** (GitHub private vulnerability reporting). This creates a draft security advisory that only
you and the maintainers can see; the discussion, the fix and the credit are handled there.

Please do not open a public issue, pull request or discussion for a suspected vulnerability, and do not include real
participant data, phenotype tables, API keys or license files in a report. A minimal synthetic BIDS folder, the
command you ran, the UnifiedNeuroPrep commit and the relevant log lines (with paths and keys removed) are enough.

Useful reports include, for example:

- the local workbench (`./run.sh web`) accepting a request from another computer, another local account or a web
  page other than the workbench itself;
- the project assistant (`./run.sh ask`, workbench conversation) or the MCP server (`./run.sh mcp`) reading files
  outside the project output, sending images or phenotype tables, running a command without the user's
  confirmation, or the MCP server changing a project;
- an API key appearing in a log, tool result, package or error message;
- `package --shareable` leaving a local path, user or host name in a rewritten text record;
- the skills installer writing outside the folders it reports, or replacing a user's file without `--force`.

Problems inside third-party tools (fMRIPrep, QSIPrep, QSIRecon, LST-AI, MNE, FreeSurfer, container runtimes) should go
to those projects; tell us too when UnifiedNeuroPrep's way of calling them makes the problem worse.

## Supported versions

UnifiedNeuroPrep is released from the `main` branch. Security fixes go into the newest commit of `main`; older
commits and copies are not patched. Update with `git pull` (then `./run.sh skills check` if you installed the agent
skills).

| Version | Supported |
| --- | --- |
| `main` (newest commit) | yes |
| any older commit or fork | no |

## Before you rely on it for controlled data

Read [docs/THREAT_MODEL.md](docs/THREAT_MODEL.md). It lists, per component, what is read, what is written, what can
leave the computer and when, where API keys come from, which network ports are opened, and what an operator of
controlled or clinical data should configure. Interface stability tiers are in [docs/STABILITY.md](docs/STABILITY.md).
