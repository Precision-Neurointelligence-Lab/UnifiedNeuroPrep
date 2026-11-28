# Agent operating guide

This repository provides a reusable, local-first multimodal BIDS preprocessing CLI. Read `README.md`, `examples/project.toml`, and the user's study config. The same workflow applies to Codex, Claude Code and Antigravity. If operating on a managed cluster, also follow that site's instructions.

If the user supplies DICOM, use `./run.sh dicom` in this order: `scan`, `probe`, `convert`, `classify`, review/edit `mapping.tsv`, then `assemble` into a new BIDS folder. Use pseudonym labels and keep the work folder private. The browser workbench (`./run.sh web`) calls the same local stages. Confirm inferred task labels, excluded series and field maps before assembly. Never overwrite an existing BIDS folder.

For a processing request:

1. Keep raw BIDS and phenotypes read only. Put the study config and outputs outside the input tree. Never commit subject data, phenotypes, licenses, secrets or derivatives.
2. Run `./run.sh inventory <project.toml>` and inspect `metadata/sessions.csv`. Cross and long indicate visit structure; sex and diagnosis come only from the optional phenotype table.
3. Run `./run.sh plan <project.toml>`. Explain ready, skipped and blocked routes. Inspect input sidecars, container availability, disk space and tool-specific requirements before a long run.
4. If the user requested processing, run `./run.sh run <project.toml>`. Ready routes execute sequentially. Report blocked routes and failures with their specific reasons and log paths.
5. Run `./run.sh qc <project.toml>` to collect `qc_summary.json`. Verify actual derivatives and native tool reports. JSON run status alone does not establish image quality. EEG saves artifact decisions, figures and optional source features; fMRIPrep and QSIPrep save native reports plus run-level metrics and figures; review LST-AI masks and overlays visually. An agent may draft a QC assessment, but a researcher confirms use or exclusion.
   For coding-agent visual QC, summarize flag counts and numerical outliers first. If one rule flags most runs, inspect that rule before selecting images. Propose a small set of outliers and representative examples, show the user their local figure paths, and have them select which figures to review. Open only those selected local figures with the agent's image-viewing tool. Record which conclusions came from images and which came from numbers; cite each viewed path and describe visible findings and uncertainty. Do not claim an automatic diagnosis or final QC validity. Before asking an API model to view images, tell the user that images may consume many tokens and incur provider charges, then require explicit image selection and confirmation. Never transmit QC images automatically.
6. Run `./run.sh package <project.toml>` when the requested derivatives and QC are ready. Check the per-modality local archives and SHA-256 manifests under `<output>/packages/`; do not upload them automatically.
