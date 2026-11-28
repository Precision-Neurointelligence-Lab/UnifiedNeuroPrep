"""One scan stored as two runs of a visit: ERROR duplicate_run (stops the route), WARN same_acquisition.

Covers the package pre-flight (preflight.duplicate_findings, the fMRI and DWI plans) and the self-contained skill
pre-flights (skills/mri-preprocessing/scripts/check_raw_bids.py, skills/dwi-preprocessing/scripts/check_dwi_inputs.py).
"""
import csv
import gzip
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.inventory import Session, discover
from unifiedneuroprep.leftout import plan_left_out
from unifiedneuroprep.preflight import duplicate_findings
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import make_plan, preflight_findings

REPO = Path(__file__).resolve().parents[1]
MRI_SCRIPT = REPO / "skills/mri-preprocessing/scripts/check_raw_bids.py"
DWI_SCRIPT = REPO / "skills/dwi-preprocessing/scripts/check_dwi_inputs.py"


def nifti(path: Path, *, fill: int = 0, shape=(4, 4, 20), volumes=200, tail: bytes = b"", tr: float = 2.0):
    """int16 NIfTI-1 (gzip) whose voxels are all `fill`; `tail` replaces the last bytes of the voxel data."""
    path.parent.mkdir(parents=True, exist_ok=True)
    header = bytearray(352)
    struct.pack_into("<I", header, 0, 348)
    struct.pack_into("<8h", header, 40, 4 if volumes > 1 else 3, *shape, volumes, 1, 1, 1)
    struct.pack_into("<2h", header, 70, 4, 16)
    struct.pack_into("<8f", header, 76, 1, 2, 2, 2, tr, 1, 1, 1)
    struct.pack_into("<f", header, 108, 352)
    struct.pack_into("<2h", header, 252, 1, 0)
    data = struct.pack("<h", fill) * (shape[0] * shape[1] * shape[2] * volumes)
    with gzip.open(path, "wb", compresslevel=1) as stream:
        stream.write(bytes(header) + data[:len(data) - len(tail)] + tail)


def sidecar(path: Path, **values):
    path.with_name(path.name.replace(".nii.gz", ".json")).write_text(json.dumps(values))


def rows_of(findings):
    return sorted((item.level, item.code, Path(item.path).name) for item in findings)


class DuplicateFindingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.bids = Path(self.tmp.name)
        self.func = self.bids / "sub-01/ses-1/func"

    def tearDown(self):
        self.tmp.cleanup()

    def bold(self, run: int, **kwargs) -> Path:
        path = self.func / f"sub-01_ses-1_task-rest_run-0{run}_bold.nii.gz"
        nifti(path, **kwargs)
        return path

    def test_identical_runs_error_on_the_later_run_only(self):
        runs = [self.bold(1, fill=7), self.bold(2, fill=7), self.bold(3, fill=7)]
        found = duplicate_findings(list(reversed(runs)), self.bids)
        self.assertEqual(rows_of(found), [("ERROR", "duplicate_run", runs[1].name),
                                          ("ERROR", "duplicate_run", runs[2].name)])
        # Both copies point at the run to keep (the lowest run number), with what to do.
        self.assertTrue(all(runs[0].name in item.detail and "keep the earlier run" in item.detail for item in found))
        self.assertEqual({(item.subject, item.session) for item in found}, {("sub-01", "ses-1")})

    def test_same_dimensions_different_data_is_no_error(self):
        runs = [self.bold(1, fill=7), self.bold(2, fill=8)]
        self.assertEqual(duplicate_findings(runs, self.bids), [])

    def test_equal_first_bytes_but_different_tail_is_no_error(self):
        # Same header and the first 4 MB agree, so every voxel byte is compared: the last voxel differs.
        big = dict(shape=(64, 64, 32), volumes=20)  # 64*64*32*20 int16 = 5.2 MB of voxel data
        one = self.bold(1, fill=3, **big)
        two = self.bold(2, fill=3, tail=b"\x01\x02", **big)
        self.assertEqual(duplicate_findings([one, two], self.bids), [])
        three = self.bold(3, fill=3, **big)
        self.assertEqual(rows_of(duplicate_findings([one, two, three], self.bids)),
                         [("ERROR", "duplicate_run", three.name)])

    def test_other_dimensions_are_never_compared(self):
        runs = [self.bold(1, fill=7), self.bold(2, fill=7, volumes=100)]
        self.assertEqual(duplicate_findings(runs, self.bids), [])

    def test_same_series_and_acquisition_time_with_different_data_warns(self):
        runs = [self.bold(1, fill=7), self.bold(2, fill=8)]
        for run in runs:
            sidecar(run, SeriesNumber=5, AcquisitionTime="10:01:02.500000")
        self.assertEqual(rows_of(duplicate_findings(runs, self.bids)), [("WARN", "same_acquisition", runs[1].name)])
        # A real copy with the same sidecar values is the ERROR only, not also the WARN.
        nifti(runs[1], fill=7)
        self.assertEqual(rows_of(duplicate_findings(runs, self.bids)), [("ERROR", "duplicate_run", runs[1].name)])

    def test_echoes_of_one_run_share_series_values_without_a_warning(self):
        echoes = []
        for echo, fill in ((1, 7), (2, 8)):
            path = self.func / f"sub-01_ses-1_task-rest_echo-{echo}_bold.nii.gz"
            nifti(path, fill=fill)
            sidecar(path, SeriesNumber=5, AcquisitionTime="10:01:02")
            echoes.append(path)
        self.assertEqual(duplicate_findings(echoes, self.bids), [])


class DuplicateRunPlanTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        bids = root / "bids"
        bids.mkdir()
        (bids / "dataset_description.json").write_text('{"Name": "toy", "BIDSVersion": "1.10.0"}')
        for subject in ("sub-01", "sub-02"):
            visit = bids / subject / "ses-1"
            nifti(visit / "anat" / f"{subject}_ses-1_T1w.nii.gz", volumes=1)
            for run, fill in ((1, 5), (2, 5 if subject == "sub-01" else 6)):
                bold = visit / "func" / f"{subject}_ses-1_task-rest_run-{run}_bold.nii.gz"
                nifti(bold, fill=fill)
                sidecar(bold, RepetitionTime=2.0, SliceTiming=[0] * 20)
        (root / "license.txt").write_text("license")
        self.config = root / "project.toml"
        self.config.write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["fmri"]\n'
                               '[images]\nfmriprep = "nipreps/fmriprep:25.1.3"\n[tools]\nfs_license = "license.txt"\n')
        self.root = root

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, project):
        with patch("unifiedneuroprep.local.requirements", return_value=([], "docker")), \
             patch("unifiedneuroprep.local.resources", return_value=(4, 16384)):
            return make_plan(project, discover(project.bids), REPO)

    def tsv(self, name):
        with (self.root / "out/fmri" / name).open(newline="") as stream:
            return list(csv.DictReader(stream, delimiter="\t"))

    def test_duplicate_run_stops_the_route_without_leaving_the_visit_out(self):
        stage = self.plan(load_project(self.config))[0]
        self.assertEqual(stage.status, "blocked")
        self.assertIn("duplicate_run: 1 run(s)", stage.reason)
        self.assertIn("sub-01_ses-1_task-rest_run-2_bold.nii.gz", stage.reason)
        self.assertIn("keep the earlier run", stage.reason)
        self.assertIn("repoint field-map IntendedFor", stage.reason)
        self.assertEqual(stage.left_out, ())  # no visit is left out: the kept run must be processed
        errors = [(row["code"], Path(row["path"]).name) for row in self.tsv("preflight.tsv") if row["level"] == "ERROR"]
        self.assertEqual(errors, [("duplicate_run", "sub-01_ses-1_task-rest_run-2_bold.nii.gz")])
        listed = {row["participant_id"]: row for row in self.tsv("left_out.tsv")}
        self.assertIn("duplicate_run", listed["sub-01"]["reason"])
        self.assertEqual(listed["sub-02"]["status"], "NOT_RUN")

    def test_removing_the_copy_or_accepting_the_code_unblocks(self):
        project = load_project(self.config)
        (self.root / "bids/sub-01/ses-1/func/sub-01_ses-1_task-rest_run-2_bold.nii.gz").unlink()
        stage = self.plan(project)[0]
        self.assertEqual((stage.status, stage.sessions), ("ready", 2))
        nifti(self.root / "bids/sub-01/ses-1/func/sub-01_ses-1_task-rest_run-2_bold.nii.gz", fill=5)
        self.config.write_text(self.config.read_text() + '[execution]\naccept_preflight = ["duplicate_run"]\n')
        stage = self.plan(load_project(self.config))[0]
        self.assertEqual((stage.status, stage.sessions), ("ready", 2))

    def test_a_visit_a_researcher_excluded_does_not_stop_the_route(self):
        from unifiedneuroprep.reviews import record_human_review
        project = load_project(self.config)
        record_human_review(project, "fmri", "sub-01_ses-1", "exclude", "unusable visit", [])
        stage = self.plan(project)[0]
        self.assertEqual((stage.status, stage.sessions), ("ready", 1))
        self.assertIn(("sub-01", "ses-1", "excluded", "unusable visit"), stage.left_out)

    def test_dwi_runs_are_checked_and_never_leave_a_subject_out(self):
        config = self.root / "dwi.toml"
        config.write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["dwi"]\n')
        project = load_project(config)
        dwi = self.root / "bids/sub-01/ses-1/dwi"
        for run in (1, 2):
            image = dwi / f"sub-01_ses-1_run-{run}_dwi.nii.gz"
            nifti(image, fill=9, volumes=8)
            image.with_name(image.name.replace(".nii.gz", ".bval")).write_text("0" + " 1000" * 7 + "\n")
            image.with_name(image.name.replace(".nii.gz", ".bvec")).write_text(("0" + " 1" * 7 + "\n") * 3)
            sidecar(image, PhaseEncodingDirection="j-", TotalReadoutTime=0.05)
        rows = [Session("sub-01", "ses-1", True, False, True, False, False)]
        found = preflight_findings(project, "dwi", rows)
        dup = [item for item in found if item.code == "duplicate_run"]
        self.assertEqual([(item.level, Path(item.path).name) for item in dup],
                         [("ERROR", "sub-01_ses-1_run-2_dwi.nii.gz")])
        self.assertEqual(plan_left_out(project, "dwi", rows, dup), {})


class SkillScriptsTest(unittest.TestCase):
    def run_script(self, script, bids):
        result = subprocess.run([sys.executable, "-I", "-B", str(script), str(bids)], capture_output=True, text=True)
        return result, [line.split("\t") for line in result.stdout.splitlines()]

    def test_mri_skill_preflight_flags_the_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp) / "bids"
            bids.mkdir()
            (bids / "dataset_description.json").write_text('{"Name": "toy", "BIDSVersion": "1.10.0"}')
            nifti(bids / "sub-01/anat/sub-01_T1w.nii.gz", volumes=1)
            runs = []
            for run, fill, series in ((1, 5, 3), (2, 5, 4), (3, 6, 3)):
                bold = bids / f"sub-01/func/sub-01_task-rest_run-{run}_bold.nii.gz"
                nifti(bold, fill=fill)
                sidecar(bold, RepetitionTime=2.0, SliceTiming=[0] * 20, SeriesNumber=series,
                        AcquisitionTime="09:00:00")
                runs.append(bold)
            report = Path(tmp) / "report.tsv"
            result = subprocess.run([sys.executable, "-I", "-B", str(MRI_SCRIPT), str(bids), "--report", str(report)],
                                    capture_output=True, text=True)
            with report.open(newline="") as stream:
                rows = [(r["level"], r["code"], Path(r["path"]).name) for r in csv.DictReader(stream, delimiter="\t")
                        if r["code"] in ("duplicate_run", "same_acquisition")]
            self.assertEqual(result.returncode, 1)
            self.assertEqual(sorted(rows), [("ERROR", "duplicate_run", runs[1].name),
                                            ("WARN", "same_acquisition", runs[2].name)])
            self.assertIn("duplicate_run", result.stdout)

    def test_dwi_skill_preflight_flags_the_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            nifti(bids / "sub-01/anat/sub-01_T1w.nii.gz", volumes=1)
            for run, fill in ((1, 9), (2, 9), (3, 4)):
                image = bids / f"sub-01/dwi/sub-01_run-{run}_dwi.nii.gz"
                nifti(image, fill=fill, volumes=8)
                image.with_name(image.name.replace(".nii.gz", ".bval")).write_text("0" + " 1000" * 7 + "\n")
                image.with_name(image.name.replace(".nii.gz", ".bvec")).write_text(("0" + " 1" * 7 + "\n") * 3)
                sidecar(image, PhaseEncodingDirection="j-", TotalReadoutTime=0.05)
            result, rows = self.run_script(DWI_SCRIPT, bids)
            flagged = [row for row in rows if len(row) == 5 and row[1] == "duplicate_run"]
            self.assertEqual(result.returncode, 1)
            self.assertEqual([(row[0], row[2], Path(row[3]).name) for row in flagged],
                             [("ERROR", "sub-01", "sub-01_run-2_dwi.nii.gz")])
            self.assertIn("sub-01_run-1_dwi.nii.gz", flagged[0][4])
            # Different data everywhere: no duplicate_run, and the script exits 0 when nothing else is wrong.
            nifti(bids / "sub-01/dwi/sub-01_run-2_dwi.nii.gz", fill=2, volumes=8)
            result, rows = self.run_script(DWI_SCRIPT, bids)
            self.assertNotIn("duplicate_run", result.stdout)
            self.assertEqual(result.returncode, 0, result.stdout)


if __name__ == "__main__":
    unittest.main()
