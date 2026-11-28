"""DWI reconstruction choices that follow the lab pipeline: shells, specs, FreeSurfer ACT and completion."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import dwi_recon
from unifiedneuroprep.dwi_atlas import session_atlases
from unifiedneuroprep.inventory import Session
from unifiedneuroprep.local import _qsirecon_args
from unifiedneuroprep.preflight import dwi_findings, fieldmap_findings
from unifiedneuroprep.project import load_project

ROOT = Path(__file__).resolve().parents[1]
SINGLE = [0] * 2 + [1000] * 30
MULTI = [0] * 2 + [1000] * 30 + [2000] * 30
UNSHELLED = [0] + [50 + 55 * index for index in range(1, 25)]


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


def write_bval(bids: Path, item: Session, values: list[float]) -> None:
    folder = bids / item.participant_id / item.session_id / "dwi"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{item.participant_id}_{item.session_id}_dwi.bval").write_text(" ".join(map(str, values)))


class ShellSchemeTests(unittest.TestCase):
    def test_shell_classes_follow_rounding_and_unshelled_rule(self):
        self.assertEqual(dwi_recon.shell_class(SINGLE), "single")
        self.assertEqual(dwi_recon.shell_class([0] + [990] * 10 + [1040] * 10), "single")
        self.assertEqual(dwi_recon.shell_class(MULTI), "multi")
        self.assertEqual(dwi_recon.shell_class(UNSHELLED), "unshelled")
        self.assertEqual(dwi_recon.shell_class([0, 0, 0]), "none")
        self.assertEqual(dwi_recon.b_scheme([0, 0]), "shelled")

    def test_qsiprep_gets_sessionwise_anatomy_and_unshelled_motion_model(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root))
            first, second = row("ses-1"), row("ses-2")
            write_bval(project.bids, first, SINGLE)
            write_bval(project.bids, second, SINGLE)
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [first]), [])
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [first, second]),
                             ["--subject-anatomical-reference", "sessionwise"])
            write_bval(project.bids, second, UNSHELLED)
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [second]), ["--hmc-model", "tensor"])
            project = load_project(write_project(root, 'unshelled_hmc_model = "eddy"'))
            self.assertEqual(dwi_recon.qsiprep_extra_args(project, [second]), [])


class SpecTests(unittest.TestCase):
    def test_auto_picks_specs_per_scan(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, 'recon_spec = "auto"'))
            derivatives = root / "out/dwi/derivatives"
            item = row()
            for values, expected in ((SINGLE, ["dsi_studio_gqi", "mrtrix_singleshell_ss3t_ACT-hsvs"]),
                                     (MULTI, ["dsi_studio_gqi", "mrtrix_multishell_msmt_ACT-hsvs"]),
                                     (UNSHELLED, ["dsi_studio_gqi"])):
                write_bval(project.bids, item, values)
                jobs, plan = dwi_recon.recon_jobs(project, item, derivatives)
                self.assertEqual([dwi_recon.spec_label(spec) for _, spec in jobs], expected)
            self.assertEqual(plan["skipped"][0]["kind"], "mrtrix")
            # The preprocessed b-values win over the raw ones once QSIPrep has run.
            folder = derivatives / "sub-01/ses-1/dwi"
            folder.mkdir(parents=True)
            (folder / "sub-01_ses-1_space-ACPC_desc-preproc_dwi.bval").write_text(" ".join(map(str, MULTI)))
            jobs, plan = dwi_recon.recon_jobs(project, item, derivatives)
            self.assertEqual(plan["shell_scheme"], "multi")

    def test_connectomes_select_reconstructions_and_builtins_map_to_shipped_specs(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "atlases").mkdir()
            project = load_project(write_project(root, 'atlas_dir = "atlases"\nconnectomes = ["dsi_studio"]'))
            self.assertEqual(project.recon_spec, "auto")
            write_bval(project.bids, row(), SINGLE)
            jobs, _ = dwi_recon.recon_jobs(project, row(), root / "d")
            self.assertEqual([kind for kind, _ in jobs], ["dsi_studio"])
            self.assertFalse(dwi_recon.uses_freesurfer(project))
            path = Path(dwi_recon.resolve_spec("mrtrix_singleshell_ss3t_ACT-fast"))
            self.assertTrue(path.is_file())
            self.assertNotIn("action: connectivity", path.read_text())
            # GQI stays QSIRecon's built-in spec (lab pipeline); it runs with --atlases.
            self.assertEqual(dwi_recon.resolve_spec("dsi_studio_gqi"), "dsi_studio_gqi")
            self.assertTrue(dwi_recon.needs_freesurfer(dwi_recon.resolve_spec("mrtrix_singleshell_ss3t_ACT-fast")))
            self.assertEqual(dwi_recon.spec_kind(dwi_recon.resolve_spec("dsi_studio_gqi")), "dsi_studio")
            self.assertEqual(dwi_recon.resolve_spec("other_builtin"), "other_builtin")

    def test_project_defaults_and_freesurfer_requirements(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, 'recon_spec = "auto"'))
            self.assertEqual(project.dwi_output_resolution, 1.2)
            self.assertEqual(project.dwi_fs_subjects_dir,
                             (root / "out/smri/derivatives/sourcedata/freesurfer").resolve())
            self.assertEqual(dwi_recon.recon_requirements(project), [])
            project = load_project(write_project(root, 'recon_spec = "auto"', '["dwi", "smri"]'))
            self.assertIn("smri before dwi", " ".join(dwi_recon.recon_requirements(project)))
            project = load_project(write_project(root, 'recon_spec = "auto"', '["dwi"]'))
            self.assertIsNone(project.dwi_fs_subjects_dir)
            self.assertIn("fs_subjects_dir", " ".join(dwi_recon.recon_requirements(project)))
            project = load_project(write_project(root, 'recon_spec = "auto"\nfs_subjects_dir = "fs"', '["dwi"]'))
            self.assertIn("FreeSurfer subjects directory", " ".join(dwi_recon.recon_requirements(project)))
            (root / "spec.yaml").write_text("name: x\n")
            project = load_project(write_project(root, 'recon_spec = "spec.yaml"', '["dwi"]'))
            self.assertEqual(project.recon_spec, str((root / "spec.yaml").resolve()))
            with self.assertRaisesRegex(ValueError, "unshelled_hmc_model"):
                load_project(write_project(root, 'unshelled_hmc_model = "none"'))

    def test_qsirecon_args_carry_session_resolution_and_freesurfer(self):
        args = _qsirecon_args("spec.yaml", Path("/d"), Path("/r"), "sub-01", Path("/w"), 2, 8192, None,
                              session="ses-1", output_resolution=1.2, fs_subjects_dir=Path("/fs"),
                              skip_odf_reports=True, omp_threads=3, work_name="job")
        for flag, value in (("--session-id", "1"), ("--output-resolution", "1.2"), ("--fs-subjects-dir", "/fs"),
                            ("--nprocs", "2"), ("--omp-nthreads", "3"), ("-w", "/w/job"),
                            ("--input-type", "qsiprep")):
            self.assertEqual(args[args.index(flag) + 1], value)
        self.assertIn("--skip-odf-reports", args)
        self.assertNotIn("--mem", _qsirecon_args("s", Path("/d"), Path("/r"), "sub-01", Path("/w"), 1, None, None))


class ReconRunTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.project = load_project(write_project(self.root, 'recon_spec = "auto"'))
        self.output = self.root / "out/dwi"
        self.status = self.output / "qc/sub-01_dwi.json"
        self.status.parent.mkdir(parents=True)
        self.status.write_text("{}")

    def tearDown(self):
        self.temporary.cleanup()

    def run_job(self, kind, spec, fake_run, act=(None, None)):
        with patch.object(dwi_recon, "runtime", return_value="docker"), \
             patch.object(dwi_recon, "resources", return_value=(4, 8192)), \
             patch.object(dwi_recon, "act_freesurfer", return_value=act), \
             patch.object(dwi_recon, "_run", side_effect=fake_run):
            return dwi_recon.run_recon_job(self.project, row(), kind, spec, output=self.output,
                                           derivatives=self.output / "derivatives", work=self.output / "work",
                                           license_file=None, qsiprep_record=self.status,
                                           input_fingerprint=[["x", 1]], unshelled=False)

    def test_mrtrix_needs_act_tolerates_report_exit_and_keeps_streamlines(self):
        commands = []
        def fake_run(command, log, record, detail, *rest):
            commands.append(command)
            work = Path(command[command.index("-w") + 1])
            node = work / "qsirecon_1_2_wf/sub_01/recon/track_ifod2/tractography"
            node.mkdir(parents=True, exist_ok=True)
            (node / "tracked.tck").write_bytes(b"mrtrix tracks\ncount: 2\nEND\n")
            (node / "command.txt").write_text("tckgen -act 5tt.mif fod.mif tracked.tck -select 10000000\n")
            out = Path(command[command.index("--input-type") - 6]) / "derivatives/qsirecon-X/sub-01/ses-1/dwi"
            out.mkdir(parents=True, exist_ok=True)
            (out / "sub-01_ses-1_space-ACPC_model-sift2_streamlineweights.csv").write_text("1,2\n")
            detail["status"] = "failed"
            record.write_text(json.dumps(detail))
            raise RuntimeError("plot_peaks failed")
        products = self.run_job("mrtrix", str(dwi_recon.SS3T_SPEC), fake_run, (Path("/fs"), {"fixed": False}))
        command = commands[0]
        self.assertEqual(command[command.index("--session-id") + 1], "1")
        self.assertEqual(command[command.index("--output-resolution") + 1], "1.2")
        self.assertEqual(command[command.index("--fs-subjects-dir") + 1], "/fs")
        self.assertEqual(command[command.index("--nprocs") + 1], "3")
        self.assertNotIn("--skip-odf-reports", command)
        self.assertTrue(products["iFOD2 tractogram"].endswith("_model-ifod2_streamlines.tck.gz"))
        record = json.loads((self.output / "qc/sub-01_ses-1_mrtrix_singleshell_ss3t_ACT-hsvs_qsirecon.json").read_text())
        self.assertEqual(record["status"], "complete")
        self.assertIn("exit_code_ignored", record)
        recon = self.output / "reconstruction/mrtrix_singleshell_ss3t_ACT-hsvs"
        self.assertIn("tckgen -act", (recon / "commands_sub-01_ses-1.txt").read_text())
        # Unchanged inputs and complete outputs: no second run.
        self.run_job("mrtrix", str(dwi_recon.SS3T_SPEC), fake_run, (Path("/fs"), {"fixed": False}))
        self.assertEqual(len(commands), 1)

    def test_mrtrix_without_act_fails(self):
        def fake_run(command, log, record, detail, *rest):
            work = Path(command[command.index("-w") + 1])
            node = work / "wf/track_ifod2/tractography"
            node.mkdir(parents=True, exist_ok=True)
            (node / "tracked.tck").write_bytes(b"x")
            (node / "command.txt").write_text("tckgen fod.mif tracked.tck\n")
            out = Path(command[command.index("--input-type") - 6]) / "derivatives/q/sub-01/ses-1/dwi"
            out.mkdir(parents=True, exist_ok=True)
            (out / "sub-01_ses-1_model-sift2_streamlineweights.csv").write_text("1\n")
            detail["status"] = "complete"
            record.write_text(json.dumps(detail))
        with self.assertRaisesRegex(ValueError, "-act"):
            self.run_job("mrtrix", str(dwi_recon.SS3T_SPEC), fake_run, (Path("/fs"), {}))

    def test_dsi_studio_skips_odf_reports_and_moves_tractogram_next_to_fib(self):
        commands = []
        def fake_run(command, log, record, detail, *rest):
            commands.append(command)
            work = Path(command[command.index("-w") + 1]) / "wf/tractography/tracking"
            work.mkdir(parents=True, exist_ok=True)
            (work / "gqi.trk.gz").write_bytes(b"trk")
            out = Path(command[command.index("--input-type") - 6]) / "derivatives/qsirecon-DSIStudio/sub-01/ses-1/dwi"
            out.mkdir(parents=True, exist_ok=True)
            (out / "sub-01_ses-1_space-ACPC_model-gqi_dwimap.fib.gz").write_bytes(b"fib")
            detail["status"] = "complete"
            record.write_text(json.dumps(detail))
        mount = (("/patches/dsi_studio.py", "/opt/qsirecon/workflows/recon/dsi_studio.py"),)
        with patch.object(dwi_recon, "dsi_report_patch", return_value=mount):
            products = self.run_job("dsi_studio", dwi_recon.DSI_SPEC, fake_run)
        self.assertEqual(commands[0][commands[0].index("--recon-spec") + 1], "dsi_studio_gqi")
        atlases = commands[0][commands[0].index("--atlases") + 1:commands[0].index("--atlases") + 7]
        self.assertEqual(tuple(atlases), dwi_recon.QSIRECON_ATLASES)
        self.assertIn("src=/patches/dsi_studio.py,dst=/opt/qsirecon/workflows/recon/dsi_studio.py,readonly", " ".join(commands[0]))
        self.assertIn("--skip-odf-reports", commands[0])
        self.assertEqual(commands[0][commands[0].index("--nprocs") + 1], "2")
        self.assertNotIn("--fs-subjects-dir", commands[0])
        self.assertTrue(products["DSI Studio tractogram"].endswith("_model-gqi_streamlines.trk.gz"))
        self.assertTrue(Path(products["DSI Studio tractogram"]).is_file())

    def test_act_uses_session_freesurfer_and_reports_the_fixed_copy(self):
        fs = self.project.dwi_fs_subjects_dir
        subject = fs / "sub-01_ses-1"
        (subject / "mri").mkdir(parents=True)
        (subject / "scripts").mkdir()
        for name in ("aparc+aseg.mgz", "aseg.mgz"):
            (subject / "mri" / name).write_bytes(b"x")
        (subject / "scripts/recon-all.log").write_text("recon-all -s sub-01_ses-1 finished without error\n")
        commands = []
        def fake_run(command, log, record, detail, *rest):
            commands.append(command)
            out = Path(command[command.index("--out") + 1])
            fixed = Path(command[command.index("--fix-root") + 1])
            fixed.mkdir(parents=True)
            out.write_text(json.dumps({"status": "complete", "fixed": True, "fs_subjects_dir": str(fixed)}))
            detail["status"] = "complete"
            record.write_text(json.dumps(detail))
        with patch.object(dwi_recon, "_run", side_effect=fake_run):
            folder, result = dwi_recon.act_freesurfer(self.project, row(), self.output, "recon:test", "docker", 4, None)
            self.assertTrue(result["fixed"])
            self.assertEqual(folder, self.output / "freesurfer_act/sub-01_ses-1")
            self.assertIn(str(subject), commands[0])
            self.assertIn(f"src={fs},dst={fs},readonly", " ".join(commands[0]))  # sMRI FreeSurfer, read-only
            dwi_recon.act_freesurfer(self.project, row(), self.output, "recon:test", "docker", 4, None)
            self.assertEqual(len(commands), 1)
        (subject / "scripts/recon-all.log").write_text("recon-all exited with ERRORS\n")
        with self.assertRaisesRegex(ValueError, "did not finish"):
            dwi_recon.act_freesurfer(self.project, row(), self.output, "recon:test", "docker", 4, None)
        with self.assertRaisesRegex(ValueError, "needs FreeSurfer"):
            dwi_recon.act_freesurfer(self.project, row("ses-2", "sub-02"), self.output, "r", "docker", 4, None)

    def test_freesurfer_lookup_matches_per_visit_smri_names(self):
        # The sMRI route runs one fMRIPrep per visit (FreeSurfer sub-X_ses-Y); a per-subject sub-X folder there
        # is a leftover of an older layout and is not used for a session. Other folders follow QSIRecon's order.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "sub-01").mkdir()
            self.assertEqual(dwi_recon.fs_subject(root, row()), root / "sub-01")
            self.assertIsNone(dwi_recon.fs_subject(root, row(), visit_only=True))
            (root / "sub-01_ses-1").mkdir()
            self.assertEqual(dwi_recon.fs_subject(root, row(), visit_only=True), root / "sub-01_ses-1")
            self.assertEqual(dwi_recon.fs_subject(root, row(""), visit_only=True), root / "sub-01")

    def test_gradient_patch_only_when_classifier_matches(self):
        source = "def f():\n" + dwi_recon.GRADIENT_OLD
        result = subprocess.CompletedProcess([], 0, "/site/qsirecon/interfaces/gradients.py\n" + source, "")
        with patch.object(dwi_recon.subprocess, "run", return_value=result):
            mounts = dwi_recon.gradient_patch(self.project, "recon:test", "docker", self.output)
        self.assertEqual(mounts[0][1], "/site/qsirecon/interfaces/gradients.py")
        self.assertIn('return "non-shelled"', Path(mounts[0][0]).read_text())
        other = subprocess.CompletedProcess([], 0, "/site/qsirecon/interfaces/gradients.py\nchanged\n", "")
        with patch.object(dwi_recon.subprocess, "run", return_value=other):
            self.assertEqual(dwi_recon.gradient_patch(self.project, "recon:other", "docker", self.output), ())


class FiveTissueScriptTests(unittest.TestCase):
    def test_tiny_vessel_labels_are_zeroed_in_a_copy(self):
        try:
            import nibabel as nib
            import numpy as np
        except ImportError:
            self.skipTest("nibabel not installed")
        spec = importlib.util.spec_from_file_location("check_5tt", ROOT / "pipelines/dwi/generic/check_5tt.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        self.assertTrue(module.brain_sized([256, 256, 256, 5]))
        self.assertFalse(module.brain_sized([6, 8, 6, 5]))
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "fs/sub-01"
            (source / "mri").mkdir(parents=True)
            data = np.full((8, 8, 8), 2, dtype=np.int32)
            data[0, 0, :3] = 30
            data[1:, :, :] = 62  # large label is kept
            for name in ("aparc+aseg", "aseg"):
                nib.save(nib.MGHImage(data, np.eye(4)), source / f"mri/{name}.mgz")
            result = module.remove_tiny_vessels(source, Path(temporary) / "fix/sub-01")
            self.assertEqual(result["labels"], [30])
            fixed = np.asanyarray(nib.load(Path(temporary) / "fix/sub-01/mri/aseg.mgz").dataobj)
            self.assertEqual(int((fixed == 30).sum()), 0)
            self.assertEqual(int((np.asanyarray(nib.load(source / "mri/aseg.mgz").dataobj) == 30).sum()), 3)
            data[0, 0, :3] = 2
            nib.save(nib.MGHImage(data, np.eye(4)), source / "mri/aparc+aseg.mgz")
            with self.assertRaisesRegex(ValueError, "no tiny vessel label"):
                module.remove_tiny_vessels(source, Path(temporary) / "fix2/sub-01")


class PreflightAndAtlasTests(unittest.TestCase):
    def make_run(self, bids: Path, sidecar: bool = True) -> Path:
        from test_preflight import write_nifti
        folder = bids / "sub-01/ses-1/dwi"
        folder.mkdir(parents=True)
        image = folder / "sub-01_ses-1_dwi.nii.gz"
        write_nifti(image, 8)
        image.with_name("sub-01_ses-1_dwi.bval").write_text("0 " + "1000 " * 7)
        image.with_name("sub-01_ses-1_dwi.bvec").write_text("1 " * 8 + "\n" + "0 " * 8 + "\n" + "0 " * 8)
        if sidecar:
            image.with_name("sub-01_ses-1_dwi.json").write_text(json.dumps({
                "PhaseEncodingDirection": "j", "TotalReadoutTime": .05}))
        return image

    def test_run_sidecar_and_fieldmap_links(self):
        from test_preflight import write_nifti
        with tempfile.TemporaryDirectory() as temporary:
            bids = Path(temporary)
            image = self.make_run(bids, sidecar=False)
            (bids / "dwi.json").write_text(json.dumps({"PhaseEncodingDirection": "j"}))
            codes = {item.code: item.level for item in dwi_findings(image, bids)}
            self.assertEqual(codes.get("no_run_sidecar"), "ERROR")
            image.with_name("sub-01_ses-1_dwi.json").write_text("{}")
            self.assertNotIn("no_run_sidecar", {item.code for item in dwi_findings(image, bids)})
            visit = bids / "sub-01/ses-1"
            fmap = visit / "fmap"
            fmap.mkdir()
            write_nifti(fmap / "sub-01_ses-1_dir-PA_epi.nii.gz", 1)
            epi = fmap / "sub-01_ses-1_dir-PA_epi.json"
            epi.write_text(json.dumps({"IntendedFor": "ses-1/dwi/sub-01_ses-1_run-2_dwi.nii.gz"}))
            codes = {item.code: item.level for item in fieldmap_findings(visit, bids, [image], "dwi")}
            self.assertEqual(codes.get("intendedfor_missing_dwi"), "ERROR")
            self.assertEqual(codes.get("fmap_not_linked"), "ERROR")
            epi.write_text(json.dumps({"IntendedFor": ["bids::sub-01/ses-1/dwi/sub-01_ses-1_dwi.nii.gz",
                                                       "ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz"]}))
            findings = fieldmap_findings(visit, bids, [image], "dwi")
            self.assertEqual([item.level for item in findings if item.level == "ERROR"], [])
            self.assertIn("intendedfor_missing_target", {item.code for item in findings})
            # Field maps that name no DWI file (or nothing at all): no SDC for DWI by design, not an error.
            epi.write_text(json.dumps({"B0FieldIdentifier": "bold_fmap"}))
            codes = {item.code: item.level for item in fieldmap_findings(visit, bids, [image], "dwi")}
            self.assertEqual(codes.get("fmap_for_other_modality"), "INFO")
            self.assertNotIn("fmap_not_linked", codes)

    def test_sessionwise_transform_is_chosen_per_session(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            atlas_dir = root / "atlases"
            atlas_dir.mkdir()
            (atlas_dir / "atlas-Test_space-MNI152NLin2009cAsym_dseg.nii.gz").write_bytes(b"t")
            project = load_project(write_project(root, f'atlas_dir = "{atlas_dir}"\nconnectomes = ["dsi_studio"]'))
            output = root / "out/dwi"
            for session in ("ses-1", "ses-2"):
                base = output / "derivatives/sub-01" / session
                (base / "dwi").mkdir(parents=True)
                (base / "anat").mkdir(parents=True)
                for path in (base / f"dwi/sub-01_{session}_dwiref.nii.gz",
                             base / f"dwi/sub-01_{session}_desc-brain_mask.nii.gz",
                             base / f"anat/sub-01_{session}_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5"):
                    path.write_bytes(b"x")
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
                session_atlases(project, row("ses-2"), output)
            transform = calls[0][calls[0].index("--transform") + 1]
            self.assertIn("sub-01_ses-2_from-MNI152NLin2009cAsym", transform)


class MatrixTests(unittest.TestCase):
    def test_tck2connectome_keeps_the_diagonal(self):
        from unifiedneuroprep import dwi_matrix
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = load_project(write_project(root, "", '["dwi"]'))
            tck, atlas = root / "a.tck", root / "atlas.nii.gz"
            tck.write_bytes(b"t")
            atlas.write_bytes(b"a")
            commands = []
            def fake_run(command, log, record, detail):
                commands.append(command)
                next(Path(item) for item in command if item.endswith("_sc.csv")).write_text("1,2\n2,0\n")
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            with patch.object(dwi_matrix, "runtime", return_value="docker"), \
                 patch.object(dwi_matrix, "resources", return_value=(2, 4096)), \
                 patch.object(dwi_matrix, "_run", side_effect=fake_run), \
                 patch("unifiedneuroprep.organize.organize_route"):
                dwi_matrix.compute_matrix(project, tck, atlas, "sub-01_ses-1", "Test")
            self.assertIn("-symmetric", commands[0])
            self.assertNotIn("-zero_diagonal", commands[0])


class SessionwiseQcTests(unittest.TestCase):
    def test_auto_qc_reads_the_per_session_report_and_anatomy(self):
        try:
            import nibabel as nib
            import numpy as np
        except ImportError:
            self.skipTest("nibabel not installed")
        spec = importlib.util.spec_from_file_location("dwi_auto_qc", ROOT / "pipelines/dwi/generic/auto_qc.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            bids, subject = root / "bids", root / "derivatives/sub-01"
            for session in ("ses-1", "ses-2"):
                (bids / "sub-01" / session / "anat").mkdir(parents=True)
                nib.save(nib.Nifti1Image(np.ones((4, 4, 4)), np.eye(4)),
                         bids / "sub-01" / session / "anat" / f"sub-01_{session}_T1w.nii.gz")
                stem = f"sub-01_{session}_space-ACPC"
                folder = subject / session / "dwi"
                folder.mkdir(parents=True)
                for suffix in ("_dwiref.nii.gz", "_desc-brain_mask.nii.gz"):
                    nib.save(nib.Nifti1Image(np.ones((4, 4, 4)), np.eye(4)), folder / f"{stem}{suffix}")
                (folder / f"{stem}_desc-image_qc.tsv").write_text("mean_fd\tmax_fd\n0.1\t0.2\n")
                (subject / session / f"sub-01_{session}.html").write_text(
                    '<div id="errors">No errors to report</div> Input T1w images: 1')
            manifest = module.run_qc(subject, root / "qc")
            self.assertEqual([item["review_flags"] for item in manifest["sessions"]], [[], []])
            self.assertEqual(manifest["report_status"], "clear")

    def test_dsi_threshold_uses_the_native_maximum(self):
        try:
            import numpy as np
            from scipy.io import savemat
        except ImportError:
            self.skipTest("scipy not installed")
        spec = importlib.util.spec_from_file_location("run_dsi", ROOT / "pipelines/dwi/generic/run_dsi_studio.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "m.mat"
            matrix = np.array([[0, 1000, 0.5], [1000, 0, 2], [0.5, 2, 0]], dtype=float)
            savemat(path, {"connectivity": matrix, "name": np.frombuffer(b"v1\nv2\nv3\n", dtype=np.uint8)})
            output, metrics = module.remap_matrix(path, [1, 2, 3], {2})
            self.assertEqual(metrics["native_max"], 1000)
            self.assertTrue(np.isnan(output[1, 0]))


class RunStageWiringTests(unittest.TestCase):
    def test_dwi_stage_passes_pl_qsiprep_options_and_reconstructs_each_session(self):
        from unifiedneuroprep import local
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "fs/sub-01_ses-1").mkdir(parents=True)
            project = load_project(write_project(root, 'recon_spec = "auto"\nfs_subjects_dir = "fs"', '["dwi"]'))
            rows = [row("ses-1"), row("ses-2")]
            for item in rows:
                visit = project.bids / "sub-01" / item.session_id
                (visit / "anat").mkdir(parents=True)
                (visit / "anat" / f"sub-01_{item.session_id}_T1w.nii.gz").write_bytes(b"t1")
                write_bval(project.bids, item, SINGLE if item.session_id == "ses-1" else UNSHELLED)
            output = project.output / "dwi"
            calls = []
            def fake_run(command, log, record, detail, *rest):
                calls.append((detail["modality"], command))
                derivatives = output / "derivatives"
                if detail["modality"] == "dwi":
                    for item in rows:
                        folder = derivatives / "sub-01" / item.session_id / "dwi"
                        folder.mkdir(parents=True, exist_ok=True)
                        (folder / f"sub-01_{item.session_id}_space-ACPC_desc-preproc_dwi.nii.gz").write_bytes(b"d")
                        (derivatives / "sub-01" / item.session_id / f"sub-01_{item.session_id}.html").write_text("r")
                else:
                    out = Path(command[command.index("--out") + 1])
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "sub-01_auto_qc.json").write_text("{}")
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            jobs = []
            with patch.object(local, "requirements", return_value=([], "")), \
                 patch.object(local, "runtime", return_value="docker"), \
                 patch.object(local, "resources", return_value=(4, 8192)), \
                 patch.object(local, "_run", side_effect=fake_run), \
                 patch.object(local, "organize_route"), \
                 patch.object(dwi_recon, "run_recon_job",
                              side_effect=lambda project, item, kind, spec, **kw: jobs.append(
                                  (item.session_id, kind, dwi_recon.spec_label(spec), kw["unshelled"]))):
                local.run_stage(project, "dwi", rows, output)
            qsiprep = calls[0][1]
            self.assertEqual(qsiprep[qsiprep.index("--output-resolution") + 1], "1.2")
            self.assertEqual(qsiprep[qsiprep.index("--subject-anatomical-reference") + 1], "sessionwise")
            self.assertEqual(qsiprep[qsiprep.index("--hmc-model") + 1], "tensor")
            self.assertEqual(qsiprep[qsiprep.index("--nprocs") + 1], "3")
            self.assertEqual(jobs, [("ses-1", "dsi_studio", "dsi_studio_gqi", False),
                                    ("ses-1", "mrtrix", "mrtrix_singleshell_ss3t_ACT-hsvs", False),
                                    ("ses-2", "dsi_studio", "dsi_studio_gqi", True)])
            plan = json.loads((output / "qc/sub-01_ses-2_dwi_recon_plan.json").read_text())
            self.assertEqual(plan["shell_scheme"], "unshelled")


if __name__ == "__main__":
    unittest.main()
