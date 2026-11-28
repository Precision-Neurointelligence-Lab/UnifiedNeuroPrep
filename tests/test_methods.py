"""METHODS.md per package, ./run.sh methods, CITATION.cff and .zenodo.json."""
import contextlib
import io
import json
import os
from pathlib import Path
import re
import tarfile
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from unifiedneuroprep import __version__
from unifiedneuroprep import methods
from unifiedneuroprep.methods import ArchiveSource, FolderSource, collect, methods_for, plain_text, texts_for
from unifiedneuroprep.package import package_project
from unifiedneuroprep.project import load_project

REPO = Path(__file__).resolve().parents[1]

FMRIPREP_COMMAND = ["apptainer", "run", "fmriprep-25.1.3.sif", "/data", "/out", "participant",
                    "--participant-label", "01", "--task-id", "rest", "--output-spaces", "MNI152NLin6Asym:res-2",
                    "--ignore", "t2w", "flair", "--no-submm-recon"]


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return path


def _provenance(route: str, images=(), settings=None, patches=(), generated_by=None) -> dict:
    section = {"modality": route, "images": list(images), "settings": settings or {}, "patches": list(patches),
               "reproducibility": {"level": 3, "label": "pinned"},
               "environment": {"unifiedneuroprep": {"version": "0.1.0", "code": {
                   "source_sha256": "a" * 64, "git_commit": "b" * 40, "git_dirty": False}},
                   "container_runtime": {"versions": {"apptainer": "apptainer version 1.3.0"}}}}
    descriptions = {route: [{"file": f"{route}/derivatives/dataset_description.json",
                             "generated_by": generated_by}]} if generated_by else {}
    return {"schema_version": 2, "modalities": {route: section}, "derivative_descriptions": descriptions,
            "atlas_definitions": {"fmri": {"space": "MNI152NLin6Asym",
                                           "atlases": [{"file": "atlas-Test_dseg.nii.gz", "sha256": "c" * 64}]}}}


class MethodsTextTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def _fmri_folder(self, command=FMRIPREP_COMMAND, status="complete") -> Path:
        root = self.root / "pkg"
        image = {"role": "fmriprep", "reference": "fmriprep-25.1.3.sif", "runtime": "apptainer",
                 "version_hint": "25.1.3", "sha256": "d" * 64, "pinned": True}
        fc_image = {"role": "unifiedneuroprep", "reference": "unifiedneuroprep:0.1", "runtime": "apptainer",
                    "version_hint": "0.1", "pinned": False}
        settings = {"task": "rest", "atlas_space": "MNI152NLin6Asym", "fmriprep_args": "default",
                    "accept_preflight": [], "fc_denoising": {"high_pass": 0.01, "low_pass": 0.1, "note": "x"}}
        patch_entry = {"tool": "fMRIPrep", "name": "fix.py", "purpose": "thread count", "sha256": "e" * 64}
        _write(root / "provenance.json", _provenance("fmri", [image, fc_image], settings, [patch_entry],
                                                      [{"Name": "fMRIPrep", "Version": "25.1.3"}]))
        _write(root / "fmri/qc/sub-01_ses-1_fmri.json", {"modality": "fmri", "status": status,
                                                         "session": "ses-1", "command": command})
        _write(root / "fmri/qc/sub-02_ses-1_fmri.json", {"modality": "fmri", "status": "failed",
                                                         "session": "ses-1", "command": command})
        _write(root / "fmri/qc/sub-01_ses-1_fmri_fc.json", {"status": status})
        _write(root / "fmri/qc/sub-01_ses-1_fmri_auto.json", {"status": status})
        _write(root / "fmri/derivatives/logs/CITATION.md", "fMRIPrep boilerplate")
        return root

    def test_fmri_text_states_recorded_versions_steps_and_references(self):
        markdown, text = methods_for(FolderSource(self._fmri_folder()), "fmri", "Toy")
        self.assertIn("# Methods: resting-state functional MRI (Toy)", markdown)
        self.assertIn("fMRIPrep 25.1.3 [fMRIPrep]", markdown)
        self.assertIn("for the BOLD task `rest`", markdown)
        self.assertIn("run once per visit", markdown)
        self.assertIn("MNI152NLin6Asym:res-2", markdown)
        self.assertIn("1 visit complete (1 failed; not described)", markdown)
        self.assertIn("(GeneratedBy in the derivatives dataset_description.json)", markdown)
        self.assertIn("recon-all", markdown)
        self.assertIn("high_pass = 0.01", markdown)
        self.assertIn("SHA-256 " + "d" * 64, markdown)
        self.assertIn("fMRIPrep patch `fix.py`: thread count", markdown)
        self.assertIn("`fmri/derivatives/logs/CITATION.md`", markdown)
        self.assertIn("atlas-Test_dseg.nii.gz", markdown)
        self.assertIn("git commit bbbbbbbbbbbb", markdown)
        self.assertIn("Reproducibility level 3/5 (pinned)", markdown)
        for reference in ("doi:10.1038/s41592-018-0235-4", "doi:10.1038/s41596-020-0327-3",
                          "doi:10.1006/nimg.1998.0395", "doi:10.5281/zenodo.8397156",
                          "doi:10.3389/fninf.2014.00014", methods.SOFTWARE_URL):
            self.assertIn(reference, markdown)
        for absent in ("QSIPrep", "MNE-Python", "LST-AI", "MRtrix3", "DSI Studio"):
            self.assertNotIn(absent, markdown)
        self.assertNotIn("`", text)
        self.assertNotRegex(text, r"(?m)^#")
        self.assertIn("Methods: resting-state functional MRI (Toy)\n=====", text)

    def test_nothing_is_claimed_without_complete_run_records(self):
        markdown, _ = methods_for(FolderSource(self._fmri_folder(status="failed")), "fmri")
        self.assertIn("No step of this route has a complete run record", markdown)
        self.assertNotIn("[fMRIPrep]", markdown)
        self.assertNotIn("10.1038/s41592-018-0235-4", markdown)
        self.assertNotIn("nilearn", markdown.split("## References")[1])
        self.assertIn(methods.SOFTWARE_URL, markdown)  # UnifiedNeuroPrep itself is always cited

    def test_freesurfer_only_cited_when_recon_all_ran(self):
        markdown, _ = methods_for(FolderSource(self._fmri_folder(FMRIPREP_COMMAND + ["--fs-no-reconall"])), "fmri")
        self.assertNotIn("recon-all", markdown)
        self.assertNotIn("10.1006/nimg.1998.0395", markdown)

    def test_version_falls_back_to_run_records_then_image(self):
        folder = self._fmri_folder()
        provenance = json.loads((folder / "provenance.json").read_text())
        provenance["derivative_descriptions"] = {}
        _write(folder / "provenance.json", provenance)
        self.assertIn("fMRIPrep 25.1.3 (container image reference)",
                      methods_for(FolderSource(folder), "fmri")[0])
        record = folder / "fmri/qc/sub-01_ses-1_fmri.json"
        _write(record, {**json.loads(record.read_text()), "fmriprep_version": "25.1.4"})
        self.assertIn("fMRIPrep 25.1.4 (run records)", methods_for(FolderSource(folder), "fmri")[0])

    def test_missing_provenance_states_that_versions_are_not_recorded(self):
        folder = self._fmri_folder()
        (folder / "provenance.json").unlink()
        markdown, _ = methods_for(FolderSource(folder), "fmri")
        self.assertIn("has no provenance.json", markdown)
        self.assertIn("fMRIPrep version not recorded", markdown)
        self.assertIn("the processing version is not recorded", markdown)

    def test_dwi_cites_only_the_backends_that_ran(self):
        root = self.root / "dwi_pkg"
        images = [{"role": "qsiprep", "reference": "qsiprep-1.1.1.sif", "version_hint": "1.1.1"},
                  {"role": "qsirecon", "reference": "qsirecon-1.2.0.sif", "version_hint": "1.2.0"}]
        _write(root / "provenance.json", _provenance("dwi", images, {"output_resolution_mm": 1.2}))
        _write(root / "dwi/qc/sub-01_dwi.json", {"modality": "dwi", "status": "complete",
                                                 "command": ["qsiprep", "--output-resolution", "1.2"]})
        _write(root / "dwi/qc/sub-01_ses-1_mrtrix_qsirecon.json", {
            "modality": "qsirecon", "status": "complete", "kind": "mrtrix",
            "spec": "/somewhere/mrtrix_multishell_msmt_ACT-hsvs.yaml"})
        _write(root / "dwi/qc/sub-01_ses-1_atlas-Test_count_sc.json", {
            "modality": "dwi_mrtrix", "status": "complete", "atlas": "Test", "metric": "count"})
        _write(root / "dwi/qc/sub-01_ses-1_atlas-Test_dsistudio_sc.json", {
            "modality": "dwi_dsi_studio", "status": "failed", "atlas": "Test"})
        _write(root / "dwi/reconstruction/derivatives/qsirecon-MRtrix3/logs/CITATION.md", "QSIRecon text")
        markdown, _ = methods_for(FolderSource(root), "dwi")
        self.assertIn("QSIPrep 1.1.1 [QSIPrep]", markdown)
        self.assertIn("output resolution 1.2 mm", markdown)
        self.assertIn("`mrtrix_multishell_msmt_ACT-hsvs.yaml`", markdown)
        self.assertNotIn("/somewhere", markdown)
        self.assertIn("MRtrix3 tck2connectome [MRtrix3] for 1 atlas(es) (count)", markdown)
        self.assertIn("doi:10.1038/s41592-021-01185-5", markdown)
        self.assertIn("doi:10.1016/j.neuroimage.2019.116137", markdown)
        self.assertIn("dwi/reconstruction/derivatives/qsirecon-MRtrix3/logs/CITATION.md", markdown)
        self.assertNotIn("DSI Studio [", markdown)
        self.assertNotIn("10.1038/s41592-025-02762-8", markdown)

    def test_eeg_cites_packages_that_were_available(self):
        root = self.root / "eeg_pkg"
        _write(root / "provenance.json", _provenance("eeg", settings={"ica": True, "source": False}))
        manifest = {"recordings": 2, "results": {"success": 3, "skipped": 1},
                    "packages": {"mne": "1.8.0", "pyprep": "unavailable", "mne-icalabel": "0.7.0"},
                    "method": {"resample_hz": 250, "bandpass_hz": [1.0, 45.0]}}
        _write(root / "eeg/processing_manifest.json", manifest)
        _write(root / "eeg/qc/placeholder.json", {})
        markdown, _ = methods_for(FolderSource(root), "eeg")
        self.assertIn("MNE-Python 1.8.0 [MNE-Python]", markdown)
        self.assertIn("band-pass filtered 1.0-45.0 Hz", markdown)
        self.assertIn("mne-icalabel 0.7.0", markdown)
        self.assertIn("doi:10.21105/joss.04484", markdown)
        self.assertIn("doi:10.1016/j.neuroimage.2019.05.026", markdown)
        self.assertNotIn("PyPREP", markdown)
        self.assertNotIn("10.3389/fninf.2015.00016", markdown)
        self.assertNotIn("Source estimation", markdown)

    def test_flair_lstai_and_regional(self):
        root = self.root / "flair_pkg"
        _write(root / "provenance.json", _provenance("flair", [{"role": "lstai", "reference": "lst-ai_1.2.0.sif",
                                                                "version_hint": "1.2.0"}]))
        _write(root / "flair/qc/sub-01_flair.json", {"status": "complete", "command": [
            "run_lst.sh", "--threshold", "0.5", "--probability_map"]})
        _write(root / "flair/qc/sub-01_flair_regions.json", {"status": "complete"})
        markdown, _ = methods_for(FolderSource(root), "flair")
        self.assertIn("LST-AI 1.2.0 [LST-AI, FastSurfer]", markdown)
        self.assertIn("threshold 0.5", markdown)
        for doi in ("10.1016/j.nicl.2024.103611", "10.1016/j.neuroimage.2020.117012",
                    "10.1016/j.neuroimage.2011.09.015", "10.1006/nimg.1998.0395"):
            self.assertIn(doi, markdown)

    def test_plain_text(self):
        self.assertEqual(plain_text("# Title\n\n_note_\n\n## Part\n- `a` **b**\n"),
                         "Title\n=====\n\nnote\n\nPart\n----\n- a b\n")

    def test_every_tool_reference_exists(self):
        for name, (keys, _, _) in methods.TOOLS.items():
            for key in keys:
                self.assertIn(key, methods.REFERENCES, name)


class PackageMethodsTests(unittest.TestCase):
    USER, HOST = "labuser42", "node17.cluster.example"

    def _project(self, root: Path):
        bids = root / "bids"
        (bids / "sub-01" / "anat").mkdir(parents=True)
        (bids / "dataset_description.json").write_text('{"Name": "Toy", "BIDSVersion": "1.8.0"}')
        (bids / "participants.tsv").write_text("participant_id\tage\nsub-01\t30\n")
        (root / "project.toml").write_text('[project]\nname = "Toy"\nbids = "bids"\noutput = "out"\n'
                                           'modalities = ["smri"]\n[images]\nfmriprep = "docker://nipreps/fmriprep:25.1.3"\n'
                                           '[execution]\nbackend = "local"\n')
        project = load_project(root / "project.toml")
        command = ["apptainer", "run", "--bind", f"{bids}:/data:ro", "fmriprep-25.1.3.sif", "/data",
                   str(project.output / "smri/derivatives"), "participant", "--anat-only",
                   "--output-spaces", "MNI152NLin6Asym:res-2"]
        _write(project.output / "smri/qc/sub-01_smri.json", {
            "modality": "smri", "participant": "sub-01", "status": "complete", "command": command,
            "inputs": [[str(bids / "sub-01/anat/sub-01_T1w.nii.gz"), 1, 1]], "host": self.HOST})
        _write(project.output / "smri/derivatives/logs/CITATION.md", "boilerplate")
        return project

    def _package(self, project, **options):
        with patch.dict(os.environ, {"HOME": str(project.output.parent / "home")}), \
             patch("getpass.getuser", return_value=self.USER), \
             patch("socket.gethostname", return_value=self.HOST), \
             patch("sys.stdout", new_callable=io.StringIO):
            archive, = package_project(project, **options)
        return archive, json.loads((archive.parent / "manifest.json").read_text())

    def test_package_contains_methods_and_cli_prints_them(self):
        from unifiedneuroprep.cli import main
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = self._project(root)
            archive, manifest = self._package(project)
            self.assertEqual(manifest["methods"], ["smri/METHODS.md", "smri/METHODS.txt"])
            with tarfile.open(archive) as bundle:
                stored = bundle.extractfile("smri/METHODS.md").read().decode()
                self.assertIn("smri/METHODS.txt", bundle.getnames())
            self.assertEqual(stored, (archive.parent / "METHODS.md").read_text())
            self.assertIn("Anatomical preprocessing used fMRIPrep 25.1.3 [fMRIPrep] in anatomical-only mode", stored)
            self.assertIn("(Toy)", stored)
            self.assertIn("`smri/derivatives/logs/CITATION.md`", stored)

            def run(*argv):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    code = main(["methods", *map(str, argv)])
                return code, out.getvalue(), err.getvalue()

            self.assertEqual(run(archive.parent), (0, stored, ""))
            self.assertEqual(run(archive.parent / "manifest.json")[1], stored)
            self.assertEqual(run(archive)[1], stored)
            self.assertEqual(run(project.output / "packages")[1], stored)
            code, text, _ = run(archive.parent, "--text")
            self.assertEqual((code, text), (0, (archive.parent / "METHODS.txt").read_text()))
            # Regenerated from the archive records: the same text apart from the date line.
            code, regenerated, _ = run(archive, "--regenerate")
            strip = lambda value: re.sub(r"on \d{4}-\d{2}-\d{2}", "", value)  # noqa: E731
            self.assertEqual((code, strip(regenerated)), (0, strip(stored)))
            # An extracted package works without the manifest.
            extracted = root / "extracted"
            with tarfile.open(archive) as bundle:
                bundle.extractall(extracted, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
            self.assertEqual(run(extracted)[1], stored)
            self.assertEqual(strip(run(extracted, "--regenerate")[1]), strip(stored))
            # Older packages without METHODS files are regenerated.
            (archive.parent / "METHODS.md").unlink()
            self.assertIn("[fMRIPrep]", run(archive.parent)[1])
            code, _, error = run(root / "nothing-here")
            self.assertEqual(code, 2)
            self.assertIn("does not exist", error)
            code, _, error = run(root / "bids")
            self.assertEqual(code, 2)
            self.assertIn("no package found", error)

    def test_shareable_methods_carry_no_local_details(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = self._project(root)
            archive, manifest = self._package(project, shareable=True)
            with tarfile.open(archive) as bundle:
                stored = bundle.extractfile("smri/METHODS.md").read().decode()
            for private in (str(root), os.path.realpath(root), self.USER, self.HOST):
                self.assertNotIn(private, stored)
                self.assertNotIn(private, (archive.parent / "METHODS.md").read_text())
            self.assertNotIn("smri/METHODS.md", manifest["rewritten_sha256"])

    def test_package_without_provenance_still_gets_methods(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            _write(output / "dwi/registered_atlases/sub-01_atlas-Test_dseg.nii.gz", "atlas")
            with patch("sys.stdout", new_callable=io.StringIO):
                archive, = package_project(SimpleNamespace(name="Example", output=output, modalities=("dwi",)))
            text = (archive.parent / "METHODS.md").read_text()
            self.assertIn("has no provenance.json", text)
            self.assertIn("No step of this route has a complete run record", text)

    def test_methods_failure_does_not_stop_packaging(self):
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary)
            _write(output / "dwi/registered_atlases/sub-01_atlas-Test_dseg.nii.gz", "atlas")
            with patch("unifiedneuroprep.package.methods_for", side_effect=KeyError("broken")), \
                 patch("sys.stdout", new_callable=io.StringIO) as printed:
                archive, = package_project(SimpleNamespace(name="Example", output=output, modalities=("dwi",)))
            self.assertIn("METHODS.md not written", printed.getvalue())
            self.assertEqual(json.loads((archive.parent / "manifest.json").read_text())["methods"], [])

    def test_archive_and_folder_sources_agree(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project = self._project(root)
            archive, _ = self._package(project)
            source = ArchiveSource(archive)
            try:
                from_archive = collect(source, "smri")
                self.assertEqual(source.routes(), ["smri"])
            finally:
                source.close()
            from_folder = collect(FolderSource(project.output), "smri")
            self.assertEqual(from_archive["boilerplate"], from_folder["boilerplate"])
            self.assertEqual(sorted(from_archive["steps"]), sorted(from_folder["steps"]))
            self.assertEqual(texts_for(archive.parent), [(archive.parent / "METHODS.md").read_text()])


class BoilerplateMergeTests(unittest.TestCase):
    def test_first_visit_boilerplate_is_kept(self):
        from unifiedneuroprep.fmriprep_visits import merge_visit
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            derivatives = root / "derivatives"
            for session, text in (("ses-1", "first"), ("ses-2", "second")):
                run = root / f"run_{session}"
                _write(run / f"sub-01/{session}/anat/x.nii.gz", "x")
                _write(run / "logs/CITATION.md", text)
                _write(run / "logs/CITATION.bib", text)
                moved = merge_visit(run, derivatives, "sub-01", session)
                if session == "ses-1":
                    self.assertIn("CITATION.md", moved)
            self.assertEqual((derivatives / "logs/CITATION.md").read_text(), "first")
            self.assertEqual((derivatives / "logs/CITATION.bib").read_text(), "first")


class CitationMetadataTests(unittest.TestCase):
    @staticmethod
    def _cff() -> dict:
        """Top-level scalars and simple lists of CITATION.cff (no YAML library needed)."""
        result, key = {}, None
        for line in (REPO / "CITATION.cff").read_text(encoding="utf-8").splitlines():
            top = re.match(r"^([a-z-]+):\s*(.*)$", line)
            if top:
                key, value = top.groups()
                result[key] = value.strip().strip('"') if value.strip() not in ("", ">-") else []
            elif key and re.match(r"^\s+- ", line):
                result[key].append(line.split("- ", 1)[1].strip())
        return result

    def test_cff_keeps_title_authors_and_matches_the_code(self):
        cff = self._cff()
        self.assertEqual(cff["cff-version"], "1.2.0")
        self.assertEqual(cff["type"], "software")
        self.assertEqual(cff["title"], methods.SOFTWARE_TITLE)
        text = (REPO / "CITATION.cff").read_text(encoding="utf-8")
        for given, family in methods.SOFTWARE_AUTHOR_LIST:
            self.assertIn(f"  - given-names: {given}\n    family-names: {family}\n"
                          f"    affiliation: {methods.SOFTWARE_AFFILIATION}\n", text)
        self.assertEqual(methods.SOFTWARE_AUTHORS, "Wang C, Zhang MY")
        self.assertEqual(cff["version"], __version__)
        self.assertEqual(cff["url"], methods.SOFTWARE_URL)
        self.assertEqual(cff["repository-code"], methods.SOFTWARE_URL)
        self.assertEqual(cff["license"], "MIT")
        self.assertIn('version = "' + __version__ + '"', (REPO / "pyproject.toml").read_text())
        self.assertNotIn("doi", cff)  # no DOI until the maintainers mint one
        self.assertNotIn("orcid", (REPO / "CITATION.cff").read_text().lower())

    def test_zenodo_metadata_matches_cff(self):
        cff = self._cff()
        zenodo = json.loads((REPO / ".zenodo.json").read_text(encoding="utf-8"))
        self.assertEqual(zenodo["title"], cff["title"])
        self.assertEqual(zenodo["creators"], [{"name": f"{family}, {given}", "affiliation": methods.SOFTWARE_AFFILIATION}
                                              for given, family in methods.SOFTWARE_AUTHOR_LIST])
        self.assertEqual(zenodo["license"], cff["license"])
        self.assertEqual(zenodo["keywords"], cff["keywords"])
        self.assertEqual(zenodo["upload_type"], "software")
        self.assertNotIn("doi", zenodo)
        self.assertNotIn("version", zenodo)  # Zenodo takes the release tag
        cff_abstract = re.search(r"^abstract: >-\n((?:  .*\n)+)", (REPO / "CITATION.cff").read_text(), re.M)
        self.assertEqual(" ".join(cff_abstract.group(1).split()), zenodo["description"])


if __name__ == "__main__":
    unittest.main()
