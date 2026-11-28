"""Small synthetic native-output checks for fMRI and diffusion QC adapters."""
from __future__ import annotations

import json
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    import nibabel as nib
    import numpy as np
except ImportError:
    nib = None
    np = None


ROOT = Path(__file__).resolve().parents[1]


class SurfaceStatsTest(unittest.TestCase):
    def test_surface_atlases_are_extracted_for_both_hemispheres(self):
        script = ROOT / "pipelines/smri/generic/surface_stats.py"
        spec = importlib.util.spec_from_file_location("surface_stats", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            subject = root / "freesurfer/sub-01"
            for hemi in ("lh", "rh"):
                path = subject / "surf" / f"{hemi}.white"
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            annotations = root / "annotations"
            annotations.mkdir()
            for atlas in module.ATLASES:
                for hemi in ("lh", "rh"):
                    (annotations / f"{hemi}.{atlas}.annot").touch()
            fsaverage = root / "fsaverage"
            fsaverage.mkdir()
            license_file = root / "license.txt"
            license_file.touch()
            commands = []

            def fake_run(args, *, env, check):
                commands.append(args)
                self.assertTrue(check)
                self.assertEqual(env["FS_LICENSE"], str(license_file))
                if args[0] == "mris_anatomical_stats":
                    output = Path(args[args.index("-f") + 1])
                    output.write_text("# ColHeaders StructName SurfArea\n" + "parcel 1\n" * 200)

            result = module.run_subject(subject, annotations, root / "surface", fsaverage,
                                        license_file, run=fake_run)
            self.assertEqual(len(result["products"]), 8)
            self.assertEqual(len(commands), 16)


@unittest.skipIf(nib is None, "nibabel is supplied by the imaging tool environment")
class NativeAutoQCTest(unittest.TestCase):
    def image(self, path: Path, data, *, tr: float | None = None) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        image = nib.Nifti1Image(np.asarray(data, dtype=np.float32), np.eye(4))
        if tr is not None:
            image.header.set_zooms((1, 1, 1, tr))
        nib.save(image, path)

    def test_fmri_numeric_qc_keeps_misalignment_distinct_from_oversized_masks(self):
        script = ROOT / "pipelines/fmri/generic/auto_qc.py"
        spec = importlib.util.spec_from_file_location("fmri_auto_qc", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            anatomical = np.indices((8, 8, 8)).sum(axis=0).astype(np.float32) + 1
            reference = root / "boldref.nii.gz"
            t1 = root / "t1.nii.gz"
            brain = root / "t1mask.nii.gz"
            self.image(reference, anatomical)
            self.image(t1, anatomical)
            self.image(brain, np.ones((8, 8, 8)))
            self.assertGreater(module.bold_t1_edge_correlation(reference, t1, brain), .99)
            self.assertIn("t1_median_over_p999", module.anatomical_intensity_metrics(t1, brain))
            signal = np.ones((8, 8, 8, 8), dtype=np.float32) * 100
            signal += np.arange(8, dtype=np.float32)[None, None, None, :]
            bold = root / "bold.nii.gz"
            bold_mask = root / "boldmask.nii.gz"
            t1_mask = root / "disjoint_t1mask.nii.gz"
            self.image(bold, signal)
            a = np.zeros((8, 8, 8)); a[:4] = 1
            b = np.zeros((8, 8, 8)); b[4:] = 1
            self.image(bold_mask, a)
            self.image(t1_mask, b)
            result = module.signal_metrics(bold, bold_mask, 0, t1_mask)
            self.assertEqual(result["bold_t1_brain_coverage"], 0)
            self.assertFalse(result["oversized_bold_mask"])

    def test_fmri_sdc_method_comes_from_the_run_summary(self):
        script = ROOT / "pipelines/fmri/generic/auto_qc.py"
        spec = importlib.util.spec_from_file_location("fmri_auto_qc_sdc", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        summary = ('<details open><summary>Summary</summary><ul class="elem-desc">'
                   "<li>Repetition time (TR): 2s</li>\n<li>Susceptibility distortion correction: {}</li>\n"
                   "<li>Registration: FreeSurfer <code>bbregister</code> - 6 dof</li></ul></details>")
        with tempfile.TemporaryDirectory() as tmp:
            subject = Path(tmp) / "sub-01"
            figures = subject / "figures"
            figures.mkdir(parents=True)
            for stem, method in (("sub-01_ses-1_task-rest_run-01", "FMB (fieldmap-based) - phase-difference map"),
                                 ("sub-01_ses-1_task-rest_run-02", "PEB/PEPOLAR (phase-encoding based / PE-POLARity)"),
                                 ("sub-01_ses-2_task-rest_run-01", "FMB (fieldmap-based) - directly measured B0 map")):
                (figures / f"{stem}_desc-summary_bold.html").write_text(summary.format(method))
            methods = module.sdc_methods(subject, "ses-1")
            self.assertEqual(len(methods), 2)
            # figure ids as file stems and as long-entity report section ids; run-01 == run-1
            self.assertEqual(module.figure_sdc_method("sub-01_ses-1_task-rest_run-01_desc-fmapCoreg_bold", methods),
                             "FMB (fieldmap-based) - phase-difference map")
            self.assertEqual(module.figure_sdc_method(
                "datatype-figures_desc-fmapCoreg_run-2_session-1_subject-01_suffix-bold_task-rest", methods),
                "PEB/PEPOLAR (phase-encoding based / PE-POLARity)")
            self.assertEqual(module.figure_sdc_method("sub-01_task-rest_run-3_desc-fmapCoreg_bold", methods), "")
            one = module.sdc_methods(subject, "ses-2")
            self.assertEqual(module.figure_sdc_method("unmatched-figure", one),
                             "FMB (fieldmap-based) - directly measured B0 map")   # the visit's only method
            self.assertEqual(module.sdc_methods(Path(tmp) / "sub-02"), [])

    def test_fmri_qc_matches_raw_run_and_native_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            source = bids / "sub-01/func/sub-01_task-rest_bold.nii.gz"
            signal = np.ones((4, 4, 4, 8), dtype=np.float32) * 100
            signal += np.arange(8, dtype=np.float32)[None, None, None, :]
            self.image(source, signal, tr=2)
            source.with_name("sub-01_task-rest_bold.json").write_text('{"RepetitionTime": 2.0}')
            derivatives = root / "derivatives"
            func = derivatives / "sub-01/func"
            stem = "sub-01_task-rest"
            bold = func / f"{stem}_space-MNI152NLin2009cAsym_res-2_desc-preproc_bold.nii.gz"
            self.image(bold, signal, tr=2)
            self.image(func / f"{stem}_space-MNI152NLin2009cAsym_res-2_desc-brain_mask.nii.gz",
                       np.ones((4, 4, 4)))
            anatomical_mask = np.zeros((4, 4, 4), dtype=np.float32)
            anatomical_mask[1:3, 1:3, 1:3] = 1
            self.image(derivatives / "sub-01/anat/sub-01_space-MNI152NLin2009cAsym_desc-brain_mask.nii.gz",
                       anatomical_mask)
            (func / f"{stem}_desc-confounds_timeseries.tsv").write_text(
                "framewise_displacement\tdvars\n" + "0.1\t1\n" * 8)
            (derivatives / "sub-01.html").write_text('<div id="errors">No errors to report</div>')
            output = root / "qc"
            subprocess.run([sys.executable, str(ROOT / "pipelines/fmri/generic/auto_qc.py"),
                            "--derivatives", str(derivatives), "--subject", "sub-01",
                            "--task", "rest", "--bids", str(bids), "--out", str(output)], check=True)
            result = json.loads((output / "sub-01_task-rest_auto_qc.json").read_text())
            self.assertEqual(result["runs"][0]["raw_volumes"], 8)
            self.assertEqual(result["runs"][0]["review_flags"], [])
            self.assertTrue(result["runs"][0]["oversized_bold_mask"])
            self.assertEqual(result["runs"][0]["bold_t1_brain_coverage"], 1)
            self.assertEqual(result["runs"][0]["bold_t1_mask_size_ratio"], 8)
            self.assertTrue((output / f"{stem}_motion.svg").is_file())

    def test_fmri_qc_flags_linked_fieldmap_without_sdc_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            source = bids / "sub-01/func/sub-01_task-rest_bold.nii.gz"
            signal = np.ones((4, 4, 4, 8), dtype=np.float32) * 100
            signal += np.arange(8, dtype=np.float32)[None, None, None, :]
            self.image(source, signal, tr=2)
            source.with_name("sub-01_task-rest_bold.json").write_text('{"RepetitionTime": 2.0}')
            fmap = bids / "sub-01/fmap/sub-01_phasediff.json"
            fmap.parent.mkdir(parents=True)
            fmap.write_text('{"IntendedFor": "bids::sub-01/func/sub-01_task-rest_bold.nii.gz"}')
            derivatives = root / "derivatives"
            func = derivatives / "sub-01/func"
            stem = "sub-01_task-rest"
            bold = func / f"{stem}_space-MNI152NLin2009cAsym_res-2_desc-preproc_bold.nii.gz"
            self.image(bold, signal, tr=2)
            self.image(func / f"{stem}_space-MNI152NLin2009cAsym_res-2_desc-brain_mask.nii.gz",
                       np.ones((4, 4, 4)))
            (func / f"{stem}_desc-confounds_timeseries.tsv").write_text(
                "framewise_displacement\tdvars\n" + "0.1\t1\n" * 8)
            (derivatives / "sub-01.html").write_text('<div id="errors">No errors to report</div>')
            output = root / "qc"
            subprocess.run([sys.executable, str(ROOT / "pipelines/fmri/generic/auto_qc.py"),
                            "--derivatives", str(derivatives), "--subject", "sub-01",
                            "--task", "rest", "--bids", str(bids), "--out", str(output)], check=True)
            result = json.loads((output / "sub-01_task-rest_auto_qc.json").read_text())
            run = result["runs"][0]
            self.assertEqual(run["sdc_sources"], [fmap.name])
            self.assertFalse(run["sdc_applied"])
            self.assertIn("raw BOLD has linked field maps but no SDC was found in fMRIPrep outputs",
                          run["review_flags"])

    def test_smri_qc_checks_freesurfer_mask_and_mni_jacobian(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            self.image(bids / "sub-01/anat/sub-01_T1w.nii.gz", np.ones((4, 4, 4)))
            derivatives = root / "derivatives"
            anat = derivatives / "sub-01/anat"
            self.image(anat / "sub-01_desc-preproc_T1w.nii.gz", np.ones((4, 4, 4)))
            self.image(anat / "sub-01_desc-brain_mask.nii.gz", np.ones((4, 4, 4)))
            self.image(anat / "sub-01_space-MNI152NLin6Asym_desc-brain_mask.nii.gz",
                       np.ones((4, 4, 4)))
            fs_brain = derivatives / "sourcedata/freesurfer/sub-01/mri/brain.mgz"
            fs_brain.parent.mkdir(parents=True)
            nib.save(nib.freesurfer.mghformat.MGHImage(np.ones((4, 4, 4), dtype=np.float32), np.eye(4)),
                     fs_brain)
            (derivatives / "sub-01.html").write_text('<div id="errors">No errors to report</div>')
            features = root / "features"
            jacobian = features / "mni/sub-01/mni_to_t1w_jacobian.nii.gz"
            self.image(jacobian, np.ones((4, 4, 4)))
            (features / "mni/sub-01_mni_features.json").write_text(json.dumps({
                "products": [{"session": "sub-01", "jacobian": str(jacobian)}]}))
            output = root / "qc"
            subprocess.run([sys.executable, str(ROOT / "pipelines/smri/generic/auto_qc.py"),
                            "--derivatives", str(derivatives), "--bids", str(bids),
                            "--features", str(features), "--subject", "sub-01", "--out", str(output)],
                           check=True)
            result = json.loads((output / "sub-01_anatomical_qc.json").read_text())
            self.assertEqual(result["visits"][0]["review_flags"], [])
            self.assertEqual(result["visits"][0]["brain_mask_dice"], 1)
            self.assertTrue((output / "sub-01_smri_mask_overlay.svg").is_file())

    def test_per_visit_qc_reads_only_its_visit_and_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            derivatives = root / "derivatives"
            features = root / "features"
            signal = np.ones((4, 4, 4, 8), dtype=np.float32) * 100
            signal += np.arange(8, dtype=np.float32)[None, None, None, :]
            for session in ("ses-1", "ses-2"):
                tag = f"sub-01_{session}"
                self.image(bids / f"sub-01/{session}/anat/{tag}_T1w.nii.gz", np.ones((4, 4, 4)))
                self.image(bids / f"sub-01/{session}/func/{tag}_task-rest_bold.nii.gz", signal, tr=2)
                anat = derivatives / "sub-01" / session / "anat"
                self.image(anat / f"{tag}_desc-preproc_T1w.nii.gz", np.ones((4, 4, 4)))
                self.image(anat / f"{tag}_desc-brain_mask.nii.gz", np.ones((4, 4, 4)))
                self.image(anat / f"{tag}_space-MNI152NLin6Asym_desc-brain_mask.nii.gz", np.ones((4, 4, 4)))
                func = derivatives / "sub-01" / session / "func"
                stem = f"{tag}_task-rest"
                self.image(func / f"{stem}_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz", signal, tr=2)
                self.image(func / f"{stem}_space-MNI152NLin6Asym_res-2_desc-brain_mask.nii.gz", np.ones((4, 4, 4)))
                (func / f"{stem}_desc-confounds_timeseries.tsv").write_text(
                    "framewise_displacement\tdvars\n" + "0.1\t1\n" * 8)
                fs_brain = derivatives / "sourcedata/freesurfer" / tag / "mri/brain.mgz"
                fs_brain.parent.mkdir(parents=True)
                nib.save(nib.freesurfer.mghformat.MGHImage(np.ones((4, 4, 4), dtype=np.float32), np.eye(4)),
                         fs_brain)
                jacobian = features / "mni" / tag / "mni_to_t1w_jacobian.nii.gz"
                self.image(jacobian, np.ones((4, 4, 4)))
                (features / "mni" / f"{tag}_mni_features.json").write_text(json.dumps({
                    "products": [{"session": tag, "jacobian": str(jacobian)}]}))
            # ses-2 has the split report pair of a subject with many sessions; ses-1 has one report.
            (derivatives / "sub-01_ses-1.html").write_text('<div id="errors">No errors to report</div>')
            (derivatives / "sub-01_ses-2_anat.html").write_text('<div id="errors">No errors to report</div>')
            (derivatives / "sub-01_ses-2_func.html").write_text('<div id="errors">No errors to report</div>')
            def load(relative):
                spec = importlib.util.spec_from_file_location("per_visit_" + Path(relative).stem, ROOT / relative)
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return module
            smri_qc, fmri_qc = load("pipelines/smri/generic/auto_qc.py"), load("pipelines/fmri/generic/auto_qc.py")
            for session in ("ses-1", "ses-2"):
                tag = f"sub-01_{session}"
                output = root / "qc" / tag
                smri_qc.run_qc(derivatives, bids, features, "sub-01", output, session)
                anatomy = json.loads((output / f"{tag}_anatomical_qc.json").read_text())
                self.assertEqual([visit["session"] for visit in anatomy["visits"]], [tag])
                self.assertEqual(anatomy["report_status"], "clear")
                self.assertEqual(anatomy["visits"][0]["review_flags"], [])
                fmri_qc.run_qc(derivatives / "sub-01", "rest", output, bids, session)
                functional = json.loads((output / f"{tag}_task-rest_auto_qc.json").read_text())
                self.assertEqual([run["run"] for run in functional["runs"]], [f"{tag}_task-rest"])
                self.assertEqual((functional["session"], functional["report_status"]), (session, "clear"))
            images = root / "images"
            subprocess.run([sys.executable, str(ROOT / "pipelines/smri/export_images.py"),
                            "--derivatives", str(derivatives), "--subject", "sub-01", "--session", "ses-2",
                            "--out", str(images)], check=True)
            exported = json.loads((images / "sub-01_ses-2_smri_images.json").read_text())
            self.assertEqual([Path(item["image"]).name for item in exported["products"]],
                             ["sub-01_ses-2_space-fsnative_desc-brain_T1w.nii.gz"])

    def test_dwi_qc_keeps_native_metrics_and_figure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bids = root / "bids"
            self.image(bids / "sub-01/anat/sub-01_T1w.nii.gz", np.ones((4, 4, 4)))
            self.image(bids / "sub-01/dwi/sub-01_dwi.nii.gz", np.ones((4, 4, 4, 8)))
            subject = root / "derivatives/sub-01"
            stem = "sub-01_space-ACPC"
            folder = subject / "dwi"
            self.image(folder / f"{stem}_dwiref.nii.gz", np.ones((4, 4, 4)))
            self.image(folder / f"{stem}_desc-brain_mask.nii.gz", np.ones((4, 4, 4)))
            (folder / f"{stem}_desc-image_qc.tsv").write_text(
                "mean_fd\tmax_fd\tt1_dice_distance\n0.2\t0.4\t0.05\n")
            (subject.parent / "sub-01.html").write_text(
                '<div id="errors">No errors to report</div> Input T1w images: 1 '
                'Susceptibility distortion correction: None')
            output = root / "qc"
            subprocess.run([sys.executable, str(ROOT / "pipelines/dwi/generic/auto_qc.py"),
                            "--derivatives", str(subject.parent), "--subject", "sub-01",
                            "--bids", str(bids), "--out", str(output)], check=True)
            result = json.loads((output / "sub-01_auto_qc.json").read_text())
            self.assertEqual(result["sessions"][0]["metrics"]["mean_fd"], .2)
            self.assertEqual(result["sessions"][0]["review_flags"], [])
            self.assertTrue((output / f"{stem}_dwi_mask.svg").is_file())


if __name__ == "__main__":
    unittest.main()
