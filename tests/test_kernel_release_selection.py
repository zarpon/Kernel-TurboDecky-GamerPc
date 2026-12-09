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

    def test_release_promotion_only_after_assets_and_preserves_rc_warning(self):
        workflow = (ROOT / ".github/workflows/validate-kernel.yml").read_text()
        publish = workflow.split("- name: Publish GitHub release", 1)[1]
        publish = publish.split("- name: Upload validation logs", 1)[0]
        self.assertIn("inputs.publish_release", publish)
        self.assertIn("github.ref_name == 'main'", publish)
        self.assertIn("inputs.kernel_channel || 'latest'", publish)
        body = publish.split("        run: |\n", 1)[1]
        body = "\n".join(line.removeprefix("          ") for line in body.splitlines())
        body = body[body.index("# Only a production build"):]
        for branch, channel, rc, latest, prerelease in [
            ("main", "latest", "true", "true", "false"),
            ("main", "latest", "false", "true", "false"),
            ("main", "stable", "false", "false", "false"),
            ("integration/bore-7.1", "latest", "true", "false", "true"),
        ]:
            with self.subTest(branch=branch, channel=channel, rc=rc):
                for fail_upload in (False, True):
                    with tempfile.TemporaryDirectory() as tmp:
                        root = Path(tmp)
                        (root / "logs").mkdir()
                        notes = root / "logs/release-notes.md"
                        notes.write_text("original notes")
                        script = f'''set -eu
GITHUB_REF_NAME={branch}
RELEASE_CHANNEL={channel}
KERNEL_IS_PRERELEASE={rc}
GITHUB_REPOSITORY=owner/repo
tag=test-tag
release_title="Teste"
assets=(test.deb)
gh() {{
  printf '%s\\n' "$*" >> commands
  if [[ "$2" == upload && {int(fail_upload)} == 1 ]]; then return 1; fi
}}
''' + body
                        result = subprocess.run(["bash", "-c", script], cwd=root,
                                                capture_output=True, text=True)
                        calls = (root / "commands").read_text().splitlines()
                        self.assertEqual(result.returncode, int(fail_upload), result.stderr)
                        self.assertIn(f"--draft --prerelease={prerelease}", calls[0])
                        self.assertTrue(calls[1].startswith("release upload "))
                        if fail_upload:
                            self.assertEqual(len(calls), 2)
                        else:
                            self.assertIn(f"--draft=false --latest={latest}", calls[2])
                        if rc == "true":
                            self.assertIn("RC upstream (experimental)", calls[0])
                        if rc == latest == "true":
                            self.assertIn("não é uma versão estável", notes.read_text())
                        self.assertTrue(notes.read_text().endswith("original notes"))


if __name__ == "__main__":
    unittest.main()
