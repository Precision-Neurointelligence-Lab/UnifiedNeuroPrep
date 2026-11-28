"""Optional artifact removal, source features and visual QC for BIDS EEG.

The source model follows the original PL MNE route. It is enabled only when
electrode geometry is known; fsaverage assets are cached in the project output.
"""
from __future__ import annotations

import csv
import os
from pathlib import Path
import shutil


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


def montage_from_bids(raw, recording: Path, *, standard: str = "") -> str:
    """Apply explicit BIDS head coordinates or an explicitly selected montage."""
    import json
    import mne

    if raw.get_montage() is not None:
        return "embedded"
    if standard:
        raw.set_montage(mne.channels.make_standard_montage(standard), on_missing="raise")
        return f"standard:{standard}"
    electrodes, coordinates = bids_geometry_files(recording)
    if not electrodes.is_file() or not coordinates.is_file():
        return "none"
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
        if name not in raw.ch_names:
            continue
        try:
            point = tuple(float(row[key]) * scale for key in ("x", "y", "z"))
        except (TypeError, ValueError, KeyError):
            continue
        if all(abs(value) < float("inf") for value in point):
            positions[name] = point
    if len(positions) < 3 or any(name not in positions for name in raw.ch_names):
        raise ValueError(f"{electrodes}: every EEG channel needs finite head coordinates")
    raw.set_montage(mne.channels.make_dig_montage(ch_pos=positions, coord_frame="head"))
    return "bids_electrodes"


def clean_artifacts(raw, out: Path, *, use_ica: bool) -> tuple[object, dict, object | None, object]:
    """Mark noisy channels, interpolate and remove high confidence artifact ICs."""
    import numpy as np
    from mne.preprocessing import ICA

    before = raw.copy()
    meta: dict = {"bad_channels": [], "ica": "disabled", "excluded_components": []}
    data = raw.get_data(picks="eeg")
    std = np.nanstd(data, axis=1)
    good = std[np.isfinite(std) & (std > 1e-12)]
    median = float(np.median(good)) if len(good) else 0.0
    bads = [name for name, value in zip(raw.ch_names, std)
            if not np.isfinite(value) or value < 1e-12 or (median and (value < median / 20 or value > median * 20))]
    if raw.get_montage() is not None:
        try:
            from pyprep.find_noisy_channels import NoisyChannels
            detector = NoisyChannels(raw.copy(), random_state=42)
            detector.find_all_bads(ransac=True)
            bads = sorted(set(bads) | set(detector.get_bads()))
            meta["bad_channel_method"] = "PyPREP plus amplitude"
        except Exception as exc:
            meta["bad_channel_method"] = "amplitude fallback"
            meta["bad_channel_warning"] = str(exc)
    else:
        meta["bad_channel_method"] = "amplitude; no electrode positions"
    meta["bad_channels"] = bads
    if len(bads) / max(1, len(raw.ch_names)) > .3:
        raise ValueError(f"bad EEG channel ratio exceeds 30%: {len(bads)}/{len(raw.ch_names)}")
    if bads:
        raw.info["bads"] = bads
        if raw.get_montage() is not None:
            raw.interpolate_bads(reset_bads=True, verbose=False)
        else:
            raw.drop_channels(bads)
    raw.set_eeg_reference("average", projection=False, verbose=False)
    pre_ica = raw.copy()
    if not use_ica or len(raw.ch_names) < 4 or raw.n_times < raw.info["sfreq"] * 60:
        meta["ica"] = "skipped: disabled or fewer than four channels or less than one minute"
        return raw, meta, None, pre_ica
    ica = None
    errors = []
    for method, fit_params in (("infomax", {"extended": True}), ("fastica", None)):
        try:
            candidate = ICA(n_components=.999, method=method, fit_params=fit_params,
                            random_state=97, max_iter="auto")
            candidate.fit(raw, picks="eeg", verbose=False)
            ica = candidate
            meta["ica_method"] = method
            break
        except Exception as exc:
            errors.append(f"{method}: {exc}")
    if ica is None:
        raise ValueError("ICA failed: " + "; ".join(errors))
    excluded = []
    labeled = False
    if raw.get_montage() is not None:
        try:
            from mne_icalabel.iclabel import iclabel_label_components
            import onnxruntime as ort
            from unittest.mock import patch

            options = ort.SessionOptions()
            options.intra_op_num_threads = max(1, int(os.environ.get("OMP_NUM_THREADS", "1")))
            options.inter_op_num_threads = 1
            create_session = ort.InferenceSession

            def limited_session(model, *args, **kwargs):
                kwargs.setdefault("sess_options", options)
                return create_session(model, *args, **kwargs)

            with patch.object(ort, "InferenceSession", limited_session):
                probabilities = np.asarray(iclabel_label_components(raw, ica, inplace=False,
                                                                    backend="onnx"), dtype=float)
            if probabilities.shape != (ica.n_components_, 7) or not np.isfinite(probabilities).all():
                raise ValueError(f"unexpected ICLabel probabilities: {probabilities.shape}")
            labeled = True
            classes = ("brain", "muscle artifact", "eye blink", "heart beat", "line noise", "channel noise", "other")
            table = []
            for i, row in enumerate(probabilities):
                predicted = classes[int(row.argmax())]
                artifact_probability = float(row[1:6].max())
                reject = bool(row[0] < .3 and (predicted in classes[1:6] or artifact_probability >= .3))
                table.append({"component": i, "label": predicted, "brain_probability": float(row[0]),
                              "artifact_probability": artifact_probability, "excluded": reject})
                if reject:
                    excluded.append(i)
            meta["iclabel"] = table
        except Exception as exc:
            meta["iclabel_warning"] = str(exc)
    if not labeled:
        frontal = [name for name in ("Fp1", "Fp2", "AF7", "AF8") if name in raw.ch_names]
        if frontal:
            try:
                excluded, _ = ica.find_bads_eog(raw, ch_name=frontal, threshold=3.0, verbose=False)
                meta["artifact_fallback"] = "frontal EEG proxy"
            except Exception as exc:
                meta["artifact_fallback_warning"] = str(exc)
    excluded = sorted(set(int(i) for i in excluded))
    if len(excluded) / max(1, int(ica.n_components_)) > .9:
        raise ValueError("more than 90% of ICA components are flagged")
    ica.exclude = excluded
    ica.save(out / "artifact-ica.fif", overwrite=True)
    ica.apply(raw, verbose=False)
    meta.update(ica="applied", n_components=int(ica.n_components_), excluded_components=excluded)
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
        psd = raw.compute_psd(method="welch", fmin=1, fmax=min(45, raw.info["sfreq"] / 2 - 1), verbose=False)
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
                shutil.copyfile(source, annotation)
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
              if not any(token in label.name.lower() for token in ("unknown", "medial", "wall"))]
    fwd = mne.make_forward_solution(raw.info, trans="fsaverage", src=str(src_path), bem=str(bem),
                                    eeg=True, meg=False, mindist=5., n_jobs=1, verbose=False)
    try:
        covariance = mne.compute_raw_covariance(raw, method="oas", rank="info", verbose=False)
        covariance_method = "oas"
    except Exception:
        covariance = mne.make_ad_hoc_cov(raw.info, verbose=False)
        covariance_method = "ad_hoc"
    mne.write_cov(model / "noise_covariance-cov.fif", covariance, overwrite=True)
    inverse = make_inverse_operator(raw.info, fwd, covariance, loose=.2, depth=.8, verbose=False)
    mne.minimum_norm.write_inverse_operator(model / "inverse_operator-MNE-inv.fif", inverse, overwrite=True)
    epochs = mne.make_fixed_length_epochs(raw, duration=2., preload=True, verbose=False)
    if len(epochs) < 2:
        raise ValueError("source features need at least two two-second epochs")
    stcs = apply_inverse_epochs(epochs, inverse, lambda2=1/9, method="MNE", pick_ori="normal", verbose=False)
    roi = np.asarray(mne.extract_label_time_course(stcs, labels, src=inverse["src"],
                                                    mode="mean_flip", verbose=False))
    if roi.ndim == 2:
        roi = roi[None, :, :]
    np.savez_compressed(out / "roi_timeseries.npz", data=roi.astype("float32"),
                        roi_names=np.asarray([label.name for label in labels], dtype=str))
    source_scale = float(np.std(roi))
    sfreq = float(epochs.info["sfreq"])
    bands = {"theta": (4, 7), "alpha": (8, 12), "beta": (13, 30), "gamma": (31, 45)}
    rows = []
    for index, label in enumerate(labels):
        signal = roi[:, index, :].reshape(-1)
        psd, freqs = mne.time_frequency.psd_array_welch(signal, sfreq=sfreq, fmin=4, fmax=45, verbose=False)
        total = float(np.mean(psd)) + 1e-15
        row = {"roi": label.name}
        for band, (low, high) in bands.items():
            value = float(np.mean(psd[(freqs >= low) & (freqs <= high)]))
            row[f"{band}_power"] = value
            row[f"{band}_relative_power"] = value / total
        rows.append(row)
    with (out / "source_power_roi_features.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    from mne_connectivity import envelope_correlation, spectral_connectivity_epochs
    payload = {"roi_names": np.asarray([label.name for label in labels], dtype=str)}
    undefined_edges = {}
    for band, (low, high) in bands.items():
        for measure in ("imcoh", "wpli"):
            result = spectral_connectivity_epochs(roi, method=measure, sfreq=sfreq,
                                                  mode="multitaper", fmin=low, fmax=high,
                                                  faverage=True, n_jobs=1, verbose=False)
            matrix = np.asarray(result.get_data(output="dense"), dtype=float)
            matrix = matrix[:, :, 0] if matrix.ndim == 3 else matrix
            if matrix.shape != (len(labels), len(labels)):
                raise ValueError(f"{band} {measure} matrix has shape {matrix.shape}")
            matrix = matrix + matrix.T if np.count_nonzero(np.tril(matrix, -1)) == 0 else matrix
            np.fill_diagonal(matrix, 0)
            payload[f"{band}__{measure}"] = matrix.astype("float32")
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
    for ax, measure in zip(axes, ("imcoh", "wpli", "power_envelope_corr")):
        ax.imshow(payload[f"alpha__{measure}"], cmap="coolwarm" if measure == "imcoh" else "viridis")
        ax.set(title=f"Alpha {measure}", xlabel="ROI", ylabel="ROI")
    fig.tight_layout()
    fig.savefig(figures / "source_alpha_connectivity.png", dpi=120)
    plt.close(fig)
    return {"atlas": atlas, "n_rois": len(labels), "n_epochs": len(epochs),
            "roi_log10_sd": float(np.log10(source_scale)) if source_scale > 0 else None,
            "covariance_method": covariance_method,
            "undefined_envelope_edges": undefined_edges,
            "connectivity": ["imcoh", "wpli", "power_envelope_corr"]}
