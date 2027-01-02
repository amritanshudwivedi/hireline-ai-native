"""Tests for what is packed, and in which order. Docker, flux and cosign are replaced, so nothing is sent; test_flux.py
uses the real ones. python3 -m unittest discover -s .github/scripts
"""
import contextlib
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pack

ROOT = Path(__file__).resolve().parents[2]
IMAGE, PACK = "ghcr.io/owner/hireline", "ghcr.io/owner/hireline/deploy"


class PublishTest(unittest.TestCase):

    def publish(self, registry, sign_fails=False):
        """The steps that ran, in order."""
        steps = mock.Mock()
        steps.push.side_effect = lambda flux, name, commit, files, source: self.assertIn(
            "    digest: sha256:app\n", (Path(files) / "kustomization.yaml").read_text())
        steps.sign.side_effect = subprocess.CalledProcessError(1, "cosign") if sign_fails else None
        with mock.patch.multiple(pack, digest=registry.get, push=steps.push, sign=steps.sign, make_latest=steps.make_latest,
                                 tools=lambda: contextlib.nullcontext(Path("/tools"))), contextlib.chdir(ROOT):
            try:
                pack.publish("Owner/HireLine", "abc123")
            except subprocess.CalledProcessError:
                self.assertTrue(sign_fails)
        return [call[0] for call in steps.mock_calls]

    def test_a_new_pack_is_signed_before_servers_see_it(self):
        self.assertEqual(["push", "sign", "make_latest"], self.publish({f"{IMAGE}:abc123": "sha256:app"}))

    def test_a_pack_that_cannot_be_signed_is_not_shown_to_servers(self):
        self.assertEqual(["push", "sign"], self.publish({f"{IMAGE}:abc123": "sha256:app"}, sign_fails=True))

    def test_a_commit_that_has_a_pack_is_left_alone(self):
        self.assertEqual([], self.publish({f"{IMAGE}:abc123": "sha256:app", f"{PACK}:abc123": "sha256:p",
                                           f"{PACK}:latest": "sha256:p"}))

    def test_a_run_that_stopped_halfway_is_done_again(self):
        self.assertEqual(["push", "sign", "make_latest"], self.publish(
            {f"{IMAGE}:abc123": "sha256:app", f"{PACK}:abc123": "sha256:p", f"{PACK}:latest": "sha256:older"}))

    def test_without_an_image_nothing_is_packed(self):
        with self.assertRaisesRegex(RuntimeError, "not in the registry"):
            self.publish({})

    def test_the_exact_image_takes_the_place_of_the_commit(self):
        with tempfile.TemporaryDirectory() as folder:
            files = shutil.copytree(ROOT / "deploy", f"{folder}/deploy")
            pack.fill_in(files, "sha256:app")
            text = (Path(files) / "kustomization.yaml").read_text()
            self.assertIn("    digest: sha256:app\n", text)
            self.assertNotIn("newTag", text)
            with self.assertRaisesRegex(RuntimeError, "must name one version"):
                pack.fill_in(files, "sha256:app")

    def test_without_a_key_it_signs_exactly_what_was_pushed(self):
        with mock.patch.object(pack, "digest", {f"{PACK}:abc123": "sha256:p"}.get), \
                mock.patch.object(pack.subprocess, "run") as run:
            pack.sign("cosign", PACK, "abc123")
        run.assert_called_once_with(["cosign", "sign", "--yes", f"{PACK}@sha256:p"], check=True)

    def test_the_tools_are_pinned_to_exact_images(self):
        for name in pack.TOOLS:
            self.assertRegex(name, r"^[^@]+:v[\d.]+@sha256:[0-9a-f]{64}$")


if __name__ == "__main__":
    unittest.main()
