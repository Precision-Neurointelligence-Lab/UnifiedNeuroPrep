"""Small synthetic BIDS EEG runtime check; run inside the pinned EEG container."""
from __future__ import annotations

import csv
import math
from pathlib import Path
import subprocess
import sys

import mne
import numpy as np


def main() -> None:
    root = Path(sys.argv[1]).resolve()
    repo = Path(__file__).resolve().parents[1]
    eeg = root / "smoke_bids/sub-01/eeg"
    eeg.mkdir(parents=True, exist_ok=True)
    sfreq = 128
    t = np.arange(160 * sfreq) / sfreq
    data = np.array([1e-5 * np.sin(2 * math.pi * f * t) for f in (6, 10, 14, 20)])
    raw = mne.io.RawArray(data, mne.create_info(["Fz", "Cz", "Pz", "Oz"], sfreq, "eeg"), verbose=False)
    path = eeg / "sub-01_task-rest_eeg.fif"
    raw.save(path, verbose=False)
    (eeg / "sub-01_task-rest_events.tsv").write_text(
        "onset\tduration\ttrial_type\n0\t80\tEO\n80\t80\tEC\n")
    (root / "smoke_bids/task-rest_eeg.json").write_text('{"PowerLineFrequency": 50}')
    output = root / "smoke_output"
    subprocess.run([sys.executable, str(repo / "pipelines/eeg/generic/preprocess.py"),
                    "--bids", str(root / "smoke_bids"), "--output", str(output)], check=True)
    with (output / "index.csv").open(newline="") as stream:
        rows = list(csv.DictReader(stream))
    assert len(rows) == 2, rows
    assert {r["condition"] for r in rows} == {"EO", "EC"}, rows
    assert all(r["status"] == "success" for r in rows), rows
    print("synthetic generic EEG smoke test passed")


if __name__ == "__main__":
    main()
