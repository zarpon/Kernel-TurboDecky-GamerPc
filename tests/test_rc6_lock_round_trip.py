"""Exercise the resolver CLI and validate the lock reloaded from disk."""
import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


class Rc6LockRoundTrip(unittest.TestCase):
    def test_cli_persists_verified_r2_provenance_without_zram_port(self):
        for target in ("7.4-rc6", "7.4-rc7"):
            with self.subTest(target=target):
                self.check_round_trip(target)

    def check_round_trip(self, target):
        resolver = load("rc6_round_trip_resolver", "resolve-patch-sources.py")
        validator = load("rc6_round_trip_validator", "validate-resolved-patches.py")
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            manifest = root / "manifest.json"
            manifest.write_text('{"schema":1,"components":{}}')
            dest = root / "resolved"
            native = b"synthetic native patch for disk round-trip"
            latest = b"synthetic reviewed r2 patch"
            native_sha = hashlib.sha256(native).hexdigest()
            latest_sha = hashlib.sha256(latest).hexdigest()
            record = {
                "kind": "git_patch", "output": "files/01-bore.patch",
                "repo": "https://github.com/firelzrd/bore-scheduler.git",
                "ref": "main", "commit": "a" * 40, "repo_dir": "repos/bore",
                "selected_path": resolver.BORE_74_RC6_NATIVE_PATH,
                "path": resolver.BORE_74_RC6_NATIVE_PATH,
                "selection": "exact", "project_version": "7.0.1",
                "kernel_target": "7.4-rc4", "sha256": native_sha, "size": len(native),
            }
            lock = {"schema": 1, "kernel": {"version": target, "series": "7.4"},
                    "components": {"bore": record}}

            def resolve(*args, **kwargs):
                payload = dest / record["output"]
                payload.parent.mkdir(parents=True)
                payload.write_bytes(native)
                (dest / "patch-lock.json").write_text(json.dumps(lock))
                return lock

            argv = ["resolve-patch-sources.py", "--manifest", str(manifest),
                    "--output-dir", str(dest), "--kernel-version", target,
                    "--kernel-series", "7.4"]
            with (
                patch.object(sys, "argv", argv),
                patch.object(resolver.base, "resolve", side_effect=resolve),
                patch.object(resolver.base, "read_git_blob",
                             return_value=(latest, resolver.BORE_73_LATEST_R2_PATH)),
                patch.object(resolver, "BORE_74_RC6_NATIVE_SHA256", native_sha),
                patch.object(resolver, "BORE_73_LATEST_R2_SHA256", latest_sha),
            ):
                resolver.main()
            lock_path = dest / "patch-lock.json"
            saved = json.loads(lock_path.read_text())["components"]["bore"]
            self.assertEqual(saved, record)
            self.assertEqual(saved["latest_reviewed_revision"]["sha256"], latest_sha)
            self.assertEqual(saved["latest_reviewed_revision"]["commit"], "a" * 40)
            # The production validator's immutable hashes must reject these
            # deliberately synthetic patches even though metadata was saved.
            with self.assertRaisesRegex(validator.IntegrityError, "r2-equivalence"):
                validator.validate_lock(lock_path)
