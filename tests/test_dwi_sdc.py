"""Synthetic BIDS checks for the portable diffusion QC adapter."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import tempfile
import unittest


# auto_qc.py imports nibabel and numpy at load time; they come with the diffusion tool environment.
if not all(importlib.util.find_spec(name) for name in ("nibabel", "numpy")):
    raise unittest.SkipTest("nibabel and numpy are supplied by the diffusion tool environment")

SCRIPT = Path(__file__).resolve().parents[1] / "pipelines/dwi/generic/auto_qc.py"
SPEC = importlib.util.spec_from_file_location("unifiedneuroprep_dwi_auto_qc_test", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class DiffusionSDCTest(unittest.TestCase):
    def test_fieldmap_and_reverse_phase_encoding_are_found(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            visit = bids / "sub-01" / "ses-1"
            dwi = visit / "dwi"
            fmap = visit / "fmap"
            dwi.mkdir(parents=True)
            fmap.mkdir()
            (dwi / "sub-01_ses-1_run-1_dwi.nii.gz").write_bytes(b"test")
            (dwi / "sub-01_ses-1_run-2_dwi.nii.gz").write_bytes(b"test")
            (dwi / "sub-01_ses-1_run-1_dwi.json").write_text(json.dumps({
                "PhaseEncodingDirection": "j", "B0FieldSource": "fmap-a"}))
            (dwi / "sub-01_ses-1_run-2_dwi.json").write_text(json.dumps({
                "PhaseEncodingDirection": "j-"}))
            (fmap / "sub-01_ses-1_epi.json").write_text(json.dumps({
                "B0FieldIdentifier": "fmap-a",
                "IntendedFor": "ses-1/dwi/sub-01_ses-1_run-1_dwi.nii.gz"}))
            sources, problems = MODULE.sdc_evidence(bids, "sub-01_ses-1_run-1_space-ACPC")
            self.assertEqual(problems, [])
            # IntendedFor field map + reverse phase-encoded run; the B0FieldIdentifier link is not a QSIPrep source
            self.assertEqual(sources, ["fieldmap sub-01_ses-1_epi.json",
                                       "reverse phase-encoded DWI sub-01_ses-1_run-2_dwi.nii.gz"])

    def test_b0field_only_link_is_no_source(self):
        """QSIPrep 1.1.1 finds field maps by IntendedFor only: a B0FieldSource link expects no correction."""
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            visit = bids / "sub-01" / "ses-1"
            (visit / "dwi").mkdir(parents=True)
            (visit / "fmap").mkdir()
            (visit / "dwi/sub-01_ses-1_dwi.nii.gz").write_bytes(b"test")
            (visit / "dwi/sub-01_ses-1_dwi.json").write_text(json.dumps({
                "PhaseEncodingDirection": "j", "B0FieldSource": "fmap-a"}))
            (visit / "fmap/sub-01_ses-1_dir-PA_epi.json").write_text(json.dumps({
                "B0FieldIdentifier": "fmap-a", "PhaseEncodingDirection": "j-"}))
            self.assertEqual(MODULE.sdc_evidence(bids, "sub-01_ses-1_space-ACPC"), ([], []))

    def test_sessionless_run_does_not_require_fmap(self):
        with tempfile.TemporaryDirectory() as tmp:
            bids = Path(tmp)
            dwi = bids / "sub-01" / "dwi"
            dwi.mkdir(parents=True)
            (dwi / "sub-01_dwi.nii").write_bytes(b"test")
            sources, problems = MODULE.sdc_evidence(bids, "sub-01_space-ACPC")
            self.assertEqual((sources, problems), ([], []))


if __name__ == "__main__":
    unittest.main()
