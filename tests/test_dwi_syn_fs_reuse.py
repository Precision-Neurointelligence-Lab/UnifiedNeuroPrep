"""Lab-pipeline DWI ports: field-map-less SyN (--force-syn), raw diffusion-weighting QC, FreeSurfer reuse check."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import dwi_recon
from unifiedneuroprep.inventory import Session
from unifiedneuroprep.leftout import plan_left_out
from unifiedneuroprep.local import _subject_fingerprint
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import preflight_findings

try:
    import nibabel as nib
    import numpy as np
except ImportError:
    nib = None
    np = None

ROOT = Path(__file__).resolve().parents[1]
SINGLE = [0] * 2 + [1000] * 30


def row(session: str = "ses-1", subject: str = "sub-01") -> Session:
    return Session(subject, session, True, False, True, False, False)


def write_project(root: Path, dwi: str = "", modalities: str = '["smri", "dwi"]') -> Path:
    (root / "bids").mkdir(exist_ok=True)
    config = root / "project.toml"
    config.write_text(f'''[project]
name = "Example"
bids = "bids"
output = "out"
modalities = {modalities}
[images]
qsiprep = "prep:test"
qsirecon = "recon:test"
[dwi]
{dwi}
''')
    return config


def write_dwi(bids: Path, item: Session, direction: str = "j", run: str = "") -> Path:
    folder = bids / item.participant_id / item.session_id / "dwi"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{item.participant_id}_{item.session_id}{run}_dwi"
    (folder / f"{stem}.nii.gz").write_bytes(b"d")
    (folder / f"{stem}.bval").write_text(" ".join(map(str, SINGLE)))
    (folder / f"{stem}.json").write_text(json.dumps({"PhaseEncodingDirection": direction}))
    return folder / f"{stem}.nii.gz"


def load_script(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SynListTests(unittest.TestCase):
    def test_key_accepts_labels_or_a_file_and_rejects_other_values(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            self.assertEqual(load_project(write_project(root)).dwi_syn_sdc_sessions, ())
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-02", "sub-01_ses-1"]'))
            self.assertEqual(project.dwi_syn_sdc_sessions, ("sub-01_ses-1", "sub-02"))
            (root / "syn.tsv").write_text("# reverse-PE images not reversed\nsub-01\tses-1\tbad reverse PE\n"
                                          "sub-03_ses-2\n\n")
            project = load_project(write_project(root, 'syn_sdc_sessions = "syn.tsv"'))
            self.assertEqual(project.dwi_syn_sdc_sessions, ("sub-01_ses-1", "sub-03_ses-2"))
            (root / "syn.tsv").write_text("participant_id\tsession_id\treason\n01\t1\tx\nsub-04\tses-2\ty\n")
            project = load_project(write_project(root, 'syn_sdc_sessions = "syn.tsv"'))
            self.assertEqual(project.dwi_syn_sdc_sessions, ("sub-01_ses-1", "sub-04_ses-2"))
            for bad in ('syn_sdc_sessions = ["01_ses-1"]', 'syn_sdc_sessions = "missing.tsv"',
                        "syn_sdc_sessions = true"):
                with self.assertRaisesRegex(ValueError, "syn_sdc_sessions"):
                    load_project(write_project(root, bad))
            with self.assertRaisesRegex(ValueError, "fs_reuse_check"):
                load_project(write_project(root, 'fs_reuse_check = "yes"'))

    def test_force_syn_only_for_listed_sessions_never_use_syn_sdc(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first, second = row("ses-1"), row("ses-2")
            project = load_project(write_project(root))
            for item in (first, second):
                write_dwi(project.bids, item)
            self.assertNotIn("--force-syn", dwi_recon.qsiprep_extra_args(project, [first, second]))
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01"]'))
            args = dwi_recon.qsiprep_extra_args(project, [first, second])
            self.assertEqual(args[-1], "--force-syn")
            self.assertNotIn("--use-syn-sdc", args)  # QSIPrep 1.1.1 parses it but never reads it
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01_ses-1", "sub-01_ses-2"]'))
            self.assertIn("--force-syn", dwi_recon.qsiprep_extra_args(project, [first, second]))
            # One QSIPrep call per subject: a partly listed subject is refused.
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01_ses-1"]'))
            with self.assertRaisesRegex(ValueError, "only some DWI sessions of sub-01 .*sub-01_ses-2"):
                dwi_recon.qsiprep_extra_args(project, [first, second])
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [first])[-1], "--force-syn")

    def test_listed_session_with_a_field_map_source_is_refused(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01_ses-1"]'))
            item = row()
            image = write_dwi(project.bids, item)
            self.assertEqual(dwi_recon.dwi_sdc_sources(project.bids, item), [])
            fmap = project.bids / "sub-01/ses-1/fmap"
            fmap.mkdir()
            (fmap / "sub-01_ses-1_dir-PA_epi.nii.gz").write_bytes(b"f")
            sidecar = fmap / "sub-01_ses-1_dir-PA_epi.json"
            sidecar.write_text(json.dumps({"IntendedFor": "bids::sub-01/ses-1/dwi/" + image.name}))
            self.assertEqual(dwi_recon.dwi_sdc_sources(project.bids, item),
                             ["field map sub-01/ses-1/fmap/sub-01_ses-1_dir-PA_epi.json"])
            with self.assertRaisesRegex(ValueError, "field-map source.*--force-syn would replace it"):
                dwi_recon.qsiprep_extra_args(project, [item])
            sidecar.write_text(json.dumps({"B0FieldIdentifier": "pepolar"}))
            self.assertEqual(dwi_recon.dwi_sdc_sources(project.bids, item), [])
            image.with_name(image.name.replace(".nii.gz", ".json")).write_text(
                json.dumps({"PhaseEncodingDirection": "j", "B0FieldSource": "pepolar"}))
            # QSIPrep 1.1.1 never uses a B0FieldIdentifier / B0FieldSource link: not a source, no conflict
            self.assertEqual(dwi_recon.dwi_sdc_sources(project.bids, item), [])
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [item])[-1], "--force-syn")
            sidecar.unlink()
            write_dwi(project.bids, item, "j-", "_run-2")  # reverse phase-encoded DWI: TOPUP source
            self.assertIn("reverse phase-encoded DWI sub-01_ses-1_run-2_dwi.nii.gz",
                          dwi_recon.dwi_sdc_sources(project.bids, item))

    def test_left_out_copies_are_no_sdc_source(self):
        # A DWI copy left out by the duplicate check is never read by QSIPrep: a field map that names only the copy,
        # or a copy with the opposite phase encoding, is no source of the kept run (SyN is not refused).
        from unifiedneuroprep import duplicates
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01_ses-1"]'))
            item = row()
            write_dwi(project.bids, item, "j", "_run-1")
            copy = write_dwi(project.bids, item, "j-", "_run-2")
            fmap = project.bids / "sub-01/ses-1/fmap"
            fmap.mkdir()
            (fmap / "sub-01_ses-1_dir-PA_epi.json").write_text(
                json.dumps({"IntendedFor": "bids::sub-01/ses-1/dwi/" + copy.name}))
            self.assertEqual(len(dwi_recon.project_sdc_sources(project, item)), 3)  # field map + both directions
            duplicates.write_table(duplicates.table_path(project, "dwi"), [
                {"action": "exclude", "level": "WARN", "code": "duplicate_run", "participant_id": "sub-01",
                 "session_id": "ses-1", "kind": "dwi", "file": str(copy), "kept_file": "", "visit_out": "",
                 "detail": "copy"}])
            self.assertEqual(dwi_recon.project_sdc_sources(project, item), [])
            self.assertEqual(len(dwi_recon.dwi_sdc_sources(project.bids, item)), 3)  # raw links unchanged
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [item])[-1], "--force-syn")

    def test_preflight_leaves_out_conflicting_or_partly_listed_subjects(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            rows = [row("ses-1"), row("ses-2"), row("ses-1", "sub-02"), row("ses-1", "sub-03")]
            project = load_project(write_project(
                root, 'syn_sdc_sessions = ["sub-01_ses-1", "sub-02", "sub-03_ses-1", "sub-09"]'))
            for item in rows:
                write_dwi(project.bids, item)
            write_dwi(project.bids, rows[3], "j-", "_run-2")
            codes = {(item.subject, item.session, item.code): item.level
                     for item in dwi_recon.syn_sdc_findings(project, rows)}
            self.assertEqual(codes[("sub-01", "ses-1", "syn_sdc_partial_subject")], "ERROR")
            self.assertEqual(codes[("sub-02", "ses-1", "syn_sdc")], "INFO")
            self.assertEqual(codes[("sub-03", "ses-1", "syn_sdc_with_fieldmap")], "ERROR")
            self.assertEqual(codes[("", "", "syn_sdc_unknown")], "WARN")
            findings = [item for item in preflight_findings(project, "dwi", rows) if item.code.startswith("syn_sdc")]
            left = plan_left_out(project, "dwi", rows, findings)
            self.assertEqual(sorted(left), [("sub-01", "ses-1"), ("sub-01", "ses-2"), ("sub-03", "ses-1")])

    def test_report_check_and_run_record_inputs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01"]'))
            item = row()
            derivatives = root / "derivatives"
            (derivatives / "sub-01/ses-1").mkdir(parents=True)
            subject_report = derivatives / "sub-01.html"
            problems = dwi_recon.syn_report_problems(project, derivatives, [item])
            self.assertIn("'not found'", problems[0])
            subject_report.write_text("x" * 100000 + "<li>Susceptibility distortion correction: <b>None</b></li>")
            self.assertIn("says 'None'", dwi_recon.syn_report_problems(project, derivatives, [item])[0])
            session_report = derivatives / "sub-01/ses-1/sub-01_ses-1.html"
            session_report.write_text("Susceptibility distortion correction: SyN</li>")
            self.assertEqual(dwi_recon.syn_report_problems(project, derivatives, [item]), [])
            self.assertEqual(dwi_recon.syn_report_problems(load_project(write_project(root)), derivatives,
                                                           [item]), [])
            # The SyN choice is an input of the QSIPrep record only when a session is listed.
            write_dwi(project.bids, item)
            listed = _subject_fingerprint(project, "sub-01", "dwi", ("ses-1",), "prep:test")
            self.assertEqual(listed[-1], ["syn_sdc_sessions", ["ses-1"]])
            plain = _subject_fingerprint(load_project(write_project(root)), "sub-01", "dwi", ("ses-1",), "prep:test")
            self.assertEqual(plain, listed[:-1])

    def test_dwi_stage_adds_force_syn_and_fails_when_the_report_says_none(self):
        from unifiedneuroprep import local
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, 'syn_sdc_sessions = ["sub-01"]', '["dwi"]'))
            item = row()
            write_dwi(project.bids, item)
            (project.bids / "sub-01/ses-1/anat").mkdir(parents=True)
            (project.bids / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz").write_bytes(b"t1")
            output = project.output / "dwi"
            calls, report = [], ["None"]

            def fake_run(command, log, record, detail, *rest):
                calls.append(command)
                derivatives = output / "derivatives"
                if detail["modality"] == "dwi":
                    folder = derivatives / "sub-01/ses-1/dwi"
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / "sub-01_ses-1_space-ACPC_desc-preproc_dwi.nii.gz").write_bytes(b"d")
                    (derivatives / "sub-01.html").write_text(
                        f"Susceptibility distortion correction: {report[0]}\n")
                else:
                    out = Path(command[command.index("--out") + 1])
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "sub-01_auto_qc.json").write_text("{}")
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            with patch.object(local, "requirements", return_value=([], "")), \
                 patch.object(local, "runtime", return_value="docker"), \
                 patch.object(local, "resources", return_value=(4, 8192)), \
                 patch.object(local, "_run", side_effect=fake_run), \
                 patch.object(local, "organize_route"):
                with self.assertRaisesRegex(ValueError, "SyN distortion correction was requested"):
                    local.run_stage(project, "dwi", [item], output)
                self.assertIn("--force-syn", calls[0])
                record = json.loads((output / "qc/sub-01_dwi.json").read_text())
                self.assertEqual(record["status"], "failed")
                report[0] = "SyN"
                local.run_stage(project, "dwi", [item], output)
            qc = calls[-1]
            self.assertEqual(qc[qc.index("--syn-sdc") + 1], "sub-01_ses-1")


@unittest.skipIf(nib is None, "nibabel is supplied by the imaging tool environment")
class RawDiffusionAndSynQCTests(unittest.TestCase):
    def write(self, path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        nib.save(nib.Nifti1Image(np.asarray(data, dtype=np.float32), np.eye(4)), str(path))

    def run_qc(self, root: Path, weighted_factor: float, report: str, syn: str = "") -> dict:
        bids = root / "bids"
        brain = np.zeros((8, 8, 8))
        brain[2:6, 2:6, 2:6] = np.random.default_rng(0).uniform(500, 1500, (4, 4, 4))
        bvals = [0, 0] + [1000] * 6
        volumes = np.stack([brain if b == 0 else brain * weighted_factor for b in bvals], axis=-1)
        self.write(bids / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz", brain)
        self.write(bids / "sub-01/ses-1/dwi/sub-01_ses-1_dwi.nii.gz", volumes)
        (bids / "sub-01/ses-1/dwi/sub-01_ses-1_dwi.bval").write_text(" ".join(map(str, bvals)))
        derivatives = root / "derivatives"
        folder = derivatives / "sub-01/ses-1/dwi"
        stem = "sub-01_ses-1_space-ACPC"
        self.write(folder / f"{stem}_dwiref.nii.gz", brain)
        self.write(folder / f"{stem}_desc-brain_mask.nii.gz", brain > 0)
        (folder / f"{stem}_desc-image_qc.tsv").write_text("mean_fd\tmax_fd\n0.2\t0.4\n")
        (derivatives / "sub-01.html").write_text('<div id="errors">No errors to report</div> Input T1w images: 1 '
                                                 f"Susceptibility distortion correction: {report}")
        out = root / "qc"
        subprocess.run([sys.executable, str(ROOT / "pipelines/dwi/generic/auto_qc.py"), "--derivatives",
                        str(derivatives), "--subject", "sub-01", "--bids", str(bids), "--out", str(out),
                        *(["--syn-sdc", syn] if syn else [])], check=True, capture_output=True)
        return json.loads((out / "sub-01_auto_qc.json").read_text())["sessions"][0]

    def test_raw_dw_b0_ratio_fails_a_scan_without_diffusion_weighting(self):
        with tempfile.TemporaryDirectory() as temporary:
            normal = self.run_qc(Path(temporary) / "a", 0.5, "None")
            self.assertAlmostEqual(normal["metrics"]["raw_dw_b0_ratio"], 0.5)
            self.assertEqual(normal["severity"], "PASS")
            flat = self.run_qc(Path(temporary) / "b", 0.99, "None")
            self.assertAlmostEqual(flat["metrics"]["raw_dw_b0_ratio"], 0.99)
            self.assertEqual(flat["severity"], "FAIL")
            self.assertIn("without diffusion weighting", flat["review_flags"][0])

    def test_syn_sessions_expect_a_reported_correction(self):
        with tempfile.TemporaryDirectory() as temporary:
            missing = self.run_qc(Path(temporary) / "a", 0.5, "None", "sub-01_ses-1")
            self.assertEqual(missing["severity"], "FAIL")
            self.assertIn("SyN distortion correction was requested", missing["review_flags"][0])
            done = self.run_qc(Path(temporary) / "b", 0.5, "SyN", "sub-01")
            self.assertEqual(done["severity"], "CHECK")
            self.assertEqual(done["sdc_expected"], "SyN (field-map-less, listed)")
            self.assertEqual(len(done["review_flags"]), 1)
            self.assertIn("field-map-less SyN", done["review_flags"][0])
            unlisted = self.run_qc(Path(temporary) / "c", 0.5, "SyN")
            self.assertIn("QSIPrep reported SDC without a matched raw-data source", unlisted["review_flags"])


@unittest.skipIf(nib is None, "nibabel is supplied by the imaging tool environment")
class FreeSurferReuseTests(unittest.TestCase):
    def setUp(self):
        self.module = load_script(ROOT / "pipelines/common/fs_reuse_check.py", "fs_reuse_check")
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        rng = np.random.default_rng(0)
        self.data = rng.random((20, 22, 24)).astype(np.float32) * 100 + 1
        self.affine = np.diag([1.0, 1.0, 1.0, 1.0])
        self.t1 = self.root / "sub-01_ses-1_T1w.nii.gz"
        nib.save(nib.Nifti1Image(self.data, self.affine), str(self.t1))
        self.fs = self.root / "fs/sub-01_ses-1"
        self.write_fs(self.data, self.affine, 1375.2, 1.03)

    def tearDown(self):
        self.temporary.cleanup()

    def write_fs(self, data, affine, etiv_ml: float | None, scale: float) -> None:
        (self.fs / "mri/transforms").mkdir(parents=True, exist_ok=True)
        (self.fs / "stats").mkdir(exist_ok=True)
        nib.save(nib.MGHImage(np.asarray(data, dtype=np.float32), affine), str(self.fs / "mri/rawavg.mgz"))
        (self.fs / "stats/aseg.stats").write_text(
            "# Measure EstimatedTotalIntraCranialVol, eTIV, Estimated Total Intracranial Volume, "
            f"{etiv_ml * 1000:.6f}, mm^3\n" if etiv_ml is not None else "# no eTIV\n")
        (self.fs / "mri/transforms/talairach.xfm").write_text(
            "MNI Transform File\n\nTransform_Type = Linear;\nLinear_Transform =\n"
            f"{scale} 0 0 1\n0 {scale} 0 2\n0 0 {scale} 3;\n")

    def test_same_t1w_and_plausible_head_is_usable(self):
        record = self.module.check(self.fs, [self.t1])
        self.assertEqual(record["status"], "usable", record)
        self.assertEqual(record["numbers"]["corr"], 1.0)
        self.assertEqual(record["numbers"]["etiv_ml"], 1375.2)
        self.assertEqual(record["numbers"]["talairach_scale"], 1.03)

    def test_other_image_cropped_shifted_or_failed_talairach_is_refused(self):
        cases = []
        self.write_fs(self.data[:, :, 4:], self.affine, 1375, 1.03)          # neck-cropped copy
        cases.append(("different image grid", self.module.check(self.fs, [self.t1])))
        shifted = self.affine.copy()
        shifted[:3, 3] = 5
        self.write_fs(self.data, shifted, 1375, 1.03)
        cases.append(("image position differs", self.module.check(self.fs, [self.t1])))
        self.write_fs(np.random.default_rng(1).random(self.data.shape) * 100 + 1, self.affine, 1375, 1.03)
        cases.append(("voxelwise correlation", self.module.check(self.fs, [self.t1])))
        self.write_fs(self.data, self.affine, 434, 1.03)                     # failed Talairach registration
        cases.append(("eTIV 434 mL outside 700-2200", self.module.check(self.fs, [self.t1])))
        self.write_fs(self.data, self.affine, 1375, 1.65)
        cases.append(("Talairach scale 1.650 outside", self.module.check(self.fs, [self.t1])))
        self.write_fs(self.data, self.affine, None, 1.03)
        cases.append(("eTIV missing", self.module.check(self.fs, [self.t1])))
        (self.fs / "mri/rawavg.mgz").unlink()
        cases.append(("FreeSurfer input is unknown", self.module.check(self.fs, [self.t1])))
        for reason, record in cases:
            self.assertEqual(record["status"], "not_usable", reason)
            self.assertIn(reason, record["reason"])

    def test_one_of_several_t1w_may_match(self):
        other = self.root / "sub-01_ses-1_run-2_T1w.nii.gz"
        nib.save(nib.Nifti1Image(self.data[:, :, 4:], self.affine), str(other))
        self.assertEqual(self.module.check(self.fs, [other, self.t1])["status"], "usable")
        self.assertEqual(self.module.check(self.fs, [other])["status"], "not_usable")

    def test_check_5tt_stops_before_tracking_on_an_unusable_freesurfer(self):
        self.write_fs(self.data, self.affine, 434, 1.03)
        out = self.root / "check.json"
        result = subprocess.run([sys.executable, str(ROOT / "pipelines/dwi/generic/check_5tt.py"), "--subject-dir",
                                 str(self.fs), "--fix-root", str(self.root / "fix"), "--out", str(out),
                                 "--t1w", str(self.t1)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        record = json.loads(out.read_text())
        self.assertEqual(record["status"], "failed")
        self.assertIn("not usable for this session: eTIV 434 mL", record["error"])
        self.assertEqual(record["fs_reuse"]["numbers"]["etiv_ml"], 434.0)


class ExternalFreeSurferWiringTests(unittest.TestCase):
    def test_external_root_gets_the_reuse_check_and_its_reason(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            subject = root / "fs/sub-01_ses-1"
            (subject / "mri").mkdir(parents=True)
            for name in ("aparc+aseg.mgz", "aseg.mgz", "rawavg.mgz"):
                (subject / "mri" / name).write_bytes(b"x")
            project = load_project(write_project(root, 'recon_spec = "auto"\nfs_subjects_dir = "fs"', '["dwi"]'))
            output = project.output / "dwi"
            item = row()
            with self.assertRaisesRegex(ValueError, "no T1w of sub-01_ses-1"):
                dwi_recon.act_freesurfer(project, item, output, "recon:test", "docker", 4, None)
            t1 = project.bids / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz"
            t1.parent.mkdir(parents=True)
            t1.write_bytes(b"t1")
            commands = []

            def refuse(command, log, record, detail, *rest):
                commands.append(command)
                out = Path(command[command.index("--out") + 1])
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps({
                    "status": "failed", "error": "FreeSurfer x is not usable for this session: eTIV 434 mL",
                    "fs_reuse": {"status": "not_usable", "numbers": {"etiv_ml": 434.0}}}))
                raise RuntimeError("dwi_act_5tt failed")
            with patch.object(dwi_recon, "_run", side_effect=refuse):
                with self.assertRaisesRegex(ValueError, "not usable for this session: eTIV 434 mL"):
                    dwi_recon.act_freesurfer(project, item, output, "recon:test", "docker", 4, None)
            command = " ".join(commands[0])
            self.assertIn(f"--t1w {t1}", command)
            self.assertIn(f"src={dwi_recon.FS_REUSE_SCRIPT},dst={dwi_recon.FS_REUSE_SCRIPT},readonly", command)
            off = load_project(write_project(root, 'recon_spec = "auto"\nfs_subjects_dir = "fs"\n'
                                                   'fs_reuse_check = false', '["dwi"]'))
            commands.clear()

            def accept(command, log, record, detail, *rest):
                commands.append(command)
                Path(command[command.index("--out") + 1]).write_text(json.dumps({
                    "status": "complete", "fs_subjects_dir": str(root / "fs")}))
                record.write_text(json.dumps({**detail, "status": "complete"}))
            with patch.object(dwi_recon, "_run", side_effect=accept):
                folder, _ = dwi_recon.act_freesurfer(off, item, output, "recon:test", "docker", 4, None)
            self.assertEqual(folder, root / "fs")
            self.assertNotIn("--t1w", commands[0])


if __name__ == "__main__":
    unittest.main()
