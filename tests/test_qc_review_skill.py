"""skills/qc-review scripts: review worksheet from qc_summary.json and the NaN/Inf array check (temporary folders)."""
from importlib.util import module_from_spec, spec_from_file_location
import contextlib
import csv
import io
import json
from pathlib import Path
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "skills" / "qc-review" / "scripts"


def _load(name):
    spec = spec_from_file_location(f"qc_review_{name}", SCRIPTS / f"{name}.py")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


rl = _load("qc_review_list")
ca = _load("check_arrays")


def _rows(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


class ReviewListTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.out = Path(self._tmp.name) / "output"
        figures = self.out / "smri" / "qc" / "auto"
        figures.mkdir(parents=True)
        (figures / "sub-03_ses-1_smri_mask_overlay.svg").write_text("<svg/>")
        visits = [f"sub-{i:02d}_ses-1" for i in range(1, 13)]
        items = [f"sMRI {visit}: native fMRIPrep report: no summary" for visit in visits]  # dataset-wide rule
        items += ["sMRI sub-03_ses-1: FreeSurfer/fMRIPrep brain-mask Dice below 0.88, MNI Jacobian maximum exceeds 15",
                  f"run record needs review: {self.out}/smri/qc/sub-05_ses-1_smri.json (failed)"]
        fmri = [f"fMRI run sub-0{i}_ses-1_task-rest_run-1: mean FD above 0.5 mm, BOLD/T1 mask Dice below 0.7"
                for i in range(1, 4)]
        fmri.append("fMRI numeric CHECK: sub-02_ses-1_task-rest_run-1: low BOLD/T1w edge correlation relative to "
                    "this study (0.050; study median 0.430)")
        summary = {"output": str(self.out), "routes": [
            {"modality": "smri", "review_items": items,
             "run_records": [{"participant": visit} for visit in visits],
             "anatomical_qc": [{"visits": [{"session": "sub-03_ses-1",
                                            "figure": str(figures / "sub-03_ses-1_smri_mask_overlay.svg")}]}]},
            {"modality": "fmri", "review_items": fmri,
             "run_records": [{"participant": visit} for visit in visits]}]}
        self.summary = self.out / "qc_summary.json"
        self.summary.write_text(json.dumps(summary))

    def tearDown(self):
        self._tmp.cleanup()

    def build(self, cap=40):
        text = io.StringIO()
        written = rl.build(self.summary, [], cap, out=text)
        return written, text.getvalue()

    def test_classification(self):
        self.assertEqual(rl.classify("mean FD above 0.5 mm"), ("CHECK", "threshold"))
        self.assertEqual(rl.classify("BOLD/T1 mask Dice below 0.7"), ("CHECK", "picture"))
        self.assertEqual(rl.classify("raw BOLD has linked field maps but no SDC was found in fMRIPrep outputs"),
                         ("FAIL", "validity"))
        self.assertEqual(rl.classify("SDC coregistration edge score is low", "FAIL"), ("FAIL", "picture"))
        self.assertEqual(rl.classify("something new"), ("CHECK", "unknown"))
        self.assertEqual(rl._rule("fMRI run sub-01_ses-1_task-rest_run-1: BOLD/T1 mask Dice below 0.7"),
                         "fMRI run <unit>: BOLD/T1 mask Dice below #")

    def test_build_queues_counts_and_figures(self):
        written, text = self.build()
        self.assertEqual(len(written), 2)
        self.assertIn("most of the dataset", text)
        smri = _rows(self.out / "smri" / "qc" / rl.NAME)
        shared = [row for row in smri if row["queue"] == "shared-cause"]
        self.assertEqual(len(shared), 12 - rl.SHARED_EXAMPLES)
        dice = next(row for row in smri if "Dice" in row["rule"])
        self.assertEqual((dice["target"], dice["kind"], dice["queue"]), ("sub-03_ses-1", "picture", "picture"))
        self.assertEqual(dice["figure"], "smri/qc/auto/sub-03_ses-1_smri_mask_overlay.svg")
        failed = next(row for row in smri if row["rule"].startswith("run record"))
        self.assertEqual((failed["severity"], failed["target"]), ("FAIL", "sub-05_ses-1"))
        fmri = _rows(self.out / "fmri" / "qc" / rl.NAME)
        self.assertEqual({row["queue"] for row in fmri if "FD" in row["rule"]}, {"threshold"})
        numeric = next(row for row in fmri if "edge correlation" in row["rule"])
        self.assertEqual((numeric["target"], numeric["visit"]), ("sub-02_ses-1_task-rest_run-1", "sub-02_ses-1"))

    def test_cap_moves_rows_to_numbers(self):
        self.build(cap=2)
        smri = _rows(self.out / "smri" / "qc" / rl.NAME)
        self.assertEqual(sum(row["queue"] == "picture" for row in smri), 2)
        self.assertTrue(any(row["queue"] == "numbers" for row in smri))
        self.assertEqual(next(row for row in smri if row["rule"].startswith("run record"))["queue"], "picture")

    def test_rebuild_keeps_filled_fields_and_check(self):
        self.build()
        path = self.out / "fmri" / "qc" / rl.NAME
        rows = _rows(path)
        self.assertEqual(rl.check([path], 40, out=io.StringIO()), 1)  # nothing filled yet
        figure = self.out / "fmri" / "qc" / "auto" / "run1_motion.svg"
        figure.parent.mkdir(parents=True)
        figure.write_text("<svg/>")
        for row in rows:
            if rl.needs_review(row):
                row.update(verdict="ok", note="[picture not viewed] ok by numbers (edge r 0.41)")
        rows[0].update(verdict="fail", note="[picture reviewed] reference off the brain; it's misregistered",
                       suggested_decision="rerun", evidence="fmri/qc/auto/run1_motion.svg")
        rl.write_tsv(path, rows)
        text = io.StringIO()
        self.assertEqual(rl.check([path], 40, "project.toml", out=text), 0, text.getvalue())
        self.assertIn("./run.sh review project.toml --modality fmri --target sub-01_ses-1_task-rest_run-1 "
                      "--decision rerun --note '[picture reviewed] reference off the brain; it'\"'\"'s "
                      "misregistered' --evidence fmri/qc/auto/run1_motion.svg", text.getvalue())
        self.assertEqual(rl.check([path], 0, out=io.StringIO()), 1)  # over the picture budget
        # A rebuild keeps the verdicts; a flag that disappeared stays as resolved.
        summary = json.loads(self.summary.read_text())
        summary["routes"][1]["review_items"] = summary["routes"][1]["review_items"][1:]
        self.summary.write_text(json.dumps(summary))
        self.build()
        again = {(row["target"], row["rule"]): row for row in _rows(path)}
        first = again[(rows[0]["target"], rows[0]["rule"])]
        self.assertEqual((first["verdict"], first["queue"]), ("fail", "resolved"))
        self.assertTrue(all(row["verdict"] for row in again.values() if rl.needs_review(row)))

    def test_check_reports_bad_evidence_and_missing_left_out_reason(self):
        self.build()
        path = self.out / "smri" / "qc" / rl.NAME
        rows = _rows(path)
        for row in rows:
            row.update(verdict="ok", note="[picture not viewed] ok by numbers", evidence="fmri/elsewhere.svg")
        rl.write_tsv(path, rows)
        with (self.out / "smri" / "left_out.tsv").open("w") as stream:
            stream.write("participant_id\tsession_id\tmodality\tcategory\tstatus\treason\n"
                         "sub-09\tses-1\tsmri\tnot_processed\tFAIL\t\n")
        text = io.StringIO()
        self.assertEqual(rl.check([path], 40, out=text), 1)
        self.assertIn("is not an existing file under smri/", text.getvalue())
        self.assertIn("sub-09 ses-1 has no reason", text.getvalue())

    def test_command_line(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(rl.main(["build", str(self.summary), "--modality", "fmri"]), 0)
        self.assertTrue((self.out / "fmri" / "qc" / rl.NAME).is_file())
        self.assertFalse((self.out / "smri" / "qc" / rl.NAME).exists())


class ArrayCheckTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "connectivity" / "sub-01" / "Atlas"
        self.root.mkdir(parents=True)
        (self.root.parent / "run_summary.json").write_text(json.dumps(
            [{"bold_file": "sub-01_task-rest_desc-preproc_bold.nii.gz", "n_volumes": 6, "n_nonsteady_dropped": 2}]))
        self.stem = "sub-01_task-rest_desc-preproc_bold"

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, ts, fc):
        with (self.root / f"{self.stem}_roi_ts_Atlas.csv").open("w") as stream:
            stream.write("roi_001,roi_002,roi_003\n" + "".join(",".join(row) + "\n" for row in ts))
        with (self.root / f"{self.stem}_fc_Atlas.csv").open("w") as stream:
            stream.write(",roi_001,roi_002,roi_003\n" + "".join(
                f"roi_00{i + 1}," + ",".join(row) + "\n" for i, row in enumerate(fc)))

    def run_check(self):
        with contextlib.redirect_stdout(io.StringIO()) as text:
            code = ca.main([str(self.root.parent.parent), "--report", str(self.root.parent / "report.tsv")])
        return code, text.getvalue(), _rows(self.root.parent / "report.tsv")

    def test_whole_no_signal_region_is_ok(self):
        self.write([["0.1", "", "0.3"], ["0.2", "", "-0.1"], ["-0.3", "", "0.5"], ["0.0", "", "0.1"]],
                   [["0", "", "0.5"], ["", "", ""], ["0.5", "", "0"]])
        code, text, rows = self.run_check()
        self.assertEqual(code, 0, text)
        self.assertEqual({row["status"] for row in rows}, {"OK"})
        self.assertEqual({row["nan_regions"] for row in rows}, {"roi_002"})

    def test_partial_nan_inf_and_time_points_fail(self):
        self.write([["0.1", "nan", "0.3"], ["0.2", "0.4", "-0.1"], ["-0.3", "0.1", "0.5"], ["0", "0.2", "0.1"]],
                   [["0", "0.2", "0.5"], ["0.2", "0", "0.1"], ["0.5", "0.1", "0"]])
        self.assertIn("partial NaN", self.run_check()[1])
        self.write([["0.1", "0.2", "0.3"], ["0.2", "0.4", "-0.1"], ["-0.3", "0.1", "0.5"]],
                   [["0", "0.2", "inf"], ["0.2", "0", "0.1"], ["inf", "0.1", "0"]])
        code, text, _ = self.run_check()
        self.assertEqual(code, 1)
        self.assertIn("3 time points, expected 4", text)
        self.assertIn("Inf values", text)

    def test_fc_nan_must_match_time_series(self):
        self.write([["0.1", "", "0.3"], ["0.2", "", "-0.1"], ["-0.3", "", "0.5"], ["0.0", "", "0.1"]],
                   [["0", "0.2", "0.5"], ["0.2", "0", "0.1"], ["0.5", "0.1", "0"]])
        self.assertIn("differ between time series and FC", self.run_check()[1])
        self.assertEqual(ca.check_matrix([[0, float("nan"), 1], [float("nan"), 0, 1], [1, 1, 0]])[0], "FAIL")

    def test_numpy_and_mat_arrays(self):
        try:
            import numpy as np
            from scipy.io import savemat
        except ImportError:
            self.skipTest("numpy / scipy not installed")
        matrix = np.array([[0, np.nan, .2], [np.nan, np.nan, np.nan], [.2, np.nan, 0]])
        series = np.random.default_rng(0).normal(size=(10, 3))
        series[:, 1] = np.nan
        broken = series.copy()
        broken[0, 0] = np.nan
        np.save(self.root / "ok.npy", series)
        cells = np.empty((1, 2), dtype=object)
        cells[0, 0], cells[0, 1] = matrix, broken
        savemat(self.root / "data.mat", {"FC": cells})
        rows = {Path(row["file"]).name + row.get("array", ""): row
                for path in (self.root / "ok.npy", self.root / "data.mat") for row in ca.check_path(path)}
        self.assertEqual(rows["ok.npy"]["status"], "OK")
        self.assertEqual(rows["data.matFC[0, 0]"]["status"], "OK")
        self.assertEqual(rows["data.matFC[0, 1]"]["status"], "FAIL")


if __name__ == "__main__":
    unittest.main()
