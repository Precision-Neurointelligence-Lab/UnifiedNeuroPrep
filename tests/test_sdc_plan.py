"""Distortion correction (SDC) decided per site before processing (source pipeline lessons 202 + 204, sdc_plan.py).

Rule: SDC wherever the data allow; a subject with a visit (or runs) without a usable source has no visit with SDC
(subject_mixed); a whole site without SDC is only recommended (sdc_advise_nosdc, from sdc_max_fraction = 0.50 of its
visits lacking a full source) and chosen by a person ([route].sdc_site_nosdc -> nosdc_mixed, site_mixed);
sdc_mixed = "keep" / sdc_keep_sites keep mixed sites without the subject rule. The plan is installed before any
visit has started, kept afterwards; a change that would touch planned visits blocks the route.
"""
import csv
import gzip
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_preflight_parity import nifti, sidecar
from unifiedneuroprep import sdc_plan as sp
from unifiedneuroprep.inventory import Session, discover
from unifiedneuroprep.methods import _sdc_plan_lines
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import _apply_sdc_ok, _sdc_coverage
from unifiedneuroprep.workflow import make_plan

REPO = Path(__file__).resolve().parents[1]

try:
    import nibabel as nib
    import numpy as np
except ImportError:
    nib = None
    np = None


def plus(d, k, v):
    d = dict(d)
    d[k] = v
    return d


class RuleTest(unittest.TestCase):
    """Ports of the source pipeline's common/tests/test_sdc_plan.py (keys instead of environment variables)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def rows(self):
        # site A mixed (one visit without source, one with some runs), B all with source, C none
        return [("a1", "1", 2, 2), ("a2", "1", 1, 0), ("a3", "1", 2, 1), ("b1", "1", 1, 1), ("b2", "1", 2, 2),
                ("c1", "1", 1, 0)]

    def sites(self):
        return {("a1", "1"): "A", ("a2", "1"): "A", ("a3", "1"): "A", ("b1", "1"): "B", ("b2", "1"): "B",
                ("c1", "1"): "C"}

    def test_sites_from_columns_scanner_or_one(self):
        ses = [("01", "1"), ("01", "2"), ("02", "1")]
        (self.root / "sub-01").mkdir()
        (self.root / "participants.tsv").write_text("participant_id\tSite\nsub-01\tNYU\nsub-02\tn/a\n")
        (self.root / "sub-01/sub-01_sessions.tsv").write_text("session_id\tsite\nses-2\tKKI\n")
        sites, method = sp.assign_sites(str(self.root), ses, {})
        self.assertEqual(sites, {("01", "1"): "NYU", ("01", "2"): "KKI", ("02", "1"): "site n/a"})
        self.assertIn("participants.tsv:Site", method)
        self.assertIn("sessions.tsv:site", method)
        (self.root / "participants.tsv").unlink()
        (self.root / "sub-01/sub-01_sessions.tsv").unlink()
        metas = {("01", "1"): {"Manufacturer": "Siemens", "ManufacturersModelName": "Prisma", "DeviceSerialNumber": "1"},
                 ("01", "2"): {"Manufacturer": "GE", "StationName": "MR1"}, ("02", "1"): {}}
        sites, method = sp.assign_sites(str(self.root), ses, metas)
        self.assertEqual(sites[("01", "1")], "? / Siemens / Prisma / 1")
        self.assertEqual(sites[("01", "2")], "? / GE / ? / MR1")
        self.assertEqual(sites[("02", "1")], "scanner n/a")
        self.assertTrue(method.startswith("scanner identity"))
        sites, method = sp.assign_sites(str(self.root), ses, {})
        self.assertEqual(set(sites.values()), {"all"})
        self.assertTrue(method.startswith("one site"))

    def test_decisions_default_and_overrides(self):
        plan = sp.make_plan(self.rows(), self.sites(), "site column")
        d = {r["sub"]: (r["sdc_source"], r["site_decision"], r["action"]) for r in plan}
        # A: 2 of 3 visits without a full source (>= 50 %): SDC kept, no SDC only recommended; a3 (some runs
        # without a source) runs without SDC by the subject rule
        self.assertEqual(d["a1"], ("all", "sdc_advise_nosdc", "as_is"))
        self.assertEqual(d["a2"], ("none", "sdc_advise_nosdc", "as_is"))
        self.assertEqual(d["a3"], ("some", "sdc_advise_nosdc", "nosdc"))
        self.assertEqual(d["b1"], ("all", "sdc", "as_is"))
        self.assertEqual(d["c1"], ("none", "no_source", "as_is"))
        keep = sp.make_plan(self.rows(), self.sites(), "x", mixed="keep")
        self.assertEqual({r["site_decision"] for r in keep if r["site"] == "A"}, {"keep_mixed"})
        self.assertEqual({r["action"] for r in keep}, {"as_is"})
        one = sp.make_plan(self.rows(), self.sites(), "x", keep_sites=["A"])
        self.assertEqual({r["site_decision"] for r in one if r["site"] == "A"}, {"keep_mixed"})
        opt = {r["sub"]: r for r in sp.make_plan(self.rows(), self.sites(), "x", nosdc_sites="all")}
        self.assertEqual((opt["a1"]["site_decision"], opt["a1"]["action"], opt["a1"]["reason"]),
                         ("nosdc_mixed", "nosdc", "site_mixed"))
        self.assertEqual(opt["b1"]["site_decision"], "sdc")
        self.assertEqual(sp.make_plan(self.rows(), self.sites(), "x", nosdc_sites=("A",))[0]["site_decision"],
                         "nosdc_mixed")

    def test_notice_block(self):
        lines = sp.notice_lines(sp.make_plan(self.rows(), self.sites(), "site column (participants.tsv:site)"))
        txt = "\n".join(lines)
        self.assertIn("WARNING: distortion correction (SDC)", txt)
        self.assertIn("Sites from: site column (participants.tsv:site)", txt)
        self.assertIn('sdc_mixed = "keep"', txt)
        self.assertIn("1 visit(s) with an SDC source run without SDC", txt)
        self.assertIn("RECOMMENDED: run site(s) A WITHOUT SDC", txt)
        self.assertIn('[fmri].sdc_site_nosdc = ["A"]', txt)
        self.assertIn("from 50 % of its visits", txt)
        row_a = [x for x in lines if x.strip().startswith("A ")][0].split()
        self.assertEqual(row_a[:4], ["A", "3", "2", "1"])
        ok = sp.notice_lines(sp.make_plan([("b1", "1", 1, 1)], {("b1", "1"): "B"}, "one site"))
        self.assertEqual(len(ok), 1)
        self.assertIn("no site mixes", ok[0])

    def test_apply_new_started_kept_and_stop(self):
        plan = self.root / "sdc_plan.tsv"
        new = sp.make_plan(self.rows(), self.sites(), "m")
        rc, lines, _, in_force = sp.apply(new, plan, 5)        # visits already started: nothing installed
        self.assertEqual((rc, in_force), (0, False))
        self.assertFalse(plan.exists())
        self.assertIn("NOT APPLIED", "\n".join(lines))
        rc, lines, _, in_force = sp.apply(new, plan, 0)
        self.assertEqual((rc, in_force), (0, True))
        self.assertIn("Plan installed", "\n".join(lines))
        rows = sp.read_plan(plan)
        self.assertEqual(sp.action(rows, "sub-a1", "ses-1"), "as_is")
        self.assertEqual(sp.action(rows, "sub-a3", "ses-1"), "nosdc")
        self.assertEqual(sp.action(rows, "b1", "1"), "as_is")
        self.assertEqual(sp.action(rows, "zz", "1"), "as_is")
        self.assertEqual(sp.action(sp.read_plan(self.root / "missing.tsv"), "a1", "1"), "as_is")
        # a later pre-flight with one more visit of site B (with a source): plan kept, visit added
        more = sp.make_plan(self.rows() + [("b3", "1", 1, 1)], plus(self.sites(), ("b3", "1"), "B"), "m")
        rc, lines, _, _ = sp.apply(more, plan, 3)
        self.assertEqual(rc, 0)
        self.assertIn("1 visit(s) added", "\n".join(lines))
        self.assertEqual(len(sp.read_plan(plan)), 7)
        # a new visit without a source at the SDC site B would change B's decision: stop for a person
        worse = sp.make_plan(self.rows() + [("b4", "1", 1, 0)], plus(self.sites(), ("b4", "1"), "B"), "m")
        rc, lines, _, _ = sp.apply(worse, plan, 3)
        self.assertEqual(rc, 3)
        self.assertIn("STOP", "\n".join(lines))
        self.assertEqual(len(sp.read_plan(plan)), 7)               # the plan is not changed

    def test_plan_is_replaced_while_no_visit_has_started(self):
        plan = self.root / "sdc_plan.tsv"
        sp.apply(sp.make_plan(self.rows(), self.sites(), "m"), plan, 0)
        rc, lines, used, _ = sp.apply(sp.make_plan(self.rows(), self.sites(), "m", nosdc_sites="all"), plan, 0)
        self.assertEqual(rc, 0)
        self.assertEqual(sp.action(sp.read_plan(plan), "a1", "1"), "nosdc")  # the person's choice before processing
        text = "\n".join(lines)
        self.assertIn("Plan replaced", text)            # PL 205: the notice names the changed sites
        self.assertIn("sdc_advise_nosdc -> nosdc_mixed", text)

    def test_minority_site_keeps_sdc_subject_rule(self):
        # site M: 20 visits, 1 without a source (5 % < 50 %): SDC kept; that subject's other visit (with a source)
        # loses SDC (subject_mixed); site N: 2 of 4 lack a source (50 %): SDC kept, no SDC recommended
        rows = [("m%02d" % i, "1", 1, 1) for i in range(18)] + [("mx", "1", 1, 0), ("mx", "2", 1, 1)]
        rows += [("n1", "1", 1, 1), ("n2", "1", 1, 0), ("n3", "1", 1, 1), ("n4", "1", 2, 1)]
        sites = {(r[0], r[1]): ("M" if r[0].startswith("m") else "N") for r in rows}
        plan = {(r["sub"], r["ses"]): r for r in sp.make_plan(rows, sites, "site column")}
        self.assertEqual(plan[("m00", "1")]["site_decision"], "sdc_minority")
        self.assertEqual((plan[("m00", "1")]["action"], plan[("m00", "1")]["reason"]), ("as_is", ""))
        self.assertEqual((plan[("mx", "2")]["action"], plan[("mx", "2")]["reason"]), ("nosdc", "subject_mixed"))
        self.assertEqual(plan[("mx", "1")]["action"], "as_is")                      # no source: as its data allow
        self.assertEqual(plan[("n1", "1")]["site_decision"], "sdc_advise_nosdc")
        self.assertEqual((plan[("n1", "1")]["action"], plan[("n1", "1")]["reason"]), ("as_is", ""))
        self.assertEqual((plan[("n4", "1")]["action"], plan[("n4", "1")]["reason"]), ("nosdc", "subject_mixed"))
        # opt-in: "all" -> only the sites at or above the threshold; a named site whatever its share
        opt = sp.make_plan(rows, sites, "x", nosdc_sites="all")
        self.assertEqual({r["site"]: r["site_decision"] for r in opt}, {"M": "sdc_minority", "N": "nosdc_mixed"})
        self.assertEqual({r["site_decision"] for r in sp.make_plan(rows, sites, "x", nosdc_sites=("M",))
                          if r["site"] == "M"}, {"nosdc_mixed"})
        # the threshold: with 0.01 every mixed site is at or above it
        low = sp.make_plan(rows, sites, "x", max_frac=0.01, nosdc_sites="all")
        self.assertEqual({r["site_decision"] for r in low if r["site"] == "M"}, {"nosdc_mixed"})
        # 0.50 default: site N with 1 of 4 lacking (25 %) is a minority, with 2 of 4 (50 %) a recommendation
        quarter = [("n1", "1", 1, 1), ("n2", "1", 1, 0), ("n3", "1", 1, 1), ("n4", "1", 1, 1)]
        self.assertEqual(sp.make_plan(quarter, {}, "x")[0]["site_decision"], "sdc_minority")
        self.assertEqual(sp.make_plan(quarter, {}, "x", max_frac=0.25)[0]["site_decision"], "sdc_advise_nosdc")
        # records: the subject rows are no_sdc_longitudinal, one note per site
        ki = sp.known_issue_rows(sp.make_plan(rows, sites, "site column"))
        cats = sorted((r["category"], r["bids_session"]) for r in ki if r["category"] != "dataset_note")
        self.assertEqual(cats, [("no_sdc_longitudinal", "sub-mx_ses-2"), ("no_sdc_longitudinal", "sub-n4_ses-1")])
        notes = [r["issue"] for r in ki if r["category"] == "dataset_note"]
        self.assertTrue(any("site M: SDC kept; 1 of its 20 visits" in t for t in notes), notes)
        txt = "\n".join(sp.notice_lines(sp.make_plan(rows, sites, "site column")))
        self.assertIn("RECOMMENDED: run site(s) N WITHOUT SDC", txt)
        self.assertIn("(2 because of their subject, 0 because of their site)", txt)

    def test_subject_rule_across_sites_is_noticed(self):
        # a subject with visits at two sites: P all with source, Q none -> P keeps SDC, but the subject's P visit
        # runs without SDC; the notice must not say "nothing to do"
        rows = [("s1", "1", 1, 1), ("s1", "2", 1, 0), ("s2", "1", 1, 1)]
        sites = {("s1", "1"): "P", ("s1", "2"): "Q", ("s2", "1"): "P"}
        plan = {(r["sub"], r["ses"]): r for r in sp.make_plan(rows, sites, "m")}
        self.assertEqual(plan[("s1", "1")]["site_decision"], "sdc")
        self.assertEqual((plan[("s1", "1")]["action"], plan[("s1", "1")]["reason"]), ("nosdc", "subject_mixed"))
        self.assertIn("WARNING", "\n".join(sp.notice_lines(list(plan.values()))))

    def test_stop_when_new_visit_changes_a_planned_one(self):
        plan = self.root / "sdc_plan.tsv"
        rows = [("m%02d" % i, "1", 1, 1) for i in range(19)] + [("mx", "1", 1, 0)]
        sites = {(r[0], r[1]): "M" for r in rows}
        self.assertEqual(sp.apply(sp.make_plan(rows, sites, "m"), plan, 0)[0], 0)
        # m00 visit 2 without a source arrives; m00 visit 1 (planned with SDC) would lose it -> stop
        rows2 = rows + [("m00", "2", 1, 0)]
        rc, lines, _, _ = sp.apply(sp.make_plan(rows2, plus(sites, ("m00", "2"), "M"), "m"), plan, 20)
        self.assertEqual(rc, 3)
        self.assertIn("sub-m00_ses-1", "\n".join(lines))
        self.assertEqual(len(sp.read_plan(plan)), 20)                               # plan not changed

    def test_ignore_list_merge(self):
        self.assertEqual(sp.ignore_args("--no-submm-recon --skip_bids_validation --ignore t2w flair".split()),
                         "--no-submm-recon --skip_bids_validation --ignore t2w flair fieldmaps".split())
        self.assertEqual(sp.ignore_args("--ignore t2w flair --random-seed 3".split()),
                         "--ignore t2w flair fieldmaps --random-seed 3".split())
        self.assertEqual(sp.ignore_args(["--ignore", "fieldmaps"]), ["--ignore", "fieldmaps"])
        self.assertEqual(sp.ignore_args(["--x"]), ["--x", "--ignore", "fieldmaps"])
        self.assertEqual(sp.ignore_args("--ignore t2w --y --ignore flair".split()),
                         "--ignore t2w flair fieldmaps --y".split())

    def test_known_issue_rows_and_summary(self):
        ki = sp.known_issue_rows(sp.make_plan(self.rows(), self.sites(), "site column"))
        notes = [r for r in ki if r["category"] == "dataset_note"]
        self.assertEqual(len(notes), 2)                            # site A (mixed) and C (no source), not B
        self.assertEqual(sorted(r["bids_session"] for r in ki if r["category"] == "no_sdc_longitudinal"),
                         ["sub-a3_ses-1"])
        self.assertEqual([r for r in ki if r["category"] == "no_sdc_site"], [])
        self.assertIn("2 of its 3 visits lack", notes[0]["issue"])
        self.assertIn("recommended, not chosen", notes[0]["issue"])
        ki = sp.known_issue_rows(sp.make_plan(self.rows(), self.sites(), "site column", nosdc_sites="all"))
        self.assertEqual(sorted(r["bids_session"] for r in ki if r["category"] == "no_sdc_site"),
                         ["sub-a1_ses-1", "sub-a3_ses-1"])
        self.assertIn("A 3 visits (2 with source) -> sdc_advise_nosdc",
                      sp.summary(sp.make_plan(self.rows(), self.sites(), "m")))


class SettingsTest(unittest.TestCase):
    def config(self, root: Path, fmri: str = "", dwi: str = "") -> Path:
        (root / "bids").mkdir(exist_ok=True)
        path = root / "project.toml"
        path.write_text(f'[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\n[fmri]\n{fmri}\n[dwi]\n{dwi}\n')
        return path

    def test_defaults_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = load_project(self.config(root))
            self.assertEqual(project.fmri_sdc, sp.SdcSettings("nosdc", (), "", 0.5))
            self.assertEqual(project.dwi_sdc.max_fraction, 0.5)
            project = load_project(self.config(root, 'sdc_site_nosdc = ["A", "B"]\nsdc_max_fraction = 0.3',
                                               'sdc_mixed = "keep"\nsdc_keep_sites = ["C"]\nsdc_site_nosdc = "all"'))
            self.assertEqual(project.fmri_sdc, sp.SdcSettings("nosdc", (), ("A", "B"), 0.3))
            self.assertEqual(project.dwi_sdc, sp.SdcSettings("keep", ("C",), "all", 0.5))
            for bad in ('sdc_mixed = "none"', "sdc_keep_sites = \"A\"", 'sdc_site_nosdc = "A"',
                        "sdc_max_fraction = 1.5", "sdc_max_fraction = true", "sdc_site_nosdc = [1]"):
                with self.assertRaises(ValueError, msg=bad):
                    load_project(self.config(root, bad))


class Toy:
    """Toy BIDS with three sites (participants.tsv site column; scanner identity when site_column is False). fMRI:
    site A has one visit with a usable field map and one without, B every visit with one, C none."""

    def __init__(self, root: Path, modality: str = "fmri", extra: str = "", site_column: bool = True):
        self.root, self.bids, self.modality, self.site_column = root, root / "bids", modality, site_column
        self.sites: dict[str, str] = {}
        (self.bids).mkdir(parents=True)
        (self.bids / "dataset_description.json").write_text(json.dumps({"Name": "toy", "BIDSVersion": "1.10.0"}))
        (root / "license.txt").write_text("license")
        self.config = root / "project.toml"
        images = '[images]\nfmriprep = "nipreps/fmriprep:25.1.3"\n' if modality == "fmri" else \
            '[images]\nqsiprep = "pennlinc/qsiprep:1.1.1"\nqsirecon = "pennlinc/qsirecon:1.1.1"\n'
        self.config.write_text(f'[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["{modality}"]'
                               f'\n{images}[tools]\nfs_license = "license.txt"\n{extra}')

    def visit(self, subject, site, fmap=True, session="ses-1", reverse_dwi=False):
        visit = self.bids / subject / session
        if self.site_column:
            self.sites.setdefault(subject, site)
            (self.bids / "participants.tsv").write_text("participant_id\tsite\n" + "".join(
                f"{name}\t{label}\n" for name, label in sorted(self.sites.items())))
        nifti(visit / "anat" / f"{subject}_{session}_T1w.nii.gz", volumes=1, voxel=1.0)
        if self.modality == "fmri":
            run = visit / "func" / f"{subject}_{session}_task-rest_bold.nii.gz"
            nifti(run)
            sidecar(run, RepetitionTime=2.0, SliceTiming=[0.1 * i for i in range(20)], TaskName="rest",
                    PhaseEncodingDirection="j-", InstitutionName=site, TotalReadoutTime=0.05)
        else:
            run = visit / "dwi" / f"{subject}_{session}_dir-AP_dwi.nii.gz"
            self.dwi(run, "j", site)
            if reverse_dwi:
                self.dwi(visit / "dwi" / f"{subject}_{session}_dir-PA_dwi.nii.gz", "j-", site, fill=7)
        if fmap:
            target = run.relative_to(self.bids / subject).as_posix()
            epi = visit / "fmap" / f"{subject}_{session}_dir-PA_epi.nii.gz"
            nifti(epi, volumes=1)
            sidecar(epi, PhaseEncodingDirection="j" if self.modality == "fmri" else "j-", IntendedFor=[target],
                    TotalReadoutTime=0.05)
        return run

    @staticmethod
    def dwi(path: Path, direction: str, site: str, fill: int = 0):
        nifti(path, volumes=8)
        if fill:  # other voxel data than the first run (not a duplicate copy)
            with gzip.open(path, "rb") as stream:
                data = stream.read()
            with gzip.open(path, "wb") as stream:
                stream.write(data[:352] + bytes([fill]) * (len(data) - 352))
        sidecar(path, TotalReadoutTime=0.05, PhaseEncodingDirection=direction, InstitutionName=site)
        path.with_name(path.name.replace(".nii.gz", ".bval")).write_text("0 " + "1000 " * 7)
        path.with_name(path.name.replace(".nii.gz", ".bvec")).write_text(("0 " + "1 " * 7 + "\n") +
                                                                         ("0 " * 8 + "\n") * 2)

    def stage(self):
        project = load_project(self.config)
        with patch("unifiedneuroprep.local.requirements", return_value=([], "docker")), \
                patch("unifiedneuroprep.local.resources", return_value=(4, 16384)):
            return project, make_plan(project, discover(project.bids), REPO)[0]


def preflight(root: Path, modality: str) -> list[dict]:
    with (root / "out" / modality / "preflight.tsv").open(newline="") as stream:
        return list(csv.DictReader(stream, delimiter="\t"))


class FunctionalRouteTest(unittest.TestCase):
    def toy(self, root: Path, extra: str = "") -> Toy:
        toy = Toy(root, "fmri", extra)
        toy.visit("sub-A1", "A")
        toy.visit("sub-A2", "A", fmap=False)
        toy.visit("sub-B1", "B")
        toy.visit("sub-B2", "B")
        toy.visit("sub-C1", "C", fmap=False)
        return toy

    def test_plan_installed_recommends_then_opt_in_runs_the_site_without_sdc(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root)
            project, stage = toy.stage()
            plan = {r["sub"]: r for r in sp.read_plan(root / "out/fmri/sdc_plan.tsv")}
            self.assertEqual({k: v["site_decision"] for k, v in plan.items()},
                             {"A1": "sdc_advise_nosdc", "A2": "sdc_advise_nosdc", "B1": "sdc", "B2": "sdc",
                              "C1": "no_source"})
            self.assertTrue(plan["A1"]["site_method"].startswith("site column (participants.tsv:site)"))
            self.assertEqual({v["action"] for v in plan.values()}, {"as_is"})
            self.assertEqual(stage.status, "ready")
            self.assertIn("sdc_plan", stage.reason)
            self.assertIn("RECOMMENDED", (root / "out/fmri/sdc_plan_notice.md").read_text())
            self.assertTrue((root / "out/fmri/sdc_plan_preflight.tsv").is_file())
            # the person follows the recommendation before processing starts: the plan is replaced
            toy.config.write_text(toy.config.read_text() + '[fmri]\nsdc_site_nosdc = "all"\n')
            project, stage = toy.stage()
            self.assertEqual(sp.visit_action(project, "fmri", "sub-A1", "ses-1"), "nosdc")
            self.assertEqual(sp.visit_action(project, "fmri", "sub-B1", "ses-1"), "as_is")
            rows = preflight(root, "fmri")
            self.assertEqual([(r["participant_id"], r["level"]) for r in rows if r["code"] == "no_sdc_by_plan"],
                             [("sub-A1", "INFO")])
            self.assertEqual(stage.left_out, ())
            self.assertIn("sdc_plan", stage.reason)

    def test_forward_only_and_stop_on_a_changed_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root)
            toy.stage()
            # a visit has started; then a new visit without a field map arrives at the SDC site B
            (root / "out/fmri/qc").mkdir(parents=True, exist_ok=True)
            (root / "out/fmri/qc/sub-B1_ses-1_fmri.json").write_text('{"status": "running"}')
            toy.visit("sub-B3", "B", fmap=False)
            project, stage = toy.stage()
            self.assertEqual(stage.status, "blocked")
            self.assertIn("sdc_plan_changed", stage.reason)
            self.assertEqual(len(sp.read_plan(root / "out/fmri/sdc_plan.tsv")), 5)   # not changed
            # accepted by a person: the plan stays, the route runs
            toy.config.write_text(toy.config.read_text() + '[execution]\naccept_preflight = ["sdc_plan_changed"]\n')
            project, stage = toy.stage()
            self.assertEqual(stage.status, "ready")
            self.assertIn("accepted by [execution].accept_preflight", stage.reason)
            # a dataset processed before any plan existed gets none (forward only)
            (root / "out/fmri/sdc_plan.tsv").unlink()
            project, stage = toy.stage()
            self.assertFalse((root / "out/fmri/sdc_plan.tsv").exists())
            self.assertIn("NOT APPLIED", (root / "out/fmri/sdc_plan_notice.md").read_text())

    def test_sites_from_scanner_identity_without_a_site_column(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = Toy(root, "fmri", site_column=False)
            toy.visit("sub-A1", "A")
            toy.visit("sub-B1", "B", fmap=False)
            toy.stage()
            plan = {r["sub"]: r for r in sp.read_plan(root / "out/fmri/sdc_plan.tsv")}
            self.assertTrue(plan["A1"]["site_method"].startswith("scanner identity"))
            self.assertEqual((plan["A1"]["site"], plan["A1"]["site_decision"], plan["B1"]["site_decision"]),
                             ("A / ? / ?", "sdc", "no_source"))

    def test_subject_rule_across_sessions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root)
            toy.visit("sub-L1", "B", session="ses-1")
            toy.visit("sub-L1", "B", fmap=False, session="ses-2")
            project, _ = toy.stage()
            self.assertEqual(sp.visit_action(project, "fmri", "sub-L1", "ses-1"), "nosdc")
            self.assertEqual(sp.visit_action(project, "fmri", "sub-L1", "ses-2"), "as_is")
            records = sp.qc_records(project, "fmri")
            self.assertEqual([r["bids_session"] for r in records["records"] if r["category"] != "dataset_note"],
                             ["sub-L1_ses-1"])
            lines = "\n".join(_sdc_plan_lines(records))
            self.assertIn("1 visit(s) with a usable field map were processed without SDC on purpose", lines)

    def test_duplicate_copy_left_out_is_no_visit_of_the_subject_rule(self):
        # ses-2 holds only a byte copy of the ses-1 BOLD and no field map: the duplicate check leaves it out, so the
        # copy does not make sub-L1 a mixed subject and ses-1 keeps its distortion correction
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root)
            first = toy.visit("sub-L1", "B", session="ses-1")
            copy = toy.visit("sub-L1", "B", fmap=False, session="ses-2")
            with gzip.open(first, "rb") as stream:
                data = stream.read()
            data = data[:352] + bytes([9]) * (len(data) - 352)
            for path in (first, copy):
                with gzip.open(path, "wb") as stream:
                    stream.write(data)
            project, _ = toy.stage()
            with (root / "out" / "fmri" / "duplicates.tsv").open(newline="") as stream:
                hits = [row for row in csv.DictReader(stream, delimiter="\t") if row["action"] == "exclude"]
            self.assertEqual([Path(row["file"]).name for row in hits], [copy.name])
            self.assertEqual(sp.visit_action(project, "fmri", "sub-L1", "ses-1"), "as_is")

    def test_same_pe_or_cross_session_field_map_is_no_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root)
            epi = root / "bids/sub-B2/ses-1/fmap/sub-B2_ses-1_dir-PA_epi.json"
            epi.write_text(json.dumps({**json.loads(epi.read_text()), "PhaseEncodingDirection": "j-"}))
            toy.stage()
            plan = {r["sub"]: r for r in sp.read_plan(root / "out/fmri/sdc_plan.tsv")}
            self.assertEqual(plan["B2"]["sdc_source"], "none")
            self.assertEqual(plan["B1"]["site_decision"], "sdc_advise_nosdc")

    def test_fmriprep_gets_fieldmaps_in_the_one_ignore_list(self):
        from unifiedneuroprep import local

        class Stop(Exception):
            pass
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root, '[fmri]\nsdc_site_nosdc = ["A"]\n')
            project, _ = toy.stage()
            calls = []

            def fake_run(command, *rest, **kwargs):
                calls.append(command)
                raise Stop()
            output = project.output / "fmri"
            with patch("unifiedneuroprep.fmriprep_visits.fmriprep_version", return_value="25.1.3"), \
                    patch.object(local, "_container_command", side_effect=lambda *a, **k: list(a[5])), \
                    patch.object(local, "fmriprep_patches", return_value=[]), \
                    patch.object(local, "_run", side_effect=fake_run):
                for subject in ("sub-A1", "sub-B1"):
                    with self.assertRaises(Stop):
                        local._run_fmriprep_visit(project, "fmri", subject, "ses-1", output, project.bids,
                                                  output / "work", "docker", 4, 16384)
            nosdc, plain = calls
            self.assertEqual(nosdc.count("--ignore"), 1)
            self.assertEqual(nosdc[nosdc.index("--ignore") + 1:nosdc.index("--ignore") + 4],
                             ["t2w", "flair", "fieldmaps"])
            self.assertNotIn("fieldmaps", plain)
            self.assertIn(["sdc_plan_nosdc", ["sub-A1_ses-1"]],
                          local._subject_fingerprint(project, "sub-A1", "fmri", ("ses-1",), "img"))
            self.assertEqual([item for item in local._subject_fingerprint(project, "sub-B1", "fmri", ("ses-1",),
                                                                          "img") if item[0] == "sdc_plan_nosdc"], [])


class DiffusionRouteTest(unittest.TestCase):
    def toy(self, root: Path, extra: str = "") -> Toy:
        toy = Toy(root, "dwi", extra)
        toy.visit("sub-A1", "A")
        toy.visit("sub-A2", "A", fmap=False)
        toy.visit("sub-B1", "B")
        toy.visit("sub-C1", "C", fmap=False, reverse_dwi=True)   # SDC from a reverse phase-encoded DWI run
        toy.visit("sub-C2", "C", fmap=False)
        return toy

    def test_sources_and_reverse_pe_stop(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root)
            project, stage = toy.stage()
            plan = {r["sub"]: r for r in sp.read_plan(root / "out/dwi/sdc_plan.tsv")}
            self.assertEqual((plan["A1"]["sdc_source"], plan["C1"]["sdc_source"], plan["C2"]["sdc_source"]),
                             ("all", "all", "none"))
            self.assertNotIn("sdc_plan_reverse_pe", stage.reason)      # default: SDC kept, nothing to turn off
            toy.config.write_text(toy.config.read_text() + '[dwi]\nsdc_site_nosdc = "all"\n')
            project, stage = toy.stage()
            self.assertEqual(stage.status, "blocked")
            self.assertIn("sdc_plan_reverse_pe", stage.reason)
            self.assertIn('sdc_keep_sites = ["C"]', stage.reason)
            # keep SDC at site C (while no visit has started): no stop; site A still runs without SDC
            toy.config.write_text(toy.config.read_text().replace('sdc_site_nosdc = "all"',
                                                                 'sdc_site_nosdc = "all"\nsdc_keep_sites = ["C"]'))
            project, stage = toy.stage()
            self.assertNotIn("sdc_plan_reverse_pe", stage.reason)
            self.assertEqual(sp.visit_action(project, "dwi", "sub-A1", "ses-1"), "nosdc")
            self.assertEqual(sp.visit_action(project, "dwi", "sub-C1", "ses-1"), "as_is")

    def test_qsiprep_args_report_check_and_conflicts(self):
        from unifiedneuroprep import dwi_recon
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            toy = self.toy(root, '[dwi]\nsdc_site_nosdc = ["A"]\n')
            project, _ = toy.stage()
            a1 = Session("sub-A1", "ses-1", True, False, True, False, False)
            b1 = Session("sub-B1", "ses-1", True, False, True, False, False)
            args = dwi_recon.qsiprep_extra_args(project, [a1])
            self.assertEqual(args[-2:], ["--ignore", "fieldmaps"])
            self.assertNotIn("--ignore", dwi_recon.qsiprep_extra_args(project, [b1]))
            derivatives = root / "derivatives"
            derivatives.mkdir()
            (derivatives / "sub-A1.html").write_text("Susceptibility distortion correction: TOPUP\n")
            self.assertIn("the SDC plan says no distortion correction", sp.dwi_report_problems(
                project, derivatives, [a1])[0])
            (derivatives / "sub-A1.html").write_text("Susceptibility distortion correction: None\n")
            self.assertEqual(sp.dwi_report_problems(project, derivatives, [a1]), [])
            # one QSIPrep call for a subject whose visits the plan treats two ways is refused
            plan = sp.read_plan(root / "out/dwi/sdc_plan.tsv")
            plan.append({**plan[0], "sub": "A1", "ses": "2", "site": "B", "action": "as_is", "reason": ""})
            sp.write_plan(root / "out/dwi/sdc_plan.tsv", plan)
            toy.visit("sub-A1", "B", session="ses-2")
            with self.assertRaisesRegex(ValueError, "sdc_plan_partial_subject"):
                dwi_recon.qsiprep_extra_args(project, [a1, Session("sub-A1", "ses-2", True, False, True, False,
                                                                   False)])

    def test_syn_listed_nosdc_visit_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            toy = self.toy(Path(tmp), '[dwi]\nsdc_site_nosdc = ["A"]\nsyn_sdc_sessions = ["sub-A1"]\n')
            _, stage = toy.stage()
            self.assertIn("sdc_plan_syn_conflict", stage.reason)


class QualityControlTest(unittest.TestCase):
    def test_nosdc_runs_get_empty_sdc_ok_and_count_as_decided(self):
        manifests = [{"subject": "sub-01", "session": "ses-1",
                      "runs": [{"run": "r1", "sdc_applied": False, "sdc_sources": ["a_epi.json"],
                                "sdc_plan": "nosdc"}]},
                     {"subject": "sub-02", "session": "ses-1",
                      "runs": [{"run": "r2", "sdc_applied": False, "sdc_sources": ["b_epi.json"]}]}]
        _apply_sdc_ok(manifests, [])
        self.assertIsNone(manifests[0]["runs"][0]["sdc_ok"])
        self.assertIs(manifests[1]["runs"][0]["sdc_ok"], False)
        coverage = _sdc_coverage(manifests, [], set())
        self.assertEqual((coverage["decided"], coverage["unusable"]), (1, 1))
        self.assertIn("1 without SDC by decision", coverage["text"])

    @unittest.skipIf(nib is None, "nibabel is supplied by the imaging tool environment")
    def test_dwi_qc_expects_none_for_a_nosdc_session(self):
        def run(root: Path, report: str) -> dict:
            bids, derivatives = root / "bids", root / "derivatives"
            brain = np.zeros((8, 8, 8))
            brain[2:6, 2:6, 2:6] = 1000.0
            bvals = [0, 0] + [1000] * 6

            def save(path, data):
                path.parent.mkdir(parents=True, exist_ok=True)
                nib.save(nib.Nifti1Image(np.asarray(data, dtype=np.float32), np.eye(4)), str(path))
            save(bids / "sub-01/ses-1/anat/sub-01_ses-1_T1w.nii.gz", brain)
            dwi = bids / "sub-01/ses-1/dwi/sub-01_ses-1_dwi.nii.gz"
            save(dwi, np.stack([brain if b == 0 else brain * 0.5 for b in bvals], axis=-1))
            dwi.with_name("sub-01_ses-1_dwi.bval").write_text(" ".join(map(str, bvals)))
            dwi.with_name("sub-01_ses-1_dwi.json").write_text(json.dumps({"PhaseEncodingDirection": "j"}))
            epi = bids / "sub-01/ses-1/fmap/sub-01_ses-1_dir-PA_epi.json"
            epi.parent.mkdir(parents=True)
            epi.write_text(json.dumps({"PhaseEncodingDirection": "j-", "IntendedFor": ["ses-1/dwi/" + dwi.name]}))
            folder = derivatives / "sub-01/ses-1/dwi"
            stem = "sub-01_ses-1_space-ACPC"
            save(folder / f"{stem}_dwiref.nii.gz", brain)
            save(folder / f"{stem}_desc-brain_mask.nii.gz", brain > 0)
            (folder / f"{stem}_desc-image_qc.tsv").write_text("mean_fd\tmax_fd\n0.2\t0.4\n")
            (derivatives / "sub-01.html").write_text('<div id="errors">No errors to report</div> Input T1w images: '
                                                     f"1 Susceptibility distortion correction: {report}")
            out = root / "qc"
            subprocess.run([sys.executable, str(REPO / "pipelines/dwi/generic/auto_qc.py"), "--derivatives",
                            str(derivatives), "--subject", "sub-01", "--bids", str(bids), "--out", str(out),
                            "--no-sdc", "sub-01_ses-1"], check=True, capture_output=True,
                           env={**os.environ, "MPLBACKEND": "Agg"})
            return json.loads((out / "sub-01_auto_qc.json").read_text())["sessions"][0]
        with tempfile.TemporaryDirectory() as tmp:
            none = run(Path(tmp) / "a", "None")
            self.assertNotIn("raw DWI has SDC sources but QSIPrep reported no correction", none["review_flags"])
            self.assertEqual(none["sdc_plan"], "nosdc")
            self.assertTrue(none["sdc_expected"].startswith("none (SDC plan"))
            corrected = run(Path(tmp) / "b", "TOPUP")
            self.assertEqual(corrected["severity"], "FAIL")
            self.assertIn("although the SDC plan runs this session without SDC", corrected["review_flags"][0])


if __name__ == "__main__":
    unittest.main()
