"""A visit a researcher excludes after it was processed leaves the data products of the package (lesson PL 174)."""
import csv
import io
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from unifiedneuroprep.package import VisitFilter, package_project
from unifiedneuroprep.project import load_project
from unifiedneuroprep.reviews import record_human_review
from unifiedneuroprep.web import create_project


def _bids(root: Path) -> None:
    for subject in ("sub-01", "sub-02"):
        for kind, name in (("anat", "T1w"), ("func", "task-rest_bold")):
            folder = root / subject / "ses-1" / kind
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f"{subject}_ses-1_{name}.nii.gz").write_bytes(b"image")
            (folder / f"{subject}_ses-1_{name}.json").write_text(json.dumps({"RepetitionTime": 2.0}))


class ExcludedVisitPackageTests(unittest.TestCase):
    def _project(self, root: Path):
        _bids(root / "bids")
        config = root / "project.toml"
        create_project({"project": str(config), "bids": str(root / "bids"), "output": str(root / "out"),
                        "name": "Study", "modalities": ["fmri"]})
        project = load_project(config)
        out = project.output / "fmri"
        for subject in ("sub-01", "sub-02"):
            bold = out / "derivatives" / subject / "ses-1" / "func" / f"{subject}_ses-1_task-rest_desc-preproc_bold.nii.gz"
            bold.parent.mkdir(parents=True, exist_ok=True)
            bold.write_bytes(b"bold")
            fc = out / "connectivity" / f"{subject}_ses-1_task-rest_atlas-Test_fc.csv"
            fc.parent.mkdir(parents=True, exist_ok=True)
            fc.write_text("1,0\n0,1\n")
        (out / "derivatives" / "sub-02.html").write_text("<html>subject report</html>")
        (out / "index.csv").write_text("participant_id,session_id,product\n"
                                       "sub-01,ses-1,fc\nsub-02,1,fc\n")
        (out / "features").mkdir(parents=True, exist_ok=True)
        (out / "features" / "mean_fd.tsv").write_text("run_id\tmean_fd\n"
                                                      "sub-01_ses-1_task-rest_bold\t0.1\n"
                                                      "sub-02_ses-1_task-rest_bold\t0.2\n")
        return project

    def test_excluded_visit_leaves_data_products(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = self._project(Path(temporary))
            record_human_review(project, "fmri", "sub-02_ses-1", "exclude", "scan of another person", [])
            archive, = package_project(project)
            with tarfile.open(archive) as bundle:
                names = set(bundle.getnames())
                products = bundle.extractfile("fmri/products.csv").read().decode()
                index = bundle.extractfile("fmri/index.csv").read().decode()
                fd = bundle.extractfile("fmri/features/mean_fd.tsv").read().decode()
            self.assertIn("fmri/derivatives/sub-01/ses-1/func/sub-01_ses-1_task-rest_desc-preproc_bold.nii.gz", names)
            self.assertNotIn("fmri/derivatives/sub-02/ses-1/func/sub-02_ses-1_task-rest_desc-preproc_bold.nii.gz", names)
            self.assertIn("fmri/connectivity/sub-01_ses-1_task-rest_atlas-Test_fc.csv", names)
            self.assertNotIn("fmri/connectivity/sub-02_ses-1_task-rest_atlas-Test_fc.csv", names)
            self.assertIn("fmri/derivatives/sub-02.html", names)   # subject-level file, other visits may use it
            self.assertEqual([row["participant_id"] for row in csv.DictReader(io.StringIO(index))], ["sub-01"])
            paths = [row["path"] for row in csv.DictReader(io.StringIO(products))]
            self.assertTrue(any("sub-01_ses-1" in path for path in paths))
            self.assertFalse(any(path.startswith(("derivatives/sub-02/", "connectivity/sub-02_")) for path in paths))
            self.assertIn("derivatives/sub-02.html", paths)
            self.assertNotIn("sub-02", fd)
            self.assertIn("sub-01_ses-1_task-rest_bold", fd)
            manifest = json.loads((project.output / "packages/fmri/manifest.json").read_text())
            self.assertEqual(manifest["excluded_visits"], ["sub-02_ses-1"])
            self.assertNotIn("shareable", manifest)

    def test_without_exclusions_package_is_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            project = self._project(Path(temporary))
            archive, = package_project(project)
            with tarfile.open(archive) as bundle:
                names = set(bundle.getnames())
                products = bundle.extractfile("fmri/products.csv").read().decode()
            self.assertIn("fmri/connectivity/sub-02_ses-1_task-rest_atlas-Test_fc.csv", names)
            self.assertIn("sub-02", products)
            self.assertNotIn("excluded_visits", json.loads((project.output / "packages/fmri/manifest.json").read_text()))

    def test_filter_matches_visit_names_only(self):
        f = VisitFilter("fmri", {("sub-1", "ses-1")})
        self.assertTrue(f.skip("fmri/derivatives/sub-1/ses-1/func/x.nii.gz"))
        self.assertTrue(f.skip("fmri/derivatives/sourcedata/freesurfer/sub-1_ses-1/mri/brain.mgz"))
        self.assertTrue(f.skip("fmri/connectivity/sub-1_ses-1_fc.csv"))
        self.assertFalse(f.skip("fmri/connectivity/sub-10_ses-1_fc.csv"))
        self.assertFalse(f.skip("fmri/derivatives/sub-1/ses-10/func/x.nii.gz"))
        self.assertFalse(f.skip("fmri/derivatives/sub-1/ses-2/func/sub-1_ses-2_bold.nii.gz"))
        self.assertFalse(f.skip("fmri/qc/sub-1_ses-1_fmri.json"))   # records stay
        self.assertFalse(f.skip("fmri/left_out.tsv"))

    def test_filter_eeg_recording_folders(self):
        f = VisitFilter("eeg", {("sub-2", "ses-1")})
        self.assertTrue(f.skip("eeg/sub-2/ses-1/task-rest/eyes_closed/recording_summary.json"))
        self.assertTrue(f.skip("eeg/sub-2/ses-1/task-rest/eyes_closed/roi_timeseries.npz"))
        self.assertFalse(f.skip("eeg/sub-2/ses-2/task-rest/eyes_closed/recording_summary.json"))
        self.assertFalse(f.skip("eeg/sub-20/ses-1/task-rest/eyes_closed/recording_summary.json"))
        self.assertFalse(f.skip("eeg/qc/sub-2_ses-1_eeg.json"))   # records stay
        self.assertFalse(f.skip("eeg/eeg_settings.json"))
        nosession = VisitFilter("eeg", {("sub-3", "")})
        self.assertTrue(nosession.skip("eeg/sub-3/task-rest/eyes_open/recording_summary.json"))
        self.assertFalse(nosession.skip("eeg/sub-30/task-rest/eyes_open/recording_summary.json"))
        with tempfile.TemporaryDirectory() as temporary:
            index = Path(temporary) / "index.csv"
            index.write_text("subject,session,recording,condition,status\n"
                             "sub-1,ses-1,task-rest,eyes_closed,success\nsub-2,ses-1,task-rest,eyes_closed,success\n")
            products = Path(temporary) / "products.csv"
            products.write_text("path,kind,bytes\nsub-1/ses-1/task-rest/eyes_closed/a.json,json,1\n"
                                "sub-2/ses-1/task-rest/eyes_closed/a.json,json,1\n")
            self.assertTrue(f.is_table("eeg/index.csv"))
            self.assertNotIn("sub-2", f.table(index).decode())
            self.assertIn("sub-1", f.table(index).decode())
            self.assertNotIn("sub-2", f.table(products).decode())


if __name__ == "__main__":
    unittest.main()
