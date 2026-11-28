import base64
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from unifiedneuroprep.chat import _request_parts, provider_from_settings
from unifiedneuroprep.vision import qc_images, selected_images
from unifiedneuroprep.web import handle_action


class VisionTest(unittest.TestCase):
    def test_generated_svg_qc_overlay_is_sent_as_bounded_png(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            figures = root / "flair" / "qc" / "qc_figures"
            figures.mkdir(parents=True)
            (figures / "wmh_overlay.svg").write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 2 2">'
                '<rect width="100%" height="100%" fill="#111827"/>'
                '<g transform="translate(1,0)"><rect x="0" y="0" width="1" height="1" '
                'fill="#f24b83"/></g></svg>')
            project = SimpleNamespace(output=root, modalities=("flair",))
            name = "flair/qc/qc_figures/wmh_overlay.svg"
            self.assertEqual([item["path"] for item in qc_images(project)], [name])
            images = selected_images(project, [name])
            self.assertEqual(images[0][:2], (name, "image/png"))
            self.assertTrue(base64.b64decode(images[0][2]).startswith(b"\x89PNG\r\n\x1a\n"))

    def test_only_selected_qc_figures_are_encoded(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            figures = root / "smri" / "qc" / "figures"
            figures.mkdir(parents=True)
            (figures / "selected.png").write_bytes(b"selected")
            (figures / "other.png").write_bytes(b"other")
            (root / "smri" / "qc" / "metrics.json").write_text("{}")
            project = SimpleNamespace(output=root, modalities=("smri",))
            listed = qc_images(project)
            self.assertEqual({item["path"] for item in listed},
                             {"smri/qc/figures/selected.png", "smri/qc/figures/other.png"})
            images = selected_images(project, ["smri/qc/figures/selected.png"])
            self.assertEqual(base64.b64decode(images[0][2]), b"selected")
            with self.assertRaisesRegex(ValueError, "available QC figure"):
                selected_images(project, ["../secret.png"])

    def test_provider_payloads_include_only_explicit_images(self):
        sample = [("qc/figure.png", "image/png", base64.b64encode(b"image").decode())]
        for name in ("openai", "anthropic", "gemini", "ollama"):
            with self.subTest(name=name):
                provider = provider_from_settings(name, "vision-model", key="test-key")
                _, text_only = _request_parts("Review QC", [], provider)
                self.assertNotIn(sample[0][2], str(text_only))
                _, with_image = _request_parts("Review QC", [], provider, sample)
                self.assertIn(sample[0][2], str(with_image))
                self.assertIn(sample[0][0], str(with_image))

    def test_web_requires_confirmation_before_provider_call(self):
        with patch("unifiedneuroprep.web.load_project") as load:
            with patch("unifiedneuroprep.web._answer") as answer:
                with self.assertRaisesRegex(ValueError, "confirm"):
                    handle_action({"action": "vision_review", "project": "study.toml",
                                   "question": "Review", "images": ["smri/qc/figure.png"]})
                load.assert_not_called()
                answer.assert_not_called()
