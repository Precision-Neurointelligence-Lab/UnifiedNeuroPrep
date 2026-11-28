"""One fMRIPrep run per visit (sMRI and fMRI routes) with mocked container calls."""
from pathlib import Path
import gzip
import json
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.inventory import discover
from unifiedneuroprep.local import _native_products, run_stage
from unifiedneuroprep.project import load_project

STATS = ["aseg", "wmparc"] + [f"{h}.{s}" for h in ("lh", "rh") for s in
                              ("aparc", "aparc.a2009s", "aparc.DKTatlas", "aparc.pial", "w-g.pct", "curv")]


def _option(cmd: list[str], name: str, default: str = "") -> str:
    return cmd[cmd.index(name) + 1] if name in cmd else default


def _freesurfer(folder: Path, subject: str) -> None:
    for name in ("scripts", "stats", "mri/orig", "surf", "label"):
        (folder / name).mkdir(parents=True, exist_ok=True)
    (folder / "scripts/recon-all.done").write_text(f"SUBJECT {subject}\nEND\n")
    for stat in STATS:
        (folder / "stats" / f"{stat}.stats").write_text("# ColHeaders Name\nx\n")
    (folder / "stats/brainvol.stats").write_text("# Measure BrainSeg, 1\n")
    for name in ("aparc+aseg.mgz", "brain.mgz", "orig/001.mgz"):
        with gzip.open(folder / "mri" / name, "wb") as stream:
            stream.write(b"volume")


class FakeContainers:
    """Writes what each container step would write and records the commands."""

    def __init__(self, fail_tags=(), version=None):
        self.calls: list[list[str]] = []
        self.fail_tags = set(fail_tags)
        self.version = version

    def __call__(self, cmd, *args, **kwargs):
        self.calls.append(list(cmd))
        if "import fmriprep; print(fmriprep.__version__)" in cmd:
            return subprocess.CompletedProcess(cmd, 0 if self.version else 1, stdout=f"{self.version or ''}\n")
        if "participant" in cmd:
            self.fmriprep(cmd)
        elif "--entrypoint" in cmd:
            self.python_step(cmd)
        return subprocess.CompletedProcess(cmd, 0)

    def fmriprep(self, cmd):
        position = cmd.index("participant")
        out = Path(cmd[position - 1])
        subject = "sub-" + _option(cmd, "--participant-label")
        filter_file = _option(cmd, "--bids-filter-file")
        session = ("ses-" + json.loads(Path(filter_file).read_text())["t1w"]["session"]) if filter_file else ""
        tag = f"{subject}_{session}" if session else subject
        if tag in self.fail_tags:
            raise subprocess.CalledProcessError(1, cmd)
        visit = out / subject / (session or "ses-01")
        anat = visit / "anat"
        anat.mkdir(parents=True, exist_ok=True)
        stem = f"{subject}_{session}" if session else f"{subject}_ses-01"
        (anat / f"{stem}_desc-preproc_T1w.nii.gz").touch()
        (anat / f"{stem}_space-MNI152NLin6Asym_res-2_desc-preproc_T1w.nii.gz").touch()
        if "--anat-only" not in cmd:
            func = visit / "func"
            func.mkdir(parents=True, exist_ok=True)
            (func / f"{stem}_task-rest_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz").touch()
            (func / f"{stem}_task-rest_desc-confounds_timeseries.tsv").touch()
        (out / subject / "figures").mkdir(parents=True, exist_ok=True)
        (out / subject / "figures" / f"{stem}_desc-summary_T1w.html").write_text("figure")
        (out / f"{subject}.html").write_text("report")
        (out / "dataset_description.json").write_text("{}")
        _freesurfer(out / "sourcedata/freesurfer" / subject, subject)
        (out / "sourcedata/freesurfer/fsaverage").mkdir(exist_ok=True)

    def python_step(self, cmd):
        script = next(Path(item) for item in cmd if item.endswith(".py"))
        subject = _option(cmd, "--subject")
        session = _option(cmd, "--session")
        tag = f"{subject}_{session}" if session else subject
        out = Path(_option(cmd, "--out"))
        out.mkdir(parents=True, exist_ok=True)
        existing = str(script)
        if script.name == "export_images.py":
            data = {"products": [{"image": existing}]}
            name = f"{tag}_smri_images.json"
        elif script.name == "mni_features.py":
            data = {"products": [{"session": tag, "atlases": [{"table": existing}]}]}
            name = f"{tag}_mni_features.json"
        elif script.name == "surface_stats.py":
            data = {"visits": [{"products": [{"stats": existing}] * 8}]}
            name = f"{tag}_surface_stats.json"
        elif script.parent.parent.name == "smri":
            data = {"subject": subject, "session": session, "visits": []}
            name = f"{tag}_anatomical_qc.json"
        else:
            data = {"subject": subject, "session": session, "runs": []}
            name = f"{tag}_task-{_option(cmd, '--task')}_auto_qc.json"
        (out / name).write_text(json.dumps(data))

    def fmriprep_calls(self):
        return [cmd for cmd in self.calls if "participant" in cmd]


class PerVisitRunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        bids = self.root / "bids"
        for session in ("ses-1", "ses-2"):
            anat = bids / "sub-01" / session / "anat"
            func = bids / "sub-01" / session / "func"
            anat.mkdir(parents=True)
            func.mkdir(parents=True)
            (anat / f"sub-01_{session}_T1w.nii.gz").touch()
            (func / f"sub-01_{session}_task-rest_bold.nii.gz").touch()
        single = bids / "sub-02/anat"
        single.mkdir(parents=True)
        (single / "sub-02_T1w.nii.gz").touch()
        (bids / "sub-02/func").mkdir()
        (bids / "sub-02/func/sub-02_task-rest_bold.nii.gz").touch()
        (self.root / "license.txt").write_text("license")
        self.config = self.root / "project.toml"
        self.config.write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\n'
                               'modalities = ["smri", "fmri"]\n[images]\nfmriprep = "nipreps/fmriprep:25.1.3"\n'
                               '[tools]\nfs_license = "license.txt"\n')
        self.project = load_project(self.config)
        self.rows = discover(self.project.bids)

    def tearDown(self):
        self.tmp.cleanup()

    def run_route(self, modality, fake):
        output = self.project.output / modality
        with patch("unifiedneuroprep.local.requirements", return_value=([], "")), \
             patch("unifiedneuroprep.local.runtime", return_value="docker"), \
             patch("unifiedneuroprep.local.resources", return_value=(8, 32768)), \
             patch("unifiedneuroprep.local.organize_smri"), \
             patch("unifiedneuroprep.local.subprocess.run", side_effect=fake):
            run_stage(self.project, modality, self.rows, output)
        return output

    def test_two_session_subject_gets_one_filtered_run_per_visit(self):
        fake = FakeContainers()
        output = self.run_route("smri", fake)
        calls = fake.fmriprep_calls()
        self.assertEqual(len(calls), 3)  # sub-01 ses-1, sub-01 ses-2, sub-02 (no sessions)
        for cmd in calls:
            self.assertNotIn("--subject-anatomical-reference", cmd)
            self.assertIn("--anat-only", cmd)
            self.assertEqual(_option(cmd, "--omp-nthreads"), "4")
        first, second, single = calls
        self.assertEqual(Path(first[first.index("participant") - 1]), output / "runs/sub-01_ses-1")
        self.assertEqual(Path(_option(first, "-w")).name, "sub-01_ses-1")
        selected = json.loads((output / "filters/sub-01_ses-1.json").read_text())
        self.assertEqual(selected["t1w"], {"session": "1"})
        self.assertEqual(selected["fmap"], {"session": "1"})  # 25.1.3 keeps the fmap session key
        self.assertEqual(json.loads((output / "filters/sub-01_ses-2.json").read_text())["bold"],
                         {"session": "2"})
        self.assertNotIn("--bids-filter-file", single)
        self.assertEqual(Path(single[single.index("participant") - 1]), output / "derivatives")
        derivatives = output / "derivatives"
        for tag, session in (("sub-01_ses-1", "ses-1"), ("sub-01_ses-2", "ses-2")):
            self.assertTrue((derivatives / f"{tag}.html").is_file())
            self.assertTrue((derivatives / "sourcedata/freesurfer" / tag / "mri/brain.mgz").is_file())
            self.assertTrue((derivatives / "sub-01" / session / "anat").is_dir())
            self.assertTrue((derivatives / "sub-01/figures" / f"{tag}_desc-summary_T1w.html").is_file())
            record = json.loads((output / "qc" / f"{tag}_smri.json").read_text())
            self.assertEqual((record["status"], record["session"]), ("complete", session))
            for step in ("smri_images", "smri_mni", "smri_surface", "smri_auto"):
                self.assertTrue((output / "qc" / f"{tag}_{step}.json").is_file(), step)
            self.assertEqual(_native_products("smri", derivatives, "sub-01", "rest", (session,),
                                              per_visit=True), [])
        self.assertFalse((derivatives / "sub-01.html").exists())
        self.assertFalse((derivatives / "sourcedata/freesurfer/sub-01").exists())
        self.assertFalse((output / "runs/sub-01_ses-1").exists())
        self.assertTrue((derivatives / "sub-02.html").is_file())
        self.assertTrue((derivatives / "sourcedata/freesurfer/sub-02").is_dir())
        steps = [_option(cmd, "--session") for cmd in fake.calls if "--entrypoint" in cmd]
        self.assertEqual(steps.count("ses-1"), 4)
        # A second run resumes per visit: nothing is repeated.
        again = FakeContainers()
        self.run_route("smri", again)
        self.assertEqual(again.calls, [])
        # A changed input of one visit reruns only that visit.
        t1 = self.project.bids / "sub-01/ses-2/anat/sub-01_ses-2_T1w.json"
        t1.write_text('{"note": "changed"}')
        changed = FakeContainers()
        self.run_route("smri", changed)
        self.assertEqual([_option(cmd, "--bids-filter-file").rsplit("/", 1)[-1]
                          for cmd in changed.fmriprep_calls()], ["sub-01_ses-2.json"])

    def test_failed_visit_does_not_stop_the_other_visits(self):
        fake = FakeContainers(fail_tags={"sub-01_ses-1"})
        with self.assertRaisesRegex(RuntimeError, "1 fmri visit\\(s\\) failed: sub-01_ses-1"):
            self.run_route("fmri", fake)
        output = self.project.output / "fmri"
        self.assertEqual(len(fake.fmriprep_calls()), 3)
        self.assertEqual(json.loads((output / "qc/sub-01_ses-1_fmri.json").read_text())["status"], "failed")
        self.assertEqual(json.loads((output / "qc/sub-01_ses-2_fmri.json").read_text())["status"], "complete")
        self.assertTrue((output / "derivatives/sub-01_ses-2.html").is_file())
        self.assertTrue((output / "qc/auto/sub-01_ses-2/sub-01_ses-2_task-rest_auto_qc.json").is_file())
        self.assertTrue((output / "runs/sub-01_ses-1").is_dir())  # kept for the resume
        # The resume removes the leftovers that block or mislead recon-all, then reruns only the failed visit.
        leftover = output / "runs/sub-01_ses-1/sourcedata/freesurfer/sub-01"
        _freesurfer(leftover, "sub-01")
        (leftover / "scripts/IsRunning.lh+rh").touch()
        (leftover / "surf/lh.white").touch()
        (leftover / "mri/T1.mgz").write_bytes(b"cut")
        retry = FakeContainers()
        self.run_route("fmri", retry)
        self.assertEqual(len(retry.fmriprep_calls()), 1)
        record = json.loads((output / "qc/sub-01_ses-1_fmri.json").read_text())
        self.assertEqual(record["status"], "complete")
        self.assertTrue(any(item.endswith("IsRunning.lh+rh") for item in record["removed_before_resume"]))
        self.assertTrue(any(item.endswith("lh.white") for item in record["removed_before_resume"]))
        self.assertTrue(any(item.endswith("T1.mgz") for item in record["removed_before_resume"]))
        self.assertTrue((output / "derivatives/sub-01/ses-1/func").is_dir())

    def test_fmriprep_25_2_drops_fmap_session_and_unknown_version_is_probed(self):
        from unifiedneuroprep import fmriprep_visits
        for image, version, expected in (("nipreps/fmriprep:25.2.7", None, {}),
                                         ("nipreps/fmriprep:latest", "25.2.0", {}),
                                         ("nipreps/fmriprep:unstable", None, {"session": "1"})):
            fmriprep_visits._VERSIONS.clear()
            project = load_project(self.config)
            project.images["fmriprep"] = image
            output = project.output / "smri"
            fake = FakeContainers(version=version)
            with patch("unifiedneuroprep.local.requirements", return_value=([], "")), \
                 patch("unifiedneuroprep.local.runtime", return_value="docker"), \
                 patch("unifiedneuroprep.local.resources", return_value=(2, 8192)), \
                 patch("unifiedneuroprep.local.organize_smri"), \
                 patch("unifiedneuroprep.local.subprocess.run", side_effect=fake):
                run_stage(project, "smri", self.rows[:1], output)
            probes = [cmd for cmd in fake.calls if "-c" in cmd and "participant" not in cmd]
            self.assertEqual(len(probes), 0 if "25.2.7" in image else 1)
            self.assertEqual(json.loads((output / "filters/sub-01_ses-1.json").read_text())["fmap"], expected)
            self.assertIn("--low-mem", fake.fmriprep_calls()[0])
            self.assertEqual(_option(fake.fmriprep_calls()[0], "--omp-nthreads"), "2")

    def test_split_reports_are_renamed_per_visit(self):
        from unifiedneuroprep.fmriprep_visits import merge_visit
        run = self.root / "run"
        derivatives = self.root / "derivatives"
        (run / "sub-01/anat").mkdir(parents=True)
        (run / "sub-01/anat/sub-01_desc-preproc_T1w.nii.gz").touch()
        (run / "sub-01_anat.html").write_text("anat")
        (run / "sub-01_ses-2_func.html").write_text("func")
        (run / "sub-01_ses-3_func.html").write_text("other visit, empty")
        _freesurfer(run / "sourcedata/freesurfer/sub-01_ses-2", "sub-01_ses-2")
        merge_visit(run, derivatives, "sub-01", "ses-2")
        self.assertEqual((derivatives / "sub-01_ses-2_anat.html").read_text(), "anat")
        self.assertEqual((derivatives / "sub-01_ses-2_func.html").read_text(), "func")
        self.assertFalse((derivatives / "sub-01_ses-3_func.html").exists())
        self.assertTrue((derivatives / "sub-01/ses-2/anat/sub-01_desc-preproc_T1w.nii.gz").is_file())
        self.assertTrue((derivatives / "sourcedata/freesurfer/sub-01_ses-2/scripts").is_dir())
        self.assertNotIn("sub-01_ses-2: native HTML report",
                         _native_products("smri", derivatives, "sub-01", "rest", ("ses-2",), per_visit=True))


    def test_interrupted_merge_is_completed_without_losing_the_visit(self):
        from unifiedneuroprep.fmriprep_visits import merge_visit
        run = self.root / "run"
        derivatives = self.root / "derivatives"
        (run / "sub-01/ses-1/anat").mkdir(parents=True)
        (run / "sub-01/ses-1/anat/sub-01_ses-1_desc-preproc_T1w.nii.gz").touch()
        _freesurfer(run / "sourcedata/freesurfer/sub-01", "sub-01")
        (run / "sub-01.html").write_text("new report")
        (derivatives / "sub-01_ses-1_anat.html").parent.mkdir(parents=True)
        (derivatives / "sub-01_ses-1_anat.html").write_text("stale split report")
        # the first merge stopped after moving the visit folder and FreeSurfer
        (derivatives / "sub-01").mkdir()
        (run / "sub-01/ses-1").rename(derivatives / "sub-01/ses-1")
        (derivatives / "sourcedata/freesurfer").mkdir(parents=True)
        (run / "sourcedata/freesurfer/sub-01").rename(derivatives / "sourcedata/freesurfer/sub-01_ses-1")
        merge_visit(run, derivatives, "sub-01", "ses-1")
        self.assertTrue((derivatives / "sub-01/ses-1/anat/sub-01_ses-1_desc-preproc_T1w.nii.gz").is_file())
        self.assertTrue((derivatives / "sourcedata/freesurfer/sub-01_ses-1/scripts/recon-all.done").is_file())
        self.assertEqual((derivatives / "sub-01_ses-1.html").read_text(), "new report")
        self.assertFalse((derivatives / "sub-01_ses-1_anat.html").exists())


if __name__ == "__main__":
    unittest.main()
