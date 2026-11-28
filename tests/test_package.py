"""Check that numerical features, images and QC survive local packaging."""
import csv
import gzip
import json
from pathlib import Path
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep.organize import organize_smri
from unifiedneuroprep.package import package_project
from unifiedneuroprep.dwi_matrix import _matrix_qc, _mark_unmeasured, run_session_matrices
from unifiedneuroprep.inventory import Session
from unifiedneuroprep.project import load_project


class PackageTests(unittest.TestCase):
    def test_mrtrix_matrices_auto_run_for_matching_session_and_resume(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bids").mkdir()
            atlas_dir = root / "atlases"
            atlas_dir.mkdir()
            atlas = atlas_dir / "sub-01_ses-1_atlas-Test_dseg.nii.gz"
            atlas.write_bytes(b"label image")
            config = root / "project.toml"
            config.write_text(f'''[project]
name = "Example"
bids = "bids"
output = "out"
modalities = ["dwi"]
[images]
qsirecon = "recon:test"
[dwi]
recon_spec = "test"
atlas_dir = "{atlas_dir}"
''')
            project = load_project(config)
            recon = root / "out/dwi/reconstruction/sub-01/ses-1/dwi"
            recon.mkdir(parents=True)
            with gzip.open(recon / "sub-01_ses-1_model-ifod2_streamlines.tck.gz", "wb") as stream:
                stream.write(b"mrtrix tracks\n")
            (recon / "sub-01_ses-1_model-sift2_streamlineweights.csv").write_text("1\n")
            row = Session("sub-01", "ses-1", True, False, True, False, False)
            calls = []
            prepared = root / "out/dwi/connectivity/atlases/sub-01_ses-1_atlas-Test_desc-mrtrix_dseg.nii.gz"
            prepared.parent.mkdir(parents=True)
            prepared.write_bytes(b"renumbered atlas")
            def fake_run(command, log, record, detail):
                calls.append(command)
                matrix = next(Path(arg) for arg in command if arg.endswith("_sc.csv"))
                matrix.write_text("0,2\n2,0\n")
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            with patch("unifiedneuroprep.dwi_matrix.runtime", return_value="docker"), \
                 patch("unifiedneuroprep.dwi_matrix.resources", return_value=(2, 8192)), \
                 patch("unifiedneuroprep.dwi_matrix._prepare_atlas", return_value=(prepared, {"labels": [3, 7], "nodes_without_dwi": []})), \
                 patch("unifiedneuroprep.dwi_matrix._run", side_effect=fake_run):
                matrices = run_session_matrices(project, row, root / "out/dwi")
                self.assertEqual(len(matrices), 4)
                self.assertEqual(len(calls), 4)
                self.assertTrue(all(_matrix_qc(path)["nodes"] == 2 for path in matrices))
                self.assertTrue(any("-tck_weights_in" in call for call in calls))
                self.assertEqual(run_session_matrices(project, row, root / "out/dwi"), matrices)
                self.assertEqual(len(calls), 4)

    def test_matrix_qc_rejects_asymmetry(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sc.csv"
            path.write_text("0,2\n2,0\n", encoding="utf-8")
            self.assertEqual(_matrix_qc(path)["nonzero_edges"], 1)
            path.write_text("0,2\n3,0\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "asymmetric"):
                _matrix_qc(path)

    def test_unmeasured_dwi_node_is_not_a_zero_connection(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sc.csv"
            path.write_text("0,2,0\n2,0,0\n0,0,0\n", encoding="utf-8")
            _mark_unmeasured(path, [3], 3)
            self.assertEqual(_matrix_qc(path)["nodes_without_dwi"], 1)
            self.assertIn("nan", path.read_text())

    def test_missing_trailing_atlas_node_is_padded_as_unmeasured(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sc.csv"
            path.write_text("0,2\n2,0\n", encoding="utf-8")
            _mark_unmeasured(path, [3], 3)
            self.assertEqual(_matrix_qc(path)["nodes"], 3)
            self.assertEqual(_matrix_qc(path)["nodes_without_dwi"], 1)

    def test_structural_features_and_qc_are_packaged(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            root = output / "smri"
            stats = root / "derivatives" / "sourcedata" / "freesurfer" / "sub-01" / "stats"
            stats.mkdir(parents=True)
            (stats / "aseg.stats").write_text(
                "# Measure BrainSeg, BrainSegVol, Brain Segmentation Volume, 1234, mm^3\n"
                "# ColHeaders Index SegId NVoxels Volume_mm3 StructName normMean normStdDev normMin normMax normRange\n"
                "1 2 3 100 Left-Cerebral-White-Matter 1 1 1 1 1\n", encoding="utf-8")
            (root / "derivatives" / "sub-01.html").write_text("<html>report</html>", encoding="utf-8")
            image = root / "derivatives" / "sub-01" / "anat" / "sub-01_desc-preproc_T1w.nii.gz"
            image.parent.mkdir(parents=True)
            image.write_bytes(b"example")
            exported = root / "features" / "images" / "sub-01_space-fsnative_desc-brain_T1w.nii.gz"
            exported.parent.mkdir(parents=True)
            exported.write_bytes(b"native brain")
            organize_smri(root)
            with (root / "features" / "sub-01_aseg.csv").open(newline="", encoding="utf-8") as stream:
                measures = list(csv.DictReader(stream))
            self.assertTrue(any(row["measure"] == "measure_BrainSegVol" for row in measures))
            archive, = package_project(SimpleNamespace(name="Example", output=output, modalities=("smri",)))
            with tarfile.open(archive) as bundle:
                names = {member.name for member in bundle}
            self.assertIn("smri/features/sub-01_aseg.csv", names)
            self.assertIn("smri/derivatives/sub-01.html", names)
            self.assertIn("smri/derivatives/sub-01/anat/sub-01_desc-preproc_T1w.nii.gz", names)
            self.assertIn("smri/features/images/sub-01_space-fsnative_desc-brain_T1w.nii.gz", names)
            self.assertIn("smri/qc/structural_features.json", names)
            self.assertIn("qc_summary.json", names)
            self.assertEqual(json.loads((output / "qc_summary.json").read_text())["routes"][0]["structural_feature_tables"], 1)

    def test_registered_atlas_survives_dwi_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            atlas = output / "dwi/registered_atlases/sub-01_atlas-Test_dseg.nii.gz"
            atlas.parent.mkdir(parents=True)
            atlas.write_bytes(b"registered atlas")
            archive, = package_project(SimpleNamespace(name="Example", output=output, modalities=("dwi",)))
            with tarfile.open(archive) as bundle:
                self.assertIn("dwi/registered_atlases/sub-01_atlas-Test_dseg.nii.gz",
                              {member.name for member in bundle})

    def test_eeg_signals_and_features_survive_package(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            recording = output / "eeg/sub-01/task-rest/EO"
            recording.mkdir(parents=True)
            (recording / "preprocessed_eeg_raw.fif").write_bytes(b"FIF")
            (recording / "channel_power_features.csv").write_text("channel,alpha_power\nOz,2\n")
            archive, = package_project(SimpleNamespace(name="Example", output=output, modalities=("eeg",)))
            with tarfile.open(archive) as bundle:
                names = {member.name for member in bundle}
            self.assertIn("eeg/sub-01/task-rest/EO/preprocessed_eeg_raw.fif", names)
            self.assertIn("eeg/sub-01/task-rest/EO/channel_power_features.csv", names)
            self.assertIn("numeric", (output / "eeg/products.csv").read_text())


if __name__ == "__main__":
    unittest.main()
