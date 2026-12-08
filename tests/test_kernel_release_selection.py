#!/usr/bin/env python3
"""Exercise upstream policy, workflow output and Debian ordering offline."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from io import BytesIO

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("upstream_selector", ROOT / "scripts/resolve-latest-stable.py")
selector = importlib.util.module_from_spec(spec)
spec.loader.exec_module(selector)


def release(version, moniker, **flags):
    return dict(version=version, moniker=moniker, source="https://kernel.org/example.tar.gz", **flags)


class KernelReleaseSelectionTests(unittest.TestCase):
    def test_newer_series_rc_beats_stable_and_rc_numbers_sort_numerically(self):
        feed = {"releases": [release("7.3.8", "stable"), release("7.4-rc9", "mainline"),
                             release("7.4-rc10", "mainline"), release("7.5-rc1", "linux-next"),
                             release("7.5-rc2", "mainline", iseol=True), release("7.6-rc0", "mainline")]}
        self.assertEqual(selector.select_latest_release(feed)["version"], "7.4-rc10")
        self.assertEqual(selector.select_latest_release(feed, "stable")["version"], "7.3.8")

    def test_final_and_point_releases_beat_rc_of_their_series(self):
        feed = {"releases": [release("7.4-rc10", "mainline"), release("7.4", "mainline"),
                             release("7.4.1", "stable")]}
        self.assertEqual(selector.select_latest_release(feed)["version"], "7.4.1")
        feed["releases"].pop()
        self.assertEqual(selector.select_latest_release(feed)["version"], "7.4")

    def test_missing_download_does_not_select_rc(self):
        with self.assertRaises(SystemExit):
            selector.select_latest_release({"releases": [{"version": "7.4-rc6", "moniker": "mainline"}]})

    def test_rc_outputs_and_debian_version(self):
        data = {"releases": [release("7.4-rc6", "mainline")]}
        with tempfile.TemporaryDirectory() as tmp:
            env = Path(tmp) / "env"
            with patch.object(sys, "argv", ["resolver", "--github-env", str(env), "--log-dir", tmp]):
                with patch.object(selector.urllib.request, "urlopen", return_value=BytesIO(json.dumps(data).encode())):
                    selector.main()
            values = dict(line.split("=", 1) for line in env.read_text().splitlines())
        self.assertEqual(values["KERNEL_TAG"], "v7.4-rc6")
        self.assertEqual(values["KERNEL_SERIES"], "7.4")
        self.assertEqual(values["KERNEL_IS_PRERELEASE"], "true")
        self.assertEqual(values["KERNEL_DEB_VERSION"], "7.4~rc6-1turbodecky1")
        subprocess.run(["dpkg", "--compare-versions", values["KERNEL_DEB_VERSION"],
                        "lt", "7.4-1turbodecky1"], check=True)

    def test_candidate_is_not_promoted_to_latest_release(self):
        workflow = (ROOT / ".github/workflows/validate-kernel.yml").read_text()
        self.assertIn('release_flags+=(--prerelease --latest=false)', workflow)
        self.assertIn('--verify-tag --draft "${release_flags[@]}"', workflow)
        self.assertIn("inputs.publish_release", workflow)
        self.assertIn("github.ref_name == 'main'", workflow)


if __name__ == "__main__":
    unittest.main()
