"""Input validation should catch cheap but consequential failures before processing."""
import gzip
import json
from pathlib import Path
import struct
import tempfile
import unittest

from unifiedneuroprep.preflight import check_dwi, check_image


def write_nifti(path: Path, volumes: int, orientation: bool = True):
    header = bytearray(352)
    struct.pack_into("<I", header, 0, 348)
    struct.pack_into("<8h", header, 40, 4, 2, 2, 2, volumes, 1, 1, 1)
    struct.pack_into("<8f", header, 76, 1, 2, 2, 2, 2, 1, 1, 1)
    struct.pack_into("<2h", header, 252, 1 if orientation else 0, 0)
    with gzip.open(path, "wb") as stream:
        stream.write(header)


class PreflightTests(unittest.TestCase):
    def test_short_bold_and_missing_orientation(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sub-01_task-rest_bold.nii.gz"
            write_nifti(path, 20, orientation=False)
            issues = " ".join(check_image(path, min_volumes=35))
            self.assertIn("orientation", issues)
            self.assertIn("at least 35", issues)

    def test_dwi_gradient_count_and_b0(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "sub-01_dwi.nii.gz"
            write_nifti(path, 8)
            path.with_suffix("").with_suffix(".bval").write_text("1000 " * 7)
            path.with_suffix("").with_suffix(".bvec").write_text("0 " * 7 + "\n" + "1 " * 7 + "\n" + "0 " * 7)
            issues = " ".join(check_dwi(path))
            self.assertIn("no b0", issues)
            self.assertIn("7 entries for 8", issues)

    def test_dwi_inherited_metadata_and_gradient_advisory(self):
        with tempfile.TemporaryDirectory() as temporary:
            bids = Path(temporary)
            folder = bids / "sub-01" / "ses-1" / "dwi"
            folder.mkdir(parents=True)
            image = folder / "sub-01_ses-1_dwi.nii.gz"
            write_nifti(image, 8)
            image.with_name("sub-01_ses-1_dwi.bval").write_text("0 " + "1000 " * 7)
            image.with_name("sub-01_ses-1_dwi.bvec").write_text(
                "0 " + "1 " * 7 + "\n" + "0 " * 8 + "\n" + "0 " * 8)
            (bids / "dwi.json").write_text(json.dumps({"PhaseEncodingDirection": "j",
                                                       "TotalReadoutTime": .05}))
            notes = []
            self.assertEqual(check_dwi(image, bids=bids, advisories=notes), [])
            self.assertEqual(notes, [])
            (bids / "dwi.json").write_text('{"PhaseEncodingDirection": "j", bad}')
            issues = " ".join(check_dwi(image, bids=bids))
            self.assertIn("invalid BIDS metadata", issues)
            self.assertIn("PhaseEncodingDirection", issues)


if __name__ == "__main__":
    unittest.main()
