"""skills/mri-preprocessing/scripts: orientation_screen.py and fix_t1w_orientation.py (wrong-orientation headers)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

try:
    import nibabel as nib
    import numpy as np
    import scipy  # noqa: F401
    HAVE_SCI = True
except ImportError:  # pragma: no cover - optional scientific stack
    HAVE_SCI = False

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/mri-preprocessing/scripts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipUnless(HAVE_SCI, "nibabel, numpy and scipy are needed")
class FixDecisionTest(unittest.TestCase):
    def setUp(self):
        self.fix = load("fix_t1w_orientation")

    def test_48_signed_permutations_half_proper(self):
        perms = self.fix.signed_perms()
        self.assertEqual(len(perms), 48)
        dets = [round(float(np.linalg.det(m))) for m in perms]
        self.assertEqual(dets.count(1), 24)
        self.assertEqual(dets.count(-1), 24)

    def test_same_handedness_tie_takes_smallest_rotation(self):
        # values from a real case: LSA and SRA reach the same fit after rigid registration (same handedness)
        res = {"LSA": (0.9268, "", None, 1, 31.0), "SRA": (0.9268, "", None, 1, 93.0),
               "RSA": (0.7345, "", None, -1, 31.0), "SLA": (0.5311, "", None, -1, 38.0),
               "LIA": (0.6566, "", None, -1, 31.0), "RIA": (0.5202, "", None, 1, 1.0)}
        win, gap, mirror = self.fix.decide(res)
        self.assertEqual(win, "LSA")
        self.assertAlmostEqual(mirror, 0.7345)
        self.assertAlmostEqual(gap, 0.1923, places=4)
        self.assertGreaterEqual(gap, self.fix.MIN_GAP)

    def test_close_mirror_is_not_decided(self):
        res = {"LAS": (0.95, "", None, -1, 2.0), "RAS": (0.93, "", None, 1, 2.0)}
        _, gap, _ = self.fix.decide(res)
        self.assertLess(gap, self.fix.MIN_GAP)

    def test_candidate_affine_keeps_image_centre(self):
        img = nib.Nifti1Image(np.zeros((10, 12, 14), "f4"), np.diag([-1.0, 1.0, 1.0, 1.0]))
        centre = (np.array(img.shape) - 1) / 2
        world = img.affine[:3, :3] @ centre + img.affine[:3, 3]
        for m in self.fix.signed_perms()[:6]:
            aff = self.fix.candidate_affine(img, m)
            np.testing.assert_allclose(aff[:3, :3] @ centre + aff[:3, 3], world)


def head(shape=(40, 48, 44)):
    """Asymmetric synthetic head on a 2 mm grid (ellipsoid with intensity gradients plus an off-centre bright blob)."""
    z = np.indices(shape).astype("f4")
    c = (np.array(shape) - 1) / 2
    r = sum(((z[i] - c[i]) / (0.45 * shape[i])) ** 2 for i in range(3))
    grad = 60 + 40 * z[1] / shape[1] + 25 * z[2] / shape[2] + 10 * np.sin(z[0] / 3.0)   # contrast inside the head
    data = np.where(r < 1, grad, 0.0)
    blob = ((z[0] - c[0] - 5) ** 2 + (z[1] - c[1] + 8) ** 2 + (z[2] - c[2] - 9) ** 2) < 36
    return (data + 150 * blob).astype("f4")


@unittest.skipUnless(HAVE_SCI, "nibabel, numpy and scipy are needed")
class ScreenTest(unittest.TestCase):
    def test_turned_header_has_a_margin_correct_header_none(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            data = head()
            aff = np.diag([2.0, 2.0, 2.0, 1.0])
            aff[:3, 3] = -np.array(data.shape) + 1
            nib.save(nib.Nifti1Image(data, aff), tmp / "tpl.nii.gz")
            for ses, img in (("01", data), ("02", np.ascontiguousarray(np.transpose(data, (0, 2, 1))[:, ::-1, :]))):
                d = tmp / "bids" / "sub-01" / f"ses-{ses}" / "anat"
                d.mkdir(parents=True)
                a = np.diag([2.0, 2.0, 2.0, 1.0])
                a[:3, 3] = -np.array(img.shape) + 1
                nib.save(nib.Nifti1Image(img, a), d / f"sub-01_ses-{ses}_T1w.nii.gz")
            out = tmp / "screen.tsv"
            subprocess.run([sys.executable, str(SCRIPTS / "orientation_screen.py"), str(tmp / "bids"), str(out),
                            str(tmp / "tpl.nii.gz")], check=True)
            rows = {line.split("\t")[0].split("/")[1]: line.split("\t") for line in out.read_text().splitlines()[1:]}
            self.assertEqual(rows["ses-01"][5], "0")                  # identity is the best rotation
            self.assertAlmostEqual(float(rows["ses-01"][6]), 0.0, places=3)
            self.assertNotEqual(rows["ses-02"][5], "0")               # the turned image prefers another rotation
            self.assertGreater(float(rows["ses-02"][6]), 0.3)


if __name__ == "__main__":
    unittest.main()
