"""skills/dwi-preprocessing/scripts/check_dwi_inputs.py: header orientation check (standard library only)."""
from __future__ import annotations

import gzip
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/dwi-preprocessing/scripts/check_dwi_inputs.py"


def write_nifti(path: Path, volumes: int, qform_code: int, sform_code: int) -> None:
    header = bytearray(352)
    header[0:4] = struct.pack("<i", 348)
    header[40:56] = struct.pack("<8h", 4, 4, 4, 4, volumes, 1, 1, 1)
    header[70:72] = struct.pack("<h", 16)
    header[76:108] = struct.pack("<8f", 1, 2, 2, 2, 1, 1, 1, 1)
    header[108:112] = struct.pack("<f", 352)
    header[252:256] = struct.pack("<2h", qform_code, sform_code)
    header[344:348] = b"n+1\0"
    with gzip.open(path, "wb") as stream:
        stream.write(bytes(header) + bytes(4 * 4 * 4 * volumes * 4))


class DwiSkillOrientationTest(unittest.TestCase):
    def test_missing_orientation_is_an_error_for_dwi_and_t1w(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            for subject, code in (("sub-01", 1), ("sub-02", 0)):
                (bids / subject / "dwi").mkdir(parents=True)
                (bids / subject / "anat").mkdir()
                write_nifti(bids / subject / "anat" / f"{subject}_T1w.nii.gz", 1, code, 0)
                write_nifti(bids / subject / "dwi" / f"{subject}_dwi.nii.gz", 8, 0, code)
                (bids / subject / "dwi" / f"{subject}_dwi.bval").write_text("0" + " 1000" * 7 + "\n")
                (bids / subject / "dwi" / f"{subject}_dwi.bvec").write_text(("0" + " 1" * 7 + "\n") * 3)
                (bids / subject / "dwi" / f"{subject}_dwi.json").write_text(
                    '{"PhaseEncodingDirection": "j-", "TotalReadoutTime": 0.05}')
            result = subprocess.run([sys.executable, "-I", str(SCRIPT), str(bids)], capture_output=True, text=True)
            flagged = [line.split("\t") for line in result.stdout.splitlines() if "\tno_orientation\t" in line]
            self.assertEqual(result.returncode, 1)
            self.assertEqual(sorted(Path(row[3]).name for row in flagged), ["sub-02_T1w.nii.gz", "sub-02_dwi.nii.gz"])
            self.assertTrue(all(row[0] == "ERROR" and row[2] == "sub-02" for row in flagged))


if __name__ == "__main__":
    unittest.main()
