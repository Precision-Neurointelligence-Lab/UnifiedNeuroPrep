"""Package checksums, the standalone verify.py and './run.sh verify': match, changed, missing, extra, no manifest."""
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep.cli import main
from unifiedneuroprep.package import package_project
from unifiedneuroprep.reproducibility import reproducibility_line
from unifiedneuroprep.verify_package import verify


def _fake_output(output: Path, modality: str = "smri") -> None:
    features = output / modality / "features"
    features.mkdir(parents=True)
    (features / "sub-01_aseg.csv").write_text("measure,value\nBrainSegVol,1234\n", encoding="utf-8")
    image = output / modality / "derivatives" / "sub-01" / "anat" / "sub-01_T1w.nii.gz"
    image.parent.mkdir(parents=True)
    image.write_bytes(bytes(range(256)) * 64)
    os.symlink("sub-01/anat/sub-01_T1w.nii.gz", output / modality / "derivatives" / "latest_T1w.nii.gz")


def _run_script(script: Path, *args: str, cwd: Path | None = None) -> tuple[int, dict]:
    """Run verify.py isolated (-I: no user site, no current-folder imports), as a collaborator without UNP would."""
    done = subprocess.run([sys.executable, "-I", str(script), *args, "--json"], cwd=cwd,
                          capture_output=True, text=True, timeout=120)
    return done.returncode, json.loads(done.stdout)


class VerifyTests(unittest.TestCase):
    def setUp(self):
        self._temporary = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary.name)
        self.output = self.root / "out"
        _fake_output(self.output)
        with patch("sys.stdout", new_callable=io.StringIO) as printed:
            self.archive, = package_project(SimpleNamespace(name="Example", output=self.output,
                                                            modalities=("smri",)))
        self.printed = printed.getvalue()
        self.folder = self.archive.parent
        self.manifest = json.loads((self.folder / "manifest.json").read_text())

    def tearDown(self):
        self._temporary.cleanup()

    def _unpack(self) -> Path:
        target = self.root / "unpacked"
        with tarfile.open(self.archive) as bundle:
            bundle.extractall(target, filter="data")
        return target

    def test_package_carries_checksums_script_and_flag(self):
        with tarfile.open(self.archive) as bundle:
            names = bundle.getnames()
            checksums = json.load(bundle.extractfile("checksums.json"))
            script = bundle.extractfile("verify.py").read()
        self.assertEqual(names[-2:], ["verify.py", "checksums.json"])
        paths = {entry["path"]: entry for entry in checksums["files"]}
        self.assertIn("verify.py", paths)
        self.assertNotIn("checksums.json", paths)
        image = self.output / "smri/derivatives/sub-01/anat/sub-01_T1w.nii.gz"
        entry = paths["smri/derivatives/sub-01/anat/sub-01_T1w.nii.gz"]
        self.assertEqual(entry["sha256"], hashlib.sha256(image.read_bytes()).hexdigest())
        self.assertEqual(entry["size"], image.stat().st_size)
        self.assertEqual(checksums["links"], [{"path": "smri/derivatives/latest_T1w.nii.gz",
                                               "target": "sub-01/anat/sub-01_T1w.nii.gz"}])
        self.assertEqual(script, (self.folder / "verify.py").read_bytes())
        integrity = self.manifest["integrity"]
        self.assertTrue(integrity["verified"])
        self.assertEqual(integrity["files"], len(checksums["files"]))
        with tarfile.open(self.archive) as bundle:
            data = bundle.extractfile("checksums.json").read()
        self.assertEqual(integrity["checksums_sha256"], hashlib.sha256(data).hexdigest())
        self.assertEqual(self.manifest["sha256"], hashlib.sha256(self.archive.read_bytes()).hexdigest())
        self.assertTrue(self.manifest["reproducibility"]["integrity_verified"])
        self.assertIn(", integrity verified", self.printed)
        self.assertEqual(reproducibility_line("smri", {"level": 3, "label": "pinned"}), "smri   reproducibility 3/5 pinned")

    def test_script_matches_tar_and_unpacked_folder(self):
        code, report = _run_script(self.folder / "verify.py")  # default: the folder with the .tar and manifest
        self.assertEqual((code, report["status"], report["kind"]), (0, "match", "archive"))
        self.assertTrue(report["archive"]["match"])
        code, report = _run_script(self.folder / "verify.py", str(self.archive))
        self.assertEqual(code, 0)
        unpacked = self._unpack()
        code, report = _run_script(unpacked / "verify.py", cwd=unpacked)
        self.assertEqual((code, report["status"], report["kind"]), (0, "match", "folder"))
        self.assertEqual(report["matched"], report["files"])

    def test_changed_missing_and_extra_files(self):
        unpacked = self._unpack()
        script = unpacked / "verify.py"
        table = unpacked / "smri/features/sub-01_aseg.csv"
        original = table.read_bytes()
        table.write_bytes(original.replace(b"1234", b"4321"))  # same size, different content
        code, report = _run_script(script)
        self.assertEqual(code, 1)
        self.assertEqual(report["changed"], [{"path": "smri/features/sub-01_aseg.csv", "reason": "SHA-256 differs"}])
        table.write_bytes(original)
        (unpacked / "qc_summary.json").unlink()
        code, report = _run_script(script)
        self.assertEqual((code, report["status"], report["missing"]), (2, "incomplete", ["qc_summary.json"]))
        (unpacked / "smri/notes.txt").write_text("added later\n")
        code, report = _run_script(script)
        self.assertEqual((code, report["status"], report["extra"]), (1, "mismatch", ["smri/notes.txt"]))
        link = unpacked / "smri/derivatives/latest_T1w.nii.gz"
        link.unlink()
        os.symlink("elsewhere.nii.gz", link)
        self.assertIn("link target", verify(str(unpacked))["changed"][0]["reason"])

    def test_unpacked_beside_archive_ignores_archive_and_manifest(self):
        with tarfile.open(self.archive) as bundle:
            bundle.extractall(self.folder, filter="data")
        report = verify(str(self.folder))
        self.assertEqual((report["exit_code"], report["kind"]), (0, "folder"), report)
        self.assertTrue(any("ignored the archive" in note for note in report["notes"]))

    def test_no_checksums_is_incomplete(self):
        unpacked = self._unpack()
        (unpacked / "checksums.json").unlink()
        code, report = _run_script(unpacked / "verify.py")
        self.assertEqual((code, report["status"]), (2, "incomplete"))
        empty = self.root / "empty"
        empty.mkdir()
        self.assertEqual(main(["verify", str(empty)]), 2)

    def test_size_only_entries_are_incomplete(self):
        unpacked = self._unpack()
        record = json.loads((unpacked / "checksums.json").read_text())
        record["files"][0].pop("sha256")
        (unpacked / "checksums.json").write_text(json.dumps(record))
        report = verify(str(unpacked))
        self.assertEqual((report["exit_code"], report["size_only"]), (2, [record["files"][0]["path"]]))
        self.assertTrue(any("size-only" in note for note in report["notes"]))

    def test_tampered_tar_is_mismatch(self):
        data = bytearray(self.archive.read_bytes())
        start = data.find(bytes(range(256)))
        data[start] ^= 0xFF
        self.archive.write_bytes(bytes(data))
        code, report = _run_script(self.folder / "verify.py", str(self.archive))
        self.assertEqual(code, 1)
        self.assertFalse(report["archive"]["match"])
        self.assertEqual([item["path"] for item in report["changed"]],
                         ["smri/derivatives/sub-01/anat/sub-01_T1w.nii.gz"])
        # The same tar without its manifest.json: the per-file check alone still finds the change.
        copy = self.root / "copy.tar"
        copy.write_bytes(bytes(data))
        self.assertEqual(verify(str(copy))["exit_code"], 1)

    def test_older_package_without_checksums(self):
        old = self.root / "old"
        old.mkdir()
        archive = old / "Old_smri.tar"
        with tarfile.open(archive, "w") as bundle:
            bundle.add(self.output / "smri", arcname="smri")
        digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        (old / "manifest.json").write_text(json.dumps({"archive": archive.name, "sha256": digest}))
        report = verify(str(old))
        self.assertEqual(report["exit_code"], 0, report)
        self.assertTrue(any("older package" in note for note in report["notes"]))
        (old / "manifest.json").write_text(json.dumps({"archive": archive.name, "sha256": "0" * 64}))
        self.assertEqual(verify(str(archive))["exit_code"], 1)
        (old / "manifest.json").unlink()
        self.assertEqual(verify(str(archive))["exit_code"], 2)

    def test_cli_verify_json_and_packages_folder(self):
        with patch("sys.stdout", new_callable=io.StringIO) as printed:
            self.assertEqual(main(["verify", str(self.archive), "--json"]), 0)
        self.assertEqual(json.loads(printed.getvalue())["status"], "match")
        _fake_output(self.output, "dwi")
        with patch("sys.stdout", new_callable=io.StringIO):
            package_project(SimpleNamespace(name="Example", output=self.output, modalities=("smri", "dwi")))
        packages = self.output / "packages"
        with patch("sys.stdout", new_callable=io.StringIO) as printed:
            self.assertEqual(main(["verify", str(packages)]), 0)
        self.assertIn("MATCH", printed.getvalue())
        (packages / "dwi" / "manifest.json").write_text(
            (packages / "dwi" / "manifest.json").read_text().replace(
                json.loads((packages / "dwi" / "manifest.json").read_text())["sha256"], "f" * 64))
        with patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(main(["verify", str(packages)]), 1)

    def test_shareable_package_verifies(self):
        bids = self.root / "bids"
        bids.mkdir()
        (self.output / "smri/logs").mkdir()
        (self.output / "smri/logs/run.log").write_text(f"input {bids}\noutput {self.output}\n")
        project = SimpleNamespace(name="Example", output=self.output, bids=bids, modalities=("smri",))
        with patch("sys.stdout", new_callable=io.StringIO):
            archive, = package_project(project, shareable=True)
        manifest = json.loads((archive.parent / "manifest.json").read_text())
        self.assertIn("smri/logs/run.log", manifest["rewritten_sha256"])
        self.assertTrue(manifest["integrity"]["verified"])
        with tarfile.open(archive) as bundle:
            listed = {entry["path"]: entry["sha256"] for entry in json.load(bundle.extractfile("checksums.json"))["files"]}
        for name, digest in manifest["rewritten_sha256"].items():
            self.assertEqual(listed[name], digest, name)
        code, report = _run_script(archive.parent / "verify.py", str(archive))
        self.assertEqual(code, 0, report)


if __name__ == "__main__":
    unittest.main()
