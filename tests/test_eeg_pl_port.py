"""Generic EEG route follows the lab pipeline (synthetic data and mocks; MNE is not needed)."""
from __future__ import annotations

import csv
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

try:
    import numpy as np
except ImportError:  # numpy comes with the EEG tool environment; plain CI runs without it
    np = None

from unifiedneuroprep.eeg_preflight import brainvision_header, check_eeg, edf_header
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import _eeg_quality

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "pipelines/eeg/generic/preprocess.py"
SPEC = importlib.util.spec_from_file_location("generic_eeg_port", SCRIPT)
eeg = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(eeg)
advanced = sys.modules["advanced"]
CONFIG = {"event_column": "trial_type", "open_labels": ["EO"], "closed_labels": ["EC"], "montage": "",
          "ica": True, "source": False, "source_atlas": "x", "line_freq": None, "reference": "auto"}


def write_edf(path: Path, *, sfreq: int = 100, seconds: int = 10, channels=("Fz", "Cz"), truncate: int = 0):
    count = len(channels)
    fixed = (b"0".ljust(8) + b"".ljust(80) + b"".ljust(80) + b"01.01.01" + b"00.00.00" +
             str(256 * (count + 1)).encode().ljust(8) + b"".ljust(44) + str(seconds).encode().ljust(8) +
             b"1".ljust(8) + str(count).encode().ljust(4))
    fields = [[c.encode().ljust(16) for c in channels], [b"".ljust(80)] * count, [b"uV".ljust(8)] * count,
              [b"-100".ljust(8)] * count, [b"100".ljust(8)] * count, [b"-32768".ljust(8)] * count,
              [b"32767".ljust(8)] * count, [b"".ljust(80)] * count, [str(sfreq).encode().ljust(8)] * count,
              [b"".ljust(32)] * count]
    data = bytes(2 * sfreq * count * seconds)
    path.write_bytes(fixed + b"".join(b"".join(f) for f in fields) + data[:len(data) - truncate])


class FakeRaw:
    """Just enough of mne.io.Raw for process(): records the filters applied."""

    def __init__(self, seconds: float, sfreq: float = 250.0, calls=None):
        self.info = {"sfreq": sfreq}
        self.n_times = int(seconds * sfreq)
        self.ch_names = ["Fz", "Cz", "Pz", "Oz"]
        self.calls = calls if calls is not None else []

    def copy(self):
        return FakeRaw(self.n_times / self.info["sfreq"], self.info["sfreq"], self.calls)

    def notch_filter(self, freqs, **_):
        self.calls.append(("notch", list(freqs)))

    def filter(self, l_freq, h_freq, **_):
        self.calls.append(("bandpass", l_freq, h_freq))

    def set_eeg_reference(self, *_, **__):
        pass

    def apply_proj(self, **_):
        pass

    def get_data(self, stop=None):
        return np.full((4, 10), 1e-5) * np.arange(10)

    def save(self, path, **_):
        Path(path).write_bytes(b"FIF")


class EEGPortTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bids = self.root / "bids"
        self.folder = self.bids / "sub-01/eeg"
        self.folder.mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_formats_one_file_per_stem_and_mff_folders(self):
        (self.folder / "sub-01_task-rest_eeg.edf").touch()
        (self.folder / "sub-01_task-rest_eeg.vhdr").touch()
        (self.folder / "sub-01_task-other_eeg.cnt").touch()
        (self.folder / "sub-01_task-net_eeg.mff").mkdir()
        names = [p.name for p in eeg.recordings(self.bids)]
        self.assertEqual(names, ["sub-01_task-net_eeg.mff", "sub-01_task-other_eeg.cnt",
                                 "sub-01_task-rest_eeg.vhdr"])

    def test_line_frequency_is_inherited_and_never_silently_skipped(self):
        data = self.folder / "sub-01_task-rest_eeg.edf"
        data.touch()
        with self.assertRaisesRegex(ValueError, "line_freq"):
            eeg.line_frequency(self.bids, data)
        (self.bids / "task-rest_eeg.json").write_text('{"PowerLineFrequency": 60, "EEGReference": "FCz"}')
        self.assertEqual(eeg.line_frequency(self.bids, data), 60.0)
        (self.folder / "sub-01_task-rest_eeg.json").write_text('{"PowerLineFrequency": 50}')
        self.assertEqual(eeg.line_frequency(self.bids, data), 50.0)
        self.assertEqual(eeg.bids_sidecar(self.bids, data, "eeg.json", merge=True)["EEGReference"], "FCz")
        self.assertEqual(eeg.line_frequency(self.bids, data, 0.0), 0.0)
        (self.folder / "sub-01_task-rest_eeg.json").write_text('{"PowerLineFrequency": "n/a"}')
        with self.assertRaises(ValueError):
            eeg.line_frequency(self.bids, data)

    def test_online_reference_choices(self):
        names = ["Fz", "Cz", "Pz"]
        self.assertEqual(eeg.online_reference({"EEGReference": "FCz"}, names)[:2], ("FCz", "absent"))
        self.assertEqual(eeg.online_reference({"EEGReference": "Cz"}, names)[:2], ("Cz", "zero?"))
        self.assertEqual(eeg.online_reference({"EEGReference": "average"}, names)[:2], (None, ""))
        self.assertEqual(eeg.online_reference({"EEGReference": "linked mastoids"}, names)[:2], (None, ""))
        self.assertEqual(eeg.online_reference({"EEGReference": "FCz"}, names, "none")[:2], (None, ""))
        self.assertEqual(eeg.online_reference({}, names, "Oz")[:2], ("Oz", "absent"))

    def test_events_cues_clipping_and_automatic_labels(self):
        data = self.folder / "sub-01_task-rest_eeg.edf"
        events = eeg.sidecar(data, "_events.tsv")
        events.write_text("onset\tduration\ttrial_type\n0\t0\tEO\n100\t0\tEC\n")
        self.assertEqual(eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 150.0),
                         {"EO": [(0.0, 100.0)], "EC": [(100.0, 150.0)]})
        events.write_text("onset\tduration\ttrial_type\n0\t90\tEO\n100\t50.3\tEC\n")
        self.assertEqual(eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 150.0),
                         {"EO": [(0.0, 90.0)], "EC": [(100.0, 150.0)]})
        # a block past the recording end (> 0.5 s) or overlapping blocks: labels not trusted, the recording stops
        events.write_text("onset\tduration\ttrial_type\n0\t90\tEO\n100\t90\tEC\n")
        with self.assertRaisesRegex(ValueError, "after the recording end"):
            eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 150.0)
        events.write_text("onset\tduration\ttrial_type\n0\t60\tEO\n40\t60\tEC\n")
        with self.assertRaisesRegex(ValueError, "overlapping"):
            eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 150.0)
        events.write_text("onset\tduration\ttrial_type\n0\t60\tEO\n59.8\t60\tEC\n")
        self.assertEqual(eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 150.0),
                         {"EO": [(0.0, 60.0)], "EC": [(59.8, 119.8)]})
        events.write_text("onset\tduration\tvalue\n5\tn/a\teyes_closed_start\n80\tn/a\tboundary\n")
        self.assertEqual(eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 100.0),
                         {"EO": [], "EC": [(5.0, 100.0)]})
        events.write_text("onset\tduration\ttrial_type\n0\tn/a\tstimulus\n")
        self.assertEqual(eeg.event_intervals(data, "trial_type", ["EO"], ["EC"], 30.0),
                         {"continuous": [(0.0, 30.0)]})

    def test_edges_are_cut_and_task_names_give_conditions(self):
        closed = self.folder / "sub-01_task-eyesclosed_eeg.edf"
        plan = eeg.condition_plan(closed, CONFIG, 120.0)
        self.assertEqual(list(plan), ["EC"])
        self.assertEqual((plan["EC"][0]["usable_onset"], plan["EC"][0]["usable_offset"]), (2.0, 118.0))
        rest = self.folder / "sub-01_task-rest_eeg.edf"
        eeg.sidecar(rest, "_events.tsv").write_text(
            "onset\tduration\ttrial_type\n0\t5\tEO\n5\t70\tEO\n75\t45\tEC\n")
        plan = eeg.condition_plan(rest, CONFIG, 120.0)
        self.assertFalse(plan["EO"][0]["included"])
        self.assertIn("margins", plan["EO"][0]["exclusion_reason"])
        self.assertEqual(eeg.usable_seconds(plan["EO"]), 66.0)
        self.assertEqual(eeg.length_gate("EO", plan["EO"]), "")
        self.assertIn("below the 60 s minimum", eeg.length_gate("EC", plan["EC"]))
        self.assertIn("no EC interval", eeg.length_gate("EC", []))

    def _run(self, events: str, *, reject: bool = False):
        data = self.folder / "sub-01_task-rest_eeg.edf"
        data.touch()
        eeg.sidecar(data, "_events.tsv").write_text(events)
        calls = []
        recording = {"line_freq": 50.0, "reference_channel": "FCz", "electrode_geometry": "template:standard_1005",
                     "montage": "standard_1005", "notes": []}

        def artifacts(raw, out, **kwargs):
            if reject:
                raise advanced.Rejected("bad channel ratio 0.400 exceeds 0.300", {"bad_channels": ["Fz"]})
            calls.append(("reference", kwargs["reference"]))
            return raw, {"bad_channels": [], "ica": "applied", "bad_channel_method": "pyprep",
                         "warnings": []}, None, raw

        header = FakeRaw(200.0, 1000.0)
        output = self.root / "out"
        argv = [str(SCRIPT), "--bids", str(self.bids), "--output", str(output)]
        prepare = patch.object(eeg, "_prepare", return_value=(FakeRaw(200.0, calls=calls), recording))
        with patch.object(sys, "argv", argv), patch.object(eeg, "_open", return_value=header), prepare as prep, \
                patch.object(eeg, "_condition", side_effect=lambda raw, blocks: FakeRaw(
                    eeg.usable_seconds(blocks), calls=calls)), \
                patch.object(eeg, "clean_artifacts", side_effect=artifacts), \
                patch.object(eeg, "_features", return_value=4), patch.object(eeg, "visual_qc", return_value=[]):
            code = eeg.main()
            prepared = prep.call_count
        with (output / "index.csv").open(newline="") as stream:
            rows = {row["condition"]: row for row in csv.DictReader(stream)}
        return code, rows, calls, prepared, output

    @unittest.skipIf(np is None, "numpy is supplied by the EEG tool environment")
    def test_short_condition_is_skipped_while_the_other_is_processed(self):
        code, rows, calls, prepared, output = self._run(
            "onset\tduration\ttrial_type\n0\t100\tEO\n100\t40\tEC\n")
        self.assertEqual(code, 0)
        self.assertEqual(rows["EO"]["status"], "success")
        self.assertEqual(rows["EC"]["status"], "skipped")
        self.assertEqual(float(rows["EC"]["duration_sec"]), 36.0)
        self.assertIn("below the 60 s minimum", rows["EC"]["reason"])
        self.assertIn(("notch", [50.0]), calls)
        self.assertIn(("bandpass", 1.0, 50.0), calls)
        self.assertIn(("reference", "FCz"), calls)
        summary = json.loads(next(output.glob("sub-01/*/EO/recording_summary.json")).read_text())
        self.assertEqual(summary["processing"]["resample_hz"], 250.0)
        self.assertEqual(summary["blocks"][0]["usable_onset"], 2.0)
        manifest = json.loads((output / "processing_manifest.json").read_text())
        self.assertEqual(manifest["results"], {"success": 1, "skipped": 1, "rejected": 0, "failed": 0})

    def test_every_condition_short_skips_without_loading_data(self):
        code, rows, _, prepared, _ = self._run("onset\tduration\ttrial_type\n0\t30\tEO\n30\t30\tEC\n")
        self.assertEqual(code, 0)
        self.assertEqual({row["status"] for row in rows.values()}, {"skipped"})
        self.assertEqual(prepared, 0)

    def test_quality_gate_rejection_is_not_a_processing_failure(self):
        code, rows, _, _, _ = self._run("onset\tduration\ttrial_type\n0\t100\tEO\n100\t100\tEC\n", reject=True)
        self.assertEqual(code, 0)
        self.assertEqual({row["status"] for row in rows.values()}, {"rejected"})
        self.assertIn("bad channel ratio", rows["EO"]["reason"])

    def test_template_montage_choice(self):
        templates = {"standard_1005": ["Fp1", "Fz", "FCz", "Cz", "Oz"], "GSN-HydroCel-129": ["E1", "E2", "Cz"]}

        def channels_of(name):
            if name not in templates:
                raise ValueError(name)
            return templates[name]

        self.assertEqual(advanced.choose_montage(["Fz", "Cz"], "FCz", "", channels_of), ("standard_1005", {}))
        self.assertEqual(advanced.choose_montage(["EEG Fp1-REF", "EEG CZ-REF"], None, "", channels_of),
                         ("standard_1005", {"EEG Fp1-REF": "Fp1", "EEG CZ-REF": "Cz"}))
        self.assertEqual(advanced.choose_montage(["E1", "E2"], "Cz", "auto", channels_of),
                         ("GSN-HydroCel-129", {}))
        self.assertEqual(advanced.choose_montage(["X1", "X2"], None, "", channels_of), (None, {}))
        with self.assertRaisesRegex(ValueError, "lacks channels"):
            advanced.choose_montage(["X1"], None, "standard_1005", channels_of)

    @unittest.skipIf(np is None, "numpy is supplied by the EEG tool environment")
    def test_ica_components_bad_channels_iclabel_and_band_power(self):
        rng = np.random.default_rng(0)
        sources = rng.standard_normal((3, 5000))
        data = np.vstack([sources, sources[:1] + sources[1:2], sources[2:] * 2])
        data -= data.mean(axis=0)  # average reference removes one more dimension
        self.assertEqual(advanced.estimate_ica_components(data), 3)
        channels = rng.standard_normal((8, 1000)) * 1e-5
        channels[1] = 0
        channels[2] *= 1e4
        self.assertEqual(advanced.fallback_bad_channels(channels, [f"C{i}" for i in range(8)]), ["C1", "C2"])
        probabilities = np.array([[.9, .02, .02, .02, .02, .01, .01],
                                  [.1, .05, .8, .01, .01, .01, .02],
                                  [.25, .1, .1, .1, .1, .1, .25]])
        excluded, table = advanced.iclabel_decisions(probabilities)
        self.assertEqual(excluded, [1])
        self.assertEqual(table[1]["label"], "eye blink")
        freqs = np.arange(4.0, 51.0)
        psd = np.ones((1, len(freqs)))
        psd[0, (freqs >= 8) & (freqs <= 12)] = 3
        row, = eeg.band_power_rows(psd, freqs, ["Oz"])
        self.assertEqual(sorted(k for k in row if k.endswith("_power") and "relative" not in k),
                         ["alpha_power", "beta_power", "gamma_power", "theta_power"])
        self.assertAlmostEqual(row["alpha_power"], 3.0)
        self.assertAlmostEqual(row["alpha_relative_power"], 3 / (1 + 10 / 47), places=6)

    def test_preflight_headers(self):
        edf = self.folder / "sub-01_task-rest_eeg.edf"
        write_edf(edf, sfreq=100, seconds=10)
        self.assertEqual(edf_header(edf), {"n_channels": 2, "sfreq": 100.0, "duration": 10.0})
        write_edf(edf, truncate=10)
        self.assertIn("shorter than the header", edf_header(edf)["problem"])
        vhdr = self.folder / "sub-01_task-bv_eeg.vhdr"
        vhdr.write_text("Brain Vision Data Exchange Header File Version 1.0\n[Common Infos]\n"
                        "DataFile=old_name.eeg\nMarkerFile=sub-01_task-bv_eeg.vmrk\nNumberOfChannels=2\n"
                        "SamplingInterval=2000\n[Binary Infos]\nBinaryFormat=INT_16\n")
        self.assertIn("old_name.eeg", brainvision_header(vhdr)["problem"])
        vhdr.write_text(vhdr.read_text().replace("old_name.eeg", "sub-01_task-bv_eeg.eeg"))
        (self.folder / "sub-01_task-bv_eeg.vmrk").touch()
        (self.folder / "sub-01_task-bv_eeg.eeg").write_bytes(bytes(4 * 500 * 70 + 2))
        result = brainvision_header(vhdr)
        self.assertEqual(result["sfreq"], 500.0)
        self.assertIn("whole number of samples", result["problem"])

    def _project(self, extra: str = ""):
        config = self.root / "project.toml"
        config.write_text(f'[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["eeg"]\n'
                          f'[eeg]\nruntime = "python"\n{extra}')
        return load_project(config)

    def test_preflight_line_frequency_blocks_and_conditions_are_reviewed(self):
        for subject, ec in (("01", 70), ("02", 30), ("03", 70)):
            folder = self.bids / f"sub-{subject}/eeg"
            folder.mkdir(parents=True, exist_ok=True)
            data = folder / f"sub-{subject}_task-rest_eeg.edf"
            write_edf(data, sfreq=250 if subject == "03" else 100, seconds=150)
            eeg.sidecar(data, "_events.tsv").write_text(
                f"onset\tduration\ttrial_type\n0\t80\tEO\n80\t{ec}\tEC\n")
        stray = self.bids / "sub-04/eeg"
        stray.mkdir(parents=True)
        write_edf(stray / "sub-04_task-rest_eeg.edf", sfreq=100, seconds=150)
        (stray / "sub-04_task-rest_events.tsv").write_text("onset\tduration\ttrial_type\n0\tn/a\tS 1\n")
        advisories: list[str] = []
        issues = check_eeg(self._project(), REPO, advisories)
        self.assertEqual(len(issues), 1)
        self.assertIn("[eeg].line_freq", issues[0])
        (self.bids / "eeg.json").write_text('{"PowerLineFrequency": 50}')
        advisories = []
        self.assertEqual(check_eeg(self._project(), REPO, advisories), [])
        text = "\n".join(advisories)
        self.assertIn("sub-02_task-rest_eeg.edf: EC", text)
        self.assertIn("match no eye-state label", text)
        self.assertIn("sampling rate 250.0 Hz", text)
        self.assertEqual(check_eeg(self._project("line_freq = 60\n"), REPO, []), [])

    def test_plan_passes_line_frequency_and_reference_to_the_route(self):
        from unifiedneuroprep.inventory import discover
        from unifiedneuroprep.workflow import make_plan
        write_edf(self.folder / "sub-01_task-rest_eeg.edf", seconds=150)
        project = self._project(f'python = "{sys.executable}"\nline_freq = 60\nreference = "Cz"\n')
        with patch("unifiedneuroprep.local.resources", return_value=(1, 2048)):
            stage, = make_plan(project, discover(project.bids), REPO)
        self.assertEqual(stage.status, "ready")
        env = dict(stage.env)
        self.assertEqual((env["EEG_LINE_FREQ"], env["EEG_REFERENCE"]), ("60", "Cz"))

    def test_project_keys_and_qc_statuses(self):
        project = self._project('line_freq = 50\nreference = "none"\n')
        self.assertEqual((project.eeg_line_freq, project.eeg_reference), (50.0, "none"))
        self.assertIsNone(self._project().eeg_line_freq)
        with self.assertRaises(ValueError):
            self._project('line_freq = "fifty"\n')
        folders = []
        for condition, summary in (("EO", {"status": "success", "duration_sec": 100, "n_channels": 4,
                                           "artifact_qc": {"electrode_geometry": "none",
                                                           "bad_channel_method": "fallback"}}),
                                   ("EC", {"status": "skipped", "reason": "36.0 s usable"})):
            folder = self.root / "out/rec" / condition
            folder.mkdir(parents=True)
            (folder / "recording_summary.json").write_text(json.dumps(summary))
            folders.append(folder)
        rows = {row["condition"]: row for row in _eeg_quality(folders)}
        self.assertEqual(rows["EC"]["severity"], "SKIPPED")
        self.assertEqual(rows["EC"]["reason"], "36.0 s usable")
        self.assertEqual(rows["EO"]["severity"], "CHECK")
        self.assertIn("no_montage", rows["EO"]["flags"])
        self.assertIn("prep_fallback", rows["EO"]["flags"])


if __name__ == "__main__":
    unittest.main()
