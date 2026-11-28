"""Source-pipeline pre-flight checks, per-visit leave-out and the left-out table."""
import csv
import gzip
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.inventory import discover
from unifiedneuroprep.leftout import write_left_out
from unifiedneuroprep.preflight import (anatomy_findings, bold_findings, dwi_findings, fieldmap_findings,
                                       image_findings)
from unifiedneuroprep.project import load_project
from unifiedneuroprep.reviews import record_human_review
from unifiedneuroprep.workflow import make_plan, submit

REPO = Path(__file__).resolve().parents[1]


def nifti(path: Path, *, shape=(4, 4, 20), volumes=200, tr=2.0, voxel=2.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    header = bytearray(352)
    struct.pack_into("<I", header, 0, 348)
    struct.pack_into("<8h", header, 40, 4 if volumes > 1 else 3, *shape, volumes, 1, 1, 1)
    struct.pack_into("<2h", header, 70, 4, 16)
    sizes = voxel if isinstance(voxel, tuple) else (voxel, voxel, voxel)
    struct.pack_into("<8f", header, 76, 1, *sizes, tr, 1, 1, 1)
    struct.pack_into("<f", header, 108, 352)
    struct.pack_into("<2h", header, 252, 1, 0)
    with gzip.open(path, "wb") as stream:
        stream.write(bytes(header) + bytes(2 * shape[0] * shape[1] * min(4, shape[2])))


def sidecar(path: Path, **values):
    path.with_name(path.name.replace(".nii.gz", ".json")).write_text(json.dumps(values))


def codes(findings, level=None):
    return sorted({item.code for item in findings if level is None or item.level == level})


class GeometryChecksTest(unittest.TestCase):
    def test_header_voxel_size_against_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            t1 = bids / "sub-01/anat/sub-01_T1w.nii.gz"
            # 203 x 2.0 mm = 406 mm on one axis while the sidecar says 1 mm: the header is wrong.
            nifti(t1, shape=(203, 4, 4), volumes=1, voxel=(2.0, 1.0, 1.0))
            sidecar(t1, SliceThickness=1)
            found = image_findings(t1, bids)
            self.assertEqual(codes(found, "ERROR"), ["voxel_size_vs_sidecar"])
            self.assertEqual(found[-1].subject, "sub-01")
            # A head-sized 2D image (21 x 6.96 mm) with SliceThickness 4: the sidecar is wrong -> WARN only.
            flair = bids / "sub-01/anat/sub-01_FLAIR.nii.gz"
            nifti(flair, shape=(4, 4, 21), volumes=1, voxel=(1.0, 1.0, 6.96))
            sidecar(flair, SliceThickness=4)
            self.assertEqual(codes(image_findings(flair, bids)), ["sidecar_slice_mismatch"])
            # Matching voxel size and sidecar: nothing; no sidecar value: field of view only.
            sidecar(flair, SliceThickness=7)
            self.assertEqual(codes(image_findings(flair, bids)), [])
            wide = bids / "sub-02/func/sub-02_task-rest_bold.nii.gz"
            nifti(wide, shape=(64, 64, 3000), voxel=1.0)
            sidecar(wide, RepetitionTime=2.0)
            self.assertIn("fov_too_large", codes(bold_findings([wide], bids), "WARN"))
            squeezed = bids / "sub-03/anat/sub-03_T1w.nii.gz"
            nifti(squeezed, shape=(4, 4, 100), volumes=1, voxel=(1.0, 1.0, 1.0))
            sidecar(squeezed, SliceThickness=2, SpacingBetweenSlices=2)
            self.assertEqual(codes(image_findings(squeezed, bids)), ["voxel_smaller_than_sidecar"])


class BoldChecksTest(unittest.TestCase):
    def test_tr_slice_timing_slices_and_volume_band(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            func = bids / "sub-01/ses-1/func"
            good = func / "sub-01_ses-1_task-rest_run-1_bold.nii.gz"
            nifti(good)
            sidecar(good, RepetitionTime=2.0, SliceTiming=[i * .1 for i in range(20)])
            self.assertEqual(codes(bold_findings([good], bids)), [])
            sidecar(good, RepetitionTime=2.0, SliceTiming=[i * .1 for i in range(19)])
            self.assertEqual(codes(bold_findings([good], bids), "ERROR"), ["slicetiming_length"])
            sidecar(good, RepetitionTime=2.0, SliceTiming=[i * .2 for i in range(20)])
            self.assertEqual(codes(bold_findings([good], bids), "ERROR"), ["slicetiming_range"])
            sidecar(good, RepetitionTime=2.0, SliceTiming=["0"] * 20)
            self.assertEqual(codes(bold_findings([good], bids), "ERROR"), ["slicetiming_invalid"])
            sidecar(good, RepetitionTime=2000)
            found = bold_findings([good], bids)
            self.assertIn("no_slicetiming", codes(found, "WARN"))
            self.assertIn("header_tr_differs", codes(found, "WARN"))
            sidecar(good)
            self.assertEqual(codes(bold_findings([good], bids), "ERROR"), ["no_tr"])
            sidecar(good, RepetitionTime="2")
            self.assertEqual(codes(bold_findings([good], bids), "ERROR"), ["tr_invalid"])
            for volumes, expected in ((33, ["run_too_short"]), (34, ["near_min_volumes"]),
                                      (39, ["near_min_volumes"]), (40, ["short_run"]), (100, [])):
                nifti(good, volumes=volumes)
                sidecar(good, RepetitionTime=2.0, SliceTiming=[0] * 20)
                found = [item for item in bold_findings([good], bids) if item.code != "no_slicetiming"]
                self.assertEqual(codes(found), expected, volumes)
            nifti(good, shape=(64, 64, 1))
            sidecar(good, RepetitionTime=2.0, SliceTiming=[0])
            self.assertEqual(codes(bold_findings([good], bids), "ERROR"), ["too_few_slices"])

    def test_echoes_of_one_run_are_checked_as_one_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            func = bids / "sub-01/func"
            echoes = [func / f"sub-01_task-rest_echo-{i}_bold.nii.gz" for i in (1, 2, 3)]
            for echo in echoes:
                nifti(echo)
            (bids / "task-rest_bold.json").write_text(json.dumps({"RepetitionTime": 2.0, "SliceTiming": [0] * 20}))
            found = bold_findings(echoes, bids)
            self.assertEqual(codes(found), ["multi_echo"])
            self.assertEqual(len([item for item in found if item.code == "multi_echo"]), 1)
            nifti(echoes[2], volumes=150)
            self.assertIn("echo_volumes_differ", codes(bold_findings(echoes, bids), "ERROR"))


class FieldMapAndAnatomyTest(unittest.TestCase):
    def test_links_by_intendedfor_b0field_and_reverse_phase(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            visit = bids / "sub-01/ses-1"
            bold = visit / "func/sub-01_ses-1_task-rest_bold.nii.gz"
            nifti(bold)
            sidecar(bold, RepetitionTime=2.0)
            epi = visit / "fmap/sub-01_ses-1_dir-PA_epi.nii.gz"
            nifti(epi, volumes=1)
            sidecar(epi, IntendedFor=["ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz"])
            self.assertEqual(codes(fieldmap_findings(visit, bids, [bold], "func")), [])
            sidecar(epi, IntendedFor="bids::sub-01/ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz")
            self.assertEqual(codes(fieldmap_findings(visit, bids, [bold], "func")), [])
            sidecar(epi, IntendedFor=["ses-1/func/sub-01_ses-1_task-other_bold.nii.gz"])
            found = fieldmap_findings(visit, bids, [bold], "func")
            self.assertEqual(codes(found, "ERROR"), ["fmap_not_linked"])
            self.assertEqual(codes(found, "WARN"), ["intendedfor_missing_target"])
            sidecar(epi, B0FieldIdentifier="pepolar")
            sidecar(bold, RepetitionTime=2.0, B0FieldSource="pepolar")
            self.assertEqual(codes(fieldmap_findings(visit, bids, [bold], "func")), [])
            sidecar(epi, IntendedFor=["ses-1/dwi/sub-01_ses-1_dwi.nii.gz"])
            nifti(visit / "dwi/sub-01_ses-1_dwi.nii.gz", volumes=8)
            sidecar(bold, RepetitionTime=2.0)
            self.assertEqual(codes(fieldmap_findings(visit, bids, [bold], "func"), "WARN"),
                             ["fmap_for_other_modality"])
            # DWI: a reverse phase-encoded DWI run of the visit is a distortion-correction source.
            ap, pa = visit / "dwi/sub-01_ses-1_dir-AP_dwi.nii.gz", visit / "dwi/sub-01_ses-1_dir-PA_dwi.nii.gz"
            for image, direction in ((ap, "j-"), (pa, "j")):
                nifti(image, volumes=8)
                sidecar(image, PhaseEncodingDirection=direction)
            (visit / "dwi/sub-01_ses-1_dwi.nii.gz").unlink()
            sidecar(epi, IntendedFor=["ses-1/dwi/sub-01_ses-1_missing_dwi.nii.gz"])
            found = fieldmap_findings(visit, bids, [ap, pa], "dwi")
            self.assertEqual(codes(found, "ERROR"), ["intendedfor_missing_dwi"])
            self.assertNotIn("fmap_not_linked", codes(found))

    def test_unlinked_dwi_fieldmap_is_not_for_bold(self):
        """A DWI field map by name (acq-dwi) or with a .bvec, linked to nothing, is not missing SDC for BOLD."""
        import subprocess
        import sys
        script = REPO / "skills/mri-preprocessing/scripts/check_raw_bids.py"
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            (bids / "dataset_description.json").write_text(json.dumps({"Name": "t", "BIDSVersion": "1.8.0"}))
            visit = bids / "sub-01/ses-1"
            nifti(visit / "anat/sub-01_ses-1_T1w.nii.gz", shape=(4, 4, 20), volumes=1)
            bold = visit / "func/sub-01_ses-1_task-rest_bold.nii.gz"
            nifti(bold)
            sidecar(bold, RepetitionTime=2.0, TaskName="rest", SliceTiming=[0.0, 1.0])
            epi = visit / "fmap/sub-01_ses-1_acq-dwi_dir-PA_epi.nii.gz"
            nifti(epi, volumes=1)
            sidecar(epi, PhaseEncodingDirection="j")

            def both():
                found = fieldmap_findings(visit, bids, [bold], "func")
                run = subprocess.run([sys.executable, "-I", str(script), str(bids), "--report",
                                      str(bids.parent / (bids.name + "_report.tsv"))],
                                     capture_output=True, text=True)
                report = (bids.parent / (bids.name + "_report.tsv")).read_text() if run.returncode in (0, 1, 2) else ""
                return found, report

            found, report = both()
            self.assertEqual(codes(found, "WARN"), ["fmap_for_other_modality", "fmap_json_unlinked"])
            self.assertNotIn("fmap_not_linked", codes(found))
            self.assertIn("fmap_for_other_modality", report)
            self.assertNotIn("fmap_not_linked", report)
            # The same map renamed (no acq-dwi) but with a .bvec next to it: still a DWI map.
            renamed = epi.with_name("sub-01_ses-1_dir-PA_epi.nii.gz")
            epi.rename(renamed)
            epi.with_name(epi.name.replace(".nii.gz", ".json")).rename(renamed.with_name(renamed.name.replace(".nii.gz", ".json")))
            renamed.with_name(renamed.name.replace(".nii.gz", ".bvec")).write_text("0\n0\n0\n")
            self.assertNotIn("fmap_not_linked", codes(fieldmap_findings(visit, bids, [bold], "func")))
            # Without the .bvec it is an ordinary unlinked BOLD field map: SDC would be skipped -> ERROR.
            renamed.with_name(renamed.name.replace(".nii.gz", ".bvec")).unlink()
            found, report = both()
            self.assertEqual(codes(found, "ERROR"), ["fmap_not_linked"])
            self.assertIn("fmap_not_linked", report)

    def test_t2w_only_flagged_when_fmriprep_would_use_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            visit = bids / "sub-01/ses-1"
            for name in ("sub-01_ses-1_run-1_T1w", "sub-01_ses-1_run-2_T1w"):
                nifti(visit / "anat" / f"{name}.nii.gz", volumes=1, voxel=1.0)
            nifti(visit / "anat/sub-01_ses-1_T2w.nii.gz", volumes=1, voxel=0.8)
            self.assertEqual(codes(anatomy_findings(visit, bids, uses_t2w=False, uses_flair=False)),
                             ["multiple_t1w"])
            self.assertEqual(codes(anatomy_findings(visit, bids, uses_t2w=True, uses_flair=True)),
                             ["multiple_t1w", "t2w_would_be_used"])

    def test_dwi_needs_its_own_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            image = bids / "sub-01/dwi/sub-01_dwi.nii.gz"
            nifti(image, volumes=8)
            image.with_name("sub-01_dwi.bval").write_text("0 " + "1000 " * 7)
            image.with_name("sub-01_dwi.bvec").write_text("0 " + "1 " * 7 + "\n" + "0 " * 8 + "\n" + "0 " * 8)
            (bids / "dwi.json").write_text(json.dumps({"PhaseEncodingDirection": "j", "TotalReadoutTime": .05}))
            self.assertEqual(codes(dwi_findings(image, bids)), ["no_run_sidecar"])
            sidecar(image, PhaseEncodingDirection="j", TotalReadoutTime=.05)
            self.assertEqual(codes(dwi_findings(image, bids)), [])


class PerVisitLeaveOutTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        bids = root / "bids"
        (bids).mkdir()
        (bids / "dataset_description.json").write_text('{"Name": "toy", "BIDSVersion": "1.10.0"}')
        for subject, session, volumes in (("sub-01", "ses-1", 200), ("sub-01", "ses-2", 20),
                                          ("sub-02", "ses-1", 200)):
            visit = bids / subject / session
            nifti(visit / "anat" / f"{subject}_{session}_T1w.nii.gz", volumes=1, voxel=1.0)
            bold = visit / "func" / f"{subject}_{session}_task-rest_bold.nii.gz"
            nifti(bold, volumes=volumes)
            sidecar(bold, RepetitionTime=2.0, SliceTiming=[0] * 20)
        # BOLD without T1w, and a visit with task BOLD only
        nifti(bids / "sub-03/ses-1/func/sub-03_ses-1_task-rest_bold.nii.gz")
        nifti(bids / "sub-02/ses-2/anat/sub-02_ses-2_T1w.nii.gz", volumes=1)
        short_task = bids / "sub-02/ses-2/func/sub-02_ses-2_task-nback_bold.nii.gz"
        nifti(short_task, volumes=10)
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

    def table(self):
        with (self.root / "out/fmri/left_out.tsv").open(newline="") as stream:
            return {(row["participant_id"], row["session_id"]): row for row in csv.DictReader(stream, delimiter="\t")}

    def test_one_bad_visit_is_left_out_and_listed(self):
        project = load_project(self.config)
        stage = self.plan(project)[0]
        self.assertEqual((stage.status, stage.sessions), ("ready", 2))
        self.assertEqual([item[:3] for item in stage.left_out], [("sub-01", "ses-2", "preflight_error")])
        self.assertIn("1 visit(s) left out", stage.reason)
        self.assertIn("task_bold", stage.reason)  # task runs are listed for review, never block a visit
        with (self.root / "out/fmri/preflight.tsv").open(newline="") as stream:
            preflight = list(csv.DictReader(stream, delimiter="\t"))
        self.assertIn(("ERROR", "run_too_short", "sub-01", "ses-2"),
                      [(row["level"], row["code"], row["participant_id"], row["session_id"]) for row in preflight])
        table = self.table()
        self.assertEqual(table[("sub-01", "ses-2")]["category"], "preflight_error")
        self.assertIn("run_too_short", table[("sub-01", "ses-2")]["reason"])
        self.assertEqual((table[("sub-03", "ses-1")]["category"], table[("sub-03", "ses-1")]["status"]),
                         ("no_t1w_session", "SKIPPED"))
        self.assertEqual(table[("sub-02", "ses-2")]["category"], "no_task_bold")
        self.assertEqual(table[("sub-01", "ses-1")]["category"], "not_processed")
        self.assertEqual(table[("sub-01", "ses-1")]["status"], "NOT_RUN")
        # submit passes only the runnable visits to the route
        with patch("unifiedneuroprep.local.run_stage") as run_stage:
            submit(project, [stage])
        visits = [(row.participant_id, row.session_id) for row in run_stage.call_args.args[2]]
        self.assertNotIn(("sub-01", "ses-2"), visits)
        self.assertIn(("sub-01", "ses-1"), visits)
        # a fixed input leaves the table at the next plan: only the latest pre-flight counts
        nifti(self.root / "bids/sub-01/ses-2/func/sub-01_ses-2_task-rest_bold.nii.gz", volumes=200)
        stage = self.plan(project)[0]
        self.assertEqual(stage.left_out, ())
        self.assertEqual(self.table()[("sub-01", "ses-2")]["category"], "not_processed")

    def test_failed_record_reviewer_note_exclusion_and_accepted_code(self):
        project = load_project(self.config)
        self.plan(project)
        qc = self.root / "out/fmri/qc"
        qc.mkdir(parents=True, exist_ok=True)
        (qc / "sub-01_ses-1_fmri.json").write_text(json.dumps(
            {"status": "failed", "exit_code": 1, "log": "logs/sub-01_ses-1_fmri.log"}))
        (qc / "sub-02_ses-1_fmri.json").write_text(json.dumps({"status": "complete"}))
        write_left_out(project, "fmri")
        table = self.table()
        self.assertEqual(table[("sub-01", "ses-1")]["status"], "FAIL")
        self.assertIn("exit code 1", table[("sub-01", "ses-1")]["reason"])
        self.assertNotIn(("sub-02", "ses-1"), table)
        (qc / "sub-02_ses-1_fmri_fc.json").write_text(json.dumps({"status": "failed", "fc_qc_error": "x"}))
        write_left_out(project, "fmri")
        self.assertIn("fmri_fc", self.table()[("sub-02", "ses-1")]["reason"])
        record_human_review(project, "fmri", "sub-03_ses-1", "rerun", "T1w is in another visit folder", [])
        record_human_review(project, "fmri", "sub-01_ses-1", "exclude", "motion far beyond the protocol", [])
        stage = self.plan(project)[0]
        table = self.table()
        self.assertEqual(table[("sub-03", "ses-1")]["reason"], "T1w is in another visit folder")
        self.assertIn("no T1w", table[("sub-03", "ses-1")]["automatic_reason"])
        self.assertEqual((table[("sub-01", "ses-1")]["category"], table[("sub-01", "ses-1")]["reason"]),
                         ("excluded", "motion far beyond the protocol"))
        self.assertIn(("sub-01", "ses-1", "excluded", "motion far beyond the protocol"), stage.left_out)
        self.config.write_text(self.config.read_text() + '[execution]\naccept_preflight = ["run_too_short"]\n')
        stage = self.plan(load_project(self.config))[0]
        self.assertNotIn("sub-01", {item[0] for item in stage.left_out if item[2] == "preflight_error"})

    def test_dataset_level_error_blocks_the_route(self):
        (self.root / "bids/dataset_description.json").unlink()
        stage = self.plan(load_project(self.config))[0]
        self.assertEqual(stage.status, "blocked")
        self.assertIn("no_dataset_description", stage.reason)


class DwiGroupingTest(unittest.TestCase):
    def test_left_out_dwi_visit_leaves_out_the_subject(self):
        from unifiedneuroprep.inventory import Session
        from unifiedneuroprep.leftout import plan_left_out
        from unifiedneuroprep.preflight import Finding
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            config.write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["dwi"]\n')
            project = load_project(config)
            rows = [Session("sub-01", "ses-1", True, False, True, False, False),
                    Session("sub-01", "ses-2", True, False, True, False, False),
                    Session("sub-02", "ses-1", True, False, True, False, False)]
            findings = [Finding("ERROR", "no_b0", "x", "", "sub-01", "ses-2")]
            left = plan_left_out(project, "dwi", rows, findings)
            self.assertEqual(sorted(left), [("sub-01", "ses-1"), ("sub-01", "ses-2")])
            self.assertIn("QSIPrep processes a subject's visits together", left[("sub-01", "ses-1")][1])
            self.assertEqual(sorted(plan_left_out(project, "fmri", rows, findings)), [("sub-01", "ses-2")])

    def test_dwi_visit_with_failed_reconstruction_is_not_complete(self):
        # QSIPrep runs per subject (sessionwise anatomy) but QSIRecon per visit: one visit's failed
        # reconstruction makes only that visit not_processed.
        from unifiedneuroprep.inventory import Session
        from unifiedneuroprep.leftout import left_out_rows
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            (root / "atlases").mkdir()
            config = root / "project.toml"
            config.write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["dwi"]\n'
                              '[dwi]\nrecon_spec = "dsi_studio_gqi"\n')
            project = load_project(config)
            rows = [Session("sub-01", "ses-1", True, False, True, False, False),
                    Session("sub-01", "ses-2", True, False, True, False, False)]
            qc = project.output / "dwi/qc"
            qc.mkdir(parents=True)
            (qc / "sub-01_dwi.json").write_text(json.dumps({"status": "complete"}))
            (qc / "sub-01_ses-1_dsi_studio_gqi_qsirecon.json").write_text(json.dumps({"status": "complete"}))
            (qc / "sub-01_ses-1_dwi_recon_plan.json").write_text(json.dumps({"jobs": []}))
            (qc / "sub-01_ses-2_dsi_studio_gqi_qsirecon.json").write_text(json.dumps(
                {"status": "failed", "missing_products": ["GQI FIB"]}))
            with patch("unifiedneuroprep.leftout.has_route_data", return_value=True):
                table = {row["session_id"]: row for row in left_out_rows(project, "dwi", rows)}
                self.assertEqual(sorted(table), ["ses-2"])
                self.assertEqual(table["ses-2"]["status"], "FAIL")
                self.assertIn("qsirecon", table["ses-2"]["reason"])
                (qc / "sub-01_ses-2_dsi_studio_gqi_qsirecon.json").unlink()
                table = {row["session_id"]: row for row in left_out_rows(project, "dwi", rows)}
                self.assertEqual(table["ses-2"]["status"], "NOT_RUN")


class PackageContentsTest(unittest.TestCase):
    def test_package_has_left_out_tables_and_phenotype_behind_a_view(self):
        import tarfile
        from unifiedneuroprep.package import package_project
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = root / "raw"
            (raw / "phenotype").mkdir(parents=True)
            (raw / "participants.tsv").write_text("participant_id\tage\nsub-01\t70\n")
            (raw / "participants.json").write_text("{}")
            (raw / "phenotype/moca.tsv").write_text("participant_id\tmoca\nsub-01\t28\n")
            (raw / "sub-01").mkdir()
            (raw / "sub-01/sub-01_sessions.tsv").write_text("session_id\tage\nses-1\t70\n")
            view = root / "view"
            nifti(view / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz", volumes=1)
            (view / "participants.tsv").symlink_to(raw / "participants.tsv")
            (view / "dataset_description.json").write_text("{}")
            table = root / "clinical.csv"
            table.write_text("participant_id,diagnosis\nsub-01,control\n")
            config = root / "project.toml"
            config.write_text('[project]\nname = "Toy"\nbids = "view"\noutput = "out"\nmodalities = ["smri"]\n'
                              '[phenotype]\nfile = "clinical.csv"\n')
            project = load_project(config)
            with patch("unifiedneuroprep.local.requirements", return_value=(["[images].fmriprep"], "")):
                make_plan(project, discover(project.bids), REPO)
            (root / "out/smri/qc").mkdir(parents=True)
            archive, = package_project(project)
            with tarfile.open(archive) as bundle:
                names = set(bundle.getnames())
                self.assertEqual(bundle.extractfile("metadata/phenotype/participants.tsv").read().decode(),
                                 "participant_id\tage\nsub-01\t70\n")
            for name in ("smri/left_out.tsv", "smri/preflight.tsv", "metadata/phenotype/participants.json",
                         "metadata/phenotype/phenotype/moca.tsv", "metadata/phenotype/sessions/sub-01_sessions.tsv",
                         "metadata/phenotype/clinical.csv"):
                self.assertIn(name, names)
            manifest = json.loads((root / "out/packages/smri/manifest.json").read_text())
            self.assertIn("metadata/phenotype/clinical.csv", manifest["phenotype_files"])
            summary = json.loads((root / "out/qc_summary.json").read_text())
            self.assertEqual(summary["routes"][0]["left_out"]["by_category"], {"not_processed": 1})


if __name__ == "__main__":
    unittest.main()
