"""FLAIR route: PL input choice, resolution notes, LST-AI launcher threads, regional QC and defaults."""
from __future__ import annotations

import gzip
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

from unifiedneuroprep.flair_inputs import choose, resolution_advisories
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import _flair_regional_reviews

ROOT = Path(__file__).resolve().parents[1]


def write_nifti(path: Path, shape=(10, 10, 10), voxel=(1.0, 1.0, 1.0), volumes: int = 1):
    header = bytearray(352)
    struct.pack_into("<I", header, 0, 348)
    struct.pack_into("<8h", header, 40, 4 if volumes > 1 else 3, *shape, volumes, 1, 1, 1)
    struct.pack_into("<8f", header, 76, 1, *voxel, 2, 1, 1, 1)
    struct.pack_into("<2h", header, 252, 1, 0)
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wb") as stream:
        stream.write(header)


class FlairInputTests(unittest.TestCase):
    def test_highest_resolution_3d_candidate_is_chosen(self):
        with tempfile.TemporaryDirectory() as tmp:
            anat = Path(tmp)
            write_nifti(anat / "sub-01_acq-low_FLAIR.nii.gz", voxel=(1.0, 1.0, 3.0))
            write_nifti(anat / "sub-01_acq-high_FLAIR.nii.gz", voxel=(1.0, 1.0, 1.0))
            write_nifti(anat / "sub-01_acq-4d_FLAIR.nii.gz", voxel=(0.5, 0.5, 0.5), volumes=2)
            (anat / "sub-01_acq-bad_FLAIR.nii.gz").write_bytes(b"broken")
            image, rule = choose(anat, "FLAIR")
            self.assertEqual(image.name, "sub-01_acq-high_FLAIR.nii.gz")
            self.assertIn("highest resolution of 4", rule)
            self.assertEqual(choose(anat, "T1w"), (None, "no T1w image"))

    def test_larger_field_of_view_breaks_a_resolution_tie(self):
        with tempfile.TemporaryDirectory() as tmp:
            anat = Path(tmp)
            write_nifti(anat / "sub-01_run-1_T1w.nii.gz", shape=(10, 10, 10))
            write_nifti(anat / "sub-01_run-2_T1w.nii.gz", shape=(12, 10, 10))
            self.assertEqual(choose(anat, "T1w")[0].name, "sub-01_run-2_T1w.nii.gz")

    def test_2d_flair_and_low_resolution_t1w_are_review_notes(self):
        with tempfile.TemporaryDirectory() as tmp:
            anat = Path(tmp)
            t1, flair = anat / "sub-01_T1w.nii.gz", anat / "sub-01_FLAIR.nii.gz"
            write_nifti(t1, voxel=(1.0, 1.0, 1.6))
            write_nifti(flair, voxel=(0.9, 0.9, 5.0))
            notes = resolution_advisories(t1, flair)
            self.assertEqual(len(notes), 2)
            self.assertIn("2D FLAIR", notes[0])
            write_nifti(t1, voxel=(1.0, 1.0, 1.0))
            write_nifti(flair, voxel=(1.0, 1.0, 1.0))
            self.assertEqual(resolution_advisories(t1, flair), [])


class LstLauncherTests(unittest.TestCase):
    def test_cpu_threads_are_exported_and_stripped(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            launcher = folder / "run_lst.sh"
            launcher.write_bytes((ROOT / "pipelines/flair/generic/run_lst.sh").read_bytes())
            fake = folder / "lst"
            fake.write_text('#!/bin/sh\necho "$OMP_NUM_THREADS $ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS $*"\n')
            fake.chmod(0o755)
            result = subprocess.run(["sh", str(launcher), "--cpu-threads", "3", "--t1", "a", "--threads", "1"],
                                    capture_output=True, text=True, check=True)
            self.assertEqual(result.stdout.strip(), "3 3 --t1 a --threads 1")
            bad = subprocess.run(["sh", str(launcher), "--cpu-threads", "x"], capture_output=True, text=True)
            self.assertEqual(bad.returncode, 2)

    def test_greedy_wrapper_adds_zero_jitter_to_affine_calls_only(self):
        wrapper = (ROOT / "pipelines/flair/generic/greedy").read_text()
        self.assertIn("real=/usr/local/bin/greedy", wrapper)
        self.assertIn('exec "$real" -jitter 0 "$@"', wrapper)


class FlairRegionalQcTests(unittest.TestCase):
    def _record(self, root: Path, unlabeled: int, removed: float) -> dict:
        qc = root / "sub-01/qc/qc_metrics.json"
        stats = root / "sub-01/regional_stats/wmh_mni_lobar_stats.csv"
        stats.parent.mkdir(parents=True)
        qc.parent.mkdir(parents=True)
        stats.write_text("compartment,kind,structure,wmh_voxels,wmh_mm3\n"
                         f"all,other,unlabeled,{unlabeled},{unlabeled}\nall,total,total,100,100\n"
                         "pv,total,total,40,40\n")
        record = {"metrics": {"bianca_excluded_wmh_percent": removed}}
        qc.write_text(json.dumps(record))
        return {"file": str(qc), **record}

    def test_lobar_gap_flags_and_bianca_share_only_with_a_study_threshold(self):
        with tempfile.TemporaryDirectory() as tmp:
            record = self._record(Path(tmp), 6, 30.0)
            messages = _flair_regional_reviews([record])
            self.assertEqual(len(messages), 1)
            self.assertIn("outside the MNI lobar atlas", messages[0])
            messages = _flair_regional_reviews([record], 20.0)
            self.assertTrue(any("BIANCA mask removes 30.0%" in item for item in messages))
            self.assertEqual(_flair_regional_reviews([record], 40.0), messages[:1])

    def test_lobar_coverage_within_limit_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(_flair_regional_reviews([self._record(Path(tmp), 5, 0.0)]), [])


class FlairDefaultsTests(unittest.TestCase):
    def test_default_lstai_image_is_the_validated_version(self):
        for path in (ROOT / "examples/project.toml", ROOT / "src/unifiedneuroprep/init_project.py"):
            text = path.read_text()
            self.assertIn("jqmcginnis/lst-ai:v1.2.0", text, path)
            self.assertNotIn("v2.0.0", text, path)

    def test_bianca_check_percent_is_optional_and_validated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bids").mkdir()
            config = root / "project.toml"
            base = '[project]\nname = "Study"\nbids = "bids"\noutput = "out"\nmodalities = ["flair"]\n'
            config.write_text(base)
            self.assertIsNone(load_project(config).flair_bianca_check_percent)
            config.write_text(base + "[flair]\nbianca_check_percent = 15\n")
            self.assertEqual(load_project(config).flair_bianca_check_percent, 15.0)
            config.write_text(base + "[flair]\nbianca_check_percent = true\n")
            with self.assertRaises(ValueError):
                load_project(config)


if __name__ == "__main__":
    unittest.main()
