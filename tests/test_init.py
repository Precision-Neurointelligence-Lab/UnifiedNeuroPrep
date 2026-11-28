"""./run.sh init and the web guided setup ask only what cannot be detected."""
from pathlib import Path
import contextlib
import io
import os
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import cli
from unifiedneuroprep.init_project import input_kind, resolve
from unifiedneuroprep.project import load_project
from unifiedneuroprep.web import handle_action


def _bids(root: Path, tasks=("rest",)) -> Path:
    bids = root / "bids"
    for subject in ("sub-01", "sub-02"):
        visit = bids / subject / "ses-1"
        (visit / "anat").mkdir(parents=True)
        (visit / "anat" / f"{subject}_ses-1_T1w.nii.gz").touch()
        (visit / "func").mkdir()
        for task in tasks:
            (visit / "func" / f"{subject}_ses-1_task-{task}_bold.nii.gz").touch()
    (bids / "dataset_description.json").write_text('{"Name": "Toy Study", "BIDSVersion": "1.8.0"}')
    return bids


@contextlib.contextmanager
def _computer(runtime="docker", reachable=True, license_env=""):
    env = {"FS_LICENSE": license_env} if license_env else {}
    with patch("unifiedneuroprep.init_project.detect_runtime", return_value=runtime), \
         patch("unifiedneuroprep.init_project.registry_reachable", return_value=reachable), \
         patch("unifiedneuroprep.init_project._docker_has", return_value=False), \
         patch.dict(os.environ, env):
        if not license_env:
            os.environ.pop("FS_LICENSE", None)
            os.environ.pop("FREESURFER_HOME", None)
        yield


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def keys(self, answers, **computer):
        with _computer(**computer):
            return [q["key"] for q in resolve(answers)["questions"]]

    def test_order_input_output_license_and_nothing_else_when_images_can_be_pulled(self):
        bids = _bids(self.root)
        self.assertEqual(self.keys({}), ["input"])
        self.assertEqual(self.keys({"input": str(bids)}), ["output"])
        self.assertEqual(self.keys({"input": str(bids), "output": str(self.root / "out")}), ["fs_license"])
        license_file = self.root / "license.txt"
        license_file.write_text("x")
        with _computer():
            result = resolve({"input": str(bids), "output": str(self.root / "out"), "fs_license": str(license_file)})
        self.assertEqual(result["questions"], [])
        values = result["values"]
        self.assertEqual(values["modalities"], ["smri", "fmri"])
        self.assertEqual(values["task"], "rest")
        self.assertEqual(values["images"]["fmriprep"], "nipreps/fmriprep:25.1.3")
        self.assertEqual(values["name"], "Toy_Study")

    def test_detected_license_is_not_asked(self):
        bids = _bids(self.root)
        license_file = self.root / "license.txt"
        license_file.write_text("x")
        self.assertEqual(self.keys({"input": str(bids), "output": str(self.root / "out")},
                                   license_env=str(license_file)), [])

    def test_license_not_asked_without_freesurfer_routes(self):
        eeg = self.root / "bids/sub-01/eeg"
        eeg.mkdir(parents=True)
        (eeg / "sub-01_task-rest_eeg.edf").touch()
        self.assertEqual(self.keys({"input": str(self.root / "bids"), "output": str(self.root / "out")}), [])

    def test_output_inside_input_is_asked_again(self):
        bids = _bids(self.root)
        with _computer():
            result = resolve({"input": str(bids), "output": str(bids / "derivatives")})
        self.assertEqual(result["questions"][0]["key"], "output")
        self.assertIn("outside", result["errors"][0])

    def test_dicom_input_points_to_the_dicom_conversion(self):
        source = self.root / "dicom/series1"
        source.mkdir(parents=True)
        (source / "IM0001").write_bytes(b"\0" * 128 + b"DICM" + b"\0" * 16)
        self.assertEqual(input_kind(self.root / "dicom"), "dicom")
        with _computer():
            result = resolve({"input": str(self.root / "dicom")})
        self.assertEqual(result["input_kind"], "dicom")
        self.assertEqual(result["questions"], [])
        self.assertIn("./run.sh dicom", result["notes"][0])

    def test_images_asked_only_when_they_cannot_be_pulled(self):
        bids = _bids(self.root)
        license_file = self.root / "license.txt"
        license_file.write_text("x")
        answers = {"input": str(bids), "output": str(self.root / "out"), "fs_license": str(license_file)}
        self.assertEqual(self.keys(answers, runtime="apptainer", reachable=True), ["image:unifiedneuroprep"])
        self.assertEqual(self.keys(answers, runtime="apptainer", reachable=False), ["image:fmriprep"])
        self.assertEqual(self.keys(answers, runtime="docker", reachable=False), ["image:fmriprep"])
        sif = self.root / "fmriprep.sif"
        sif.touch()
        shared = self.root / "shared.sif"
        shared.touch()
        answers["images"] = {"fmriprep": str(sif), "unifiedneuroprep": str(shared)}
        with _computer(runtime="apptainer", reachable=False):
            result = resolve(answers)
        self.assertEqual(result["questions"], [])
        self.assertEqual(result["values"]["images"]["fmriprep"], str(sif))

    def test_rest_task_asked_only_when_several_rest_like_tasks_exist(self):
        bids = _bids(self.root, tasks=("rest", "restAP", "nback"))
        license_file = self.root / "license.txt"
        license_file.write_text("x")
        with _computer():
            result = resolve({"input": str(bids), "output": str(self.root / "out"), "fs_license": str(license_file)})
        self.assertEqual(result["questions"][0]["key"], "task")
        self.assertEqual(result["questions"][0]["choices"], ["rest", "restAP"])


class InitCommandTest(unittest.TestCase):
    def test_interactive_init_asks_three_questions_then_nothing_on_rerun(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = _bids(root)
            license_file = root / "license.txt"
            license_file.write_text("x")
            answers = iter([str(bids), str(bids / "out"), str(root / "out"), str(license_file)])
            prompts = []
            target = root / "study/project.toml"
            with _computer(), patch.dict(os.environ, {"UNIFIEDNEUROPREP_BACKEND": "local"}), \
                 patch("unifiedneuroprep.cli._ask", side_effect=lambda prompt: prompts.append(prompt) or next(answers)), \
                 patch("unifiedneuroprep.cli.make_plan", return_value=[]), \
                 contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(cli.main(["init", str(target)]), 0)
            self.assertEqual(len(prompts), 4)  # input, output (re-asked once: inside the input), license
            self.assertTrue(prompts[0].startswith("Input folder"))
            self.assertTrue(prompts[3].startswith("FreeSurfer license"))
            self.assertIn("must be outside", shown.getvalue())
            self.assertIn("routes that can run: smri, fmri", shown.getvalue())
            text = target.read_text()
            self.assertIn("# FreeSurfer license", text)
            self.assertIn('backend = "auto"', text)
            project = load_project(target)
            self.assertEqual(project.modalities, ("smri", "fmri"))
            self.assertEqual(project.tools["fs_license"], license_file.resolve())
            self.assertEqual(project.backend, "auto")
            with _computer(), patch.dict(os.environ, {"UNIFIEDNEUROPREP_BACKEND": "local"}), \
                 patch("unifiedneuroprep.cli._ask", side_effect=AssertionError("asked again")), \
                 patch("unifiedneuroprep.cli.make_plan", return_value=[]), \
                 contextlib.redirect_stdout(io.StringIO()) as shown:
                self.assertEqual(cli.main(["init", str(target)]), 0)
            self.assertIn("Unchanged", shown.getvalue())

    def test_non_interactive_init_names_the_missing_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = _bids(root)
            with _computer(), contextlib.redirect_stderr(io.StringIO()) as errors, \
                 contextlib.redirect_stdout(io.StringIO()):
                code = cli.main(["init", str(root / "p.toml"), "--input", str(bids), "--output",
                                 str(root / "out"), "--yes"])
            self.assertEqual(code, 2)
            self.assertIn("--fs-license", errors.getvalue())
            self.assertIn("surfer.nmr.mgh.harvard.edu/registration.html", errors.getvalue())

    def test_web_setup_asks_the_same_questions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = _bids(root)
            with _computer():
                web = handle_action({"action": "setup", "input": str(bids), "output": str(root / "out")})
                direct = resolve({"input": str(bids), "output": str(root / "out")})
            self.assertEqual(web["questions"], direct["questions"])
            self.assertTrue(web["summary"])


if __name__ == "__main__":
    unittest.main()
