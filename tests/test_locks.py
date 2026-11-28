"""One writer at a time for project-level outputs (locks.py): two collections or packagings of the same project at
once (a finish job and ./run.sh qc, two finish jobs) give the same tables as one, and never share a temporary name."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from unittest.mock import patch

from unifiedneuroprep import locks, scheduler
from unifiedneuroprep.leftout import _write_tsv
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import write_qc
from unifiedneuroprep.web import create_project

SRC = Path(__file__).resolve().parents[1] / "src"


def _project(root: Path):
    bids = root / "bids"
    for subject in ("sub-01", "sub-02"):
        anat = bids / subject / "ses-1" / "anat"
        anat.mkdir(parents=True)
        (anat / f"{subject}_ses-1_FLAIR.nii.gz").write_bytes(b"x")
        (anat / f"{subject}_ses-1_T1w.nii.gz").write_bytes(b"x")
    (bids / "dataset_description.json").write_text('{"Name": "x", "BIDSVersion": "1.8.0"}')
    config = root / "project.toml"
    create_project({"project": str(config), "bids": str(bids), "output": str(root / "out"), "name": "Study",
                    "modalities": ["flair"]})
    project = load_project(config)
    qc = project.output / "flair/derivatives/sub-01/qc"
    qc.mkdir(parents=True)
    (qc / "qc_metrics.json").write_text(json.dumps({"checks": {"t1_mni_brain_overlap": "WARN - inspect"},
                                                   "metrics": {}}))
    for index in range(40):
        (project.output / f"flair/derivatives/sub-01/file_{index:02d}.csv").write_text("a,b\n1,2\n")
    return config, project


def _child(code: str, *args: str) -> subprocess.Popen:
    env = {**os.environ, "PYTHONPATH": str(SRC)}
    return subprocess.Popen([sys.executable, "-c", textwrap.dedent(code), *args], env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)


HOLD = """
    import sys, time
    from types import SimpleNamespace
    from unifiedneuroprep.locks import project_lock
    with project_lock(SimpleNamespace(output=sys.argv[1]), "collect"):
        print("held", flush=True)
        time.sleep(float(sys.argv[2]))
"""


@unittest.skipIf(locks.fcntl is None, "no fcntl on this platform")
class LockTest(unittest.TestCase):
    def test_temporary_names_are_hidden_and_unique(self):
        path = Path("/x/out/flair/left_out.tsv")
        names = {locks.temporary_path(path) for _ in range(50)}
        self.assertEqual(len(names), 50)
        for name in names:
            self.assertEqual(name.parent, path.parent)
            self.assertTrue(name.name.startswith(".left_out.tsv.") and name.name.endswith(".part"), name)

    def test_lock_is_reentrant_in_one_thread_and_exclusive_between_processes(self):
        with tempfile.TemporaryDirectory() as tmp:
            project = type("P", (), {"output": Path(tmp)})()
            with locks.project_lock(project, "collect") as path:
                with locks.project_lock(project, "collect") as again:  # package -> QC summary: no self-wait
                    self.assertEqual(path, again)
                self.assertEqual(path, Path(tmp) / ".unifiedneuroprep" / "collect.lock")
                child = _child("""
                    import sys
                    from types import SimpleNamespace
                    from unifiedneuroprep.locks import LockTimeout, project_lock
                    try:
                        with project_lock(SimpleNamespace(output=sys.argv[1]), "collect", wait=0.5):
                            print("got it")
                    except LockTimeout as exc:
                        print("timeout:", exc)
                """, tmp)
                out, err = child.communicate(timeout=60)
                self.assertIn("timeout: another run still holds", out)
                self.assertIn("another run is writing the collect outputs", err)
            child = _child("""
                import sys
                from types import SimpleNamespace
                from unifiedneuroprep.locks import project_lock
                with project_lock(SimpleNamespace(output=sys.argv[1]), "collect", wait=0.5):
                    print("got it")
            """, tmp)
            self.assertEqual(child.communicate(timeout=60)[0].strip(), "got it")

    def test_second_writer_waits_for_the_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            holder = _child(HOLD, tmp, "1.5")
            self.assertEqual(holder.stdout.readline().strip(), "held")
            start = time.monotonic()
            with locks.project_lock(type("P", (), {"output": Path(tmp)})(), "collect", wait=60):
                waited = time.monotonic() - start
            holder.communicate(timeout=60)
            self.assertGreater(waited, 0.5)

    def test_concurrent_table_writers_give_the_same_table_as_one(self):
        fields = ("participant_id", "session_id", "reason")
        rows = [{"participant_id": f"sub-{index:03d}", "session_id": "ses-1", "reason": "x" * 200}
                for index in range(300)]
        with tempfile.TemporaryDirectory() as tmp:
            one, many = Path(tmp) / "one.tsv", Path(tmp) / "many.tsv"
            _write_tsv(one, fields, rows)
            errors = []

            def writer():
                try:
                    for _ in range(20):
                        _write_tsv(many, fields, rows)
                except Exception as exc:  # noqa: BLE001 - collected for the assertion
                    errors.append(exc)

            threads = [threading.Thread(target=writer) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
            self.assertEqual(errors, [])
            self.assertEqual(many.read_bytes(), one.read_bytes())
            self.assertEqual(sorted(path.name for path in Path(tmp).iterdir()), ["many.tsv", "one.tsv"])

    def test_two_concurrent_qc_collections_match_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            config, project = _project(Path(tmp))
            write_qc(project)
            names = ("qc_summary.json", "flair/products.csv", "flair/left_out.tsv")
            single = {name: (project.output / name).read_bytes() for name in names}
            code = """
                import sys
                from pathlib import Path
                from unifiedneuroprep.project import load_project
                from unifiedneuroprep.qc import write_qc
                project = load_project(Path(sys.argv[1]))
                for _ in range(4):
                    write_qc(project)
            """
            children = [_child(code, str(config)) for _ in range(3)]
            for child in children:
                out, err = child.communicate(timeout=300)
                self.assertEqual(child.returncode, 0, err)
            for name in names:
                self.assertEqual((project.output / name).read_bytes(), single[name], name)
            leftovers = [path for path in project.output.rglob("*.part")]
            self.assertEqual(leftovers, [])

    def test_finish_leaves_tables_and_packages_to_the_run_that_holds_the_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, project = _project(Path(tmp))
            holder = _child(HOLD, str(project.output), "5")
            self.assertEqual(holder.stdout.readline().strip(), "held")
            try:
                with patch.object(locks, "WAIT_SECONDS", 0.3), \
                        patch("unifiedneuroprep.package.package_project") as package, \
                        patch.object(scheduler, "_collect_steps") as collect:
                    scheduler._final_steps(project, lambda *_: None)
                package.assert_not_called()
                collect.assert_not_called()
                log = (project.output / "logs" / "processing_log.md")
                text = log.read_text() if log.is_file() else ""
                self.assertIn("route tables, QC and packages not written", text)
            finally:
                holder.kill()
                holder.communicate(timeout=60)


if __name__ == "__main__":
    unittest.main()
