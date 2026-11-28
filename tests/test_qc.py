import json
import tempfile
import unittest
from pathlib import Path

from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import (_eeg_quality, _fmri_numeric_outliers, _sdc_alignment_reviews,
                                 _wmh_group_reviews, write_qc)
from unifiedneuroprep.web import create_project


class QcTest(unittest.TestCase):
    def test_flair_sensitivity_share_is_information_unless_mask_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            create_project({"project": str(config), "bids": str(root / "bids"),
                            "output": str(root / "out"), "name": "Study", "modalities": ["flair"]})
            project = load_project(config)
            qc = project.output / "flair/derivatives/sub-01/qc"
            qc.mkdir(parents=True)
            path = qc / "qc_metrics.json"
            path.write_text(json.dumps({"checks": {
                "bianca_excluded_fraction": "WARN - sensitivity share is high",
                "t1_mni_brain_overlap": "WARN - inspect alignment"}, "metrics": {}}))
            _, summary = write_qc(project)
            review = summary["routes"][0]["review_items"]
            self.assertTrue(any("t1_mni_brain_overlap" in item for item in review))
            self.assertFalse(any("bianca_excluded_fraction" in item for item in review))
            path.write_text(json.dumps({"checks": {
                "bianca_excluded_fraction": "FAIL - BIANCA mask missing"}, "metrics": {}}))
            _, summary = write_qc(project)
            self.assertTrue(any("BIANCA mask missing" in item for item in summary["routes"][0]["review_items"]))

    def test_wmh_reviews_empty_mask_and_material_atlas_gap(self):
        summaries = [{"file": "one.json", "empty_mask": True, "lesion_voxels": 0,
                      "lesion_volume_mm3": 0, "lesion_volume_ml": 0},
                     {"file": "two.json", "empty_mask": False, "lesion_voxels": 100,
                      "lesion_volume_mm3": 100, "lesion_volume_ml": .1,
                      "regional_coverage": {"lobes": {"lesion_voxels_uncovered": 6}}}]
        reviews = _wmh_group_reviews(summaries)
        self.assertEqual(len(reviews), 2)
        self.assertIn("empty WMH mask", reviews[0]["flags"][0])
        self.assertIn("outside atlas", reviews[1]["flags"][0])

    def test_sdc_alignment_outlier_uses_study_relative_score(self):
        figures = [{"figure_id": f"run-{index}", "edge_score": .6 + index * .0001}
                   for index in range(20)]
        figures.append({"figure_id": "run-low", "edge_score": .15,
                        "review_figure": "sdc_run-low.png"})
        flagged = _sdc_alignment_reviews([{"subject": "sub-01", "sdc_figures": figures}])
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["figure_id"], "run-low")
        self.assertEqual(flagged[0]["severity"], "FAIL")

    def test_sdc_alignment_is_judged_against_the_same_field_map_method(self):
        pepolar = "PEB/PEPOLAR (phase-encoding based / PE-POLARity)"
        gre = "FMB (fieldmap-based) - phase-difference map"

        def runs(method, count, centre, low):
            figures = [{"figure_id": f"{method[:3]}-{index}", "sdc_method": method,
                        "edge_score": centre + (index % 21 - 10) * .002} for index in range(count)]
            figures += [{"figure_id": f"{method[:3]}-bad{index}", "sdc_method": method, "edge_score": value}
                        for index, value in enumerate(low)]
            return figures

        # 300 PEPOLAR runs around 0.62 and 60 GRE runs around 0.32 (aligned), plus 2 misaligned runs per method
        figures = runs(pepolar, 300, .62, (.20, .25)) + runs(gre, 60, .32, (.10, .12))
        flagged = {item["figure_id"]: item for item in _sdc_alignment_reviews([{"subject": "sub-01",
                                                                                "sdc_figures": figures}])}
        self.assertEqual(sorted(flagged), ["FMB-bad0", "FMB-bad1", "PEB-bad0", "PEB-bad1"])
        self.assertIn("same field-map method (FMB, 62 runs)", flagged["FMB-bad0"]["reason"])
        self.assertEqual(flagged["FMB-bad0"]["reference_runs"], 62)
        self.assertAlmostEqual(flagged["FMB-bad0"]["reference_median"], .32, places=2)
        self.assertIn("same field-map method (PEB/PEPOLAR, 302 runs)", flagged["PEB-bad0"]["reason"])
        # the old study-wide reference flagged the aligned GRE runs: reproduce with the method unknown
        unknown = [{key: value for key, value in figure.items() if key != "sdc_method"} for figure in figures]
        old = _sdc_alignment_reviews([{"subject": "sub-01", "sdc_figures": unknown}])
        self.assertGreater(sum(item["figure_id"].startswith("FMB-") for item in old), 50)
        self.assertTrue(all(item["reference"] == "this study" for item in old))

    def test_sdc_small_method_group_uses_the_study_reference(self):
        pepolar, gre = "PEB/PEPOLAR (phase-encoding based / PE-POLARity)", "FMB (fieldmap-based) - B0 map"
        figures = [{"figure_id": f"peb-{index}", "sdc_method": pepolar, "edge_score": .62 + index * .0001}
                   for index in range(200)]
        figures += [{"figure_id": f"fmb-{index}", "sdc_method": gre, "edge_score": .60 + index * .0001}
                    for index in range(48)]          # 49 GRE runs with the low one: below the 50-run threshold
        figures.append({"figure_id": "fmb-low", "sdc_method": gre, "edge_score": .15})
        flagged = _sdc_alignment_reviews([{"subject": "sub-01", "sdc_figures": figures}])
        self.assertEqual([item["figure_id"] for item in flagged], ["fmb-low"])
        self.assertEqual(flagged[0]["reference"], "this study")
        self.assertEqual(flagged[0]["reference_runs"], 249)
        self.assertEqual(flagged[0]["severity"], "FAIL")
        # one method only: the study is the reference (as before)
        single = [dict(figure, sdc_method=pepolar) for figure in figures]
        self.assertEqual(_sdc_alignment_reviews([{"sdc_figures": single}])[0]["reference"], "this study")

    def test_fmri_numeric_outlier_ranks_only_clear_low_alignment(self):
        runs = [{"run": f"sub-{index:02d}_task-rest", "bold_t1_edge_correlation": .40 + index * .001}
                for index in range(20)]
        runs.append({"run": "sub-low_task-rest", "bold_t1_edge_correlation": .05})
        flagged = _fmri_numeric_outliers([{"runs": runs}])
        self.assertEqual(len(flagged), 1)
        self.assertEqual(flagged[0]["run"], "sub-low_task-rest")
        self.assertEqual(flagged[0]["severity"], "CHECK")

    def test_eeg_condition_qc_uses_input_channels_and_ec_eo_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "recording"
            for condition, alpha in (("EO", 1.0), ("EC", 0.8)):
                folder = root / condition
                folder.mkdir(parents=True)
                (folder / "recording_summary.json").write_text(json.dumps({
                    "status": "success", "n_channels": 7, "n_channels_input": 10,
                    "duration_sec": 120, "source": {"n_epochs": 58},
                    "artifact_qc": {"bad_channels": ["A", "B", "C"],
                                    "n_components": 10, "excluded_components": [1, 2]}}))
                (folder / "channel_power_features.csv").write_text(
                    f"channel,alpha_power\nO1,{alpha}\nOz,{alpha}\nO2,{alpha}\n")
            rows = _eeg_quality([root / "EO", root / "EC"])
            self.assertEqual(len(rows), 2)
            self.assertTrue(all(row["bad_channel_ratio"] == .3 for row in rows))
            self.assertTrue(all("alpha_ec_lt_eo" in row["flags"] for row in rows))
            self.assertTrue(all(row["severity"] == "CHECK" for row in rows))

    def test_fmri_auto_qc_review_flags_reach_project_summary(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            create_project({"project": str(config), "bids": str(root / "bids"),
                            "output": str(root / "out"), "name": "Study", "modalities": ["fmri"]})
            project = load_project(config)
            qc = project.output / "fmri" / "qc" / "auto" / "sub-01"
            qc.mkdir(parents=True)
            (qc / "sub-01_auto_qc.json").write_text(json.dumps({
                "runs": [{"run": "sub-01_task-rest", "mean_fd_mm": .1,
                          "tsnr_median": 20, "review_flags": ["raw and preprocessed BOLD TR differ"]}]}))
            _, summary = write_qc(project)
            self.assertTrue(any("BOLD TR differ" in item for item in summary["routes"][0]["review_items"]))
            self.assertEqual(summary["routes"][0]["review_flag_counts"],
                             {"raw and preprocessed BOLD TR differ": 1})

    def test_guided_project_enables_bundled_fc_and_dwi_connectomes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            license_file = root / "license.txt"
            license_file.write_text("test license path")
            config = root / "project.toml"
            create_project({"project": str(config), "bids": str(root / "bids"),
                            "output": str(root / "out"), "name": "Study",
                            "modalities": ["fmri", "dwi"], "fs_license": str(license_file)})
            project = load_project(config)
            self.assertEqual(len(project.dwi_connectomes), 1)
            self.assertEqual(project.dwi_connectomes[0], "dsi_studio")
            self.assertEqual(project.recon_spec, "dsi_studio_gqi")
            self.assertTrue(project.fmri_atlas_dir.is_dir())
            self.assertTrue(project.dwi_atlas_dir.is_dir())
            self.assertEqual(project.tools["fs_license"], license_file)

    def test_failed_mri_and_flagged_eeg_are_visible_for_review(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            create_project({"project": str(config), "bids": str(root / "bids"),
                            "output": str(root / "out"), "name": "Study",
                            "modalities": ["smri", "eeg"]})
            project = load_project(config)
            mri_qc = project.output / "smri" / "qc"
            mri_qc.mkdir(parents=True)
            (mri_qc / "sub-01_smri.json").write_text(json.dumps(
                {"participant": "sub-01", "status": "failed", "log": "run.log"}))
            eeg = project.output / "eeg"
            eeg.mkdir()
            (eeg / "processing_manifest.json").write_text(json.dumps(
                {"results": {"success": 1, "failed": 0}}))
            (eeg / "index.csv").write_text(
                'subject,recording,status,amplitude_qc_channels\n'
                'sub-01,rest,success,"[""Fp1""]"\n')
            path, summary = write_qc(project)
            self.assertTrue(path.is_file())
            self.assertIn("need review", summary["routes"][0]["attention"])
            self.assertTrue(any("sub-01_smri.json" in item for item in summary["routes"][0]["review_items"]))
            self.assertEqual(summary["routes"][1]["eeg_flagged_recordings"][0]["amplitude_qc_channels"], ["Fp1"])
            self.assertTrue(summary["routes"][1]["review_items"])
            self.assertIn("researcher decides", summary["note"])


if __name__ == "__main__":
    unittest.main()
