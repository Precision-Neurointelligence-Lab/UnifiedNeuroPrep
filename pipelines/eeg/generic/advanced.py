"""Electrode geometry, artifact removal, source features and visual QC for BIDS EEG.

The methods follow the lab pipeline's generic BIDS adapter (base module plus its source model):
template electrode positions chosen from the channel names, PyPREP noisy channels, the online
reference restored after the bad-channel search, average reference, extended Infomax ICA with
ICLabel, and an fsaverage MNE inverse. fsaverage assets are cached in the project output.
"""
from __future__ import annotations

import contextlib
import csv
import os
from pathlib import Path
import re
import shutil
import warnings

# The first MNE template that holds every EEG channel is used (standard_1005 covers 10-20/10-10/10-5 caps).
TEMPLATE_MONTAGES = (
    "standard_1005", "GSN-HydroCel-129", "GSN-HydroCel-128", "GSN-HydroCel-257", "GSN-HydroCel-256",
    "GSN-HydroCel-65_1.0", "GSN-HydroCel-64_1.0", "GSN-HydroCel-32", "EGI_256", "biosemi16", "biosemi32",
    "biosemi64", "biosemi128", "biosemi160", "biosemi256", "easycap-M1", "easycap-M10", "easycap-M43",
    "brainproducts-RNP-BA-128", "mgh60", "mgh70")
BAD_CHANNEL_RATIO = 0.30
BAD_IC_RATIO = 0.90
ICA_VARIANCE = 0.999
ICA_SEED = 97
ICA_METHODS = (("infomax_extended", "infomax", {"extended": True}), ("picard", "picard", None),
               ("fastica", "fastica", None))
ICLABEL_CLASSES = ("brain", "muscle artifact", "eye blink", "heart beat", "line noise", "channel noise", "other")
SOURCE_BANDS = {"theta": (4.0, 7.0), "alpha": (8.0, 12.0), "beta": (13.0, 30.0), "gamma": (31.0, 50.0)}
_TEMPLATES: dict[str, list[str]] = {}


class Rejected(ValueError):
    """A quality gate rejected the condition (data outcome, not a processing error)."""

    def __init__(self, reason: str, meta: dict | None = None):
        super().__init__(reason)
        self.meta = meta or {}


def template_channels(name: str) -> list[str]:
    if name not in _TEMPLATES:
        import mne
        with warnings.catch_warnings():  # MNE 1.13 announces a rename of standard_1005
            warnings.simplefilter("ignore", FutureWarning)
            _TEMPLATES[name] = list(mne.channels.make_standard_montage(name).ch_names)
    return _TEMPLATES[name]


def clean_channel_name(name: str) -> str:
    """EDF-style labels such as 'EEG Fp1-REF' -> 'Fp1' (used only to match a template)."""
    value = re.sub(r"^(EEG|eeg)[\s_-]+", "", name.strip())
    return re.sub(r"[-_](REF|Ref|ref|LE|AR|A1|A2|M1|M2|AVG|Avg|avg)$", "", value)


def choose_montage(names, reference: str | None = None, wanted: str = "",
                   channels_of=template_channels) -> tuple[str | None, dict[str, str]]:
    """-> (template, {old: new} renames) for the first template with every channel (and the reference).

    Exact names first, then case-insensitive and EDF-label matches. An explicit template that does not
    hold every channel raises; with automatic selection no match returns (None, {}).
    """
    need = list(names) + ([reference] if reference else [])
    explicit = wanted not in (None, "", "auto")
    for template in ((wanted,) if explicit else TEMPLATE_MONTAGES):
        try:
            positions = channels_of(template)
        except Exception:
            if explicit:
                raise
            continue
        if all(name in positions for name in need):
            return template, {}
        lower = {name.lower(): name for name in positions}
        renames = {}
        for name in need:
            hit = name if name in positions else lower.get(clean_channel_name(name).lower())
            if hit is None:
                break
            if hit != name:
                renames[name] = hit
        else:
            if len(set(renames.values()) | (set(need) - set(renames))) == len(need):  # one channel per position
                return template, renames
    if explicit:
        missing = sorted(set(need) - set(channels_of(wanted)))
        raise ValueError(f"montage {wanted} lacks channels {missing[:10]}; set [eeg].montage to a matching montage")
    return None, {}


def bids_geometry_files(recording: Path) -> tuple[Path, Path]:
    """Resolve the closest paired BIDS electrode and coordinate sidecars."""
    entities = recording.name[: -len(recording.suffix) - 4].split("_")
    for length in range(len(entities), 0, -1):
        prefix = "_".join(entities[:length])
        electrodes = recording.with_name(prefix + "_electrodes.tsv")
        coordinates = recording.with_name(prefix + "_coordsystem.json")
        if electrodes.is_file() and coordinates.is_file():
            return electrodes, coordinates
    return recording.with_name("_electrodes.tsv"), recording.with_name("_coordsystem.json")


def _bids_montage(raw, recording: Path, extra: tuple[str, ...] = ()):
    """DigMontage from BIDS head / CapTrak coordinates, or None when no complete set exists."""
    import json
    import mne

    electrodes, coordinates = bids_geometry_files(recording)
    if not electrodes.is_file() or not coordinates.is_file():
        return None
    metadata = json.loads(coordinates.read_text())
    if str(metadata.get("EEGCoordinateSystem", "")).lower() not in {"captrak", "head"}:
        raise ValueError(f"{coordinates}: EEGCoordinateSystem must be head or CapTrak for source modeling")
    unit = str(metadata.get("EEGCoordinateUnits", "m"))
    scale = {"m": 1.0, "cm": .01, "mm": .001}.get(unit)
    if scale is None:
        raise ValueError(f"{coordinates}: unsupported EEGCoordinateUnits {unit}")
    with electrodes.open(newline="", encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    positions = {}
    for row in rows:
        name = row.get("name", "")
        if name not in raw.ch_names and name not in extra:
            continue
        try:
            point = tuple(float(row[key]) * scale for key in ("x", "y", "z"))
        except (TypeError, ValueError, KeyError):
            continue
        if all(abs(value) < float("inf") for value in point):
            positions[name] = point
    if len(positions) < 3 or any(name not in positions for name in raw.ch_names):
        raise ValueError(f"{electrodes}: every EEG channel needs finite head coordinates")
    return mne.channels.make_dig_montage(ch_pos=positions, coord_frame="head")


def apply_montage(raw, recording: Path, *, standard: str = "", reference: str | None = None,
                  channels_of=template_channels) -> dict:
    """Set electrode positions in place; -> geometry record with the montage to re-apply later.

    Order: an explicit [eeg].montage, else the first MNE template holding every channel (the lab
    pipeline's choice: the template head model needs template positions), else an embedded FIF
    montage or BIDS head coordinates, else none (sensor-level fallbacks only).
    """
    record = {"geometry": "none", "montage": None, "reference": reference, "renames": {}, "notes": []}
    template, renames = choose_montage(raw.ch_names, reference, standard, channels_of)
    if template is None and reference:
        template, renames = choose_montage(raw.ch_names, None, standard, channels_of)
        if template is not None:
            record["notes"].append(f"online reference {reference} is not on {template}: not added back")
            record["reference"] = None
    if template is not None:
        reference = record["reference"]
        record["renames"] = renames
        channel_renames = {old: new for old, new in renames.items() if old in raw.ch_names}
        if channel_renames:
            raw.rename_channels(channel_renames)
        record["reference"] = renames.get(reference, reference) if reference else None
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", FutureWarning)
            raw.set_montage(template, on_missing="raise", verbose=False)
        record.update(geometry=f"template:{template}", montage=template)
        return record
    if raw.get_montage() is not None:
        if reference:
            record["notes"].append(f"embedded montage has no position for {reference}: not added back")
        record.update(geometry="embedded", reference=None)
        return record
    extra = (reference,) if reference else ()
    montage = _bids_montage(raw, recording, extra)
    if montage is not None:
        if reference and reference not in montage.ch_names:
            record["notes"].append(f"electrodes.tsv has no position for {reference}: not added back")
            record["reference"] = None
        raw.set_montage(montage, on_missing="ignore" if record["reference"] else "raise", verbose=False)
        record.update(geometry="bids_electrodes", montage=montage)
    return record


def fallback_bad_channels(data, names) -> list[str]:
    """Non-finite, flat (SD <= 1e-6 uV) and log-SD robust-z > 6 channels (data in volts)."""
    import numpy as np

    data_uv = np.asarray(data, dtype=float) * 1e6
    finite = np.isfinite(data_uv).all(axis=1)
    with np.errstate(invalid="ignore"):
        std = np.nanstd(np.where(np.isfinite(data_uv), data_uv, np.nan), axis=1)
    bad = [names[i] for i, ok in enumerate(finite) if not ok]
    bad.extend(names[i] for i, value in enumerate(std) if not value > 1e-6)
    positive = std[std > 1e-6]
    if positive.size:
        log_std = np.log10(np.maximum(np.nan_to_num(std, nan=1e-12), 1e-12))
        median = np.nanmedian(log_std)
        mad = np.nanmedian(np.abs(log_std - median)) + 1e-12
        robust_z = 0.6745 * (log_std - median) / mad
        bad.extend(names[i] for i, z in enumerate(robust_z) if abs(z) > 6.0)
    return sorted(set(bad))


def estimate_ica_components(data, threshold: float = ICA_VARIANCE) -> int:
    """Smallest PCA count reaching the variance threshold, at most channels - 1."""
    import numpy as np

    data = np.asarray(data, dtype=float)
    data = data - data.mean(axis=1, keepdims=True)
    eigenvalues = np.sort(np.real(np.linalg.eigvalsh(np.cov(data, bias=True))))[::-1]
    eigenvalues = eigenvalues[eigenvalues > 0]
    if eigenvalues.size == 0:
        return 1
    cumulative = np.cumsum(eigenvalues) / np.sum(eigenvalues)
    count = int(np.searchsorted(cumulative, threshold, side="left") + 1)
    return max(1, min(count, data.shape[0] - 1))


def iclabel_decisions(probabilities) -> tuple[list[int], list[dict]]:
    """Exclude a component when brain < 0.30 and the top class or any artifact class >= 0.30 is an artifact."""
    import numpy as np

    probabilities = np.asarray(probabilities, dtype=float)
    excluded, table = [], []
    for index, row in enumerate(probabilities):
        predicted = ICLABEL_CLASSES[int(row.argmax())]
        artifact_probability = float(row[1:6].max())
        reject = bool(row[0] < .3 and (predicted in ICLABEL_CLASSES[1:6] or artifact_probability >= .3))
        table.append({"component": index, "label": predicted, "brain_probability": float(row[0]),
                      "artifact_probability": artifact_probability, "excluded": reject})
        if reject:
            excluded.append(index)
    return excluded, table


def _iclabel(raw, ica):
    from mne_icalabel.iclabel import iclabel_label_components
    import onnxruntime as ort
    from unittest.mock import patch

    # onnxruntime ignores OMP_NUM_THREADS and would start one thread per CPU.
    options = ort.SessionOptions()
    options.intra_op_num_threads = max(1, int(os.environ.get("OMP_NUM_THREADS", "1")))
    options.inter_op_num_threads = 1
    create_session = ort.InferenceSession

    def limited_session(model, *args, **kwargs):
        kwargs.setdefault("sess_options", options)
        return create_session(model, *args, **kwargs)

    with patch.object(ort, "InferenceSession", limited_session):
        return iclabel_label_components(raw, ica, inplace=False, backend="onnx")


def clean_artifacts(raw, out: Path, *, use_ica: bool, reference: str | None = None,
                    montage=None) -> tuple[object, dict, object | None, object]:
    """Noisy channels, online reference, average reference and ICLabel-guided ICA (in place).

    Raises Rejected when more than 30 % of the channels or 90 % of the components are flagged.
    """
    import mne
    import numpy as np
    from mne.preprocessing import ICA

    meta: dict = {"bad_channels": [], "ica": "disabled", "excluded_components": [], "warnings": []}
    if raw.get_montage() is not None:
        try:
            from pyprep.find_noisy_channels import NoisyChannels
            detector = NoisyChannels(raw.copy(), random_state=42)
            detector.find_all_bads(ransac=True)
            bads = sorted(set(detector.get_bads()))
            meta["bad_channel_method"] = "pyprep"
        except Exception as exc:
            meta["warnings"].append(f"PyPREP failed; using fallback bad-channel detector: {exc!r}")
            bads = fallback_bad_channels(raw.get_data(picks="eeg"), raw.ch_names)
            meta["bad_channel_method"] = "fallback"
    else:
        bads = fallback_bad_channels(raw.get_data(picks="eeg"), raw.ch_names)
        meta["bad_channel_method"] = "fallback; no electrode positions"
    bads = [name for name in bads if name != reference]
    meta.update(bad_channels=bads, n_channels=len(raw.ch_names),
                bad_ratio=len(bads) / max(1, len(raw.ch_names)), bad_ratio_threshold=BAD_CHANNEL_RATIO)
    if meta["bad_ratio"] > BAD_CHANNEL_RATIO:
        raise Rejected(f"bad channel ratio {meta['bad_ratio']:.3f} exceeds {BAD_CHANNEL_RATIO:.3f}", meta)
    if bads:
        raw.info["bads"] = bads
        if raw.get_montage() is not None:
            raw.interpolate_bads(reset_bads=True, verbose=False)
        else:
            raw.drop_channels(bads)
    # Restore the unrecorded online reference after noisy-channel detection.
    if reference and reference not in raw.ch_names:
        mne.add_reference_channels(raw, [reference], copy=False)
        if montage is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", FutureWarning)
                raw.set_montage(montage, on_missing="raise", verbose=False)
        meta["reference_restored"] = reference
    raw.set_eeg_reference("average", projection=False, verbose=False)
    pre_ica = raw.copy()
    if not use_ica or len(raw.ch_names) < 4 or raw.n_times < raw.info["sfreq"] * 60:
        meta["ica"] = "skipped: disabled or fewer than four channels or less than one minute"
        return raw, meta, None, pre_ica
    n_components = estimate_ica_components(raw.get_data(picks="eeg"))
    meta["ica_n_components"] = {"mode": "auto", "value": n_components, "variance_threshold": ICA_VARIANCE}
    ica = None
    errors = []
    for label, method, fit_params in ICA_METHODS:
        try:
            candidate = ICA(n_components=n_components, method=method, fit_params=fit_params,
                            random_state=ICA_SEED, max_iter="auto")
            candidate.fit(raw, picks="eeg", verbose=False)
            ica = candidate
            meta["ica_method"] = label
            break
        except Exception as exc:
            errors.append(f"{label}: {exc!r}")
    if ica is None:
        raise RuntimeError("all ICA methods failed: " + "; ".join(errors))
    excluded = []
    labeled = False
    if raw.get_montage() is not None:
        try:
            import mne_icalabel  # noqa: F401
            import onnxruntime  # noqa: F401
            available = True
        except ImportError as exc:
            available = False
            meta["iclabel_warning"] = f"ICLabel unavailable: {exc}"
            meta["warnings"].append(meta["iclabel_warning"])
        if available:
            probabilities = np.asarray(_iclabel(raw, ica), dtype=float)
            if probabilities.shape != (ica.n_components_, 7) or not np.isfinite(probabilities).all():
                raise ValueError(f"unexpected ICLabel probabilities: {probabilities.shape}")
            excluded, meta["iclabel"] = iclabel_decisions(probabilities)
            labeled = True
    if not labeled:
        frontal = [name for name in ("Fp1", "Fp2", "AF7", "AF8") if name in raw.ch_names]
        if frontal:
            try:
                excluded, _ = ica.find_bads_eog(raw, ch_name=frontal, threshold=3.0, verbose=False)
                meta["artifact_fallback"] = "frontal EEG proxy"
            except Exception as exc:
                meta["artifact_fallback_warning"] = str(exc)
    excluded = sorted(set(int(i) for i in excluded))
    meta.update(n_components=int(ica.n_components_), excluded_components=excluded, ica_method=meta["ica_method"])
    if len(excluded) / max(1, int(ica.n_components_)) > BAD_IC_RATIO:
        raise Rejected(f"bad IC ratio {len(excluded) / max(1, int(ica.n_components_)):.3f} exceeds "
                       f"{BAD_IC_RATIO:.3f}", meta)
    ica.exclude = excluded
    ica.save(out / "artifact-ica.fif", overwrite=True)
    ica.apply(raw, verbose=False)
    meta["ica"] = "applied"
    return raw, meta, ica, pre_ica


def visual_qc(before, after, pre_ica, ica, out: Path) -> list[str]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np

    figures = out / "qc_figures"
    figures.mkdir(exist_ok=True)
    saved = []
    for title, raw, name in (("Before filtering", before, "raw_signal.png"),
                             ("After artifact removal", after, "clean_signal.png")):
        duration = min(10.0, (raw.n_times - 1) / raw.info["sfreq"])
        sample = raw.copy().crop(tmax=duration).get_data(picks="eeg") * 1e6
        fig, ax = plt.subplots(figsize=(12, 5))
        scale = max(float(np.nanpercentile(np.abs(sample), 95)), 1.) * 2.5
        for index, channel in enumerate(sample[:20]):
            ax.plot(np.arange(len(channel)) / raw.info["sfreq"], channel / scale + index, lw=.5)
        ax.set(title=title, xlabel="Seconds", ylabel="EEG channels (offset)")
        fig.tight_layout()
        fig.savefig(figures / name, dpi=120)
        plt.close(fig)
        saved.append(str((figures / name).relative_to(out)))
    fig, ax = plt.subplots(figsize=(8, 4))
    for label, raw in (("Pre ICA", pre_ica), ("Clean", after)):
        psd = raw.compute_psd(method="welch", fmin=1, fmax=min(50, raw.info["sfreq"] / 2 - 1), verbose=False)
        ax.plot(psd.freqs, 10 * np.log10(np.maximum(psd.get_data().mean(axis=0), 1e-15)), label=label)
    ax.set(xlabel="Hz", ylabel="dB", title="Power spectrum")
    ax.legend()
    fig.tight_layout()
    fig.savefig(figures / "power_spectrum.png", dpi=120)
    plt.close(fig)
    saved.append(str((figures / "power_spectrum.png").relative_to(out)))
    if ica is not None and before.get_montage() is not None:
        try:
            fig = ica.plot_components(show=False)
            if isinstance(fig, list):
                fig = fig[0]
            fig.savefig(figures / "ica_components.png", dpi=120)
            plt.close(fig)
            saved.append(str((figures / "ica_components.png").relative_to(out)))
        except Exception:
            pass
    return saved


def source_band_power(roi, sfreq: float, names) -> list[dict]:
    """ROI band power and relative power (band mean PSD / 4-50 Hz mean PSD, float64 tiny guard)."""
    import mne
    import numpy as np

    flat = np.asarray(roi, dtype=float).transpose(1, 0, 2).reshape(len(names), -1)
    psd, freqs = mne.time_frequency.psd_array_welch(flat, sfreq=sfreq, fmin=4., fmax=50., verbose=False)
    return band_rows(psd, freqs, names, "roi", SOURCE_BANDS, total=(4., 50.), guard=np.finfo(float).tiny)


def band_rows(psd, freqs, names, key: str, bands: dict, *, total: tuple[float, float],
              guard: float, additive: bool = False) -> list[dict]:
    """Band mean PSD and relative power per row; guard is added (channel) or a lower bound (source)."""
    import numpy as np

    psd, freqs = np.asarray(psd, dtype=float), np.asarray(freqs, dtype=float)
    span = (freqs >= total[0]) & (freqs <= total[1])
    denominator = psd[:, span].mean(axis=1)
    denominator = denominator + guard if additive else np.maximum(denominator, guard)
    rows = []
    for index, name in enumerate(names):
        row = {key: name}
        for band, (low, high) in bands.items():
            selected = (freqs >= low) & (freqs <= high)
            value = float(psd[index, selected].mean()) if selected.any() else float("nan")
            row[f"{band}_power"] = value
            row[f"{band}_relative_power"] = value / float(denominator[index])
        rows.append(row)
    return rows


@contextlib.contextmanager
def _assets_lock(folder: Path):
    """Exclusive lock on <assets>/.lock (no lock where fcntl is unavailable)."""
    try:
        import fcntl
    except ImportError:
        yield
        return
    with (folder / ".lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def source_features(raw, out: Path, assets_root: Path,
                    *, atlas: str = "Schaefer2018_100Parcels_7Networks_order") -> dict:
    """Build fsaverage inverse model and per-ROI power/connectivity features."""
    import mne
    import numpy as np
    from mne.minimum_norm import apply_inverse_epochs, make_inverse_operator

    if raw.get_montage() is None:
        raise ValueError("source reconstruction needs BIDS electrode coordinates or an explicit montage")
    # MNE inverse modeling requires an average-reference projector, even when
    # cleaning already applied the average reference to the signal values.
    raw = raw.copy()
    raw.set_eeg_reference("average", projection=True, verbose=False)
    raw.apply_proj(verbose=False)
    assets_root.mkdir(parents=True, exist_ok=True)
    fsaverage = assets_root / "fsaverage"
    # Several Slurm array tasks share the assets folder: one fetches and copies at a time, the others wait.
    with _assets_lock(assets_root):
        if not (fsaverage / "bem" / "fsaverage-5120-5120-5120-bem-sol.fif").is_file():
            fsaverage = Path(mne.datasets.fetch_fsaverage(subjects_dir=assets_root, verbose=False))
        if atlas.startswith("Schaefer2018_"):
            bundled = Path(__file__).resolve().parents[1] / "templates" / "source_annots"
            for hemi in ("lh", "rh"):
                annotation = fsaverage / "label" / f"{hemi}.{atlas}.annot"
                if not annotation.is_file():
                    source = bundled / annotation.name
                    if not source.is_file():
                        raise FileNotFoundError(f"no bundled fsaverage annotation for {atlas}")
                    partial = annotation.with_name(f".{annotation.name}.{os.getpid()}.part")
                    shutil.copyfile(source, partial)
                    os.replace(partial, annotation)
    src_path = fsaverage / "bem" / "fsaverage-ico5-src.fif"
    bem = fsaverage / "bem" / "fsaverage-5120-5120-5120-bem-sol.fif"
    if not bem.is_file():
        raise FileNotFoundError("fsaverage BEM solution is missing")
    model = out / "source_model"
    model.mkdir(exist_ok=True)
    if not src_path.is_file():
        src_path = model / "fsaverage-ico5-src.fif"
        if not src_path.is_file():
            spaces = mne.setup_source_space("fsaverage", spacing="ico5", add_dist=False,
                                            subjects_dir=assets_root, verbose=False)
            mne.write_source_spaces(src_path, spaces, overwrite=True)
    labels = [label for label in mne.read_labels_from_annot("fsaverage", parc=atlas,
                                                             subjects_dir=assets_root, verbose=False)
              if not any(token in label.name.lower() for token in ("unknown", "medial", "wall", "background"))]
    fwd = mne.make_forward_solution(raw.info, trans="fsaverage", src=str(src_path), bem=str(bem),
                                    eeg=True, meg=False, mindist=5., n_jobs=1, verbose=False)
    # rank=None estimates the rank from the in-memory float64 data, which accounts for the removed ICA
    # directions (a float32 reload would distort it: lab lesson, ROI signals about 70 x too small).
    covariance = mne.compute_raw_covariance(raw, method="oas", rank=None, reject_by_annotation=True,
                                            verbose=False)
    covariance_method = "oas"
    mne.write_cov(model / "noise_covariance-cov.fif", covariance, overwrite=True)
    inverse = make_inverse_operator(raw.info, fwd, covariance, loose=.2, depth=.8, rank=None, verbose=False)
    mne.minimum_norm.write_inverse_operator(model / "inverse_operator-MNE-inv.fif", inverse, overwrite=True)
    # Epochs overlapping BAD boundary annotations (concatenation seams) are dropped.
    epochs = mne.make_fixed_length_epochs(raw, duration=2., preload=True, reject_by_annotation=True,
                                          verbose=False)
    epochs.drop_bad(verbose=False)
    if len(epochs) < 2:
        raise ValueError("source features need at least two two-second epochs")
    stcs = apply_inverse_epochs(epochs, inverse, lambda2=1/9, method="MNE", pick_ori="normal", verbose=False)
    roi = np.asarray(mne.extract_label_time_course(stcs, labels, src=inverse["src"],
                                                    mode="mean_flip", verbose=False))
    if roi.ndim == 2:
        roi = roi[None, :, :]
    sfreq = float(epochs.info["sfreq"])
    np.savez_compressed(out / "roi_timeseries.npz", data=roi.astype("float32"), sfreq=sfreq,
                        roi_names=np.asarray([label.name for label in labels], dtype=str))
    source_scale = float(np.std(roi))
    bands = SOURCE_BANDS
    rows = source_band_power(roi, sfreq, [label.name for label in labels])
    with (out / "source_power_roi_features.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    from mne_connectivity import envelope_correlation, spectral_connectivity_epochs
    payload = {"roi_names": np.asarray([label.name for label in labels], dtype=str),
               "bands": np.asarray(list(bands), dtype=str)}
    undefined_edges = {}
    for band, (low, high) in bands.items():
        for measure, name in (("imcoh", "imag_coh"), ("wpli", "wpli")):
            result = spectral_connectivity_epochs(roi, method=measure, sfreq=sfreq,
                                                  mode="multitaper", fmin=low, fmax=high,
                                                  faverage=True, mt_adaptive=False, n_jobs=1, verbose=False)
            matrix = np.asarray(result.get_data(output="dense"), dtype=float)
            matrix = matrix[:, :, 0] if matrix.ndim == 3 else matrix
            if matrix.shape != (len(labels), len(labels)):
                raise ValueError(f"{band} {measure} matrix has shape {matrix.shape}")
            matrix = matrix + matrix.T if np.count_nonzero(np.tril(matrix, -1)) == 0 else matrix
            np.fill_diagonal(matrix, 0)
            payload[f"{band}__{name}"] = matrix.astype("float32")
        filtered = mne.filter.filter_data(roi, sfreq=sfreq, l_freq=low, h_freq=high,
                                          n_jobs=1, verbose=False)
        envelope = envelope_correlation(filtered, orthogonalize="pairwise", absolute=True,
                                        verbose=False)
        matrix = np.asarray(envelope.get_data(output="dense") if hasattr(envelope, "get_data")
                            else envelope, dtype=float)
        if matrix.ndim == 4 and matrix.shape[-1] == 1:
            matrix = matrix[..., 0]
        if matrix.ndim == 3:
            if matrix.shape[:2] == (len(labels), len(labels)):
                matrix = matrix.mean(axis=2)
            elif matrix.shape[1:] == (len(labels), len(labels)):
                matrix = matrix.mean(axis=0)
        if matrix.shape != (len(labels), len(labels)):
            raise ValueError(f"{band} envelope correlation has shape {matrix.shape}, expected "
                             f"{(len(labels), len(labels))}")
        if np.isinf(matrix).any():
            raise ValueError(f"{band} envelope correlation contains infinite values")
        undefined_edges[band] = int(np.count_nonzero(np.isnan(np.triu(matrix, 1))))
        np.fill_diagonal(matrix, 0)
        payload[f"{band}__power_envelope_corr"] = matrix.astype("float32")
    np.savez_compressed(out / "source_connectivity_roi_metrics.npz", **payload)
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    figures = out / "qc_figures"
    figures.mkdir(exist_ok=True)
    power_map = np.asarray([[row[f"{band}_relative_power"] for band in bands] for row in rows])
    fig, ax = plt.subplots(figsize=(7, max(4, min(18, len(labels) * .12))))
    ax.imshow(power_map, aspect="auto", cmap="magma")
    ax.set(xticks=range(len(bands)), xticklabels=list(bands), ylabel=f"{atlas} regions",
           title="Source relative band power")
    fig.tight_layout()
    fig.savefig(figures / "source_power.png", dpi=120)
    plt.close(fig)
    fig, axes = plt.subplots(1, 3, figsize=(12, 4))
    for ax, measure in zip(axes, ("imag_coh", "wpli", "power_envelope_corr")):
        ax.imshow(payload[f"alpha__{measure}"], cmap="coolwarm" if measure == "imag_coh" else "viridis")
        ax.set(title=f"Alpha {measure}", xlabel="ROI", ylabel="ROI")
    fig.tight_layout()
    fig.savefig(figures / "source_alpha_connectivity.png", dpi=120)
    plt.close(fig)
    return {"atlas": atlas, "n_rois": len(labels), "n_epochs": len(epochs),
            "roi_log10_sd": float(np.log10(source_scale)) if source_scale > 0 else None,
            "covariance_method": covariance_method,
            "undefined_envelope_edges": undefined_edges,
            "connectivity": ["imag_coh", "wpli", "power_envelope_corr"], "bands": bands}
