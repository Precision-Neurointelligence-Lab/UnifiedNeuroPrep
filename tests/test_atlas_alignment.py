"""Keep the bundled FC runner, planner and DWI intermediate on one atlas set."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import unittest

from unifiedneuroprep.fmri_fc import atlas_files


class AtlasAlignmentTest(unittest.TestCase):
    def test_bundled_fc_runner_and_dwi_intermediate_share_13_names(self):
        repo = Path(__file__).resolve().parents[1]
        script = repo / "pipelines/fmri/generic/run_fc.py"
        spec = spec_from_file_location("fc_runner_for_test", script)
        self.assertIsNotNone(spec)
        runner = module_from_spec(spec)
        spec.loader.exec_module(runner)

        original = repo / "assets/Parcellation"
        converted = repo / "pipelines/fmri/templates/Parcellation/MNI152NLin2009cAsym"
        expected = atlas_files(original, "MNI152NLin6Asym")
        actual = runner.atlas_paths(original, "MNI152NLin6Asym")
        dwi = atlas_files(converted, "MNI152NLin2009cAsym")
        self.assertEqual(len(expected), 13)
        self.assertEqual(set(actual), set(expected))
        self.assertEqual(set(dwi), set(expected))
        self.assertEqual(actual, expected)


if __name__ == "__main__":
    unittest.main()
