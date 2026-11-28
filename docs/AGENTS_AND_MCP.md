# Coding agents, Q&A assistant and MCP

UnifiedNeuroPrep can be driven by a coding agent, asked questions through an optional Q&A mode and project assistant, and inspected from your own MCP client. None of these is required for processing, and none uploads data by default; see the [threat model](THREAT_MODEL.md) for every data flow.

## Use with a coding agent

Give your coding agent the repository and your project config. [AGENTS.md](../AGENTS.md) describes how to inventory, plan, run, collect QC and package without changing source data; [AGENT_WORKFLOW.md](AGENT_WORKFLOW.md) summarises the expected behaviour.

Install the bundled [agent skills](../skills/README.md) (data transfer, preprocessing, organization) with one command: `./run.sh skills install --target claude` (or `codex`, `cursor`, `all`; add `--dry-run` to preview, `--scope project --project-dir DIR` for one project; `--target cursor` defaults to project scope, `--scope user` installs to `~/.cursor/skills/` without rules). The agent can summarize flags and point to native reports; a researcher records the quality decision.

## Q&A

For optional Q&A, run `./run.sh chat --provider <provider> --model <model>`. Supported providers are `openai`, `openai-compatible`, `anthropic`, `gemini` and `ollama`; there is no default. In the local workbench, paste a key into the optional AI provider panel or set `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY` or `UNIFIEDNEUROPREP_API_KEY` in your shell. Ollama runs locally without a key. Without a project, the conversation answers from a public guide and sends no project data.

## Project assistant

With a project open, the workbench conversation becomes a **project assistant**; in a terminal, ask one question with `./run.sh ask project.toml "Why did sub-01 fail in fMRI?" --provider <provider> --model <model>`. The assistant uses a plain JSON tool protocol in the prompt, so it works with every provider above, and lists the tools it used under each answer (at most 6 tool steps per question).

| Tool | Kind | What it does |
| --- | --- | --- |
| `project_summary` | read-only | Inventory counts: sessions, subjects, cross/long visits, visits per modality |
| `plan` | read-only | Routes ready, skipped or blocked, with reasons and left-out counts (as `./run.sh plan`) |
| `status` | read-only | Slurm status (as `./run.sh status`), the local workbench job and run records per route |
| `qc_summary` | read-only | `qc_summary.json`: attention, flag counts, review items, latest decisions |
| `left_out` | read-only | `left_out.tsv` reasons and `preflight.tsv` findings |
| `log_tail`, `log_search` | read-only | End of, or matching lines in, a unit's logs or a text file under the output (bounded size) |
| `explain_failure` | read-only | A unit's run records, Slurm attempts, left-out reason, last error lines and failure signature (cause, fix, retry class) |
| `processing_log` | read-only | Last entries of, or entries matching a text in, `logs/processing_log.md` (step notes left out) |
| `explain_step` | read-only | The plain-language notes of one step (why, what it does, output, signal, limitation), or the list of steps |
| `doctor` | read-only | Install self-check for the project (as `./run.sh doctor`, without the registry probe): OK/WARN/FAIL with fix hints |
| `draft_qc_note` | read-only | A draft QC note from the local evidence (text only, nothing recorded) |
| `dataset_catalog` | read-only | The public dataset catalog in `website/` (totals, one line per dataset, or one dataset's details) |
| `run` | needs confirmation | `./run.sh run` or `./run.sh run --retry-failed` |
| `cancel` | needs confirmation | `./run.sh cancel` |
| `review` | needs confirmation | `./run.sh review` with an exclude, accept (keep) or rerun decision |

Read-only tools run without asking. A state-changing tool only creates a proposal with the exact command; the workbench shows it with **Confirm** and **Cancel** (the terminal asks `y/N`), and only a confirmed proposal runs, once, through the same CLI entry point a person uses. In the workbench, a confirmed `run` on a computer without Slurm starts the usual background job (process, collect QC, package).

The assistant cannot run arbitrary shell commands or write files; it reads only the inventory, plan and records of the project and text files under the project output (paths outside it, image files and phenotype tables are rejected). Read-only tool results (counts, reasons, subject labels, short log excerpts, with local roots shown as `<output>` and `<bids>`) are sent to the selected provider; choose Ollama to keep them on your computer. API keys and key-like strings are removed from tool results, and images are never sent by a tool.

Every question, tool call with a short result summary, proposal, confirmation or cancellation and final answer is appended to `<output>/logs/assistant_log.jsonl`, without API keys; a confirmed proposal also adds one line ("assistant: <command> confirmed by the user") to `<output>/logs/processing_log.md`. The assistant drafts and recommends; a researcher records the QC decision. Terminal `chat` with a project keeps its explicit `/inventory`, `/plan`, `/run` and `/qc` commands.

## AI image review

The local workbench can list QC figures and send only images you select to the configured vision-capable model after an explicit confirmation. Generated sMRI, DWI and FLAIR SVG overlays are converted to PNG for this review; their text captions are omitted, so inspect the original QC figure too. Image requests may consume many tokens and incur API charges. Collecting QC evidence or asking a text question does not send images.

## Use from your MCP client

`./run.sh mcp project.toml [more.toml ...]` starts a read-only [Model Context Protocol](https://modelcontextprotocol.io) server on stdio, so an MCP client on your computer (Claude Code, Claude Desktop, Cursor, Codex and others) can inspect your projects. It needs no extra package and no API key: the client's own model calls the tools. It offers `list_projects`, the assistant's read-only tools above (status, inventory summary, plan, QC summary, left-out units, logs and text files under the project output, processing log, step notes, failure explanation, QC note draft, dataset catalog) and `propose_action`. With several projects, tools take a `project` argument (a name from `list_projects`).

Nothing changes a project through MCP. `run`, `retry`, `cancel` and `review` are not tools: `propose_action` returns the exact `./run.sh ...` command, and you decide whether to run it in a terminal. File reads stay inside the project output and never return images, phenotype tables or `assistant_log.jsonl`; tools write no project file other than that log. Every tool call is appended to `<output>/logs/assistant_log.jsonl` with `"source": "mcp"`, with the same key redaction as the assistant. Tool results (counts, reasons, subject labels, short log excerpts) go to whatever model your client uses.

Use absolute paths. Claude Code ([docs](https://code.claude.com/docs/en/mcp)):

```bash
claude mcp add --transport stdio unifiedneuroprep -- /path/to/UnifiedNeuroPrep/run.sh mcp /path/to/project.toml
```

Claude Desktop (`claude_desktop_config.json`, opened from Settings > Developer > Edit Config; [guide](https://modelcontextprotocol.io/docs/develop/connect-local-servers)) and Cursor (`~/.cursor/mcp.json` or `.cursor/mcp.json` in a project) use the same JSON:

```json
{
  "mcpServers": {
    "unifiedneuroprep": {
      "command": "/path/to/UnifiedNeuroPrep/run.sh",
      "args": ["mcp", "/path/to/project.toml"]
    }
  }
}
```

Codex: `codex mcp add unifiedneuroprep -- /path/to/UnifiedNeuroPrep/run.sh mcp /path/to/project.toml`.

If your client cannot find Python 3.11 or newer, add `"env": {"UNIFIEDNEUROPREP_PYTHON": "/path/to/python3"}`. The server answers both the `initialize` handshake (protocol revisions 2024-11-05 to 2025-11-25) and per-request versioning (2026-07-28), and exits when the client closes it. On a shared computer, let the client start it in your own session; do not leave it running unattended.

MCP tools carry a contract version and a stability tier; see [Stability tiers](STABILITY.md#mcp-contract).
