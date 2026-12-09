#!/usr/bin/env python3
"""Exercise the real release preparation block with small Debian payloads."""

import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/validate-kernel.yml").read_text()
STEP = WORKFLOW.split("- name: Prepare release files", 1)[1].split(
    "- name: Upload Debian packages", 1
)[0]
PREPARE = "\n".join(line.removeprefix("          ")
                    for line in STEP.split("        run: |\n", 1)[1].splitlines())
RELEASE = "7.4-rc6.turbodecky"
IMAGE = f"linux-image-{RELEASE}"
BASELINE = "linux-image-7.2.5.turbodecky"


class ReleaseBundleTests(unittest.TestCase):
    def check_bundle(self, packages, error=None):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            artifacts = root / "artifacts"
            artifacts.mkdir()
            for number, (filename, name) in enumerate(packages):
                control = root / f"deb-{number}" / "DEBIAN" / "control"
                control.parent.mkdir(parents=True)
                control.write_text(f"Package: {name}\nArchitecture: amd64\nVersion: 1\n"
                                   "Maintainer: Fixture <fixture@example.invalid>\n"
                                   "Description: Fixture\n")
                subprocess.run(["dpkg-deb", "--build", str(control.parent.parent),
                                str(artifacts / filename)], check=True, capture_output=True)
            result = subprocess.run(["bash", "-c", PREPARE], cwd=root,
                                    env={**os.environ, "KERNEL_RELEASE_NAME": RELEASE},
                                    capture_output=True, text=True)
            bundle = artifacts / f"turbodecky-linux-{RELEASE}.zip"
            if error:
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr)
                self.assertFalse(bundle.exists())
                self.assertFalse((artifacts / "SHA256SUMS").exists())
            else:
                self.assertEqual(result.returncode, 0, result.stderr)
                with zipfile.ZipFile(bundle) as archive:
                    self.assertEqual(set(archive.namelist()),
                                     {filename for filename, _ in packages} | {"SHA256SUMS"})

    def test_publishes_expected_image_and_companion_packages(self):
        self.check_bundle([("image.deb", IMAGE), ("tuning.deb", "turbodecky-tuning")])

    def test_rejects_build_only_baseline_before_creating_zip(self):
        self.check_bundle([("image.deb", IMAGE), ("generic-pc-baseline.deb", BASELINE)],
                          "Build-only baseline leaked")

    def test_rejects_old_image_even_renamed(self):
        self.check_bundle([("image.deb", IMAGE), ("innocent.deb", BASELINE)],
                          "Unexpected image")

    def test_rejects_duplicate_expected_image(self):
        self.check_bundle([("image.deb", IMAGE), ("duplicate.deb", IMAGE)],
                          "got 2")

    def test_rejects_missing_image(self):
        self.check_bundle([("tuning.deb", "turbodecky-tuning")], "got 0")

    def test_config_seed_is_nested_below_the_package_collection(self):
        builder = (ROOT / "scripts/build-kernelnote-core.sh").read_text()
        rewriter = (ROOT / "scripts/apply-upstream-generic.py").read_text()
        self.assertIn('GENERIC_PC_BASELINE_DIR="$WORKDIR/config-seed"', rewriter)
        self.assertIn('GENERIC_PC_BASELINE_DEB="$GENERIC_PC_BASELINE_DIR/', rewriter)
        self.assertIn('find "$WORKDIR" -maxdepth 1', builder)


if __name__ == "__main__":
    unittest.main()
