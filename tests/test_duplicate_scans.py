"""Duplicate scans over the whole dataset (lab pipeline lessons 164, 199, 203): src/unifiedneuroprep/duplicates.py and
its use by the plan, the runs and the tables of the fMRI, DWI, FLAIR and EEG routes. Toy BIDS trees with byte copies
within a visit, across sessions of a subject and across subjects, a whole-visit copy, a T1w-only copy, symlinks, EEG
raw files, defaced images with megabytes of leading zeros, the digest cache, a person's decisions, a copy no BIDS filter
can leave out and a copy in a file the route does not read."""
import csv
import gzip
import json
import os
from pathlib import Path
import shutil
import struct
import tempfile
import unittest
from unittest.mock import patch

from unifiedneuroprep import duplicates as dr
from unifiedneuroprep.inventory import discover
from unifiedneuroprep.leftout import write_left_out
from unifiedneuroprep.project import load_project
from unifiedneuroprep.workflow import make_plan

REPO = Path(__file__).resolve().parents[1]


def write_nii(path, seed, shape=(16, 16, 8, 4), zeros=0, gz=True, tr=2.0):
    """A minimal NIfTI-1 (int16) whose voxels follow `seed`; `zeros` leading zero bytes of voxel data."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    dim = [len(shape)] + list(shape) + [1] * (7 - len(shape))
    header = bytearray(348)
    struct.pack_into("<i", header, 0, 348)
    struct.pack_into("<8h", header, 40, *dim)
    struct.pack_into("<h", header, 70, 4)        # datatype int16
    struct.pack_into("<h", header, 72, 16)       # bitpix
    struct.pack_into("<8f", header, 76, 1, 2, 2, 2, tr, 1, 1, 1)
    struct.pack_into("<f", header, 108, 352)     # vox_offset
    struct.pack_into("<2h", header, 252, 1, 0)   # qform_code: the orientation is known
    header[344:348] = b"n+1\0"
    count = 1
    for size in shape:
        count *= size
    values = bytearray(b"\0" * zeros)
    value = seed
    while len(values) < count * 2:
        value = (value * 1103515245 + 12345) & 0x7FFF
        values += struct.pack("<h", value)
    data = bytes(header) + b"\0" * 4 + bytes(values[:count * 2])
    if gz:
        with gzip.open(str(path), "wb", compresslevel=1) as stream:
            stream.write(data)
    else:
        path.write_bytes(data)
    return path


def copy(source, target):
    Path(target).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(source), str(target))
    return Path(target)


def by_code(rows):
    return sorted((r["code"], Path(r["path"]).name, r["action"], r["level"]) for r in rows)


class DatasetDuplicatesTest(unittest.TestCase):
    """The comparison engine (port of the source pipeline's common/tests/test_duplicate_scans.py)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.b = self.root / "bids"

    def tearDown(self):
        self.tmp.cleanup()

    def items(self, kinds=("bold", "T1w")):
        out = []
        for path in sorted(self.b.rglob("*.nii.gz")) + sorted(self.b.rglob("*.edf")):
            subject = path.name.split("_")[0]
            session = "ses-" + path.name.split("_ses-")[1].split("_")[0] if "_ses-" in path.name else ""
            kind = path.name.split("_")[-1].split(".")[0]
            if kind in kinds:
                out.append((path, subject, session, kind))
        return out

    def test_no_duplicates(self):
        for i, (s, e) in enumerate([("01", "1"), ("01", "2"), ("02", "1")]):
            write_nii(self.b / f"sub-{s}/ses-{e}/func/sub-{s}_ses-{e}_task-rest_bold.nii.gz", 10 + i)
            write_nii(self.b / f"sub-{s}/ses-{e}/anat/sub-{s}_ses-{e}_T1w.nii.gz", 50 + i, (16, 16, 8))
        self.assertEqual(dr.dataset_duplicates(self.items(), {"bold"}), [])

    def test_within_session_cross_session_cross_subject(self):
        a = write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_run-1_bold.nii.gz", 1)
        copy(a, self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_run-2_bold.nii.gz")     # same visit
        write_nii(self.b / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz", 2, (16, 16, 8))
        copy(a, self.b / "sub-01/ses-2/func/sub-01_ses-2_task-rest_bold.nii.gz")           # other session
        write_nii(self.b / "sub-01/ses-2/func/sub-01_ses-2_task-rest_run-2_bold.nii.gz", 3)
        write_nii(self.b / "sub-01/ses-2/anat/sub-01_ses-2_T1w.nii.gz", 4, (16, 16, 8))
        c = write_nii(self.b / "sub-02/ses-1/func/sub-02_ses-1_task-rest_bold.nii.gz", 5)
        copy(c, self.b / "sub-03/ses-1/func/sub-03_ses-1_task-rest_bold.nii.gz")            # other subject
        rows = dr.dataset_duplicates(self.items(), {"bold"})
        self.assertEqual(by_code(rows), [
            ("duplicate_run", "sub-01_ses-1_task-rest_run-2_bold.nii.gz", "exclude", "WARN"),
            ("duplicate_scan_session", "sub-01_ses-2_task-rest_bold.nii.gz", "exclude", "WARN"),
            ("duplicate_scan_subject", "sub-02_ses-1_task-rest_bold.nii.gz", "decide", "ERROR"),
            ("duplicate_scan_subject", "sub-03_ses-1_task-rest_bold.nii.gz", "decide", "ERROR")])
        keep = {Path(r["path"]).name: Path(r["keep"]).name for r in rows if r["keep"]}
        self.assertEqual(keep["sub-01_ses-1_task-rest_run-2_bold.nii.gz"], "sub-01_ses-1_task-rest_run-1_bold.nii.gz")
        self.assertEqual(dr.session_actions(rows, self.items(), {"bold"}), {})

    def test_decisions_resolve_cross_subject(self):
        c = write_nii(self.b / "sub-21/ses-1/func/sub-21_ses-1_task-rest_bold.nii.gz", 5)
        copy(c, self.b / "sub-22/ses-1/func/sub-22_ses-1_task-rest_bold.nii.gz")
        rows = dr.dataset_duplicates(self.items(), {"bold"}, decisions={"sub-22_ses-1_task-rest_bold.nii.gz": "exclude"})
        self.assertEqual(by_code(rows), [
            ("duplicate_scan_subject", "sub-21_ses-1_task-rest_bold.nii.gz", "keep", "INFO"),
            ("duplicate_scan_subject", "sub-22_ses-1_task-rest_bold.nii.gz", "exclude", "WARN")])
        table = self.root / "duplicate_decisions.tsv"
        table.write_text("file\tdecision\treason\tdecided_by\tdate\n"
                         "bids/sub-22/ses-1/func/sub-22_ses-1_task-rest_bold.nii.gz\tExclude\tcopy\tperson\t2026-12-28\n"
                         "sub-23_T1w.nii.gz\tmaybe\t\t\t\n")
        self.assertEqual(dr.read_decisions(table), {"sub-22_ses-1_task-rest_bold.nii.gz": "exclude"})

    def test_whole_session_copy_and_t1w_only_copy(self):
        b1 = write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz", 1)
        t1 = write_nii(self.b / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz", 2, (16, 16, 8))
        copy(b1, self.b / "sub-01/ses-2/func/sub-01_ses-2_task-rest_bold.nii.gz")
        copy(t1, self.b / "sub-01/ses-2/anat/sub-01_ses-2_T1w.nii.gz")
        write_nii(self.b / "sub-02/ses-1/func/sub-02_ses-1_task-rest_bold.nii.gz", 7)
        t2 = write_nii(self.b / "sub-02/ses-1/anat/sub-02_ses-1_T1w.nii.gz", 8, (16, 16, 8))
        write_nii(self.b / "sub-02/ses-2/func/sub-02_ses-2_task-rest_bold.nii.gz", 9)
        copy(t2, self.b / "sub-02/ses-2/anat/sub-02_ses-2_T1w.nii.gz")                    # T1w copied only
        items = self.items()
        rows = dr.dataset_duplicates(items, {"bold"})
        whole = dr.session_actions(rows, items, {"bold"})
        self.assertEqual(sorted(whole), [("sub-01", "ses-2")])
        self.assertIn("ses-1", whole[("sub-01", "ses-2")])
        self.assertEqual(by_code(rows), [
            ("duplicate_session", "sub-01_ses-2_T1w.nii.gz", "exclude", "WARN"),
            ("duplicate_session", "sub-01_ses-2_task-rest_bold.nii.gz", "exclude", "WARN"),
            ("duplicate_t1w_session", "sub-02_ses-2_T1w.nii.gz", "decide", "ERROR")])

    def test_t1w_runs_same_session_note_and_symlink(self):
        t = write_nii(self.b / "sub-01/ses-1/anat/sub-01_ses-1_run-1_T1w.nii.gz", 2, (16, 16, 8))
        copy(t, self.b / "sub-01/ses-1/anat/sub-01_ses-1_run-2_T1w.nii.gz")
        b = write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz", 3)
        folder = self.b / "sub-01/ses-2/func"
        folder.mkdir(parents=True)
        os.symlink(str(b), str(folder / "sub-01_ses-2_task-rest_bold.nii.gz"))                # the same file linked
        rows = dr.dataset_duplicates(self.items(), {"bold"})
        self.assertEqual(by_code(rows), [
            ("duplicate_scan_session", "sub-01_ses-2_task-rest_bold.nii.gz", "exclude", "WARN"),
            ("duplicate_t1w_run", "sub-01_ses-1_run-2_T1w.nii.gz", "note", "WARN")])

    def test_leading_zeros_and_late_difference(self):
        # defaced: 5 MB of zeros, then data; two images that differ only after the first 4 MB of non-zero data
        shape = (64, 64, 64, 20)
        a = write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_bold.nii.gz", 1, shape, zeros=5 << 20)
        raw = bytearray(gzip.open(str(a)).read())
        raw[-10] ^= 0xFF
        other = self.b / "sub-02/ses-1/func/sub-02_ses-1_task-rest_bold.nii.gz"
        other.parent.mkdir(parents=True)
        with gzip.open(str(other), "wb", compresslevel=1) as stream:
            stream.write(bytes(raw))
        self.assertEqual(dr.dataset_duplicates(self.items(), {"bold"}), [])
        self.assertEqual(dr.content_digest(a, 352, dr.PREFIX), dr.content_digest(other, 352, dr.PREFIX))
        self.assertNotEqual(dr.content_digest(a, 352), dr.content_digest(other, 352))
        self.assertNotEqual(dr.content_digest(a, 352, dr.PREFIX), dr.content_digest(a, 352 + 2, dr.PREFIX))

    def test_images_without_signal_are_not_compared(self):
        # toy or empty images (every voxel byte zero) hold no scan: never a copy of another subject's scan
        for subject in ("sub-01", "sub-02"):
            path = self.b / f"{subject}/func/{subject}_task-rest_bold.nii.gz"
            path.parent.mkdir(parents=True)
            with gzip.open(path, "wb") as stream:
                stream.write(gzip.decompress(write_nii(self.root / "x.nii.gz", 1).read_bytes())[:352] + bytes(4096))
        self.assertIsNone(dr.content_digest(path, 352, dr.PREFIX))
        self.assertEqual(dr.dataset_duplicates(self.items(), {"bold"}), [])

    def test_eeg_raw_bytes_and_cache(self):
        e = self.b / "sub-01/ses-1/eeg/sub-01_ses-1_task-rest_eeg.edf"
        e.parent.mkdir(parents=True)
        e.write_bytes(os.urandom(300000))
        copy(e, self.b / "sub-02/ses-1/eeg/sub-02_ses-1_task-rest_eeg.edf")
        f = self.b / "sub-03/ses-1/eeg/sub-03_ses-1_task-rest_eeg.edf"
        f.parent.mkdir(parents=True)
        f.write_bytes(os.urandom(300000))
        cache = self.root / "cache.jsonl"
        rows = dr.dataset_duplicates(self.items(("eeg",)), {"eeg"}, cache=cache)
        self.assertEqual(sorted(r["code"] for r in rows), ["duplicate_scan_subject", "duplicate_scan_subject"])
        self.assertGreater(cache.stat().st_size, 0)
        calls = []
        original = dr.content_digest
        with patch.object(dr, "content_digest", side_effect=lambda *a, **k: calls.append(a) or original(*a, **k)):
            again = dr.dataset_duplicates(self.items(("eeg",)), {"eeg"}, cache=cache)
        self.assertEqual(calls, [])                                # every digest came from the cache
        self.assertEqual(by_code(rows), by_code(again))
        f.write_bytes(e.read_bytes())                              # a changed file is read again
        with patch.object(dr, "content_digest", side_effect=lambda *a, **k: calls.append(a) or original(*a, **k)):
            third = dr.dataset_duplicates(self.items(("eeg",)), {"eeg"}, cache=cache)
        self.assertTrue(calls)
        self.assertEqual(len(third), 3)

    def test_nifti_cache_rerun(self):
        a = write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_run-1_bold.nii.gz", 1)
        copy(a, self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_run-2_bold.nii.gz")
        cache = self.root / "cache.jsonl"
        first = dr.dataset_duplicates(self.items(), {"bold"}, cache=cache)
        second = dr.dataset_duplicates(self.items(), {"bold"}, cache=cache)   # keys read back from JSON
        self.assertEqual(by_code(first), by_code(second))
        self.assertEqual(len(first), 1)

    def test_same_acquisition_warn(self):
        write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_run-1_bold.nii.gz", 1)
        write_nii(self.b / "sub-01/ses-1/func/sub-01_ses-1_task-rest_run-2_bold.nii.gz", 2)
        rows = dr.dataset_duplicates(self.items(), {"bold"},
                                     meta=lambda p: {"SeriesNumber": 5, "AcquisitionTime": "10:00:00"})
        self.assertEqual([(r["code"], r["level"]) for r in rows], [("same_acquisition", "WARN")])

    def test_run_filter(self):
        names = ["sub-01_task-rest_run-1_bold.nii.gz", "sub-01_task-rest_run-02_bold.nii.gz",
                 "sub-01_task-rest_run-3_bold.nii.gz"]
        self.assertEqual(dr.run_filter(names, {names[1]}), (["1", "3"], ""))
        runs, why = dr.run_filter(names + ["sub-01_task-rest_acq-x_bold.nii.gz"], {names[1]})
        self.assertIsNone(runs)
        self.assertIn("without run entity", why)
        runs, why = dr.run_filter(names + ["sub-01_task-rest_acq-x_run-2_bold.nii.gz"], {names[1]})
        self.assertIsNone(runs)
        self.assertIn("[2]", why)


class RouteBase(unittest.TestCase):
    modality = "fmri"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bids = self.root / "bids"
        self.bids.mkdir()
        (self.bids / "dataset_description.json").write_text('{"Name": "toy", "BIDSVersion": "1.10.0"}')
        (self.root / "license.txt").write_text("license")
        self.seed = 100

    def tearDown(self):
        self.tmp.cleanup()

    def config(self, extra=""):
        path = self.root / "project.toml"
        path.write_text(f'[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["{self.modality}"]\n'
                        '[images]\nfmriprep = "nipreps/fmriprep:25.1.3"\n[tools]\nfs_license = "license.txt"\n' + extra)
        return load_project(path)

    def t1w(self, subject, session, source=None):
        name = f"{subject}_{session}_T1w.nii.gz" if session else f"{subject}_T1w.nii.gz"
        target = self.bids / subject / session / "anat" / name
        if source:
            return copy(source, target)
        self.seed += 1
        return write_nii(target, self.seed, (16, 16, 8))

    def bold(self, subject, session, run=None, source=None, task="rest"):
        parts = [subject] + ([session] if session else []) + [f"task-{task}"] + ([f"run-{run}"] if run else [])
        target = self.bids / subject / session / "func" / ("_".join(parts) + "_bold.nii.gz")
        if source:
            path = copy(source, target)
        else:
            self.seed += 1
            path = write_nii(target, self.seed, (16, 16, 12, 60))
        path.with_name(path.name.replace(".nii.gz", ".json")).write_text(
            json.dumps({"RepetitionTime": 2.0, "SliceTiming": [0.1 * i for i in range(12)]}))
        return path

    def plan(self, project):
        with patch("unifiedneuroprep.local.requirements", return_value=([], "docker")), \
             patch("unifiedneuroprep.local.resources", return_value=(4, 16384)):
            return make_plan(project, discover(project.bids), REPO)[0]

    def tsv(self, name):
        with (self.root / "out" / self.modality / name).open(newline="") as stream:
            return list(csv.DictReader(stream, delimiter="\t"))

    def table(self):
        return sorted((r["code"], Path(r["file"]).name, r["action"], r["visit_out"]) for r in self.tsv("duplicates.tsv"))


class FmriRouteTest(RouteBase):
    def build(self):
        a = self.bold("sub-01", "ses-1", 1)
        self.bold("sub-01", "ses-1", 2, source=a)                    # a copy of run-1 in the same visit
        self.t1w("sub-01", "ses-1")
        b = self.bold("sub-02", "ses-1")
        t = self.t1w("sub-02", "ses-1")
        self.bold("sub-02", "ses-2", source=b)                       # the whole visit is a copy of ses-1
        self.t1w("sub-02", "ses-2", source=t)
        self.bold("sub-03", "ses-1", 1)
        self.t1w("sub-03", "ses-1")
        self.bold("sub-03", "ses-2", 1, source=a)                    # a copy under another subject
        self.t1w("sub-03", "ses-2")

    def test_copies_are_left_out_and_a_cross_subject_copy_stops(self):
        # Before the dataset-wide check, run-2 of sub-01 stopped the whole route (duplicate_run ERROR) and the copies
        # across sessions and subjects were not found at all.
        self.build()
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "blocked")
        self.assertIn("duplicate scans: 3 file(s) need a person's decision (duplicate_scan_subject", stage.reason)
        self.assertNotIn("duplicate_run:", stage.reason)
        self.assertIn(("duplicate_scan_subject", "sub-01_ses-1_task-rest_run-1_bold.nii.gz", "decide", ""), self.table())
        errors = {(r["code"], Path(r["path"]).name) for r in self.tsv("preflight.tsv") if r["level"] == "ERROR"}
        self.assertEqual({code for code, _ in errors}, {"duplicate_scan_subject"})
        # a person decides that sub-03's run is the copy: the rules settle the rest, the route runs
        # (a group is resolved when at most one copy is undecided: sub-01's own copy run-2 needs a decision too)
        (self.root / "out/duplicate_decisions.tsv").write_text(
            "file\tdecision\treason\tdecided_by\tdate\n"
            "sub-03_ses-2_task-rest_run-1_bold.nii.gz\texclude\tcopy of sub-01\tperson\t2026-12-28\n")
        stage = self.plan(self.config())
        self.assertIn("duplicate scans: 2 file(s) need a person's decision", stage.reason)
        with (self.root / "out/duplicate_decisions.tsv").open("a") as stream:
            stream.write("sub-01_ses-1_task-rest_run-2_bold.nii.gz\texclude\tcopy of run-1\tperson\t2026-12-28\n")
        project = self.config()
        stage = self.plan(project)
        self.assertEqual(stage.status, "ready", stage.reason)
        self.assertEqual(stage.sessions, 3)   # 5 visits: sub-02 ses-2 and sub-03 ses-2 are left out
        self.assertEqual(sorted((s, e, c) for s, e, c, _ in stage.left_out),
                         [("sub-02", "ses-2", "duplicate_run"), ("sub-03", "ses-2", "duplicate_run")])
        self.assertEqual(self.table(), [
            ("duplicate_scan_subject", "sub-01_ses-1_task-rest_run-1_bold.nii.gz", "keep", ""),
            ("duplicate_scan_subject", "sub-01_ses-1_task-rest_run-2_bold.nii.gz", "exclude", ""),
            ("duplicate_scan_subject", "sub-03_ses-2_task-rest_run-1_bold.nii.gz", "exclude", "1"),
            ("duplicate_session", "sub-02_ses-2_T1w.nii.gz", "exclude", "1"),
            ("duplicate_session", "sub-02_ses-2_task-rest_bold.nii.gz", "exclude", "1")])
        listed = {(r["participant_id"], r["session_id"]): r for r in self.tsv("left_out.tsv")}
        self.assertEqual(listed[("sub-02", "ses-2")]["category"], "duplicate_run")
        self.assertEqual(listed[("sub-02", "ses-2")]["status"], "EXCLUDED")
        self.assertIn("duplicates.tsv", listed[("sub-02", "ses-2")]["evidence"])
        self.assertEqual(listed[("sub-01", "ses-1")]["category"], "not_processed")   # processed without its copy
        # the run keeps the copy out of fMRIPrep: the visit's BIDS filter lists the kept runs
        self.assertEqual(dr.fmri_filter(project, "sub-01", "ses-1"), ["1"])
        self.assertIsNone(dr.fmri_filter(project, "sub-03", "ses-1"))
        # every hit is printed by the plan and counted in the processing log
        lines = dr.report_lines(project, ["fmri"])
        self.assertIn("4 copies left out (2 whole visits)", lines[0])   # run-2, sub-03 ses-2, sub-02 ses-2 BOLD + T1w
        self.assertTrue(any("duplicate_session" in line and "sub-02_ses-2_task-rest_bold.nii.gz [keep "
                            "sub-02_ses-1_task-rest_bold.nii.gz]" in line and line.split()[0] == "exclude"
                            for line in lines), lines)

    def test_unfilterable_copy_and_accept(self):
        a = self.bold("sub-01", "", None)
        self.bold("sub-01", "", 2)
        copy(a, self.bids / "sub-01/func/sub-01_task-rest_acq-x_bold.nii.gz")   # no run entity next to the kept run
        self.t1w("sub-01", "")
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "blocked")
        self.assertIn("duplicate_run_unfilterable", stage.reason)
        rows = [r for r in self.tsv("duplicates.tsv") if r["code"] == "duplicate_run_unfilterable"]
        self.assertEqual(len(rows), 1)
        self.assertIn("no BIDS filter can leave it out", rows[0]["detail"])
        stage = self.plan(self.config('[execution]\naccept_preflight = ["duplicate_run_unfilterable"]\n'))
        self.assertEqual(stage.status, "ready")
        self.assertEqual(self.tsv("duplicates.tsv")[0]["action"], "accepted")

    def test_t1w_copied_across_sessions_stops_and_the_check_can_be_turned_off(self):
        self.bold("sub-01", "ses-1")
        t = self.t1w("sub-01", "ses-1")
        self.bold("sub-01", "ses-2")
        self.t1w("sub-01", "ses-2", source=t)
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "blocked")
        self.assertIn("duplicate_t1w_session", stage.reason)
        stage = self.plan(self.config("[execution]\nduplicate_check = false\n"))
        self.assertEqual(stage.status, "ready")
        self.assertEqual(self.tsv("duplicates.tsv"), [])   # rewritten empty: no stale copy is left out

    def test_copies_of_task_runs_and_anatomy_only_visits_are_notes(self):
        task = self.bold("sub-01", "ses-1", task="nback")
        self.bold("sub-01", "ses-1")
        self.t1w("sub-01", "ses-1")
        self.bold("sub-02", "ses-1", task="nback", source=task)      # BOLD of a task the route never reads
        self.bold("sub-02", "ses-1")
        t = self.t1w("sub-02", "ses-1")
        self.t1w("sub-03", "ses-1", source=t)                        # the T1w of a visit without resting BOLD
        stage = self.plan(self.config())
        rows = {Path(r["file"]).name: (r["code"], r["action"], r["level"]) for r in self.tsv("duplicates.tsv")}
        self.assertNotIn("sub-02_ses-1_task-nback_bold.nii.gz", rows)   # other tasks are not compared
        self.assertEqual(rows["sub-03_ses-1_T1w.nii.gz"], ("duplicate_not_read", "note", "INFO"))
        # one copy is read by the route (sub-02's T1w): whose anatomy is it? stop for a person
        self.assertEqual(rows["sub-02_ses-1_T1w.nii.gz"], ("duplicate_scan_subject", "decide", "ERROR"))
        self.assertEqual(stage.status, "blocked")
        os.remove(self.bids / "sub-03/ses-1/anat/sub-03_ses-1_T1w.nii.gz")
        self.t1w("sub-04", "ses-1", source=self.t1w("sub-03", "ses-1"))   # copies only in visits without BOLD
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "ready", stage.reason)
        self.assertEqual({r["action"] for r in self.tsv("duplicates.tsv")}, {"note"})

    def test_left_out_copy_never_reaches_a_table(self):
        project = self.config()
        a = self.bold("sub-01", "ses-1", 1)
        self.bold("sub-01", "ses-1", 2, source=a)
        self.t1w("sub-01", "ses-1")
        output = project.output / "fmri"
        # outputs an earlier run (before the check) made from the copy
        func = output / "derivatives/sub-01/ses-1/func"
        func.mkdir(parents=True)
        for run in (1, 2):
            stem = f"sub-01_ses-1_task-rest_run-{run}"
            (func / f"{stem}_desc-confounds_timeseries.tsv").write_text("framewise_displacement\nn/a\n0.1\n")
            (func / f"{stem}_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz").touch()
        fc = output / "connectivity/sub-01/ses-1/Atlas"
        fc.mkdir(parents=True)
        (fc / "sub-01_ses-1_task-rest_run-2_space-MNI152NLin6Asym_res-2_desc-preproc_bold_fc_Atlas.csv").touch()
        self.plan(project)
        from unifiedneuroprep.qc import _fmri_motion
        motion = _fmri_motion(output, tuple(dr.fmri_copy_prefixes(project)))
        self.assertEqual([Path(item["file"]).name for item in motion],
                         ["sub-01_ses-1_task-rest_run-1_desc-confounds_timeseries.tsv"])
        moved = dr.set_aside_outputs(project, output, "sub-01", "ses-1")
        self.assertEqual(len(moved), 3)
        self.assertEqual(sorted(p.name for p in func.iterdir()),
                         ["sub-01_ses-1_task-rest_run-1_desc-confounds_timeseries.tsv",
                          "sub-01_ses-1_task-rest_run-1_space-MNI152NLin6Asym_res-2_desc-preproc_bold.nii.gz"])
        self.assertFalse(any(fc.iterdir()))
        self.assertTrue(all(dr.SET_ASIDE in str(p) for p in moved))


class FmriRunFilterTest(RouteBase):
    def test_the_visit_filter_keeps_the_other_runs(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_visits import FakeContainers
        from unifiedneuroprep.local import run_stage
        a = self.bold("sub-01", "ses-1", 1)
        self.bold("sub-01", "ses-1", 2, source=a)
        self.bold("sub-01", "ses-1", 3)
        self.t1w("sub-01", "ses-1")
        project = self.config()
        self.assertEqual(self.plan(project).status, "ready")
        fake = FakeContainers()
        with patch("unifiedneuroprep.local.requirements", return_value=([], "")), \
             patch("unifiedneuroprep.local.runtime", return_value="docker"), \
             patch("unifiedneuroprep.local.resources", return_value=(8, 32768)), \
             patch("unifiedneuroprep.local.subprocess.run", side_effect=fake):
            try:
                run_stage(project, "fmri", discover(project.bids), project.output / "fmri")
            except (RuntimeError, ValueError):
                pass   # the toy outputs are incomplete; only the fMRIPrep call matters here
        selected = json.loads((project.output / "fmri/filters/sub-01_ses-1.json").read_text())
        self.assertEqual(selected["bold"], {"session": "1", "run": ["1", "3"]})
        self.assertNotIn("run", selected["sbref"])   # no sbref with a run entity: the sbref filter is unchanged
        self.assertNotIn("run", selected["t1w"])


class DwiRouteTest(RouteBase):
    modality = "dwi"

    def dwi(self, subject, session, run, source=None):
        name = "_".join([subject] + ([session] if session else []) + ([f"run-{run}"] if run else [])) + "_dwi.nii.gz"
        target = self.bids / subject / session / "dwi" / name
        if source:
            path = copy(source, target)
        else:
            self.seed += 1
            path = write_nii(target, self.seed, (8, 8, 8, 8))
        path.with_name(path.name.replace(".nii.gz", ".bval")).write_text("0" + " 1000" * 7 + "\n")
        path.with_name(path.name.replace(".nii.gz", ".bvec")).write_text(("0" + " 1" * 7 + "\n") * 3)
        path.with_name(path.name.replace(".nii.gz", ".json")).write_text(
            json.dumps({"PhaseEncodingDirection": "j-", "TotalReadoutTime": 0.05}))
        return path

    def test_copy_left_out_by_a_run_filter_and_whole_visit_copy(self):
        a = self.dwi("sub-01", "ses-1", 1)
        self.dwi("sub-01", "ses-1", 2, source=a)
        self.t1w("sub-01", "ses-1")
        self.dwi("sub-01", "ses-2", 1)
        self.t1w("sub-01", "ses-2")
        b = self.dwi("sub-02", "ses-1", 1)
        t = self.t1w("sub-02", "ses-1")
        self.dwi("sub-02", "ses-2", 1, source=b)
        self.t1w("sub-02", "ses-2", source=t)
        project = self.config()
        stage = self.plan(project)
        self.assertEqual(stage.status, "ready", stage.reason)
        out = {(s, e): c for s, e, c, _ in stage.left_out}
        self.assertEqual(out[("sub-02", "ses-2")], "duplicate_run")
        self.assertEqual(out[("sub-02", "ses-1")], "preflight_error")   # QSIPrep runs a subject's visits together
        self.assertNotIn(("sub-01", "ses-1"), out)
        # one filter per QSIPrep call (the subject): the kept run numbers of every visit, as strings
        self.assertEqual(dr.dwi_filter(project, "sub-01", ("ses-1", "ses-2")), {"dwi": {"run": ["1"]}})
        self.assertIsNone(dr.dwi_filter(project, "sub-02", ("ses-1",)))

    def test_same_run_number_kept_in_another_visit_is_unfilterable(self):
        self.dwi("sub-01", "ses-1", 1)
        b = self.dwi("sub-01", "ses-1", 2)
        self.t1w("sub-01", "ses-1")
        self.dwi("sub-01", "ses-2", 1)
        self.dwi("sub-01", "ses-2", 2, source=b)   # ses-2 run-2 is a copy, but ses-1 keeps a run-2
        self.t1w("sub-01", "ses-2")
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "blocked")
        self.assertIn("duplicate_run_unfilterable", stage.reason)


class FlairRouteTest(RouteBase):
    modality = "flair"

    def flair(self, subject, session, acq=None, source=None):
        name = "_".join([subject, session] + ([f"acq-{acq}"] if acq else [])) + "_FLAIR.nii.gz"
        target = self.bids / subject / session / "anat" / name
        if source:
            return copy(source, target)
        self.seed += 1
        return write_nii(target, self.seed, (16, 16, 8))

    def test_chosen_flair_copied_from_an_earlier_session_leaves_the_visit_out(self):
        f = self.flair("sub-01", "ses-1")
        self.t1w("sub-01", "ses-1")
        self.flair("sub-01", "ses-2", source=f)
        self.t1w("sub-01", "ses-2")
        g = self.flair("sub-02", "ses-1")
        self.flair("sub-02", "ses-1", acq="b", source=g)   # two identical candidates of one visit: no effect
        self.t1w("sub-02", "ses-1")
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "ready", stage.reason)
        self.assertEqual([(s, e, c) for s, e, c, _ in stage.left_out], [("sub-01", "ses-2", "duplicate_run")])
        self.assertEqual(self.table(), [
            ("duplicate_run", "sub-02_ses-1_acq-b_FLAIR.nii.gz", "note", ""),
            ("duplicate_scan_session", "sub-01_ses-2_FLAIR.nii.gz", "exclude", "1")])
        listed = {(r["participant_id"], r["session_id"]): r["category"] for r in self.tsv("left_out.tsv")}
        self.assertEqual(listed[("sub-01", "ses-2")], "duplicate_run")


class EegRouteTest(RouteBase):
    modality = "eeg"

    def recording(self, subject, session, task, data=None, fmt="edf"):
        folder = self.bids / subject / session / "eeg"
        folder.mkdir(parents=True, exist_ok=True)
        stem = f"{subject}_{session}_task-{task}_eeg"
        (folder / f"{stem}.json").write_text(json.dumps({"PowerLineFrequency": 50}))
        if fmt == "vhdr":
            (folder / f"{stem}.vhdr").write_text(f"[Common Infos]\nDataFile={stem}.eeg\nNumberOfChannels=1\n"
                                                 "SamplingInterval=4000\n")
            (folder / f"{stem}.eeg").write_bytes(data or os.urandom(20000))
            return folder / f"{stem}.vhdr"
        (folder / f"{stem}.{fmt}").write_bytes(data or os.urandom(20000))
        return folder / f"{stem}.{fmt}"

    def test_copied_recording_skipped_whole_visit_out_and_files_not_read(self):
        data = os.urandom(30000)
        self.recording("sub-01", "ses-1", "rest", data, fmt="vhdr")
        self.recording("sub-01", "ses-2", "rest", data, fmt="vhdr")   # a copy of ses-1 (the BrainVision .eeg bytes)
        self.recording("sub-01", "ses-2", "eyesclosed")               # the visit keeps another recording
        self.recording("sub-01", "ses-3", "rest", data, fmt="vhdr")   # the visit's only recording is a copy
        other = os.urandom(25000)
        for subject in ("sub-02", "sub-03"):                          # copies in files the route never reads:
            self.recording(subject, "ses-1", "rest", fmt="vhdr")      # the .vhdr of the same stem is preferred
            self.recording(subject, "ses-1", "rest", other, fmt="edf")
        shared = os.urandom(22000)
        self.recording("sub-04", "ses-1", "rest", shared)
        self.recording("sub-05", "ses-1", "rest", shared)             # a copy under another subject, read
        project = self.config()
        stage = self.plan(project)
        self.assertEqual(stage.status, "blocked")
        self.assertIn("duplicate_scan_subject", stage.reason)
        rows = {Path(r["file"]).name: (r["code"], r["action"], r["visit_out"]) for r in self.tsv("duplicates.tsv")}
        self.assertEqual(rows["sub-02_ses-1_task-rest_eeg.edf"], ("duplicate_not_read", "note", ""))
        self.assertEqual(rows["sub-03_ses-1_task-rest_eeg.edf"], ("duplicate_not_read", "note", ""))
        self.assertEqual(rows["sub-01_ses-2_task-rest_eeg.vhdr"], ("duplicate_scan_session", "exclude", ""))
        self.assertEqual(rows["sub-01_ses-3_task-rest_eeg.vhdr"], ("duplicate_session", "exclude", "1"))
        self.assertEqual(rows["sub-05_ses-1_task-rest_eeg.edf"][:2], ("duplicate_scan_subject", "decide"))
        # the decision may name the header or the data file; then the route runs
        (self.root / "out/duplicate_decisions.tsv").write_text(
            "file\tdecision\treason\tdecided_by\tdate\nsub-05_ses-1_task-rest_eeg.edf\texclude\tcopy\tperson\t\n")
        stage = self.plan(self.config())
        self.assertEqual(stage.status, "ready", stage.reason)
        self.assertEqual(sorted((s, e, c) for s, e, c, _ in stage.left_out),
                         [("sub-01", "ses-3", "duplicate_run"), ("sub-05", "ses-1", "duplicate_run")])
        excluded = dr.excluded_files(project, "eeg")
        self.assertEqual(excluded, {"sub-01_ses-2_task-rest_eeg.vhdr", "sub-01_ses-3_task-rest_eeg.vhdr",
                                    "sub-05_ses-1_task-rest_eeg.edf"})
        # the EEG route reads the same table: the copies get no row, the other recordings run
        import importlib.util
        spec = importlib.util.spec_from_file_location("eeg_route_dup", REPO / "pipelines/eeg/generic/preprocess.py")
        route = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(route)
        self.assertEqual(route.duplicate_copies(project.output / "eeg"), excluded)

    def test_data_file_mapping(self):
        vhdr = self.recording("sub-01", "ses-1", "rest", fmt="vhdr")
        self.assertEqual(dr.eeg_data_file(vhdr).suffix, ".eeg")
        folder = vhdr.parent
        (folder / "x_eeg.set").write_bytes(b"1")
        self.assertEqual(dr.eeg_data_file(folder / "x_eeg.set").name, "x_eeg.set")
        (folder / "x_eeg.fdt").write_bytes(b"1")
        self.assertEqual(dr.eeg_data_file(folder / "x_eeg.set").name, "x_eeg.fdt")
        (folder / "y_eeg.mff").mkdir()
        (folder / "y_eeg.mff/signal1.bin").write_bytes(b"1")
        self.assertEqual(dr.eeg_data_file(folder / "y_eeg.mff").name, "signal1.bin")


class LeftOutTableTest(RouteBase):
    def test_package_leaves_duplicate_visits_out(self):
        b = self.bold("sub-01", "ses-1")
        t = self.t1w("sub-01", "ses-1")
        self.bold("sub-01", "ses-2", source=b)
        self.t1w("sub-01", "ses-2", source=t)
        project = self.config()
        self.plan(project)
        from unifiedneuroprep.package import excluded_visits
        self.assertEqual(excluded_visits(project, "fmri"), {("sub-01", "ses-2")})
        write_left_out(project, "fmri")
        rows = {(r["participant_id"], r["session_id"]): r["category"] for r in self.tsv("left_out.tsv")}
        self.assertEqual(rows[("sub-01", "ses-2")], "duplicate_run")


if __name__ == "__main__":
    unittest.main()
