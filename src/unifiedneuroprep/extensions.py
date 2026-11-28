"""Small declarative contract for additional BIDS modalities."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re
import tomllib

_NAME = re.compile(r"^[a-z][a-z0-9_]*$")


@dataclass(frozen=True)
class Extension:
    name: str
    input_glob: str
    entry: Path
    required_tools: tuple[str, ...]
    required_assets: tuple[Path, ...]


def load_extensions(repo: Path) -> dict[str, Extension]:
    found: dict[str, Extension] = {}
    for manifest in sorted((repo / "extensions").glob("*.toml")):
        with manifest.open("rb") as stream:
            data = tomllib.load(stream)
        name = data.get("name", "")
        pattern = data.get("input_glob", "")
        entry = Path(data.get("entry", ""))
        if not isinstance(name, str) or not _NAME.fullmatch(name) or name in {"smri", "fmri", "dwi", "eeg", "flair"} \
                or not isinstance(pattern, str) or not pattern or Path(pattern).is_absolute() or ".." in Path(pattern).parts:
            raise ValueError(f"invalid extension manifest: {manifest}")
        if entry.is_absolute() or ".." in entry.parts or not entry.parts:
            raise ValueError(f"invalid entry in {manifest}")
        required_tools = tuple(data.get("required_tools", []))
        if any(not _NAME.fullmatch(key) for key in required_tools):
            raise ValueError(f"invalid required_tools in {manifest}")
        assets = tuple(Path(p) for p in data.get("required_assets", []))
        if any(p.is_absolute() or ".." in p.parts for p in assets):
            raise ValueError(f"invalid required_assets in {manifest}")
        if name in found:
            raise ValueError(f"duplicate extension: {name}")
        found[name] = Extension(name, pattern, repo / entry, required_tools, assets)
    return found


def has_input(bids: Path, participant_id: str, session_id: str, extension: Extension) -> bool:
    visit = bids / participant_id / session_id if session_id else bids / participant_id
    return any(p.is_file() for p in visit.glob(extension.input_glob))
