"""Focused tests for the two portable connectivity routes and their QC."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.dwi_dsi import run_session_dsi
from unifiedneuroprep.dwi_atlas import session_atlases
from unifiedneuroprep.dwi_matrix import _tracking_qc
from unifiedneuroprep.fmri_fc import atlas_files, fc_qc
from unifiedneuroprep.inventory import Session
from unifiedneuroprep.project import load_project


class ConnectivityTests(unittest.TestCase):
    def test_mrtrix_tracking_qc_matches_weights_and_act_log(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            recon = output / "reconstruction"
            recon.mkdir()
            tck = recon / "sub-01_ses-1.tck"
            tck.write_bytes(b"mrtrix tracks\ncount: 2\nEND\n")
            weights = recon / "weights.csv"
            weights.write_text("1\n2\n")
            (recon / "commands_sub-01_ses-1.txt").write_text("tckgen -act tissue.mif -select 2\n")
            row = Session("sub-01", "ses-1", True, False, True, False, False)
            result = _tracking_qc(output, row, tck, weights)
            self.assertEqual(result["sift2_weights"], 2)
            self.assertEqual(result["review_flags"], [])
            weights.write_text("1\n")
            result = _tracking_qc(output, row, tck, weights)
            self.assertTrue(any("differ" in flag for flag in result["review_flags"]))

    def test_bundled_fmri_atlases_are_usable(self):
        repo = Path(__file__).resolve().parents[1]
        directory = repo / "pipelines/fmri/templates/Parcellation/MNI152NLin2009cAsym"
        atlases = atlas_files(directory, "MNI152NLin2009cAsym")
        self.assertEqual(len(atlases), 13)
        self.assertIn("AAL116", atlases)
        self.assertIn("Schaefer100PlusSubcortTian54", atlases)

    def test_template_atlas_registers_with_subject_transform_and_resumes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bids").mkdir()
            atlas_dir = root / "atlases"
            atlas_dir.mkdir()
            template = atlas_dir / "atlas-Test_space-MNI152NLin2009cAsym_dseg.nii.gz"
            template.write_bytes(b"template")
            config = root / "project.toml"
            config.write_text(f'''[project]
name = "Example"
bids = "bids"
output = "out"
modalities = ["dwi"]
[images]
qsirecon = "recon:test"
[dwi]
recon_spec = "dsi_studio_gqi"
atlas_dir = "{atlas_dir}"
connectomes = ["dsi_studio"]
''')
            project = load_project(config)
            output = root / "out/dwi"
            dwi = output / "derivatives/sub-01/ses-1/dwi"
            anat = output / "derivatives/sub-01/anat"
            dwi.mkdir(parents=True)
            anat.mkdir(parents=True)
            for path in (dwi / "sub-01_ses-1_dwiref.nii.gz",
                         dwi / "sub-01_ses-1_desc-brain_mask.nii.gz",
                         anat / "sub-01_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5"):
                path.write_bytes(b"input")
            row = Session("sub-01", "ses-1", True, False, True, False, False)
            calls = []
            def fake_run(command, log, record, detail):
                calls.append(command)
                destination = Path(command[command.index("--out") + 1])
                destination.write_bytes(b"registered")
                destination.with_suffix(".labels.json").write_text(json.dumps({"labels": [1, 2]}))
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            with patch("unifiedneuroprep.dwi_atlas.runtime", return_value="docker"), \
                 patch("unifiedneuroprep.dwi_atlas.resources", return_value=(2, 8192)), \
                 patch("unifiedneuroprep.dwi_atlas._run", side_effect=fake_run):
                first = session_atlases(project, row, output)
                self.assertEqual(len(first), 1)
                self.assertEqual(session_atlases(project, row, output), first)
                self.assertEqual(len(calls), 1)
                self.assertIn(str(anat / "sub-01_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5"), calls[0])

    def test_project_selects_dwi_routes(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('''[project]
name = "Example"
bids = "bids"
output = "out"
modalities = ["dwi"]
[dwi]
atlas_dir = "atlases"
connectomes = ["mrtrix", "dsi_studio"]
''')
            self.assertEqual(load_project(config).dwi_connectomes, ("mrtrix", "dsi_studio"))
            config.write_text(config.read_text().replace('"dsi_studio"', '"other"'))
            with self.assertRaisesRegex(ValueError, "dwi.connectomes"):
                load_project(config)

    def test_fc_qc_accepts_missing_signal_only_as_whole_region(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fc.csv"
            with path.open("w", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerows([["", "a", "b", "c"], ["a", 0, .4, ""],
                                  ["b", .4, 0, ""], ["c", "", "", ""]])
            self.assertEqual(fc_qc(path)["no_signal_regions"], 1)
            text = path.read_text().replace('b,0.4,0,', 'b,0.2,0,')
            path.write_text(text)
            with self.assertRaisesRegex(ValueError, "asymmetric"):
                fc_qc(path)

    def test_dsi_route_writes_record_and_skips_unchanged_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "bids").mkdir()
            atlas_dir = root / "atlases"
            atlas_dir.mkdir()
            atlas = atlas_dir / "sub-01_ses-1_atlas-Test_dseg.nii.gz"
            atlas.write_bytes(b"atlas")
            config = root / "project.toml"
            config.write_text(f'''[project]
name = "Example"
bids = "bids"
output = "out"
modalities = ["dwi"]
[images]
qsirecon = "recon:test"
[dwi]
recon_spec = "dsi_studio_gqi"
atlas_dir = "{atlas_dir}"
connectomes = ["dsi_studio"]
''')
            project = load_project(config)
            output = root / "out/dwi"
            output.mkdir(parents=True)
            sources = [root / name for name in ("fib.gz", "tract.gz", "mask.nii.gz")]
            for path in sources:
                path.write_bytes(b"input")
            calls = []
            def fake_run(command, log, record, detail):
                calls.append(command)
                destination = Path(command[command.index("--out") + 1])
                destination.mkdir(parents=True, exist_ok=True)
                (destination / "atlas-Test_pipeline-dsistudio_sc.mat").write_bytes(b"matrix")
                (destination / "matrix_qc.json").write_text(json.dumps({"atlas": "Test", "metrics": {"count_end": {"nodes": 2}}}))
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            row = Session("sub-01", "ses-1", True, False, True, False, False)
            with patch("unifiedneuroprep.dwi_dsi._inputs", return_value=tuple(sources)), \
                 patch("unifiedneuroprep.dwi_dsi.runtime", return_value="docker"), \
                 patch("unifiedneuroprep.dwi_dsi.resources", return_value=(2, 8192)), \
                 patch("unifiedneuroprep.dwi_dsi._run", side_effect=fake_run):
                result = run_session_dsi(project, row, output)
                self.assertEqual(len(result), 1)
                self.assertEqual(run_session_dsi(project, row, output), result)
                self.assertEqual(len(calls), 1)
            record = json.loads((output / "qc/sub-01_ses-1_atlas-Test_dsistudio_sc.json").read_text())
            self.assertEqual(record["matrix_qc"]["metrics"]["count_end"]["nodes"], 2)


if __name__ == "__main__":
    unittest.main()
