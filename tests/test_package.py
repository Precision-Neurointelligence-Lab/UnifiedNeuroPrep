"""Check that numerical features, images and QC survive local packaging."""
import csv
import gzip
import hashlib
import io
import json
import os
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


class ShareablePackageTests(unittest.TestCase):
    """./run.sh package --shareable: text records lose local paths, user and host; binaries stay byte-identical."""

    USER, HOST = "labuser42", "node17.cluster.example"

    def _project(self, root: Path):
        home = root / "home" / self.USER
        (home / "scripts").mkdir(parents=True)
        bids = root / "bids"
        (bids / "sub-01" / "func").mkdir(parents=True)
        (bids / "dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
        (bids / "participants.tsv").write_text("participant_id\tage\nsub-01\t30\n")
        (bids / "sub-01" / "func" / "sub-01_task-rest_bold.nii.gz").write_bytes(b"bold")
        (bids / "sub-01" / "func" / "sub-01_task-rest_bold.json").write_text('{"RepetitionTime": 2}')
        config = root / "project.toml"
        config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["fmri"]
[execution]
backend = "local"
work_dir = "work"
''')
        project = load_project(config)
        out, work = project.output, project.work_dir
        fmri = out / "fmri"
        (fmri / "qc").mkdir(parents=True)
        (fmri / "logs").mkdir()
        derivatives = fmri / "derivatives" / "sub-01"
        derivatives.mkdir(parents=True)
        command = ["apptainer", "run", "--bind", f"{bids}:/data:ro", "--bind", f"{work}/fmri:/work",
                   str(home / "images/fmriprep.sif"), "/data", str(out / "fmri/derivatives"), "participant"]
        (fmri / "qc" / "sub-01_fmri.json").write_text(json.dumps({
            "modality": "fmri", "participant": "sub-01", "status": "complete", "command": command,
            "host": self.HOST, "user": self.USER, "inputs": [[str(bids / "sub-01/func/x_bold.nii.gz"), 1, 1]]}))
        (fmri / "logs" / "sub-01.log").write_text(
            f"started on {self.HOST.split('.')[0]} by {self.USER}\nwork {work}/fmri\nhome {home}/scripts/run.sh\n")
        (derivatives / "report.html").write_text(f"<p>Input: {bids}/sub-01</p><p>{self.HOST}</p>\n")
        (derivatives / "notes.md").write_text(f"Run in {os.path.realpath(work)} by {self.USER}\n")
        (derivatives / "sub-01_bold.nii.gz").write_bytes(b"\x1f\x8b\x08" + str(bids).encode() + bytes(range(256)))
        (derivatives / "matrix.npy").write_bytes(b"\x93NUMPY" + str(out).encode() + self.USER.encode())
        (derivatives / "input_link").symlink_to(bids / "sub-01")
        return project, home

    def _package(self, project, home, **options):
        with patch.dict(os.environ, {"HOME": str(home)}), \
             patch("getpass.getuser", return_value=self.USER), \
             patch("socket.gethostname", return_value=self.HOST), \
             patch("sys.stdout", new_callable=io.StringIO) as printed:
            archive, = package_project(project, **options)
        manifest = json.loads((archive.parent / "manifest.json").read_text())
        return archive, manifest, printed.getvalue()

    def test_default_package_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            project, home = self._project(Path(temporary))
            archive, manifest, _ = self._package(project, home)
            self.assertNotIn("shareable", manifest)
            record = project.output / "fmri/qc/sub-01_fmri.json"
            with tarfile.open(archive) as bundle:
                self.assertEqual(bundle.extractfile("fmri/qc/sub-01_fmri.json").read(), record.read_bytes())

    def test_shareable_rewrites_text_members_only(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, home = self._project(root)
            archive, manifest, printed = self._package(project, home, shareable=True)
            self.assertTrue(manifest["shareable"])
            self.assertEqual(manifest["sha256"], hashlib.sha256(archive.read_bytes()).hexdigest())
            rewritten = manifest["rewritten_sha256"]
            self.assertEqual(manifest["rewritten_members"], len(rewritten))
            self.assertIn(f"fmri: shareable package, {len(rewritten)} text member(s) rewritten", printed)
            for name in ("fmri/qc/sub-01_fmri.json", "fmri/logs/sub-01.log", "fmri/derivatives/sub-01/report.html", "fmri/derivatives/sub-01/notes.md"):
                self.assertIn(name, rewritten)
            private = {str(root), os.path.realpath(root), str(home), self.USER, self.HOST,
                       self.HOST.split(".")[0]}
            binaries = {"fmri/derivatives/sub-01/sub-01_bold.nii.gz", "fmri/derivatives/sub-01/matrix.npy",
                        "metadata/phenotype/participants.tsv"}
            with tarfile.open(archive) as bundle:
                members = bundle.getmembers()
                for member in members:
                    self.assertEqual((member.uname, member.gname), ("", ""))
                    if member.issym():
                        self.assertEqual(member.linkname, "<bids>/sub-01")
                    if not member.isfile() or member.name in binaries:
                        continue
                    data = bundle.extractfile(member).read()
                    if member.name in rewritten:
                        self.assertEqual(hashlib.sha256(data).hexdigest(), rewritten[member.name])
                    text = data.decode("utf-8")
                    for value in private:
                        self.assertNotIn(value, text, member.name)
                record = json.load(bundle.extractfile("fmri/qc/sub-01_fmri.json"))
                log = bundle.extractfile("fmri/logs/sub-01.log").read().decode()
                for name in binaries:
                    source = (project.bids / "participants.tsv" if name.endswith("participants.tsv")
                              else project.output / name)
                    self.assertEqual(bundle.extractfile(name).read(), source.read_bytes(), name)
            self.assertEqual(record["command"][3], "<bids>:/data:ro")
            self.assertEqual(record["command"][5], "<work>/fmri:/work")
            self.assertEqual(record["command"][6], "~/images/fmriprep.sif")
            self.assertEqual(record["command"][8], "<output>/fmri/derivatives")
            self.assertEqual((record["host"], record["user"]), ("<host>", "<user>"))
            self.assertEqual(log, "started on <host> by <user>\nwork <work>/fmri\nhome ~/scripts/run.sh\n")
            # The project folder itself is untouched.
            self.assertIn(str(project.bids), (project.output / "fmri/qc/sub-01_fmri.json").read_text())

    def test_shareable_cli_reports_rewritten_members(self):
        from unifiedneuroprep.cli import main
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, home = self._project(root)
            with patch.dict(os.environ, {"HOME": str(home)}), \
                 patch("getpass.getuser", return_value=self.USER), \
                 patch("socket.gethostname", return_value=self.HOST), \
                 patch("sys.stdout", new_callable=io.StringIO) as printed:
                self.assertEqual(main(["package", "--shareable", str(root / "project.toml")]), 0)
            self.assertRegex(printed.getvalue(), r"fmri: shareable package, \d+ text member\(s\) rewritten")
            manifest = json.loads((project.output / "packages/fmri/manifest.json").read_text())
            self.assertTrue(manifest["shareable"])
            log = (project.output / "logs/processing_log.md").read_text()
            self.assertIn("shareable: local paths", log)
