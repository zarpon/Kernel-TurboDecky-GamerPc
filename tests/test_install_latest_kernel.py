#!/usr/bin/env python3
"""Test the installer entry point with local GitHub response fixtures only."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/install-latest-release.sh"
REPO = "zarpon/Kernel-TurboDecky-GamerPc"


def release(version, build=1, **flags):
    tag = f"{version}.turbodecky-abcd123-run{build}-attempt1"
    name = f"turbodecky-linux-{version}.turbodecky.zip"
    return {
        "tag_name": tag, "draft": False, "published_at": "2026-12-08T12:00:00Z",
        "prerelease": "-rc" in version,
        "assets": [{"name": name, "state": "uploaded", "size": 1,
                    "browser_download_url": f"https://github.com/{REPO}/releases/download/{tag}/{name}"}],
        **flags,
    }


class InstallerTests(unittest.TestCase):
    def resolve(self, *pages):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for n, page in enumerate(pages, 1):
                (root / f"page-{n}.json").write_text(json.dumps(page))
            curl = root / "curl"
            curl.write_text("""#!/bin/sh
set -eu
while [ "$#" -gt 0 ]; do
    case "$1" in
      *'?per_page=100&page='*) page=${1##*=};;
      -o) shift; out=$1;;
    esac
    shift
done
cp "$FIXTURES/page-$page.json" "$out"
""")
            curl.chmod(0o755)
            env = {**os.environ, "FIXTURES": d, "PATH": f"{d}:{os.environ['PATH']}"}
            for name in ("TURBODECKY_RELEASE_API", "KERNELNOTE_RELEASE_API",
                         "TURBODECKY_REPOSITORY", "KERNELNOTE_REPOSITORY",
                         "GH_TOKEN", "GITHUB_TOKEN"):
                env.pop(name, None)
            return subprocess.run(["sh", str(SCRIPT), "--print-release"],
                                  env=env, capture_output=True, text=True)

    def assert_selects(self, expected, *pages):
        result = self.resolve(*pages)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), expected["tag_name"])

    def test_latest_includes_rc_even_if_older_stable_was_rebuilt_more_recently(self):
        rc = release("7.4-rc6", 20)
        self.assert_selects(rc, [release("7.3.8", 100), rc])

    def test_page_two_and_numeric_rc_comparison(self):
        rc = release("7.4-rc10")
        self.assert_selects(rc, [release("7.4-rc9")] * 100, [rc])

    def test_final_beats_rc_in_same_series_and_drafts_are_ignored(self):
        final = release("7.4")
        self.assert_selects(final, [release("7.5-rc1", draft=True), release("7.4-rc10"), final])

    def test_incomplete_wrong_origin_and_other_assets_are_ignored(self):
        good = release("7.3.8")
        bad = release("7.5")
        bad["assets"][0]["browser_download_url"] = "https://example.invalid/fake.zip"
        incomplete = release("7.6")
        incomplete["assets"][0]["state"] = "new"
        self.assert_selects(good, [release("8.0", assets=[]), bad, incomplete, good])

    def test_equal_version_uses_most_recent_build_attempt(self):
        good = release("7.4-rc6", 12)
        self.assert_selects(good, [release("7.4-rc6", 11), good])

    def test_listing_failure_does_not_fall_back_to_stable(self):
        result = self.resolve([release("7.3.8")] * 100)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout.strip())


if __name__ == "__main__":
    unittest.main()
