#!/usr/bin/env python3
"""Build DSI Studio end/pass matrices from a reconstructed session and a DWI-space atlas."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

import nibabel as nib
import numpy as np
from scipy.io import loadmat, savemat

VALUES = ("count", "ncount", "mean_length", "gfa")
TYPES = ("end", "pass")


def names_from_mat(value):
    array = np.asarray(value)
    if array.dtype == np.uint8:
        text = bytes(array.ravel()).decode("utf-8", "ignore")
    else:
        text = "\n".join(str(item) for item in array.ravel())
    return [item.strip().strip("\0") for item in re.split(r"[\r\n]+", text) if item.strip().strip("\0")]


def remap_matrix(path: Path, labels: list[int], absent: set[int]):
    raw = loadmat(path)
    matrix = np.asarray(raw["connectivity"], dtype=np.float64)
    names = names_from_mat(raw["name"])
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1] or len(names) != matrix.shape[0]:
        raise ValueError(f"invalid DSI Studio matrix dimensions: {path}")
    positions = {}
    for index, name in enumerate(names):
        if not re.fullmatch(r"v\d+", name):
            raise ValueError(f"unexpected DSI Studio region {name!r} in {path}")
        label = int(name[1:])
        if label in positions or label not in labels:
            raise ValueError(f"duplicate or unexpected DSI Studio region {name!r} in {path}")
        positions[label] = index
    unexplained = set(labels) - set(positions) - absent
    if unexplained:
        raise ValueError(f"DSI Studio omitted measured atlas regions {sorted(unexplained)[:8]}: {path}")
    output = np.zeros((len(labels), len(labels)), dtype=np.float64)
    present = [index for index, label in enumerate(labels) if label in positions]
    source = [positions[labels[index]] for index in present]
    output[np.ix_(present, present)] = matrix[np.ix_(source, source)]
    absent_positions = [index for index, label in enumerate(labels) if label in absent]
    output[absent_positions, :] = np.nan
    output[:, absent_positions] = np.nan
    valid = output[np.ix_([index for index in range(len(labels)) if index not in absent_positions],
                           [index for index in range(len(labels)) if index not in absent_positions])]
    if not valid.size or not np.isfinite(valid).all() or (valid < -1e-8).any():
        raise ValueError(f"non-finite or negative measured DSI Studio edge: {path}")
    asymmetry = float(np.max(np.abs(valid - valid.T)))
    if asymmetry > 1e-5:
        raise ValueError(f"asymmetric DSI Studio matrix ({asymmetry}): {path}")
    return output, {"nodes": len(labels), "nodes_without_dwi": len(absent),
                    "native_max": float(np.max(matrix)) if matrix.size else 0.0,
                    "nonzero_edges": int(np.count_nonzero(np.triu(np.nan_to_num(output), 1))),
                    "max_asymmetry": asymmetry, "finite_measured_edges": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ("fib", "tract", "atlas", "mask", "out", "fixer"):
        parser.add_argument("--" + field, type=Path, required=True)
    parser.add_argument("--label", required=True)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--labels-file", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]*", args.label):
        raise ValueError("atlas label must be a simple name")
    atlas = nib.load(args.atlas)
    mask = nib.load(args.mask)
    if atlas.shape[:3] != mask.shape[:3] or not np.allclose(atlas.affine, mask.affine, atol=1e-3):
        raise ValueError("atlas and DWI brain mask are not on the same grid")
    values = np.asanyarray(atlas.dataobj)
    if not np.isfinite(values).all() or not np.array_equal(values, np.rint(values)) or (values < 0).any():
        raise ValueError("atlas must have finite nonnegative integer labels")
    labels = (json.loads(args.labels_file.read_text(encoding="utf-8"))["labels"]
              if args.labels_file else sorted(int(value) for value in np.unique(values) if value > 0))
    if labels != sorted(set(labels)) or any(not isinstance(value, int) or value <= 0 for value in labels):
        raise ValueError("expected atlas labels must be sorted unique positive integers")
    if not set(int(value) for value in np.unique(values) if value > 0).issubset(labels):
        raise ValueError("registered atlas contains labels outside the expected node list")
    if len(labels) < 2:
        raise ValueError("atlas has fewer than two regions on this DWI grid")
    inside = np.asanyarray(mask.dataobj) > 0
    absent = {label for label in labels if not np.count_nonzero(values == label) or
              np.count_nonzero(inside & (values == label)) / np.count_nonzero(values == label) < .10}
    if len(absent) == len(labels):
        raise ValueError("no atlas regions have sufficient DWI brain-mask coverage")
    args.out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="dsi_", dir=args.out.parent) as temporary:
        work = Path(temporary)
        subprocess.run([sys.executable, str(args.fixer), str(args.fib), str(work / "gqi.fib.gz"),
                        "--report", str(args.out / "fib_nan_fixed.tsv")], check=True)
        shutil.copyfile(args.tract, work / "dsi.trk.gz")
        shutil.copyfile(args.atlas, work / f"{args.label}.nii.gz")
        with (work / f"{args.label}.txt").open("w") as stream:
            for label in labels:
                stream.write(f"{label}\tv{label}\n")
        command = ["dsi_studio", "--action=ana", "--source=gqi.fib.gz", "--tract=dsi.trk.gz",
                   f"--connectivity={args.label}.nii.gz", "--connectivity_type=end,pass",
                   "--connectivity_value=count,ncount,mean_length,gfa", "--connectivity_threshold=0",
                   "--connectivity_output=matrix", f"--thread_count={args.threads}"]
        with (args.out / "dsi_ana.log").open("w") as stream:
            subprocess.run(command, cwd=work, stdout=stream, stderr=subprocess.STDOUT, check=True)
        matrices = {}
        qc = {"atlas": args.label, "labels": labels, "nodes_without_dwi": sorted(absent), "metrics": {}}
        for value in VALUES:
            for kind in TYPES:
                key = f"{value}_{kind}"
                native = work / f"dsi.trk.gz.{args.label}.{value}.{kind}.connectivity.mat"
                if not native.is_file():
                    raise ValueError(f"DSI Studio did not write {key} for {args.label}")
                matrix, metrics = remap_matrix(native, labels, absent)
                matrices[key] = matrix
                qc["metrics"][key] = metrics
                shutil.copyfile(native, args.out / native.name)
        for kind in TYPES:
            # DSI Studio's default rule on the native matrix: edges below 0.1% of its maximum, taken
            # before regions without DWI coverage are set to NaN, become 0.
            matrix = matrices[f"count_{kind}"].copy()
            matrix[matrix < 0.001 * qc["metrics"][f"count_{kind}"]["native_max"]] = 0
            matrices[f"count_{kind}_thr0001"] = matrix
        final = args.out / f"atlas-{args.label}_pipeline-dsistudio_sc.mat"
        savemat(final, {"labels": np.asarray(labels, dtype=np.int32)[None, :],
                        "nodes_no_dwi": np.asarray(sorted(absent), dtype=np.int32)[None, :],
                        **matrices}, do_compression=True)
        (args.out / "matrix_qc.json").write_text(json.dumps(qc, indent=2) + "\n")
        print(final)


if __name__ == "__main__":
    main()
