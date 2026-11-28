import csv
import importlib.util
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

from unifiedneuroprep.anat_view import prepare_anat_view
from unifiedneuroprep.inventory import discover, write_index
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import make_plan
from unifiedneuroprep.extensions import load_extensions


class WorkflowTest(unittest.TestCase):
    def test_generic_bids_eeg_events_and_plan(self):
        repo = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location("generic_eeg", repo / "pipelines/eeg/generic/preprocess.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            eeg = root / "bids/sub-01/ses-1/eeg"
            eeg.mkdir(parents=True)
            signal = eeg / "sub-01_ses-1_task-rest_eeg.edf"
            signal.touch()
            (root / "bids/task-rest_eeg.json").write_text('{"PowerLineFrequency": 50}')
            module.sidecar(signal, "_events.tsv").write_text(
                "onset\tduration\ttrial_type\n0\t20\tEO\n20\t20\tEC\n")
            self.assertEqual(module.recordings(root / "bids"), [signal])
            self.assertEqual(module.event_intervals(signal, "trial_type", ("EO",), ("EC",)),
                             {"EO": [(0.0, 20.0)], "EC": [(20.0, 40.0)]})
            module.sidecar(signal, "_events.tsv").write_text(
                "onset\tduration\tvalue\n0\tn/a\topen\n20\tn/a\tclosed\n40\tn/a\tboundary\n")
            self.assertEqual(module.event_intervals(signal, "value", ("open",), ("closed",), 45),
                             {"EO": [(0.0, 20.0)], "EC": [(20.0, 45.0)]})
            from pipelines.eeg.generic.advanced import bids_geometry_files
            electrodes = eeg / "sub-01_ses-1_electrodes.tsv"
            coordsystem = eeg / "sub-01_ses-1_coordsystem.json"
            electrodes.write_text("name\tx\ty\tz\n")
            coordsystem.write_text('{"EEGCoordinateSystem":"CapTrak"}')
            self.assertEqual(bids_geometry_files(signal), (electrodes, coordsystem))
            (root / "project.toml").write_text(f'''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["eeg"]

[execution]
backend = "local"

[eeg]
runtime = "python"
python = "{sys.executable}"
''')
            project = load_project(root / "project.toml")
            self.assertEqual(project.eeg_runtime, "python")
            plan = make_plan(project, discover(project.bids), repo)
            self.assertEqual(plan[0].status, "ready")
            self.assertIn("generic/run_local.sh", plan[0].command[1])

    def test_discovery_index_and_anatomical_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            for ses in ("ses-1", "ses-2"):
                anat = bids / "sub-01" / ses / "anat"
                anat.mkdir(parents=True)
                (anat / f"sub-01_{ses}_T1w.nii.gz").touch()
            func = bids / "sub-01" / "ses-1" / "func"
            func.mkdir()
            (func / "sub-01_ses-1_task-rest_bold.nii.gz").touch()
            eeg = bids / "sub-02" / "eeg"
            eeg.mkdir(parents=True)
            (eeg / "sub-02_task-rest_eeg.vhdr").touch()
            (root / "phenotypes.csv").write_text("id,sex,dx,age\n01,F,control,12\n02,M,case,15\n")
            config = root / "project.toml"
            config.write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri", "fmri", "eeg"]

[phenotype]
file = "phenotypes.csv"

[phenotype.columns]
participant_id = "id"
sex = "sex"
diagnosis = "dx"
age = "age"
''')
            project = load_project(config)
            rows = discover(project.bids)
            self.assertEqual(len(rows), 3)
            self.assertEqual([(r.cross, r.long) for r in rows[:2]], [(True, True), (False, True)])
            self.assertTrue(rows[2].eeg)
            index = root / "out" / "metadata" / "sessions.csv"
            write_index(project, rows, index)
            with index.open(newline="") as stream:
                table = list(csv.DictReader(stream))
            self.assertEqual(table[0]["sex"], "F")
            self.assertEqual(table[0]["diagnosis"], "control")
            self.assertEqual(table[0]["age"], "12")
            self.assertEqual(table[1]["age"], "")
            self.assertEqual(table[1]["sex"], "F")
            self.assertEqual(table[2]["sex"], "M")
            self.assertEqual(prepare_anat_view(bids, root / "out" / "smri" / "anat_bids"), 2)
            self.assertTrue((root / "out" / "smri" / "anat_bids" / "sub-01" / "ses-1" / "anat" /
                             "sub-01_ses-1_T1w.nii.gz").is_symlink())
            plan = make_plan(project, rows, root)
            self.assertEqual([s.status for s in plan], ["blocked"] * 3)
            (bids / "sub-01/ses-1/fmap").mkdir()
            (bids / "sub-01/ses-1/fmap/sub-01_ses-1_epi.json").write_text('{"IntendedFor": bad}')
            plan = make_plan(project, rows, root)
            self.assertIn("invalid BIDS JSON", plan[1].reason)

    def test_sessionless_smri_and_pet_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            anat = bids / "sub-03" / "anat"
            pet = bids / "sub-04" / "pet"
            anat.mkdir(parents=True)
            pet.mkdir(parents=True)
            (anat / "sub-03_T1w.nii.gz").touch()
            (pet / "sub-04_pet.nii.gz").touch()
            (root / "extensions").mkdir()
            (root / "extensions" / "pet.toml").write_text('''name = "pet"
input_glob = "pet/*_pet.nii.gz"
entry = "pipelines/pet/run_all.sh"
required_tools = []
required_assets = []
''')
            (root / "project.toml").write_text('''[project]
name = "Toy"
bids = "bids"
output = "out"
modalities = ["smri", "pet"]
''')
            extensions = load_extensions(root)
            rows = discover(bids, extensions)
            self.assertEqual(len(rows), 2)
            self.assertEqual(prepare_anat_view(bids, root / "out" / "smri" / "anat_bids"), 1)
            self.assertTrue((root / "out/smri/anat_bids/sub-03/ses-01/anat/sub-03_ses-01_T1w.nii.gz").is_symlink())
            project = load_project(root / "project.toml")
            index = root / "out" / "metadata" / "sessions.csv"
            write_index(project, rows, index, extensions)
            with index.open(newline="") as stream:
                table = list(csv.DictReader(stream))
            self.assertEqual([row["pet"] for row in table], ["False", "True"])
            plan = make_plan(project, rows, root)
            self.assertEqual(plan[1].status, "blocked")
            entry = root / "pipelines" / "pet" / "run_all.sh"
            entry.parent.mkdir(parents=True)
            entry.write_text("#!/bin/sh\nexit 0\n")
            plan = make_plan(project, rows, root)
            self.assertEqual(plan[1].status, "ready")

    def test_anatomical_view_relinks_after_temporary_bids_input_is_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            view = root / "output/anat_bids"
            for name in ("old", "new"):
                anat = root / name / "sub-01/ses-01/anat"
                anat.mkdir(parents=True)
                (anat / "sub-01_ses-01_T1w.nii.gz").touch()
                (anat / "sub-01_ses-01_T1w.json").write_text("{}")
                (root / name / "participants.tsv").write_text("participant_id\nsub-01\n")
            self.assertEqual(prepare_anat_view(root / "old", view), 1)
            shutil.rmtree(root / "old")
            self.assertEqual(prepare_anat_view(root / "new", view), 1)
            self.assertEqual(prepare_anat_view(root / "new", view), 1)
            for relative in ("participants.tsv",
                             "sub-01/ses-01/anat/sub-01_ses-01_T1w.nii.gz",
                             "sub-01/ses-01/anat/sub-01_ses-01_T1w.json"):
                link = view / relative
                self.assertTrue(link.is_symlink())
                self.assertEqual(link.resolve(), (root / "new" / relative).resolve())


if __name__ == "__main__":
    unittest.main()
