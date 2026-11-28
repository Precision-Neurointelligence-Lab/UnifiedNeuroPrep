"""Container runtime executables.

The configured engine names stay "docker" and "apptainer". The Apptainer engine runs with the `apptainer` command
and falls back to `singularity` when only that is installed: SingularityCE 3.x and Apptainer accept the same
`run` / `exec` / `--cleanenv` / `--bind` / `--env` syntax the pipelines use.
"""
from __future__ import annotations

import shutil

APPTAINER_COMMANDS = ("apptainer", "singularity")


def apptainer_command() -> str | None:
    """`apptainer` when on PATH, else `singularity`, else None."""
    return next((name for name in APPTAINER_COMMANDS if shutil.which(name)), None)


def engine_available(engine: str) -> bool:
    """True when the engine can be called here (Apptainer also through `singularity`)."""
    if engine == "apptainer":
        return apptainer_command() is not None
    return bool(engine) and bool(shutil.which(engine))


def engine_command(engine: str) -> str:
    """The command to call for an engine; `apptainer` when neither Apptainer command is found."""
    if engine == "apptainer":
        return apptainer_command() or "apptainer"
    return engine
