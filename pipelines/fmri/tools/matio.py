#!/usr/bin/env python3
"""
MATLAB .mat input/output for the pipeline: every .mat it writes is MATLAB v7.3 (HDF5), every reader accepts v5 too.

Lab decision 2026-10-31: one format for all datasets. v7.3 has no 4 GB limit per variable (MATLAB v5 has; large
studies such as ExampleStudy Schaefer400 FC ~7 GB cannot be written as v5) and allows reading one cell (one run) without
loading the whole file, which a deep-learning data loader needs. MATLAB reads both with `load`; in Python v7.3 needs
h5py / hdf5storage / mat73 (scipy.io.loadmat reads v5 only).

  is_v73(path)                      True for an HDF5 (v7.3) file
  save_v73(path, mat)               write a dict as v7.3 (hdf5storage, MATLAB-compatible, no Python metadata), atomic
  add_text_variable(path, name, s)  append a char variable to an existing v7.3 file
  load_any(path)                    dict of variables for v5 or v7.3 (cells as numpy object arrays, as scipy gives them)
  iter_cells(path, var, id_var)     yields (id string, array) per cell; v7.3 reads one cell at a time (h5py)
  read_cell(path, var, i)           one cell (0-based) from a v5 or v7.3 file
  convert_to_v73(src, dst, extra)   v5 -> v7.3 copy (+ extra variables), then every variable compared with the source
  compare(a, b)                     None when two loaded dicts hold the same values, else a description
Command line: matio.py convert <src.mat> <dst.mat>   |   matio.py check <a.mat> <b.mat>
"""
import os
import sys

import h5py
import numpy as np
import scipy.io as sio


def is_v73(path):
    return h5py.is_hdf5(str(path))


def _hdf5storage():
    """The shared environment has hdf5storage 0.2.2 (NumPy 2 compatible) since 2026-10-31. The alias below only matters
    for an older environment with hdf5storage 0.1.19, which still names np.unicode_ (removed in NumPy 2). Output of
    both versions read back in MATLAB R2020a: identical to the v5 originals."""
    if not hasattr(np, "unicode_"):
        np.unicode_ = np.str_
    import hdf5storage
    return hdf5storage


def save_v73(path, mat):
    hdf5storage = _hdf5storage()
    path = str(path)
    tmp = path + ".part"
    hdf5storage.savemat(tmp, mat, appendmat=False, format="7.3", matlab_compatible=True, store_python_metadata=False,
                        truncate_existing=True)
    os.replace(tmp, path)


def add_text_variable(path, name, text):
    """Append a char variable (e.g. the NACC `task`) to an existing v7.3 file without rewriting it."""
    _hdf5storage().write(text, path="/" + name, filename=str(path), matlab_compatible=True,
                         store_python_metadata=False, truncate_existing=False)


def read_strings(path, var):
    """A cell array of strings (e.g. run_id) as a list, without reading the data cells"""
    path = str(path)
    if not is_v73(path):
        return [_cell_str(x) for x in sio.loadmat(path, variable_names=[var])[var].ravel()]
    with h5py.File(path, "r") as h:
        return [_cell_str(_h5_value(h, r)) for r in np.ravel(h[var][()], order="F")]


def write_strings(path, var, values):
    """Write / replace a (n, 1) cell array of strings in an existing v7.3 file without rewriting the other variables
    (the lab ID columns subject_id / session_id / run_id, docs/id_rule.md)."""
    cell = np.empty((len(values), 1), dtype=object)
    for i, v in enumerate(values):
        cell[i, 0] = str(v)
    with h5py.File(str(path), "a") as h:
        if var in h:
            del h[var]
    _hdf5storage().write(cell, path="/" + var, filename=str(path), matlab_compatible=True,
                         store_python_metadata=False, truncate_existing=False)
    back = read_strings(path, var)
    if back != [str(v) for v in values]:
        raise RuntimeError(f"{path}: {var} written but read back differently")


def _h5_value(h, obj):
    """Read an h5py object written by MATLAB / hdf5storage into the same shapes scipy.io.loadmat returns."""
    if isinstance(obj, h5py.Reference):
        obj = h[obj]
    cls = obj.attrs.get("MATLAB_class", b"")
    cls = cls.decode() if isinstance(cls, bytes) else str(cls)
    if isinstance(obj, h5py.Group):
        return {k: _h5_value(h, obj[k]) for k in obj.keys()}
    a = obj[()]
    if cls == "cell":
        refs = np.asarray(a).T                     # MATLAB column-major
        out = np.empty(refs.shape, dtype=object)
        for idx in np.ndindex(refs.shape):
            out[idx] = _h5_value(h, refs[idx])
        return out
    if cls == "char":
        if obj.attrs.get("MATLAB_empty", 0):
            return np.array([""])
        return np.array(["".join(chr(c) for c in np.ravel(np.asarray(a).T, order="C"))]) if np.asarray(a).ndim else np.array([chr(int(a))])
    if obj.attrs.get("MATLAB_empty", 0):
        return np.zeros((0, 0))
    a = np.asarray(a)
    return a.T if a.ndim >= 2 else a.reshape(1, -1) if a.ndim == 1 else a.reshape(1, 1)


def load_any(path):
    path = str(path)
    if not is_v73(path):
        return {k: v for k, v in sio.loadmat(path).items() if not k.startswith("__")}
    with h5py.File(path, "r") as h:
        return {k: _h5_value(h, h[k]) for k in h.keys() if not k.startswith("#")}


def _cell_str(x):
    v = np.ravel(x)
    return str(v[0]) if v.size else ""


def iter_cells(path, var, id_var="run_id"):
    path = str(path)
    if not is_v73(path):
        d = sio.loadmat(path)
        ids = d[id_var].ravel() if id_var in d else [None] * d[var].size
        for i, c in zip(ids, d[var].ravel()):
            yield (_cell_str(i) if i is not None else None), c
        return
    with h5py.File(path, "r") as h:
        refs = np.ravel(h[var][()], order="F")
        ids = np.ravel(h[id_var][()], order="F") if id_var in h else [None] * len(refs)
        for i, r in zip(ids, refs):
            yield (_cell_str(_h5_value(h, i)) if i is not None else None), _h5_value(h, r)


def read_cell(path, var, i):
    path = str(path)
    if not is_v73(path):
        return sio.loadmat(path, variable_names=[var])[var].ravel()[i]
    with h5py.File(path, "r") as h:
        return _h5_value(h, np.ravel(h[var][()], order="F")[i])


def compare(a, b, where=""):
    if isinstance(a, dict) or isinstance(b, dict):
        if not (isinstance(a, dict) and isinstance(b, dict)) or set(a) != set(b):
            return f"{where}: keys {sorted(a) if isinstance(a, dict) else type(a)} vs {sorted(b) if isinstance(b, dict) else type(b)}"
        for k in a:
            r = compare(a[k], b[k], f"{where}/{k}")
            if r:
                return r
        return None
    a, b = np.asarray(a), np.asarray(b)
    if a.dtype == object or b.dtype == object:
        if a.shape != b.shape:
            return f"{where}: cell shape {a.shape} vs {b.shape}"
        for idx in np.ndindex(a.shape):
            r = compare(a[idx], b[idx], f"{where}{list(idx)}")
            if r:
                return r
        return None
    if a.dtype.kind in "US" or b.dtype.kind in "US":
        return None if [str(x) for x in a.ravel()] == [str(x) for x in b.ravel()] else f"{where}: text {a.ravel()[:1]} vs {b.ravel()[:1]}"
    if a.size == b.size == 0:
        return None
    if a.shape != b.shape:
        return f"{where}: shape {a.shape} vs {b.shape}"
    if a.dtype != b.dtype:
        return f"{where}: dtype {a.dtype} vs {b.dtype}"
    return None if np.array_equal(a, b, equal_nan=a.dtype.kind == "f") else f"{where}: values differ"


def convert_to_v73(src, dst, extra=None):
    src, dst = str(src), str(dst)
    d = load_any(src)
    mat = dict(d)
    mat.update(extra or {})
    save_v73(dst, mat)
    back = load_any(dst)
    want = dict(d)
    if extra:
        want.update({k: back[k] for k in extra})   # extra variables are checked by presence only
    r = compare(want, back)
    if r:
        os.remove(dst)
        raise RuntimeError(f"{src} -> {dst}: {r}")
    return sorted(back)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "convert":
        print(convert_to_v73(sys.argv[2], sys.argv[3]))
    elif len(sys.argv) == 4 and sys.argv[1] == "check":
        r = compare(load_any(sys.argv[2]), load_any(sys.argv[3]))
        print(r or "identical"); sys.exit(1 if r else 0)
    else:
        print(__doc__); sys.exit(2)
