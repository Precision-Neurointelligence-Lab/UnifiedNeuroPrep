"""Distortion-correction (SDC) pre-flight checks on toy BIDS trees, their parity in the standalone skill scripts, and
the SDC QC summary (source pipeline lessons 187-190):
  fmap_same_pe_as_bold       a linked PEPOLAR estimator with one phase-encoding direction only (no SDC, no message)
  fmap_cross_session         one B0FieldIdentifier in several sessions: sdcflows pools their images
  fmap_intendedfor_ignored   an IntendedFor link sdcflows never reaches once identifiers exist (or a bids:: URI)
  fmap_same_pe_as_dwi        DWI field maps with the run's own phase encoding and no reverse-PE DWI run
  dwi_b0field_only_link      a DWI linked only by B0FieldSource (QSIPrep 1.1.1 reads IntendedFor only)
  sdc_ok / SDC coverage      qc.py per-run sdc_ok and the METHODS.md "Distortion correction (SDC):" paragraph
"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from test_preflight_parity import nifti, sidecar
from unifiedneuroprep.inventory import discover
from unifiedneuroprep.methods import collect, render
from unifiedneuroprep.preflight import fieldmap_findings
from unifiedneuroprep.project import load_project
from unifiedneuroprep.qc import SDC_LEAD, _apply_sdc_ok, _sdc_coverage
from unifiedneuroprep.workflow import make_plan

REPO = Path(__file__).resolve().parents[1]
MRI_SCRIPT = REPO / "skills/mri-preprocessing/scripts/check_raw_bids.py"
DWI_SCRIPT = REPO / "skills/dwi-preprocessing/scripts/check_dwi_inputs.py"
SDC_CODES = {"fmap_same_pe_as_bold", "fmap_cross_session", "fmap_intendedfor_ignored", "fmap_not_linked",
             "fmap_same_pe_as_dwi", "dwi_b0field_only_link"}


def write_json(path: Path, **values) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(values))


def found(items, code=None):
    return sorted((Path(item.path).name, item.code, item.level) for item in items if code in (None, item.code)
                  and item.code in SDC_CODES)


def script_codes(script: Path, bids: Path) -> set[tuple[str, str]]:
    """(file name, code) of the SDC codes a standalone skill script reports."""
    report = bids.parent / (bids.name + "_report.tsv")
    subprocess.run([sys.executable, "-I", str(script), str(bids), "--report", str(report)],
                   capture_output=True, text=True)
    with report.open(newline="", encoding="utf-8") as stream:
        rows = list(csv.DictReader(stream, delimiter="\t"))
    return {(Path(row["path"]).name, row["code"]) for row in rows if row["code"] in SDC_CODES}


class Tree:
    """A toy BIDS tree with session folders."""

    def __init__(self, root: Path):
        self.bids = root / "bids"
        write_json(self.bids / "dataset_description.json", Name="toy", BIDSVersion="1.10.0")

    def bold(self, subject="sub-01", session="ses-1", echo="", **meta) -> Path:
        name = f"{subject}_{session}_task-rest" + (f"_echo-{echo}" if echo else "") + "_bold.nii.gz"
        path = self.bids / subject / session / "func" / name
        nifti(path)
        nifti(self.bids / subject / session / "anat" / f"{subject}_{session}_T1w.nii.gz", volumes=1, voxel=1.0)
        sidecar(path, RepetitionTime=2.0, SliceTiming=[0.1 * i for i in range(20)], TaskName="rest", **meta)
        return path

    def fmap(self, name: str, subject="sub-01", session="ses-1", **meta) -> Path:
        path = self.bids / subject / session / "fmap" / f"{subject}_{session}_{name}.nii.gz"
        nifti(path, volumes=1)
        sidecar(path, **meta)
        return path

    def visit(self, subject="sub-01", session="ses-1") -> Path:
        return self.bids / subject / session


class SamePhaseEncodingTest(unittest.TestCase):
    """PL 187 (docs/LESSONS.md): the estimator fMRIPrep would use has one PhaseEncodingDirection only."""

    def test_single_epi_pepolar_and_same_pe_pairs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(Path(tmp))
            # single-EPI PEPOLAR: the field map has the reverse PE of the BOLD, which is the second direction
            echoes = [tree.bold(echo="1", PhaseEncodingDirection="i", B0FieldIdentifier="pepolar_ses1",
                                B0FieldSource="pepolar_ses1"),
                      tree.bold(echo="2", PhaseEncodingDirection="i", B0FieldSource="pepolar_ses1")]
            epi = tree.fmap("acq-LR_dir-ROW_epi", PhaseEncodingDirection="i-", B0FieldIdentifier="pepolar_ses1")
            visit = tree.visit()
            self.assertEqual(found(fieldmap_findings(visit, tree.bids, echoes, "func")), [])
            # the same session with the field map written in the BOLD's own direction: one WARN per echo file
            sidecar(epi, PhaseEncodingDirection="i", B0FieldIdentifier="pepolar_ses1")
            self.assertEqual(found(fieldmap_findings(visit, tree.bids, echoes, "func")),
                             [(echo.name, "fmap_same_pe_as_bold", "WARN") for echo in echoes])
            self.assertEqual(script_codes(MRI_SCRIPT, tree.bids),
                             {(echo.name, "fmap_same_pe_as_bold") for echo in echoes})

    def test_pairs_by_intendedfor_identifier_inheritance_and_non_epi(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(Path(tmp))
            bold = tree.bold(PhaseEncodingDirection="j")
            target = "ses-1/func/" + bold.name
            ap = tree.fmap("dir-AP_epi", PhaseEncodingDirection="j", IntendedFor=[target])
            pa = tree.fmap("dir-PA_epi", PhaseEncodingDirection="j", IntendedFor=[target])
            visit = tree.visit()

            def codes():
                return [code for _, code, _ in found(fieldmap_findings(visit, tree.bids, [bold], "func"))]
            self.assertEqual(codes(), ["fmap_same_pe_as_bold"])        # AP/PA pair with one PE (by IntendedFor)
            self.assertEqual({code for _, code in script_codes(MRI_SCRIPT, tree.bids)}, {"fmap_same_pe_as_bold"})
            sidecar(pa, PhaseEncodingDirection="j-", IntendedFor=[target])
            self.assertEqual(codes(), [])                              # opposite PE: a working pair
            sidecar(pa, IntendedFor=[target])
            self.assertEqual(codes(), [])                              # PE missing: no guess, no finding
            write_json(tree.bids / "dir-PA_epi.json", PhaseEncodingDirection="j")
            self.assertEqual(codes(), ["fmap_same_pe_as_bold"])        # PE inherited from a dataset-level sidecar
            (tree.bids / "dir-PA_epi.json").unlink()
            # the same-PE pair linked by B0FieldIdentifier / B0FieldSource, and with a bids:: URI
            sidecar(ap, PhaseEncodingDirection="j", B0FieldIdentifier="pair")
            sidecar(pa, PhaseEncodingDirection="j", B0FieldIdentifier="pair")
            sidecar(bold, RepetitionTime=2.0, PhaseEncodingDirection="j", B0FieldSource="pair")
            self.assertEqual(codes(), ["fmap_same_pe_as_bold"])
            sidecar(bold, RepetitionTime=2.0, PhaseEncodingDirection="j")
            sidecar(ap, PhaseEncodingDirection="j", IntendedFor="bids::sub-01/" + target)
            sidecar(pa, PhaseEncodingDirection="j", IntendedFor="bids::sub-01/" + target)
            self.assertEqual(codes(), ["fmap_same_pe_as_bold"])
            # a linked phase-difference map is not PEPOLAR: no finding
            for path in (ap, pa):
                path.unlink()
                path.with_name(path.name.replace(".nii.gz", ".json")).unlink()
            tree.fmap("phasediff", IntendedFor=[target], EchoTime1=0.004, EchoTime2=0.006)
            tree.fmap("magnitude1")
            self.assertEqual(codes(), [])

    def test_inherited_b0fieldidentifier_is_a_link(self):
        """A B0FieldIdentifier set in a subject-level sidecar links the field map (was a false fmap_not_linked)."""
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(Path(tmp))
            bold = tree.bold(PhaseEncodingDirection="j-", B0FieldSource="pepolar", B0FieldIdentifier="pepolar")
            tree.fmap("dir-PA_epi", PhaseEncodingDirection="j")
            write_json(tree.bids / "sub-01/sub-01_dir-PA_epi.json", B0FieldIdentifier="pepolar")
            self.assertEqual(found(fieldmap_findings(tree.visit(), tree.bids, [bold], "func")), [])
            self.assertEqual(script_codes(MRI_SCRIPT, tree.bids), set())


class CrossSessionTest(unittest.TestCase):
    """PL 188 (docs/LESSONS.md): sdcflows looks B0FieldIdentifier up over every session of the subject."""

    def test_one_identifier_for_every_session(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(Path(tmp))
            bolds = []
            for session in ("ses-1", "ses-2"):
                bolds.append(tree.bold(session=session, PhaseEncodingDirection="j-", B0FieldSource="pepolar_fmap0",
                                       B0FieldIdentifier="pepolar_fmap0"))
                tree.fmap("dir-PA_epi", session=session, PhaseEncodingDirection="j",
                          B0FieldIdentifier="pepolar_fmap0")
            # a third session without field maps whose BOLD names the identifier of the others
            bolds.append(tree.bold(session="ses-3", PhaseEncodingDirection="j-", B0FieldSource="pepolar_fmap0"))
            index: dict = {}
            result = {bold.name: fieldmap_findings(bold.parent.parent, tree.bids, [bold], "func", index)
                      for bold in bolds}
            for bold in bolds:
                self.assertEqual(found(result[bold.name]), [(bold.name, "fmap_cross_session", "ERROR")])
            self.assertIn("also carried by files of ses-2", result[bolds[0].name][0].detail)
            self.assertIn("carried only by files of ses-1, ses-2", result[bolds[2].name][0].detail)
            self.assertEqual(len(index), 1)                            # one index per subject, reused
            self.assertEqual(script_codes(MRI_SCRIPT, tree.bids),
                             {(bold.name, "fmap_cross_session") for bold in bolds})
            # one identifier per session: no finding (ses-3 then has no source at all, and no fmap/)
            for session in ("ses-1", "ses-2"):
                bold = tree.visit(session=session) / "func" / f"sub-01_{session}_task-rest_bold.nii.gz"
                sidecar(bold, RepetitionTime=2.0, PhaseEncodingDirection="j-", B0FieldSource=f"pepolar_{session}",
                        B0FieldIdentifier=f"pepolar_{session}")
                sidecar(tree.visit(session=session) / "fmap/sub-01_" f"{session}_dir-PA_epi.nii.gz",
                        PhaseEncodingDirection="j", B0FieldIdentifier=f"pepolar_{session}")
            sidecar(bolds[2], RepetitionTime=2.0, PhaseEncodingDirection="j-")
            for bold in bolds:
                self.assertEqual(found(fieldmap_findings(bold.parent.parent, tree.bids, [bold], "func")), [])
            # an identifier inherited from a subject-level sidecar names every session
            write_json(tree.bids / "sub-01/sub-01_dir-PA_epi.json", B0FieldIdentifier="shared")
            for session in ("ses-1", "ses-2"):
                sidecar(tree.visit(session=session) / "fmap/sub-01_" f"{session}_dir-PA_epi.nii.gz",
                        PhaseEncodingDirection="j", IntendedFor=[f"{session}/func/sub-01_{session}_task-rest_bold.nii.gz"])
                sidecar(tree.visit(session=session) / "func" / f"sub-01_{session}_task-rest_bold.nii.gz",
                        RepetitionTime=2.0, PhaseEncodingDirection="j-")
            for session in ("ses-1", "ses-2"):
                bold = tree.visit(session=session) / "func" / f"sub-01_{session}_task-rest_bold.nii.gz"
                items = fieldmap_findings(bold.parent.parent, tree.bids, [bold], "func")
                self.assertEqual(found(items), [(bold.name, "fmap_cross_session", "ERROR")])
                self.assertIn("inherited from a sidecar above the run level", items[0].detail)

    def test_intendedfor_ignored_when_identifiers_exist(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(Path(tmp))
            first = tree.bold(session="ses-1", PhaseEncodingDirection="j-")
            tree.fmap("dir-PA_epi", session="ses-1", PhaseEncodingDirection="j",
                      IntendedFor=["ses-1/func/" + first.name])
            second = tree.bold(session="ses-2", PhaseEncodingDirection="j-", B0FieldSource="pepolar_ses2",
                               B0FieldIdentifier="pepolar_ses2")
            tree.fmap("dir-PA_epi", session="ses-2", PhaseEncodingDirection="j", B0FieldIdentifier="pepolar_ses2")
            items = fieldmap_findings(tree.visit(session="ses-1"), tree.bids, [first], "func")
            self.assertEqual(found(items), [(first.name, "fmap_intendedfor_ignored", "ERROR")])
            self.assertIn("have no B0FieldIdentifier while files of ses-2 carry one", items[0].detail)
            self.assertEqual(found(fieldmap_findings(tree.visit(session="ses-2"), tree.bids, [second], "func")), [])
            self.assertEqual(script_codes(MRI_SCRIPT, tree.bids), {(first.name, "fmap_intendedfor_ignored")})
            # an identifier on the ses-1 map too, but IntendedFor as a bids:: URI and no B0FieldSource on the BOLD
            sidecar(tree.visit(session="ses-1") / "fmap/sub-01_ses-1_dir-PA_epi.nii.gz", PhaseEncodingDirection="j",
                    B0FieldIdentifier="pepolar_ses1", IntendedFor="bids::sub-01/ses-1/func/" + first.name)
            items = fieldmap_findings(tree.visit(session="ses-1"), tree.bids, [first], "func")
            self.assertEqual(found(items), [(first.name, "fmap_intendedfor_ignored", "ERROR")])
            self.assertIn("bids:: URI", items[0].detail)
            # a plain subject-relative IntendedFor next to the identifier: sdcflows matches it
            sidecar(tree.visit(session="ses-1") / "fmap/sub-01_ses-1_dir-PA_epi.nii.gz", PhaseEncodingDirection="j",
                    B0FieldIdentifier="pepolar_ses1", IntendedFor="ses-1/func/" + first.name)
            self.assertEqual(found(fieldmap_findings(tree.visit(session="ses-1"), tree.bids, [first], "func")), [])


class LeaveOutTest(unittest.TestCase):
    """The new ERRORs leave their visit out like fmap_not_linked, unless [execution].accept_preflight lists them."""

    def test_cross_session_visit_is_left_out_unless_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = Tree(root)
            for session in ("ses-1", "ses-2"):
                tree.bold(session=session, PhaseEncodingDirection="j-", B0FieldSource="fmap0")
                tree.fmap("dir-PA_epi", session=session, PhaseEncodingDirection="j", B0FieldIdentifier="fmap0")
            tree.bold(subject="sub-02", PhaseEncodingDirection="j-")
            (root / "license.txt").write_text("license")
            config = root / "project.toml"
            config.write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\nmodalities = ["fmri"]\n'
                              '[images]\nfmriprep = "nipreps/fmriprep:25.1.3"\n[tools]\nfs_license = "license.txt"\n')

            def plan():
                project = load_project(config)
                with patch("unifiedneuroprep.local.requirements", return_value=([], "docker")), \
                        patch("unifiedneuroprep.local.resources", return_value=(4, 16384)):
                    return make_plan(project, discover(project.bids), REPO)[0]
            stage = plan()
            self.assertEqual(stage.status, "ready")
            self.assertEqual(sorted(item[:3] for item in stage.left_out),
                             [("sub-01", "ses-1", "preflight_error"), ("sub-01", "ses-2", "preflight_error")])
            with (root / "out/fmri/left_out.tsv").open(newline="") as stream:
                table = {row["session_id"]: row for row in csv.DictReader(stream, delimiter="\t")
                         if row["participant_id"] == "sub-01"}
            self.assertIn("fmap_cross_session", table["ses-1"]["reason"])
            config.write_text(config.read_text() + '[execution]\naccept_preflight = ["fmap_cross_session"]\n')
            stage = plan()
            self.assertEqual(stage.left_out, ())
            self.assertIn("accepted by [execution].accept_preflight", stage.reason)


class DiffusionSourcesTest(unittest.TestCase):
    """QSIPrep 1.1.1 uses IntendedFor field maps and reverse phase-encoded DWI runs, never B0FieldIdentifier."""

    def dwi(self, tree: Tree, name="dwi", **meta) -> Path:
        path = tree.visit() / "dwi" / f"sub-01_ses-1_{name}.nii.gz"
        nifti(path, volumes=8)
        sidecar(path, TotalReadoutTime=0.05, **meta)
        path.with_name(path.name.replace(".nii.gz", ".bval")).write_text("0 " + "1000 " * 7)
        path.with_name(path.name.replace(".nii.gz", ".bvec")).write_text(("0 " + "1 " * 7 + "\n") +
                                                                         ("0 " * 8 + "\n") * 2)
        return path

    def test_b0field_only_link_and_same_pe(self):
        with tempfile.TemporaryDirectory() as tmp:
            tree = Tree(Path(tmp))
            nifti(tree.visit() / "anat/sub-01_ses-1_T1w.nii.gz", volumes=1, voxel=1.0)
            run = self.dwi(tree, PhaseEncodingDirection="j", B0FieldSource="dwi_pair")
            epi = tree.fmap("acq-dwi_dir-PA_epi", PhaseEncodingDirection="j-", B0FieldIdentifier="dwi_pair")
            visit = tree.visit()

            def codes():
                return [(code, level) for _, code, level in found(fieldmap_findings(visit, tree.bids, [run], "dwi"))]
            self.assertEqual(codes(), [("dwi_b0field_only_link", "WARN")])
            self.assertEqual(script_codes(DWI_SCRIPT, tree.bids), {(run.name, "dwi_b0field_only_link")})
            sidecar(epi, PhaseEncodingDirection="j", B0FieldIdentifier="dwi_pair")
            items = fieldmap_findings(visit, tree.bids, [run], "dwi")
            self.assertEqual(sorted(item.code for item in items if item.code in SDC_CODES),
                             ["dwi_b0field_only_link", "fmap_same_pe_as_dwi"])
            self.assertIn("IntendedFor would not help either",
                          next(item.detail for item in items if item.code == "dwi_b0field_only_link"))
            # IntendedFor with the run's own PE: a source for QSIPrep, but no reverse phase encoding
            sidecar(epi, PhaseEncodingDirection="j", IntendedFor="ses-1/dwi/" + run.name)
            self.assertEqual(codes(), [("fmap_same_pe_as_dwi", "WARN")])
            self.assertEqual(script_codes(DWI_SCRIPT, tree.bids), {(run.name, "fmap_same_pe_as_dwi")})
            # opposite PE, a missing PE, or a reverse phase-encoded DWI run: no finding
            sidecar(epi, PhaseEncodingDirection="j-", IntendedFor="ses-1/dwi/" + run.name)
            self.assertEqual(codes(), [])
            sidecar(epi, IntendedFor="ses-1/dwi/" + run.name)
            self.assertEqual(codes(), [])
            sidecar(epi, PhaseEncodingDirection="j", IntendedFor="ses-1/dwi/" + run.name)
            self.dwi(tree, "dir-PA_dwi", PhaseEncodingDirection="j-")
            self.assertEqual(codes(), [])
            self.assertEqual(script_codes(DWI_SCRIPT, tree.bids), set())


class SdcQcSummaryTest(unittest.TestCase):
    """Lessons 189 / 190: sdc_ok combines sdc_applied with the SDC coregistration FAIL; one coverage paragraph."""

    @staticmethod
    def manifests():
        def run(name, applied, sources=True):
            return {"run": name, "sdc_applied": applied, "sdc_sources": ["fmap.json"] if sources else []}
        return [
            {"subject": "sub-01", "session": "ses-1", "runs": [run("sub-01_ses-1_task-rest_run-1", True),
                                                             run("sub-01_ses-1_task-rest_run-2", True)],
             "sdc_figures": [{"figure_id": "a", "run": "sub-01_ses-1_task-rest_run-2"}]},
            {"subject": "sub-02", "session": "ses-1", "runs": [run("sub-02_ses-1_task-rest", False)]},
            {"subject": "sub-03", "session": "ses-1", "runs": [run("sub-03_ses-1_task-rest", False, False)]},
            {"subject": "sub-04", "session": "ses-1", "runs": [run("sub-04_ses-1_task-rest_run-1", True),
                                                             run("sub-04_ses-1_task-rest_run-2", False, False)]},
            {"subject": "sub-05", "session": "ses-1", "runs": [{"run": "sub-05_ses-1_task-rest"}]},
            {"subject": "sub-06", "session": "ses-1", "runs": [run("sub-06_ses-1_task-rest", False, False)]},
            {"subject": "sub-07", "session": "ses-1", "runs": [run("sub-07_ses-1_task-rest", True)]},
        ]

    def test_sdc_ok_rule(self):
        manifests = self.manifests()
        alignment = [{"subject": "sub-01_ses-1", "run": "sub-01_ses-1_task-rest_run-2", "severity": "FAIL"},
                     {"subject": "sub-07_ses-1", "severity": "CHECK"}]   # no run named: the visit's single run
        _apply_sdc_ok(manifests, alignment)
        ok = {run["run"]: run["sdc_ok"] for item in manifests for run in item["runs"]}
        self.assertEqual(ok, {"sub-01_ses-1_task-rest_run-1": True,       # applied, no FAIL
                              "sub-01_ses-1_task-rest_run-2": False,      # applied in the wrong place
                              "sub-02_ses-1_task-rest": False,            # linked field map, no SDC
                              "sub-03_ses-1_task-rest": None,             # no field map, no SDC
                              "sub-04_ses-1_task-rest_run-1": True, "sub-04_ses-1_task-rest_run-2": None,
                              "sub-05_ses-1_task-rest": None,             # raw BOLD not matched
                              "sub-06_ses-1_task-rest": None,
                              "sub-07_ses-1_task-rest": True})            # a CHECK leaves True
        self.assertEqual(manifests[6]["runs"][0]["sdc_registration"], "CHECK")

    def test_coverage_paragraph_and_methods(self):
        preflight = [{"level": "WARN", "code": "fmap_same_pe_as_bold", "participant_id": "sub-06",
                      "session_id": "ses-1"}]
        coverage = _sdc_coverage(self.manifests(), preflight, {"sub-07_ses-1"})
        self.assertEqual({key: coverage[key] for key in ("sessions", "no_sdc", "no_fieldmap", "unusable", "unknown",
                                                          "partial")},
                         {"sessions": 6, "no_sdc": 4, "no_fieldmap": 1, "unusable": 2, "unknown": 1, "partial": 1})
        self.assertTrue(coverage["text"].startswith(
            f"{SDC_LEAD} 4 of 6 sessions have no SDC in any run (1 without a BOLD field map in the source data; "
            "2 with a BOLD field map that was unusable or not used; 1 with no recorded reason); 1 session has SDC "
            "in some runs only."))
        everyone = _sdc_coverage([self.manifests()[0]], [], set())
        self.assertTrue(everyone["text"].startswith(f"{SDC_LEAD} all 1 sessions have SDC in all their runs."))

        class Source:
            def json(self, name):
                return {"routes": [{"modality": "fmri", "sdc_coverage": coverage}]} if name == "qc_summary.json" \
                    else None

            def records(self, route):
                return [("sub-01_ses-1_fmri.json", {"status": "complete", "session": "ses-1",
                                                    "command": ["fmriprep", "--task-id", "rest"]})]

            def boilerplate(self, route):
                return []
        markdown = render(collect(Source(), "fmri"))
        self.assertIn("## Distortion correction (SDC)\n\n" + coverage["text"], markdown)
        self.assertNotIn("Distortion correction (SDC)", render(collect(Source(), "smri")))


if __name__ == "__main__":
    unittest.main()
