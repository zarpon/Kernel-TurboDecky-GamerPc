"""Native PerfOpt may replace the old patch only on reviewed Linux bytes."""
import os
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

CORE = Path(__file__).resolve().parents[1] / "scripts/build-kernelnote-core.sh"


class NativePerfOptTests(unittest.TestCase):
    def run_function(self, version, drift=False):
        text = CORE.read_text()
        code = re.search(r"(?ms)^apply_iommu_perfopt_patch\(\) \{.*?^\}", text).group()
        reviewed = re.search(r"(?ms)^([a-f\d]{40} drivers/iommu/amd/.*?)(?=^PERFOPT_RC6_BLOBS$)",
                             code).group(1)
        if version in {"7.4-rc7", "7.4"}:
            reviewed = reviewed.replace("e3b3a2eebd954781a27f088f22aeeaa74bab67eb",
                                        "5bd34ee2717b13ec3fcae86f7ca485f7a771bee4")
        if version == "7.4":
            reviewed = reviewed.replace("58f63298493b48c3847dd20da69bcc7361e7b4bd",
                                        "69f38ca8ff87006b0baea57d759baeca0622e4d2")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "hashes").write_text(reviewed)
            git = root / "git"
            git.write_text("""#!/bin/sh
case "$1" in
  hash-object)
    if [ "$DRIFT" = yes ] && [ "$3" = drivers/iommu/amd/init.c ]; then
      printf '%040d\\n' 0
    else
      awk -v path="$3" '$2 == path {print $1}' "$FIXTURE/hashes"
    fi
    ;;
  *) echo "attempted legacy patch command: $*" >&2; exit 1;;
esac
""")
            git.chmod(0o755)
            env = {**os.environ, "PATH": f"{d}:{os.environ['PATH']}",
                   "FIXTURE": d, "LOGDIR": d, "KERNEL_VERSION": version,
                   "DRIFT": "yes" if drift else "no"}
            result = subprocess.run(["bash", "-euo", "pipefail", "-c",
                                     code + "\napply_iommu_perfopt_patch fixture.patch"],
                                    env=env, capture_output=True, text=True)
            record = root / "04-iommu-perfopt-native.log"
            return result, record.read_text() if record.exists() else None

    def test_reviewed_source_keeps_native_perfopt_without_applying_v3(self):
        result, log = self.run_function("7.4-rc6")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verified native AMD IOMMU PerfOpt", log)
        self.assertNotIn("Applying the AMD IOMMU PerfOpt v3 patch", result.stdout)

    def test_rc7_accepts_only_its_reviewed_native_blobs(self):
        result, log = self.run_function("7.4-rc7")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Linux 7.4-rc7", log)
        changed, missing = self.run_function("7.4-rc7", drift=True)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIsNone(missing)

    def test_final_74_keeps_native_protection_on_reviewed_source(self):
        result, log = self.run_function("7.4")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Verified native AMD IOMMU PerfOpt: Linux 7.4", log)
        changed, missing = self.run_function("7.4", drift=True)
        self.assertNotEqual(changed.returncode, 0)
        self.assertIsNone(missing)

    def test_changed_source_fails_without_applying_v3(self):
        result, log = self.run_function("7.4-rc6", drift=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(log)
        self.assertIn("source changed: drivers/iommu/amd/init.c", result.stderr)
        self.assertNotIn("Applying the AMD IOMMU PerfOpt v3 patch", result.stdout)

    def test_other_kernels_keep_existing_patch_checks(self):
        result, log = self.run_function("7.3.8")
        self.assertNotEqual(result.returncode, 0)
        self.assertIsNone(log)
        self.assertIn("attempted legacy patch command: apply --check", result.stdout)
        self.assertIn("patch does not match", result.stderr)
