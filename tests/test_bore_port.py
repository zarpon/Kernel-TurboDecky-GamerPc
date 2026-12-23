#!/usr/bin/env python3
"""Contract checks for the current dynamic BORE and sched_ext build path."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "scripts/build-kernelnote-core.sh"
WRAPPER = ROOT / "scripts/build-kernelnote.sh"
MANIFEST = ROOT / "config/patch-sources.json"
FINALIZER = ROOT / "scripts/finalize-bore-stable-port.py"
FINALIZER_BASE = ROOT / "scripts/finalize-bore-stable-port-base.py"
LOCK = "__DYNAMIC_PATCH_LOCK_REQUIRED__"


class BoreLinuxPortTests(unittest.TestCase):
    def test_build_defers_bore_to_the_exact_dynamic_lock(self) -> None:
        core = CORE.read_text(encoding="utf-8")
        finalizer = FINALIZER.read_text(encoding="utf-8") + FINALIZER_BASE.read_text(encoding="utf-8")
        self.assertIn(f'BORE_REPO="{LOCK}"', core)
        self.assertIn(f'BORE_COMMIT="{LOCK}"', core)
        self.assertIn(f'BORE_PATCH_PATH="{LOCK}"', core)
        self.assertIn(f'BORE_PORT_VERSION="{LOCK}"', core)
        self.assertIn("load_locked_bore", finalizer)
        self.assertNotIn("6.8.0-rc1", finalizer)
        self.assertIn('apply_bore_patch "$BORE_PATCH"', core)
        function = core.split("apply_bore_patch() {", 1)[1].split("apply_adios_patch() {", 1)[0]
        self.assertIn("--dry-run", function)
        self.assertIn("--fuzz=0", function)

    def test_bore_runtime_revision_guard_accepts_only_current_or_base_banner(self) -> None:
        core = CORE.read_text(encoding="utf-8")
        function = re.search(r"(?ms)^validate_bore_runtime_version\(\) \{\n.*?^\}\n", core)
        self.assertIsNotNone(function)
        script = "set -Eeuo pipefail\n" + function.group(0) + 'validate_bore_runtime_version "$1"\n'
        with tempfile.TemporaryDirectory() as directory:
            header = Path(directory) / "bore.h"
            for release, banner, accepted in (
                ("7.1.0r2", "7.1.0", True), ("7.1.0r2", "7.1.0r2", True),
                ("7.1.0r2", "7.1.0r3", False), ("7.1.0r2", "7.0.9", False),
                ("7.1.0-rc1", "7.1.0", False),
            ):
                with self.subTest(release=release, banner=banner):
                    header.write_text(f'#define SCHED_BORE_VERSION  "{banner}"\n')
                    result = subprocess.run(["bash", "-c", script, "bore-test", str(header)],
                                            env=dict(os.environ, BORE_PORT_VERSION=release), check=False)
                    self.assertEqual(result.returncode == 0, accepted)

    def test_sched_ext_coexistence_is_lock_only_and_applied_after_bore(self) -> None:
        core = CORE.read_text(encoding="utf-8")
        self.assertIn(f'BORE_SCHED_EXT_REPO="{LOCK}"', core)
        self.assertIn(f'BORE_SCHED_EXT_COMMIT="{LOCK}"', core)
        self.assertIn(f'BORE_SCHED_EXT_PATCH_PATH="{LOCK}"', core)
        self.assertIn(f'BORE_SCHED_EXT_PORT_UPSTREAM_SHA256="{LOCK}"', core)
        self.assertLess(
            core.index('apply_bore_patch "$BORE_PATCH"'),
            core.index('apply_bore_sched_ext_coexistence_fix "$BORE_SCHED_EXT_PATCH"'),
        )
        function = core.split("apply_bore_sched_ext_coexistence_fix() {", 1)[1].split("apply_adios_patch() {", 1)[0]
        self.assertIn("--dry-run", function)
        self.assertIn("--fuzz=0", function)
        self.assertIn("include/linux/sched/bore.h", function)
        wrapper = WRAPPER.read_text(encoding="utf-8")
        shared_anchor = (
            'apply_cast_testing_patch "$CAST_PATCH"\n'
            'apply_bore_patch "$BORE_PATCH"\n'
            'apply_bore_sched_ext_coexistence_fix "$BORE_SCHED_EXT_PATCH"\n'
            'apply_adios_patch "$PATCHDIR/0003-adios-current.patch"\n'
        )
        self.assertIn(shared_anchor, core)
        self.assertIn(shared_anchor, wrapper)
        self.assertIn(
            'apply_bore_sched_ext_coexistence_fix "$BORE_SCHED_EXT_PATCH"\n'
            'apply_poc_patch "$POC_PATCH"',
            wrapper,
        )

    def test_bore_and_sched_ext_reject_fuzzy_context_before_mutating_source(self) -> None:
        core = CORE.read_text(encoding="utf-8")
        source = "changed start\nbefore-a\nbefore-b\nold\nafter-a\nafter-b\nchanged end\n"
        patch_data = (
            "diff --git a/fixture.c b/fixture.c\n"
            "--- a/fixture.c\n+++ b/fixture.c\n"
            "@@ -1,7 +1,7 @@\n"
            " original start\n before-a\n before-b\n-old\n+new\n"
            " after-a\n after-b\n original end\n"
        )
        for name, log_name in (
            ("apply_bore_patch", "01-bore.dry-run.log"),
            ("apply_bore_sched_ext_coexistence_fix", "01-bore-sched-ext.dry-run.log"),
        ):
            with self.subTest(function=name), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                tree = root / "linux"
                tree.mkdir()
                tracked = tree / "fixture.c"
                tracked.write_text(source)
                patch = root / "source.patch"
                patch.write_text(patch_data)
                logs = root / "logs"
                logs.mkdir()
                environment = dict(os.environ, LC_ALL="C", KERNELDIR=str(tree), LOGDIR=str(logs),
                                   BORE_PORT_VERSION="7.0.1", KERNEL_VERSION="7.3.7")
                # This fixture demonstrates the unsafe default: patch succeeds
                # after ignoring both changed outer context lines with fuzz 1.
                default = subprocess.run(
                    ["patch", "--batch", "--forward", "--strip=1", "--dry-run"],
                    cwd=tree, env=environment, input=patch_data, text=True, capture_output=True,
                )
                self.assertEqual(default.returncode, 0, default.stdout + default.stderr)
                self.assertIn("with fuzz", default.stdout)
                self.assertEqual(tracked.read_text(), source)

                function = re.search(rf"(?ms)^{name}\(\) \{{\n.*?^\}}\n", core)
                self.assertIsNotNone(function)
                script = (
                    "set -Eeuo pipefail\n"
                    "report_bore_rejects() { :; }\n"
                    + function.group(0)
                    + f'{name} "$1"\n'
                )
                result = subprocess.run(
                    ["bash", "-c", script, "bore-test", str(patch)],
                    cwd=tree, env=environment, text=True, capture_output=True,
                )
                self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("FAILED", (logs / log_name).read_text())
                self.assertEqual(tracked.read_text(), source)
                self.assertEqual(patch.read_text(), patch_data)
                self.assertFalse(list(tree.rglob("*.rej")))
                self.assertFalse(list(tree.rglob("*.orig")))

    def test_dynamic_manifest_resolves_current_bore_and_sched_ext(self) -> None:
        manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))["components"]
        bore = manifest["bore"]
        self.assertEqual(bore["repo"], "https://github.com/firelzrd/bore-scheduler.git")
        self.assertEqual(bore["ref"], "main")
        self.assertFalse(bore["require_exact_series"])
        self.assertEqual(bore["fallback_globs"], [
            "patches/stable/*bore-*.patch", "patches/testing/*bore-*.patch"
        ])
        finalizer = FINALIZER.read_text(encoding="utf-8")
        self.assertIn("LINUX_74_BORE_BASE_SHA256", finalizer)
        self.assertIn("_reviewed_linux74_bore", finalizer)
        self.assertEqual(bore["output"], "01-bore.patch")
        self.assertEqual(
            bore["exact_globs"],
            [
                "patches/testing/0001-linux{series}*-bore-*.patch",
                "patches/stable/0001-linux{series}*-bore-*.patch",
                "patches/stable/linux-{series}-bore/0001-linux{series}*-bore-*.patch",
            ],
        )
        self.assertEqual(
            bore["project_version_regex"],
            r"bore[-_]?([0-9]+(?:\.[0-9]+)+(?:-rc[0-9]+|r[0-9]+)?)",
        )
        self.assertNotIn("approved_sha256", bore)
        sched_ext = manifest["bore_sched_ext_coexistence"]
        self.assertEqual(sched_ext["repo"], "https://github.com/firelzrd/bore-scheduler.git")
        self.assertEqual(sched_ext["ref"], "main")
        self.assertEqual(sched_ext["output"], "01-bore-sched-ext-coexistence-fix.patch")
        self.assertEqual(sched_ext["exact_globs"], ["patches/additions/0002-sched-ext-coexistence-fix.patch"])


if __name__ == "__main__":
    unittest.main()
