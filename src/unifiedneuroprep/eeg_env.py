"""EEG Python environment: the modules the EEG route imports and a host install of the locked environment.

The container build (containers/Dockerfile) installs containers/eeg-requirements.lock.txt as is. On a host
Python (``[eeg] runtime = "python"``), ``./run.sh eeg-env <python>`` installs the same pins from binary wheels
only, without dependency resolution (the lock is the complete pinned closure). Pins listed in OPTIONAL are
declared by a locked package but never imported by the EEG route; when no wheel exists for the host (for
example netCDF4 on macOS 13 and 14) they are skipped with a message, and results do not change.

On Linux the locked wheels need glibc 2.28 or newer (h5py and netCDF4 are manylinux_2_28; numpy, scipy,
scikit-learn, pillow, contourpy and onnxruntime manylinux_2_27; onnxruntime has no source distribution).
Older hosts, such as CentOS 7 with glibc 2.17, cannot install the lock into a host Python and run the
same environment through the container route instead.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
from pathlib import Path
import re
import subprocess
import sys

TIMEOUT = 180  # seconds for one import probe (first imports on network file systems can be slow)

# (import name, pip name): modules the EEG scripts in pipelines/eeg/generic import in every run.
# A missing PyPREP or ICLabel would silently switch to the fallback detectors and change results,
# so they are required, not optional. pymatreader reads EEGLAB .set files; scikit-learn backs FastICA
# and the OAS noise covariance.
REQUIRED_MODULES = (("mne", "mne"), ("numpy", "numpy"), ("scipy", "scipy"), ("matplotlib", "matplotlib"),
                    ("sklearn", "scikit-learn"), ("pyprep", "pyprep"), ("mne_icalabel", "mne-icalabel"),
                    ("onnxruntime", "onnxruntime"), ("pymatreader", "pymatreader"))
# Added when [eeg].source = true: source connectivity. mne_connectivity imports xarray at import time.
SOURCE_MODULES = (("mne_connectivity", "mne-connectivity"), ("xarray", "xarray"))

# Locked pins that are installed when a wheel exists and skipped otherwise (canonical name -> reason).
OPTIONAL = {
    "netcdf4": "declared by mne-connectivity only for saving connectivity objects to netCDF files; "
               "the EEG route saves .npz files and never imports netCDF4",
    "cftime": "a dependency of netCDF4 only; never imported by the EEG route",
}

INSTALL_HINT = "./run.sh eeg-env {python} (installs containers/eeg-requirements.lock.txt from wheels)"
# Oldest glibc with Linux wheels for every required pin of the current lock (h5py 3.16: manylinux_2_28).
# Update together with the lock.
LOCK_MIN_GLIBC = (2, 28)
CONTAINER_HINT = ('use the container route, which runs the same lock: [eeg].runtime = "apptainer" with '
                  '[eeg].image = a SIF of the included image (./run.sh images build eeg <project.toml>), or "docker"')

_PROBE = """
import importlib, json, sys
result = {}
for name in sys.argv[1:]:
    try:
        module = importlib.import_module(name)
        result[name] = {"ok": True, "version": str(getattr(module, "__version__", ""))}
    except Exception as exc:
        result[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
print(json.dumps(result))
"""


def canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def lock_path() -> Path:
    repo = Path(os.environ.get("UNIFIEDNEUROPREP_HOME", Path(__file__).resolve().parents[2])).resolve()
    return repo / "containers" / "eeg-requirements.lock.txt"


def read_lock(path: Path | None = None) -> list[tuple[str, str]]:
    """(canonical name, pin line) for every requirement line of the lock."""
    pins = []
    for line in Path(path or lock_path()).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            pins.append((canonical(re.split(r"[\s=<>!~;\[]", line, maxsplit=1)[0]), line))
    return pins


def required_modules(source: bool) -> tuple[tuple[str, str], ...]:
    return REQUIRED_MODULES + (SOURCE_MODULES if source else ())


def probe_imports(python: str, modules: list[str] | tuple[str, ...], timeout: int = TIMEOUT) -> dict:
    """Import each module in the given interpreter. Returns {module: {"ok": bool, ...}}; raises RuntimeError."""
    try:
        # -B: no bytecode files, so the probe writes nothing into the environment.
        result = subprocess.run([python, "-B", "-c", _PROBE, *modules], capture_output=True, text=True,
                                timeout=timeout, check=False, cwd=Path(python).parent if "/" in python else None)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"importing the EEG modules took longer than {timeout} s") from exc
    except OSError as exc:
        raise RuntimeError(f"cannot start {python}: {exc}") from exc
    lines = (result.stdout or "").strip().splitlines()
    try:
        found = json.loads(lines[-1]) if lines else None
    except ValueError:
        found = None
    if result.returncode or not isinstance(found, dict):
        tail = (result.stderr or result.stdout or "").strip().splitlines()[-1:] or ["no output"]
        raise RuntimeError(f"{python} could not run the import check (exit {result.returncode}): {tail[0][:300]}")
    return found


def host_glibc() -> tuple[int, int] | None:
    """glibc version of this Linux host; None elsewhere or when unknown."""
    if not sys.platform.startswith("linux"):
        return None
    name, version = platform.libc_ver()
    match = re.match(r"(\d+)\.(\d+)", version or "")
    return (int(match[1]), int(match[2])) if name == "glibc" and match else None


def old_glibc_note() -> str:
    """Empty, or why the locked wheels cannot install on this host."""
    glibc = host_glibc()
    if glibc is None or glibc >= LOCK_MIN_GLIBC:
        return ""
    return (f"this host has glibc {glibc[0]}.{glibc[1]}; the locked Linux wheels need glibc "
            f"{LOCK_MIN_GLIBC[0]}.{LOCK_MIN_GLIBC[1]} or newer (numpy, scipy, onnxruntime, h5py), so the lock "
            "cannot be installed into a host Python here")


def install(python: str, lock: Path | None = None, *, source: bool = True, dry_run: bool = False,
            host_check: bool = True, out=None) -> int:
    """Install the locked EEG environment into `python` from wheels; skip OPTIONAL pins without a wheel."""
    out = out or sys.stdout
    pins = read_lock(lock)
    core = [line for name, line in pins if name not in OPTIONAL]
    extras = [(name, line) for name, line in pins if name in OPTIONAL]
    # --no-deps: the lock already pins the full closure; resolving again would pull netCDF4 back in
    # through mne-connectivity and try a source build where no wheel exists.
    base = [python, "-m", "pip", "install", "--no-deps", "--only-binary=:all:"]
    note = old_glibc_note() if host_check else ""
    if note and not dry_run:
        print(f"Not installing: {note}. Instead {CONTAINER_HINT}. (--no-host-check tries anyway, for example "
              "with a local wheel index built for this host.)", file=out)
        return 1
    if dry_run:
        if note:
            print(f"Note: {note}.", file=out)
        print("Would run:", " ".join(base + core), file=out)
        for _, line in extras:
            print("Would run (skipped if no wheel):", " ".join(base + [line]), file=out)
        return 0
    print(f"Installing {len(core)} locked EEG packages into {python} (wheels only) ...", file=out, flush=True)
    if subprocess.run(base + core, check=False).returncode:
        print("Install failed: a required locked package has no wheel for this platform or could not be "
              f"downloaded (see the pip message above). Instead {CONTAINER_HINT}.", file=out)
        return 1
    skipped = []
    for name, line in extras:
        result = subprocess.run(base + [line], check=False, capture_output=True, text=True)
        if result.returncode:
            skipped.append(line)
            reason = ((result.stderr or result.stdout or "").strip().splitlines() or ["no pip output"])[-1]
            print(f"Skipped {line}: no compatible wheel for this platform or download failed ({reason[:200]}). "
                  f"Not needed: {OPTIONAL[name]}. EEG results are unchanged.", file=out)
    modules = [module for module, _ in required_modules(source)]
    try:
        found = probe_imports(python, modules)
    except RuntimeError as exc:
        print(f"Import check failed: {exc}", file=out)
        return 1
    missing = [f"{module} ({found[module].get('error', 'missing')})" for module in modules
               if not found.get(module, {}).get("ok")]
    if missing:
        print("Installed, but these EEG modules do not import: " + "; ".join(missing), file=out)
        return 1
    print(f"EEG environment ready: {', '.join(modules)} import"
          + (f"; skipped {', '.join(skipped)} (pip check will list them as missing for mne-connectivity; "
             "this is expected)" if skipped else "") + ".", file=out)
    print(f'Set in project.toml: [eeg] runtime = "python", python = "{python}"', file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="unifiedneuroprep eeg-env",
                                     description="install the locked EEG environment into a host Python "
                                                 "(use a fresh virtual environment)")
    parser.add_argument("python", help="target interpreter, for example /path/to/venv/bin/python")
    parser.add_argument("--lock", type=Path, help="lock file (default containers/eeg-requirements.lock.txt)")
    parser.add_argument("--dry-run", action="store_true", help="print the pip commands only")
    parser.add_argument("--no-host-check", action="store_true",
                        help="skip the glibc check (for a local wheel index built for this host)")
    args = parser.parse_args(argv)
    return install(args.python, args.lock, dry_run=args.dry_run, host_check=not args.no_host_check)


if __name__ == "__main__":
    raise SystemExit(main())
