"""Read-only view of the public dataset catalog kept for the project page.

website/dataset-counts.js (window.UNP_DATASET_COUNTS: one {name, subjects, about[, children]} entry per study)
and website/dataset-details.js (window.UNP_DATASET_DETAILS: design, ages, modalities, source, paper per name)
are JavaScript object literals. They are parsed here with a small literal parser (strings, numbers, booleans,
null, arrays, objects, comments); nothing is executed and the files are never written.
"""
from __future__ import annotations

import json
from pathlib import Path
import re

COUNTS_FILE = "website/dataset-counts.js"
DETAILS_FILE = "website/dataset-details.js"
_TOKEN = re.compile(r"""\s+|//[^\n]*|/\*.*?\*/|'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|"""
                    r"""-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[A-Za-z_$][\w$]*|[{}\[\]:,]""", re.S)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _string(token: str) -> str:
    if token[0] == '"':
        return json.loads(token)
    return re.sub(r"\\(u[0-9a-fA-F]{4}|.)", lambda match: chr(int(match.group(1)[1:], 16))
                  if len(match.group(1)) == 5 else _ESCAPES.get(match.group(1), match.group(1)), token[1:-1])


class _Tokens:
    """Lazy tokens from one offset, so code after the literal (functions, operators) is never read."""

    def __init__(self, text: str, position: int):
        self.text, self.position, self.buffer = text, position, []

    def __getitem__(self, index: int) -> str:
        while len(self.buffer) <= index:
            if self.position >= len(self.text):
                raise ValueError("the literal ends early")
            match = _TOKEN.match(self.text, self.position)
            if not match:
                raise ValueError(f"unexpected character {self.text[self.position]!r} at offset {self.position}")
            self.position = match.end()
            token = match.group(0)
            if not token.isspace() and not token.startswith(("//", "/*")):
                self.buffer.append(token)
        return self.buffer[index]


def parse_assignment(text: str, name: str) -> object:
    """The literal value assigned to window.<name> in a JavaScript file."""
    match = re.search(r"\bwindow\." + re.escape(name) + r"\s*=", text)
    if not match:
        raise ValueError(f"window.{name} is not assigned in this file")
    value, _ = _value(_Tokens(text, match.end()), 0)
    return value


def _value(tokens: _Tokens, index: int) -> tuple[object, int]:
    token = tokens[index]
    if token == "{":
        result, index = {}, index + 1
        while tokens[index] != "}":
            key = tokens[index]
            if key[0] in "'\"":
                key = _string(key)
            elif not re.fullmatch(r"[A-Za-z_$][\w$]*|-?\d+", key):
                raise ValueError(f"unexpected object key {key!r}")
            if tokens[index + 1] != ":":
                raise ValueError(f"expected ':' after {key!r}")
            result[key], index = _value(tokens, index + 2)
            if tokens[index] == ",":
                index += 1
            elif tokens[index] != "}":
                raise ValueError(f"expected ',' or '}}' after {key!r}")
        return result, index + 1
    if token == "[":
        items, index = [], index + 1
        while tokens[index] != "]":
            item, index = _value(tokens, index)
            items.append(item)
            if tokens[index] == ",":
                index += 1
            elif tokens[index] != "]":
                raise ValueError("expected ',' or ']' in a list")
        return items, index + 1
    if token[0] in "'\"":
        return _string(token), index + 1
    if re.fullmatch(r"-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", token):
        return (float(token) if any(char in token for char in ".eE") else int(token)), index + 1
    literals = {"true": True, "false": False, "null": None}
    if token in literals:
        return literals[token], index + 1
    raise ValueError(f"unsupported value {token!r} (only literals are read)")


def load_catalog(repo: Path) -> tuple[list[dict], dict] | None:
    """(counts, details) or None when the catalog files are not part of this installation."""
    counts_path, details_path = Path(repo) / COUNTS_FILE, Path(repo) / DETAILS_FILE
    if not counts_path.is_file():
        return None
    counts = parse_assignment(counts_path.read_text(encoding="utf-8"), "UNP_DATASET_COUNTS")
    details = (parse_assignment(details_path.read_text(encoding="utf-8"), "UNP_DATASET_DETAILS")
               if details_path.is_file() else {})
    if not isinstance(counts, list) or not isinstance(details, dict):
        raise ValueError("the dataset catalog files do not hold the expected list and mapping")
    return [item for item in counts if isinstance(item, dict) and item.get("name")], details


def dataset_catalog(repo: Path, name: str = "", limit: object = None) -> dict:
    from .assistant import _limit
    count = _limit(limit, 100, 200)
    loaded = load_catalog(repo)
    if loaded is None:
        return {"dataset_catalog": f"not available: {COUNTS_FILE} is not part of this installation"}
    counts, details = loaded
    total = sum(len(item["children"]) if item.get("children") else 1 for item in counts)
    result = {"files": [COUNTS_FILE, DETAILS_FILE], "datasets": total, "entries": len(counts),
              "subjects": sum(int(item.get("subjects") or 0) for item in counts),
              "note": "an umbrella entry with children counts each child study or site as one dataset"}
    if name:
        if not isinstance(name, str) or len(name) > 100:
            raise ValueError("name must be text under 100 characters")
        needle = name.strip().lower()
        hits = [item for item in counts if item["name"].lower() == needle] or \
               [item for item in counts if needle in item["name"].lower()]
        if not hits:
            raise ValueError(f"no dataset named like {name!r}; call dataset_catalog without a name for the list")
        result["matches"] = [{**{key: value for key, value in item.items() if key != "children"},
                              **({"child_studies": len(item["children"])} if item.get("children") else {}),
                              "details": details.get(item["name"], {})} for item in hits[:count]]
        return result
    result["list"] = [{"name": item["name"], "subjects": item.get("subjects"), "about": item.get("about", ""),
                       **{key: details.get(item["name"], {}).get(key) for key in ("category", "longitudinal")
                          if key in details.get(item["name"], {})},
                       **({"child_studies": len(item["children"])} if item.get("children") else {})}
                      for item in counts[:count]]
    result["truncated"] = len(counts) > count
    return result
