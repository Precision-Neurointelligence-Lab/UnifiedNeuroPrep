import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from unifiedneuroprep.dicom2bids import assemble, read_tsv, scan, write_tsv
from unifiedneuroprep.dicom_runtime import run_dicom
from unifiedneuroprep.project import load_project
from unifiedneuroprep.web import create_project, handle_action, serve


class IntakeWebTest(unittest.TestCase):
    def test_scan_needs_no_dataset_adapter_and_uses_pseudonym_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "sub-pseudo01" / "series"
            source.mkdir(parents=True)
            (source / "image001.dcm").write_bytes(b"test")
            work = root / "private"
            scan(SimpleNamespace(source=[str(source)], work=str(work), series_depth=0,
                                 zip_is_series=False, id_regex=r"sub-(?P<sub>[A-Za-z0-9]+)",
                                 id_table="", only_subjects=""))
            rows = read_tsv(work / "series.tsv")
            self.assertEqual(rows[0]["sub"], "pseudo01")
            self.assertEqual(len(rows), 1)

    def test_assemble_refuses_existing_bids_before_mutating_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            bids.mkdir()
            marker = bids / "keep.txt"
            marker.write_text("keep")
            with self.assertRaisesRegex(ValueError, "already exists"):
                assemble(SimpleNamespace(work=str(root / "private"), out=str(bids),
                                         for_="", report_dir="", name=""))
            self.assertEqual(marker.read_text(), "keep")

    def test_assemble_keeps_source_report_private_and_removes_personal_sidecar_fields(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "private"
            stage = work / "staging" / "s01"
            stage.mkdir(parents=True)
            (stage / "scan.nii.gz").write_bytes(b"sample")
            (stage / "scan.json").write_text(
                '{"PatientName":"Example Person","AcquisitionDateTime":"2020-01-01",'
                '"RepetitionTime":2.0}')
            row = {"series_id": "s01", "series_key": "source", "file": "scan.nii.gz",
                   "sub": "pseudo01", "ses": "", "datatype": "anat", "suffix": "T1w",
                   "task": "", "override": "", "reason": "", "description": "T1w",
                   "acq_date": "20200101", "acq_time": "10:00:00", "series_number": "1"}
            write_tsv(work / "mapping.tsv", [row], list(row))
            bids = root / "bids"
            assemble(SimpleNamespace(work=str(work), out=str(bids), for_="",
                                     report_dir="", name="Study"))
            self.assertTrue((work / "dicom2bids_manifest.tsv").is_file())
            self.assertFalse((root / "dicom2bids_manifest.tsv").exists())
            sidecar = next(bids.rglob("*_T1w.json")).read_text()
            self.assertNotIn("PatientName", sidecar)
            self.assertNotIn("AcquisitionDateTime", sidecar)
            self.assertIn("RepetitionTime", sidecar)
            self.assertTrue((bids / "sub-pseudo01" / "ses-01").is_dir())

    def test_workbench_creates_valid_config_without_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            bids.mkdir()
            target = root / "study.toml"
            values = {"project": str(target), "bids": str(bids), "output": str(root / "out"),
                      "name": "Study", "modalities": ["eeg"]}
            create_project(values)
            project = load_project(target)
            self.assertEqual(project.modalities, ("eeg",))
            with self.assertRaisesRegex(ValueError, "new .toml"):
                create_project(values)

    def test_workbench_refuses_shared_login_node(self):
        with patch("unifiedneuroprep.web.socket.gethostname", return_value="cluster-ln04.example.org"):
            with self.assertRaisesRegex(ValueError, "login node"):
                serve(open_browser=False)

    def test_workbench_chat_accepts_a_local_per_request_provider_key(self):
        with patch.dict("os.environ", {}, clear=True):
            with patch("unifiedneuroprep.web._answer", return_value="Ready") as answer:
                result = handle_action({"action": "chat", "provider": "anthropic",
                                        "model": "test-model", "api_key": "local-test-key",
                                        "question": "How do I review QC?", "history": []})
        self.assertEqual(result, {"answer": "Ready"})
        self.assertEqual(answer.call_args.args[2].key, "local-test-key")
        with self.assertRaisesRegex(ValueError, "invalid API key"):
            handle_action({"action": "chat", "provider": "ollama", "model": "local",
                           "api_key": {"bad": "type"}, "question": "Hello"})

    def test_dicom_uses_shared_image_when_local_converter_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "source"
            source.mkdir()
            work = root / "private"
            work.mkdir()
            (work / "series.tsv").write_text(
                "source\tseries_id\n" + str(source) + "\ts01\n")
            commands = []

            def fake_run(command, **kwargs):
                commands.append(command)
                return SimpleNamespace(returncode=1 if command[:3] == ["docker", "image", "inspect"] else 0,
                                       stdout="converted\n")

            with patch("unifiedneuroprep.dicom_runtime._inside_shared_login", return_value=False):
                with patch("unifiedneuroprep.dicom_runtime.shutil.which",
                           side_effect=lambda name: "/usr/bin/docker" if name == "docker" else None):
                    with patch("unifiedneuroprep.dicom_runtime.subprocess.run", side_effect=fake_run):
                        run_dicom(["probe", "--work", str(work)])
            self.assertTrue(any(command[:2] == ["docker", "build"] for command in commands))
            run = next(command for command in commands if command[:2] == ["docker", "run"])
            self.assertIn("unifiedneuroprep:0.1", run)
            self.assertIn(f"{source}:{source}:ro", run)
            self.assertIn(f"{work}:{work}:rw", run)
