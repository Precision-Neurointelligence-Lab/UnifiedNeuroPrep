"""Files cut short by a kill (pipelines/common/check_partial_files.py), the fMRIPrep visit resume and the QSIPrep
transform check that use it, and the self-contained skill copies of the checker."""
from pathlib import Path
import gzip
import importlib.util
import io
import json
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep.fmriprep_visits import partial_files_checker, prepare_resume

REPO = Path(__file__).resolve().parents[1]
CHECKER = REPO / "pipelines/common/check_partial_files.py"
SKILL_COPIES = [REPO / "skills/mri-preprocessing/scripts/check_partial_files.py",
                REPO / "skills/dwi-preprocessing/scripts/check_partial_files.py"]
XFM = "_from-MNI152NLin2009cAsym_to-ACPC_mode-image_xfm.h5"

HAVE_H5PY = importlib.util.find_spec("h5py") is not None


def hdf5_bytes(version: int = 0, payload: int = 4096, user_block: int = 0) -> bytes:
    """A minimal HDF5 file: a superblock whose stored end-of-file address equals the file length."""
    signature = b"\x89HDF\r\n\x1a\n"
    if version in (0, 1):
        head = 8 + 8 + 4 + 4 + (4 if version == 1 else 0) + 4 * 8
    else:
        head = 8 + 4 + 4 * 8 + 4
    eof = head + payload            # relative to the base address (the superblock)
    base = user_block
    if version in (0, 1):
        block = bytes([version, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HH", 4, 16) + struct.pack("<I", 0)
        if version == 1:
            block += struct.pack("<HH", 32, 0)
        block += struct.pack("<QQQQ", base, 0xFFFFFFFFFFFFFFFF, eof, 0xFFFFFFFFFFFFFFFF)
    else:
        block = bytes([version, 8, 8, 0]) + struct.pack("<QQQQ", base, 0xFFFFFFFFFFFFFFFF, eof, 48) + b"\0" * 4
    data = signature + block
    assert len(data) == head
    return b"\0" * user_block + data + b"\1" * payload


def nifti1_bytes(shape=(4, 4, 3), bitpix: int = 16) -> bytes:
    header = bytearray(348)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, len(shape), *shape, *([1] * (7 - len(shape))))
    struct.pack_into("<h", header, 70, 4)
    struct.pack_into("<h", header, 72, bitpix)
    struct.pack_into("<f", header, 108, 352.0)
    header[344:348] = b"n+1\0"
    voxels = 1
    for size in shape:
        voxels *= size
    return bytes(header) + b"\0" * 4 + b"\2" * (voxels * bitpix // 8)


def gzip_bytes(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with gzip.GzipFile(fileobj=buffer, mode="wb", mtime=0) as stream:
        stream.write(data)
    return buffer.getvalue()


GII = b'<?xml version="1.0" encoding="UTF-8"?>\n<GIFTI Version="1.0" NumberOfDataArrays="0"></GIFTI>\n'


class CheckerTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.checker = partial_files_checker()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name: str, data: bytes) -> Path:
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_hdf5_superblock_versions_and_user_block(self):
        for version in (0, 1, 2, 3):
            data = hdf5_bytes(version)
            whole = self.write(f"v{version}.h5", data)
            cut = self.write(f"v{version}_cut.h5", data[:-1])
            self.assertIsNone(self.checker.check(str(whole)), version)
            self.assertIn("truncated HDF5", self.checker.check(str(cut)), version)
        data = hdf5_bytes(0, user_block=512)
        self.assertIsNone(self.checker.check(str(self.write("ub.h5", data))))
        self.assertIn("truncated HDF5", self.checker.check(str(self.write("ub_cut.h5", data[:-100]))))
        self.assertEqual(self.checker.check(str(self.write("junk.h5", b"x" * 2048))), "no HDF5 signature")

    @unittest.skipUnless(HAVE_H5PY, "h5py is not installed")
    def test_hdf5_written_by_h5py(self):
        import h5py
        import numpy
        path = self.root / "real.h5"
        with h5py.File(path, "w") as handle:
            handle["x"] = numpy.arange(200000, dtype="f8")
        self.assertIsNone(self.checker.check(str(path)))
        data = path.read_bytes()
        cut = self.write("real_cut.h5", data[:int(len(data) * 0.7)])
        self.assertIn("truncated HDF5", self.checker.check(str(cut)))

    def test_gzip_nifti_gifti_json_and_empty_files(self):
        nii = nifti1_bytes()
        gz = gzip_bytes(nii)
        cases = {
            "ok.nii.gz": (gz, None), "cut.nii.gz": (gz[:len(gz) // 2], "gzip stream broken"),
            "ok.mgz": (gzip_bytes(b"volume" * 100), None), "cut.mgz": (gzip_bytes(b"volume" * 100)[:-6],
                                                                       "gzip stream broken"),
            "ok.nii": (nii, None), "cut.nii": (nii[:-10], "truncated NIfTI"),
            "short_header.nii": (nii[:200], "NIfTI header cut short"),
            "ok.surf.gii": (GII, None), "cut.surf.gii": (GII[:40], "GIfTI XML does not parse"),
            "ok.json": (b'{"a": 1}', None), "cut.json": (b'{"a": ', "JSON does not parse"),
            "empty.json": (b"", "empty file"), "empty.h5": (b"", "empty file"),
        }
        for name, (data, expected) in cases.items():
            problem = self.checker.check(str(self.write(name, data)))
            if expected is None:
                self.assertIsNone(problem, name)
            else:
                self.assertIsNotNone(problem, name)
                self.assertIn(expected, problem, name)
        # Other file types are not judged, even when empty.
        self.assertIsNone(self.checker.check(str(self.write("table.tsv", b""))))

    def test_command_line_remove_only_broken_files(self):
        intact = [self.write("out/sub-01/anat/a_xfm.h5", hdf5_bytes()),
                  self.write("out/sub-01/anat/b.nii.gz", gzip_bytes(nifti1_bytes())),
                  self.write("out/sub-01/anat/c.json", b"{}"),
                  self.write("out/sub-01/anat/d.tsv", b"")]
        broken = [self.write("out/sub-01/anat/e_xfm.h5", hdf5_bytes()[:-500]),
                  self.write("out/sub-01/anat/f.surf.gii", GII[:30])]
        skipped = self.write("out/sourcedata/freesurfer/sub-01/mri/g.mgz", b"cut")
        report = subprocess.run([sys.executable, str(CHECKER), str(self.root / "out"), "--exclude-dir", "sourcedata"],
                                capture_output=True, text=True)
        self.assertEqual(report.returncode, 3)
        self.assertEqual(report.stdout.count("BROKEN "), 2)
        self.assertIn("5 files checked, 2 broken", report.stdout)
        self.assertTrue(all(path.exists() for path in broken))  # no --remove: nothing deleted
        removed = subprocess.run([sys.executable, str(CHECKER), "--remove", "--quiet", "--exclude-dir", "sourcedata",
                                  str(self.root / "out")], capture_output=True, text=True)
        self.assertEqual(removed.returncode, 3)
        self.assertIn("-> removed", removed.stdout)
        self.assertFalse(any(path.exists() for path in broken))
        self.assertTrue(all(path.exists() for path in intact))
        self.assertTrue(skipped.exists())
        clean = subprocess.run([sys.executable, str(CHECKER), "--quiet", str(self.root / "out"),
                                "--exclude-dir", "sourcedata"], capture_output=True, text=True)
        self.assertEqual((clean.returncode, clean.stdout), (0, ""))

    def test_skill_copies_match_the_shared_checker(self):
        for copy in SKILL_COPIES:
            self.assertEqual(copy.read_bytes(), CHECKER.read_bytes(), f"{copy} differs from {CHECKER}")


class VisitResumeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, path: Path, data: bytes) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def test_private_run_folder_loses_cut_files_but_keeps_sourcedata(self):
        run = self.root / "runs/sub-01_ses-1"
        anat = run / "sub-01/ses-1/anat"
        good = self.write(anat / "sub-01_ses-1_from-MNI152NLin6Asym_to-T1w_mode-image_xfm.h5", hdf5_bytes())
        cut = self.write(anat / "sub-01_ses-1_from-MNI152NLin2009cAsym_to-T1w_mode-image_xfm.h5",
                         hdf5_bytes(payload=90000)[:60000])
        sphere = self.write(anat / "sub-01_ses-1_hemi-L_desc-msm_sphere.surf.gii", GII[:50])
        description = self.write(run / "dataset_description.json", b'{"Name": "x"')
        fs_volume = run / "sourcedata/freesurfer/sub-01_ses-1/mri/orig/001.mgz"
        self.write(fs_volume, gzip_bytes(b"volume"))
        fs_json = self.write(run / "sourcedata/freesurfer/sub-01_ses-1/scripts/cut.json", b"{")
        log_json = self.write(run / "logs/run.json", b"{")
        removed = prepare_resume(run, "sub-01", "ses-1")
        self.assertEqual(sorted(Path(item.split(" (")[0]).name for item in removed),
                         sorted(path.name for path in (cut, sphere, description)))
        self.assertTrue(any("truncated HDF5" in item for item in removed))
        self.assertFalse(cut.exists() or sphere.exists() or description.exists())
        self.assertTrue(good.exists() and fs_volume.exists() and fs_json.exists() and log_json.exists())

    def test_shared_folder_checks_only_this_subject(self):
        derivatives = self.root / "derivatives"
        mine = self.write(derivatives / "sub-01/anat/sub-01_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5",
                          hdf5_bytes()[:-1])
        other = self.write(derivatives / "sub-02/anat/sub-02_from-T1w_to-MNI152NLin6Asym_mode-image_xfm.h5",
                           hdf5_bytes()[:-1])
        top = self.write(derivatives / "dataset_description.json", b"{")
        removed = prepare_resume(derivatives, "sub-01", "", shared=True)
        self.assertEqual([Path(item.split(" (")[0]) for item in removed], [mine])
        self.assertTrue(other.exists() and top.exists())

    def test_missing_subject_folder_is_a_no_op(self):
        run = self.root / "runs/sub-01_ses-1"
        stray = self.write(run / "dataset_description.json", b"{")
        self.assertEqual(prepare_resume(run, "sub-01", "ses-1"), [])
        self.assertTrue(stray.exists())


class QsiprepTransformTests(unittest.TestCase):
    def test_cut_transform_makes_outputs_incomplete(self):
        from unifiedneuroprep.local import _native_products
        with tempfile.TemporaryDirectory() as temporary:
            derivatives = Path(temporary)
            dwi = derivatives / "sub-01/ses-1/dwi"
            dwi.mkdir(parents=True)
            (dwi / "sub-01_ses-1_space-ACPC_desc-preproc_dwi.nii.gz").write_bytes(b"d")
            (derivatives / "sub-01.html").write_text("report")
            self.assertEqual(_native_products("dwi", derivatives, "sub-01", "rest", ("ses-1",)), [])
            transform = derivatives / "sub-01/anat" / f"sub-01{XFM}"
            transform.parent.mkdir(parents=True)
            transform.write_bytes(hdf5_bytes())
            self.assertEqual(_native_products("dwi", derivatives, "sub-01", "rest", ("ses-1",)), [])
            transform.write_bytes(hdf5_bytes()[:-100])
            missing = _native_products("dwi", derivatives, "sub-01", "rest", ("ses-1",))
            self.assertEqual(len(missing), 1)
            self.assertIn("QSIPrep MNI transform cut short", missing[0])

    def test_qsiprep_runs_again_after_removing_a_cut_transform(self):
        from unifiedneuroprep import dwi_recon, local
        from unifiedneuroprep.inventory import Session
        from unifiedneuroprep.project import load_project
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            anat = root / "bids/sub-01/ses-1/anat"
            anat.mkdir(parents=True)
            (anat / "sub-01_ses-1_T1w.nii.gz").write_bytes(b"t1")
            (root / "bids/sub-01/ses-1/dwi").mkdir()
            (root / "bids/sub-01/ses-1/dwi/sub-01_ses-1_dwi.nii.gz").write_bytes(b"dwi")
            config = root / "project.toml"
            config.write_text('[project]\nname = "Example"\nbids = "bids"\noutput = "out"\nmodalities = ["dwi"]\n'
                              '[images]\nqsiprep = "prep:test"\n')
            project = load_project(config)
            output = project.output / "dwi"
            derivatives = output / "derivatives"
            transform = derivatives / "sub-01/anat" / f"sub-01{XFM}"
            transform.parent.mkdir(parents=True)
            transform.write_bytes(hdf5_bytes()[:-100])
            seen = []

            def fake_run(command, log, record, detail, *rest):
                if detail["modality"] == "dwi":
                    seen.append(transform.exists())
                    folder = derivatives / "sub-01/ses-1/dwi"
                    folder.mkdir(parents=True, exist_ok=True)
                    (folder / "sub-01_ses-1_space-ACPC_desc-preproc_dwi.nii.gz").write_bytes(b"d")
                    (derivatives / "sub-01.html").write_text("r")
                    transform.write_bytes(hdf5_bytes())
                else:
                    out = Path(command[command.index("--out") + 1])
                    out.mkdir(parents=True, exist_ok=True)
                    (out / "sub-01_auto_qc.json").write_text("{}")
                detail["status"] = "complete"
                record.write_text(json.dumps(detail))
            rows = [Session("sub-01", "ses-1", True, False, True, False, False)]
            with patch.object(local, "requirements", return_value=([], "")), \
                 patch.object(local, "runtime", return_value="docker"), \
                 patch.object(local, "resources", return_value=(4, 8192)), \
                 patch.object(local, "_run", side_effect=fake_run), \
                 patch.object(local, "organize_route"), \
                 patch.object(dwi_recon, "run_subject_recon", return_value=[]):
                local.run_stage(project, "dwi", rows, output)
            self.assertEqual(seen, [False])  # removed before QSIPrep started
            record = json.loads((output / "qc/sub-01_dwi.json").read_text())
            self.assertEqual(len(record["removed_before_resume"]), 1)
            self.assertIn("truncated HDF5", record["removed_before_resume"][0])
            self.assertEqual(local._native_products("dwi", derivatives, "sub-01", "rest", ("ses-1",)), [])


if __name__ == "__main__":
    unittest.main()
