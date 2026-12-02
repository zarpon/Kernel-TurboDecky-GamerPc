#!/usr/bin/env python3
"""Guard the dmemcg-booster fallback against parallel make clean/all races."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BUILD_SCRIPT = ROOT / "scripts" / "build-vram-package.sh"


class DmemcgBuildOrderTests(unittest.TestCase):
    def test_fallback_build_serializes_clean_before_all(self) -> None:
        source = BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertNotIn('make -C "$SRC" clean all', source)
        pattern = r'(?m)^\s*make -C "\$SRC" clean\s*\n\s*make -C "\$SRC" all\s*$'
        self.assertEqual(len(re.findall(pattern, source)), 1)

    @unittest.skipUnless(shutil.which("make"), "GNU make not installed")
    def test_makeflags_parallel_build_from_clean_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "Makefile").write_text(
                "all: final\n"
                "final: first.o second.o\n"
                "\tcat first.o second.o > final\n"
                "first.o:\n\tprintf first > first.o\n"
                "second.o:\n\tprintf second > second.o\n"
                "clean:\n\trm -f first.o second.o final\n"
                ".PHONY: all clean\n",
                encoding="utf-8",
            )
            env = dict(os.environ, MAKEFLAGS="-j8")
            for goal in ("clean", "all"):
                subprocess.run(
                    ["make", "-C", str(root), goal], env=env,
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
                )
            self.assertEqual((root / "final").read_text(encoding="utf-8"), "firstsecond")


if __name__ == "__main__":
    unittest.main()
