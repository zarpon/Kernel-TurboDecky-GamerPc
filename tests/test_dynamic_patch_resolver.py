#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
RESOLVER = ROOT / "scripts/resolve-patch-sources.py"
REWRITER = ROOT / "scripts/apply-dynamic-patch-sources.py"
SPEC = importlib.util.spec_from_file_location("resolve_patch_sources", RESOLVER)
assert SPEC and SPEC.loader
resolver_module = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = resolver_module
SPEC.loader.exec_module(resolver_module)


def run(*args: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, cwd=cwd, check=True, text=True, capture_output=True)


def patch(subject: str, marker: str = "marker") -> str:
    return (
        f"From {'1'*40} Mon Sep 17 00:00:00 2001\n"
        f"Subject: [PATCH] {subject}\n\n"
        f"diff --git a/{marker}.c b/{marker}.c\n"
        f"--- a/{marker}.c\n"
        f"+++ b/{marker}.c\n"
        "@@ -1 +1 @@\n-old\n+new\n"
    )


def init_repo(path: Path, files: dict[str, str]) -> None:
    path.mkdir(parents=True)
    run("git", "init", "-q", "-b", "main", cwd=path)
    run("git", "config", "user.email", "test@example.invalid", cwd=path)
    run("git", "config", "user.name", "Test", cwd=path)
    for name, content in files.items():
        target = path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    run("git", "add", ".", cwd=path)
    run("git", "commit", "-qm", "fixture", cwd=path)


class ResolverTests(unittest.TestCase):
    def test_immutable_http_revision_metadata_is_preserved_in_lock(self) -> None:
        commit = "fab45b962749184e1a1a57c7c583782b78fad539"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manifest = {"components": {"libbpf_uninitialized": {
                "kind": "http_patch", "output": "13-libbpf.patch",
                "urls": [f"https://github.com/torvalds/linux/commit/{commit}.patch"],
                "project_version": "v4", "upstream_commit": commit,
            }}}
            with mock.patch.object(resolver_module.base, "fetch_url", return_value=patch("libbpf fixture").encode()):
                lock = resolver_module.resolve(manifest, root / "resolved", resolver_module.KernelVersion.parse("7.3.6"), "7.3")
            component = lock["components"]["libbpf_uninitialized"]
            self.assertEqual(component["project_version"], "v4")
            self.assertEqual(component["upstream_commit"], commit)

    def test_real_adios_names_select_latest_release_then_native_variant(self) -> None:
        upstream_paths = {
            "patches/stable/0001-linux7.3-rc1-ADIOS-3.3.0r3.patch": patch("ADIOS 3.3.0r3", "adios"),
            "patches/testing/0001-6.18.3-adios-v4.0.0-rc1.patch": patch("ADIOS 4.0.0-rc1", "adios"),
        }
        for native in (False, True):
            with self.subTest(native=native), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                repo = root / "repo"
                files = dict(upstream_paths)
                if native:
                    files["patches/testing/0001-7.3.6-adios-v4.0.0-rc1.patch"] = patch("ADIOS 4.0.0-rc1", "adios")
                init_repo(repo, files)
                spec = json.loads((ROOT / "config/patch-sources.json").read_text())["components"]["adios"]
                spec.update(repo=str(repo), required_markers=["ADIOS"])
                lock = resolver_module.resolve({"components": {"adios": spec}}, root / "resolved", resolver_module.KernelVersion.parse("7.3.6"), "7.3")
                record = lock["components"]["adios"]
                self.assertEqual(record["project_version"], "4.0.0-rc1")
                self.assertEqual(record["latest_upstream_version"], "4.0.0-rc1")
                self.assertEqual(record["selection"], "exact" if native else "fallback")
                self.assertEqual(record["kernel_target"], "7.3.6" if native else "6.18.3")

    def test_invalid_latest_release_never_silently_downgrades(self) -> None:
        for invalid in ("not a patch\n", patch("demo 3.0", "wrong_marker"), "missing.patch\n"):
            with self.subTest(invalid=invalid), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                repo = root / "repo"
                init_repo(repo, {
                    "patches/linux7.1-demo-2.0.patch": patch("demo 2.0", "required_marker"),
                    "patches/linux7.2-demo-3.0.patch": invalid,
                })
                manifest = {"components": {"demo": {
                    "kind": "git_patch", "repo": str(repo), "ref": "main",
                    "exact_globs": ["patches/linux{series}*-demo-*.patch"],
                    "fallback_globs": ["patches/*-demo-*.patch"],
                    "project_version_regex": r"demo-([0-9.]+)",
                    "required_markers": ["required_marker"], "output": "demo.patch",
                }}}
                output = root / "resolved"
                output.mkdir()
                previous_lock = output / "patch-lock.json"
                previous_lock.write_text("previous validated lock\n")
                with self.assertRaisesRegex(
                    resolver_module.ResolverError,
                    "newest upstream release 3.0.*refuse downgrade to 2.0",
                ):
                    resolver_module.resolve(manifest, output, resolver_module.KernelVersion.parse("7.1.3"), "7.1")
                self.assertEqual(previous_lock.read_text(), "previous validated lock\n")

    def test_invalid_native_variant_can_use_same_latest_release_for_port(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "repo"
            init_repo(repo, {
                "patches/linux7.1-demo-2.0.patch": patch("demo 2.0", "required_marker"),
                "patches/linux7.1-demo-3.0.patch": "not a patch\n",
                "patches/linux7.2-demo-3.0.patch": patch("demo 3.0", "required_marker"),
            })
            manifest = {"components": {"demo": {
                "kind": "git_patch", "repo": str(repo), "ref": "main",
                "exact_globs": ["patches/linux{series}*-demo-*.patch"],
                "fallback_globs": ["patches/*-demo-*.patch"],
                "project_version_regex": r"demo-([0-9.]+)",
                "required_markers": ["required_marker"], "output": "demo.patch",
            }}}
            lock = resolver_module.resolve(manifest, root / "resolved", resolver_module.KernelVersion.parse("7.1.3"), "7.1")
            record = lock["components"]["demo"]
            self.assertEqual(record["latest_upstream_version"], "3.0")
            self.assertEqual(record["project_version"], "3.0")
            self.assertEqual(record["selected_path"], "patches/linux7.2-demo-3.0.patch")
            self.assertEqual(record["selection"], "fallback")

    def test_exact_only_policy_cannot_hide_a_newer_foreign_release(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / "repo"
            init_repo(repo, {
                "patches/linux7.1-demo-2.0.patch": patch("demo 2.0"),
                "patches/linux7.2-demo-3.0.patch": patch("demo 3.0"),
            })
            manifest = {"components": {"demo": {
                "kind": "git_patch", "repo": str(repo), "ref": "main",
                "exact_globs": ["patches/linux{series}*-demo-*.patch"],
                "fallback_globs": ["patches/*-demo-*.patch"],
                "project_version_regex": r"demo-([0-9.]+)",
                "require_exact_series": True, "output": "demo.patch",
            }}}
            with self.assertRaisesRegex(resolver_module.ResolverError, "refuse downgrade to 2.0"):
                resolver_module.resolve(manifest, root / "resolved", resolver_module.KernelVersion.parse("7.1.3"), "7.1")

    def test_remote_commands_have_a_bounded_timeout(self) -> None:
        with mock.patch.object(
            resolver_module.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(["git", "fetch"], 7),
        ):
            with self.assertRaisesRegex(resolver_module.ResolverError, "timed out after 7s"):
                resolver_module.run(["git", "fetch"], timeout=7)

    def test_latest_exact_version_and_latest_release_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            init_repo(
                repo,
                {
                    "patches/stable/0001-linux7.1-lru_cast-0.7.9.patch": patch("lru_cast 0.7.9"),
                    "patches/testing/0001-linux7.1-lru_cast-0.8.0.patch": patch("lru_cast 0.8.0"),
                    "patches/stable/0001-linux6.19.3-nap-v0.6.0.patch": patch("nap 0.6.0"),
                    "patches/stable/0001-linux6.18.3-nap-v0.9.0.patch": patch("nap 0.9.0"),
                },
            )
            raw = tmp / "fixed.patch"
            raw.write_text(patch("fixed"), encoding="utf-8")
            manifest = {
                "schema": 1,
                "components": {
                    "cast": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/stable/*linux{series}*lru_cast*.patch", "patches/testing/*linux{series}*lru_cast*.patch"],
                        "fallback_globs": ["patches/*/*lru_cast*.patch"],
                        "require_exact_series": False,
                        "output": "cast.patch",
                        "project_version_regex": r"lru_cast-([0-9.]+)",
                    },
                    "nap": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/stable/*linux{series}*nap*.patch"],
                        "fallback_globs": ["patches/stable/*nap*.patch"],
                        "require_exact_series": False,
                        "output": "nap.patch",
                        "project_version_regex": r"nap-v([0-9.]+)",
                    },
                    "fixed": {
                        "kind": "http_patch",
                        "urls": [raw.as_uri()],
                        "output": "fixed.patch",
                    },
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output = tmp / "resolved"
            run(
                "python3", str(RESOLVER),
                "--manifest", str(manifest_path),
                "--output-dir", str(output),
                "--kernel-version", "7.1.3",
                "--kernel-series", "7.1",
            )
            lock = json.loads((output / "patch-lock.json").read_text())
            self.assertIn("0.8.0", lock["components"]["cast"]["path"])
            self.assertIn("6.18.3", lock["components"]["nap"]["path"])
            self.assertEqual(lock["components"]["nap"]["project_version"], "0.9.0")
            self.assertEqual(lock["components"]["nap"]["selection"], "fallback")
            self.assertEqual((output / "files/fixed.patch").read_text(), raw.read_text())

            record = lock["components"]["cast"]
            clone = tmp / "consumer"
            run("git", "init", "-q", str(clone))
            run("git", "-C", str(clone), "remote", "add", "origin", str(output / record["repo_dir"]))
            run("git", "-C", str(clone), "fetch", "--depth=1", "origin", record.get("snapshot_commit", record["commit"]))
            shown = run("git", "-C", str(clone), "show", f"FETCH_HEAD:{record['path']}").stdout
            self.assertIn("lru_cast 0.8.0", shown)

    def test_latest_release_outranks_kernel_distance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            init_repo(
                repo,
                {
                    "patches/stable/0001-linux7.2-demo-v1.0.patch": patch("demo 1.0"),
                    "patches/stable/0001-linux7.9-demo-v9.0.patch": patch("demo 9.0"),
                    "patches/stable/0001-linux7.0-demo-v2.0.patch": patch("demo 2.0"),
                },
            )
            manifest = {
                "schema": 1,
                "components": {
                    "demo": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/stable/*linux{series}*demo*.patch"],
                        "fallback_globs": ["patches/stable/*demo*.patch"],
                        "require_exact_series": False,
                        "output": "demo.patch",
                        "project_version_regex": r"demo-v([0-9]+(?:\.[0-9]+)*)",
                    }
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output = tmp / "resolved"
            run(
                "python3", str(RESOLVER), "--manifest", str(manifest_path),
                "--output-dir", str(output), "--kernel-version", "7.1.3",
                "--kernel-series", "7.1",
            )
            record = json.loads((output / "patch-lock.json").read_text())["components"]["demo"]
            self.assertIn("linux7.9", record["selected_path"])
            self.assertEqual(record["project_version"], "9.0")

    def test_same_upstream_11_native_618_beats_73_variant_and_older_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            repo = tmp / "repo"
            init_repo(repo, {
                "patches/stable/0001-linux6.18.53-demo-v1.0.patch": patch("demo 1.0"),
                "patches/testing/0001-linux6.18.22-demo-v1.1.patch": patch("demo 1.1 native"),
                "patches/testing/0001-linux7.3-rc1-demo-v1.1.patch": patch("demo 1.1 foreign"),
            })
            manifest = {
                "schema": 1,
                "components": {
                    "demo": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": [
                            "patches/testing/*linux{series}*demo*.patch",
                            "patches/stable/*linux{series}*demo*.patch",
                        ],
                        "fallback_globs": ["patches/*/*demo*.patch"],
                        "require_exact_series": False,
                        "output": "demo.patch",
                        "project_version_regex": r"demo-v([0-9]+(?:\.[0-9]+)*)",
                    }
                },
            }
            path = tmp / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            output = tmp / "resolved"
            run(
                sys.executable, str(RESOLVER),
                "--manifest", str(path), "--output-dir", str(output),
                "--kernel-version", "6.18.53", "--kernel-series", "6.18",
            )
            record = json.loads((output / "patch-lock.json").read_text())["components"]["demo"]
            self.assertIn("linux6.18.22-demo-v1.1.patch", record["selected_path"])
            self.assertEqual(record["project_version"], "1.1")
            self.assertEqual(record["selection"], "exact")

    def test_newest_upstream_requires_port_when_no_native_variant_for_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            repo = tmp / "repo"
            init_repo(repo, {
                "patches/testing/0001-linux6.18.22-demo-v1.0.patch": patch("demo native older"),
                "patches/testing/0001-linux7.3-rc1-demo-v1.1.patch": patch("demo 1.1 foreign"),
            })
            manifest = {
                "schema": 1,
                "components": {
                    "demo": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/testing/*linux{series}*demo*.patch"],
                        "fallback_globs": ["patches/testing/*demo*.patch"],
                        "require_exact_series": False,
                        "output": "demo.patch",
                        "project_version_regex": r"demo-v([0-9]+(?:\.[0-9]+)*)",
                    }
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output = tmp / "resolved"
            run(
                sys.executable, str(RESOLVER),
                "--manifest", str(manifest_path), "--output-dir", str(output),
                "--kernel-version", "6.18.53", "--kernel-series", "6.18",
            )
            record = json.loads((output / "patch-lock.json").read_text())["components"]["demo"]
            self.assertIn("linux7.3-rc1-demo-v1.1.patch", record["selected_path"])
            self.assertEqual(record["project_version"], "1.1")
            self.assertEqual(record["selection"], "fallback")

    def test_newer_foreign_r2_beats_older_native_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            repo = tmp / "repo"
            init_repo(repo, {
                "patches/testing/0001-linux6.18.22-lru_cast-0.12.0.patch": patch("CAST native"),
                "patches/testing/0001-linux7.3-rc1-lru_cast-0.12.0r2.patch": patch("CAST r2 foreign"),
            })
            manifest = {
                "schema": 1,
                "components": {
                    "cast": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/testing/*linux{series}*lru_cast*.patch"],
                        "fallback_globs": ["patches/testing/*lru_cast*.patch"],
                        "require_exact_series": False,
                        "output": "cast.patch",
                        "project_version_regex": r"lru_cast-([0-9]+(?:\.[0-9]+)*(?:r[0-9]+)?)",
                    }
                },
            }
            path = tmp / "manifest.json"
            path.write_text(json.dumps(manifest), encoding="utf-8")
            output = tmp / "resolved"
            run(
                sys.executable, str(RESOLVER),
                "--manifest", str(path), "--output-dir", str(output),
                "--kernel-version", "6.18.53", "--kernel-series", "6.18",
            )
            record = json.loads((output / "patch-lock.json").read_text())["components"]["cast"]
            self.assertIn("linux7.3-rc1-lru_cast-0.12.0r2.patch", record["selected_path"])
            self.assertEqual(record["project_version"], "0.12.0r2")
            self.assertEqual(record["selection"], "fallback")

    def test_latest_cast_100_rc1_uses_native_73_testing_patch(self) -> None:
        config = json.loads((ROOT / "config/patch-sources.json").read_text())
        pattern = config["components"]["cast"]["project_version_regex"]
        for suffix in ("6.18.22", "7.2-rc1", "7.3-rc7"):
            path = f"patches/testing/0001-linux{suffix}-lru_cast-1.0.0-rc1.patch"
            self.assertEqual(resolver_module.project_version(path, pattern), "1.0.0-rc1")
        self.assertLess(resolver_module.upstream_release_key("0.12.0"),
                        resolver_module.upstream_release_key("1.0.0-rc1"))
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            init_repo(repo, {
                "patches/stable/0001-linux7.3-rc7-lru_cast-0.12.0.patch": patch("old stable"),
                "patches/testing/0001-linux6.18.22-lru_cast-1.0.0-rc1.patch": patch("new foreign"),
                "patches/testing/0001-linux7.3-rc7-lru_cast-1.0.0-rc1.patch": patch("new native"),
            })
            src = {"schema": 1, "components": {"cast": {
                "kind": "git_patch", "repo": str(repo), "ref": "main",
                "exact_globs": ["patches/testing/*linux{series}*lru_cast*.patch",
                                "patches/stable/*linux{series}*lru_cast*.patch"],
                "fallback_globs": ["patches/*/*lru_cast*.patch"],
                "require_exact_series": False, "output": "cast.patch",
                "project_version_regex": pattern,
            }}}
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(src), encoding="utf-8")
            output = tmp / "resolved"
            run(sys.executable, str(RESOLVER), "--manifest", str(manifest_path),
                "--output-dir", str(output), "--kernel-version", "7.3-rc7",
                "--kernel-series", "7.3")
            record = json.loads((output / "patch-lock.json").read_text())["components"]["cast"]
            self.assertEqual(record["project_version"], "1.0.0-rc1")
            self.assertEqual(record["selection"], "exact")
            self.assertIn("linux7.3-rc7-lru_cast-1.0.0-rc1.patch", record["selected_path"])

    def test_upstream_release_order_rc_stable_and_post_release(self) -> None:
        key = resolver_module.upstream_release_key
        self.assertLess(key("1.1-rc2"), key("1.1"))
        self.assertLess(key("1.1"), key("1.1r2"))
        self.assertLess(key("1.1r2"), key("1.2-rc1"))
        self.assertLess(key("1.2-rc1"), key("1.2"))
        manifest = json.loads((ROOT / "config/patch-sources.json").read_text())
        for component, sample, expected in (
            ("poc", "patches/testing/0001-7.3-rc1-poc-selector-v3.0.1-rc2.patch", "3.0.1-rc2"),
            ("bore", "patches/stable/0001-linux7.3-rc2-bore-7.0.1r2.patch", "7.0.1r2"),
        ):
            with self.subTest(component=component):
                pattern = manifest["components"][component]["project_version_regex"]
                self.assertEqual(
                    resolver_module.project_version(sample, pattern), expected,
                )

    def test_historical_fallback_refs_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            init_repo(repo, {"patches/7.1/demo-v2.0.patch": patch("demo 2.0")})
            manifest = {
                "schema": 1,
                "components": {
                    "demo": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "fallback_refs": ["a" * 40],
                        "exact_globs": ["patches/{series}/demo-*.patch"],
                        "fallback_globs": ["patches/*/demo-*.patch"],
                        "require_exact_series": False,
                        "output": "demo.patch",
                        "project_version_regex": r"demo-v([0-9.]+)",
                    }
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = subprocess.run(
                [
                    "python3", str(RESOLVER), "--manifest", str(manifest_path),
                    "--output-dir", str(tmp / "resolved"), "--kernel-version", "7.1.3",
                    "--kernel-series", "7.1",
                ],
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("historical patch fallback is forbidden", result.stderr)

    def test_git_symlink_patch_is_followed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            init_repo(repo, {"patches/7.0/clear.patch": patch("clear target")})
            link = repo / "patches/7.1/clear.patch"
            link.parent.mkdir(parents=True)
            link.symlink_to("../7.0/clear.patch")
            run("git", "add", "-A", cwd=repo)
            run("git", "commit", "-qm", "series symlink", cwd=repo)
            manifest = {
                "schema": 1,
                "components": {
                    "clear": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/{series}/clear.patch"],
                        "fallback_globs": ["patches/*/clear.patch"],
                        "require_exact_series": False,
                        "output": "clear.patch",
                    }
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output = tmp / "resolved"
            run(
                "python3", str(RESOLVER), "--manifest", str(manifest_path),
                "--output-dir", str(output), "--kernel-version", "7.1.3",
                "--kernel-series", "7.1",
            )
            record = json.loads((output / "patch-lock.json").read_text())["components"]["clear"]
            self.assertEqual(record["selected_path"], "patches/7.1/clear.patch")
            self.assertEqual(record["path"], "patches/7.0/clear.patch")
            self.assertIn("clear target", (output / "files/clear.patch").read_text())

    def test_exact_required_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            init_repo(repo, {"patches/stable/linux7.0/demo.patch": patch("demo")})
            manifest = {
                "schema": 1,
                "components": {
                    "demo": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/stable/linux{series}/demo.patch"],
                        "fallback_globs": ["patches/stable/*/demo.patch"],
                        "require_exact_series": True,
                        "output": "demo.patch",
                    }
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            result = subprocess.run(
                [
                    "python3", str(RESOLVER), "--manifest", str(manifest_path),
                    "--output-dir", str(tmp / "resolved"), "--kernel-version", "7.1.3",
                    "--kernel-series", "7.1",
                ],
                text=True,
                capture_output=True,
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("no exact compatible current-upstream path", result.stderr)

    def test_dynamic_upstream_sha_is_recorded_in_the_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            repo = tmp / "repo"
            source = patch("bore 6.8.0", "kernel/sched/bore")
            selected_path = "patches/testing/0001-linux7.1.5-bore-6.8.0.patch"
            init_repo(repo, {selected_path: source})
            manifest = {
                "schema": 1,
                "components": {
                    "bore": {
                        "kind": "git_patch",
                        "repo": str(repo),
                        "ref": "main",
                        "exact_globs": ["patches/testing/*linux{series}*bore*.patch"],
                        "fallback_globs": [],
                        "require_exact_series": True,
                        "output": "bore.patch",
                        "project_version_regex": r"bore[-_]?([0-9]+(?:\.[0-9]+)+(?:-rc[0-9]+)?)",
                        "required_markers": ["kernel/sched/bore"],
                    }
                },
            }
            manifest_path = tmp / "manifest.json"
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            output_dir = tmp / "resolved"
            result = subprocess.run(
                [
                    "python3", str(RESOLVER), "--manifest", str(manifest_path),
                    "--output-dir", str(output_dir), "--kernel-version", "7.1.5",
                    "--kernel-series", "7.1",
                ],
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            lock = json.loads((output_dir / "patch-lock.json").read_text(encoding="utf-8"))
            record = lock["components"]["bore"]
            self.assertEqual(record["selection"], "exact")
            self.assertEqual(record["selected_path"], selected_path)
            self.assertEqual(record["project_version"], "6.8.0")
            self.assertRegex(record["commit"], r"^[0-9a-f]{40}$")
            self.assertEqual(record["sha256"], hashlib.sha256(source.encode()).hexdigest())
            self.assertEqual((output_dir / record["output"]).read_text(), source)


class RewriterTests(unittest.TestCase):
    def test_rewrite_is_idempotent_and_uses_local_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            components = {}
            git_names = {"bore", "bore_sched_ext_coexistence", "cast", "adios", "zram_ir", "poc", "nap", "generic_config_fixture"}
            requested = {
                "clear": "09-clear.patch", "o3": "11-o3.patch", "libbpf_uninitialized": "13-libbpf-uninitialized.patch",
                "cpu_optimizations": "14-cpu-optimizations.patch", "dkms_clang": "15-dkms-clang.patch",
                "clang_polly": "16-clang-polly.patch", "firmware_name": "17-firmware-name.patch",
                "minstrel_frac": "18-minstrel-frac.patch", "minstrel_fluctuation": "19-minstrel-fluctuation.patch",
                "minstrel_downgrade": "20-minstrel-downgrade.patch", "ath11k_remapped_ce": "21-ath11k-remapped-ce.patch",
                "ath11k_disable_key": "22-ath11k-disable-key.patch",
                "ath11k_rekey_flags": "23-ath11k-rekey-flags.patch",
            }
            for name in git_names:
                components[name] = {
                    "kind": "git_patch", "output": f"files/{name}.patch", "repo_dir": f"repos/{name}",
                    "commit": "a" * 40, "path": f"patches/{name}.patch", "ref": "main",
                    "project_version": "9.9.9",
                }
            components["generic_config_fixture"]["kind"] = "git_file"
            components["generic_config_fixture"]["output"] = "files/generic.config"
            for name, output in requested.items():
                components[name] = {"kind": "http_patch", "output": f"files/{output}"}
            lock = {"schema": 1, "components": components}
            lock_path = tmp / "lock.json"
            for name in git_names:
                output = tmp / components[name]["output"]
                output.parent.mkdir(parents=True, exist_ok=True)
                if name == "generic_config_fixture":
                    output.write_text("CONFIG_GENERIC_CPU=y\n", encoding="utf-8")
                else:
                    output.write_text(patch(f"{name} snapshot"), encoding="utf-8")
            lock_path.write_text(json.dumps(lock), encoding="utf-8")

            requested_calls = "".join(
                f'  "$REQUESTED_SERIES_DIR/{output}" "{prefix}" \\\n    "__DYNAMIC_PATCH_LOCK_REQUIRED__:{name}"\n'
                for name, output, prefix in [
                    ("clear", "09-clear.patch", "09-clear"),
                    ("o3", "11-o3.patch", "11-o3"),
                    ("libbpf_uninitialized", "13-libbpf-uninitialized.patch", "13-libbpf-uninitialized"),
                    ("cpu_optimizations", "14-cpu-optimizations.patch", "14-cpu-optimizations"),
                    ("dkms_clang", "15-dkms-clang.patch", "15-dkms-clang"),
                    ("clang_polly", "16-clang-polly.patch", "16-clang-polly"),
                    ("firmware_name", "17-firmware-name.patch", "17-firmware-name"),
                    ("minstrel_frac", "18-minstrel-frac.patch", "18-minstrel-frac"),
                    ("minstrel_fluctuation", "19-minstrel-fluctuation.patch", "19-minstrel-fluctuation"),
                    ("minstrel_downgrade", "20-minstrel-downgrade.patch", "20-minstrel-downgrade"),
                    ("ath11k_remapped_ce", "21-ath11k-remapped-ce.patch", "21-ath11k-remapped-ce"),
                    ("ath11k_disable_key", "22-ath11k-disable-key.patch", "22-ath11k-disable-key"),
                    ("ath11k_rekey_flags", "23-ath11k-rekey-flags.patch", "23-ath11k-rekey-flags"),
                ]
            )
            core = tmp / "core.sh"
            core.write_text(
                '#!/bin/bash\nROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"\n'
                'WORKDIR="$ROOT/work"\nLOGDIR="$ROOT/logs"\nARTIFACTS="$ROOT/artifacts"\nPATCHDIR="$WORKDIR/patches"\n'
                'GENERIC_CONFIG_URL="old"\nADIOS_URL="old"\n'
                'BORE_REPO="old"\nBORE_BRANCH="main"\nBORE_COMMIT="old"\nBORE_PATCH_PATH="old"\n'
                'BORE_SCHED_EXT_REPO="old"\nBORE_SCHED_EXT_COMMIT="old"\nBORE_SCHED_EXT_PATCH_PATH="old"\n'
                'CAST_REPO="old"\nCAST_COMMIT="old"\nCAST_PATCH_PATH="old"\nCAST_PATCH="$PATCHDIR/0002-lru-cast-0.7.7-testing-linux7.1.patch"\n'
                'rm -rf "$WORKDIR" "$LOGDIR" "$ARTIFACTS"\nmkdir -p "$PATCHDIR" "$LOGDIR" "$ARTIFACTS"\n'
                + requested_calls,
                encoding="utf-8",
            )
            wrapper = tmp / "wrapper.sh"
            wrapper.write_text(
                'ZRAM_IR_REPO="old"\nZRAM_IR_COMMIT="old"\nZRAM_IR_PATCH_PATH="old"\n'
                'POC_REPO="old"\nPOC_COMMIT="old"\nPOC_PATCH_PATH="old"\n'
                'NAP_REPO="old"\nNAP_COMMIT="old"\nNAP_PATCH_PATH="old"\n'
                'NAP_PATCH="$PATCHDIR/0006-nap-current-port.patch"\n'
                'PATCH_ZRAM_IR_VERSION="__DYNAMIC_PATCH_LOCK_REQUIRED__"\n'
                'PATCH_POC_VERSION="__DYNAMIC_PATCH_LOCK_REQUIRED__"\n'
                'PATCH_NAP_VERSION="__DYNAMIC_PATCH_LOCK_REQUIRED__"\n',
                encoding="utf-8",
            )
            run("python3", str(REWRITER), str(core), str(wrapper), str(lock_path))
            first_core = core.read_text()
            first_wrapper = wrapper.read_text()
            run("python3", str(REWRITER), str(core), str(wrapper), str(lock_path))
            self.assertEqual(first_core, core.read_text())
            self.assertEqual(first_wrapper, wrapper.read_text())
            self.assertIn("RESOLVED_PATCH_ROOT", first_core)
            self.assertIn("file://$RESOLVED_PATCH_ROOT/files/09-clear.patch", first_core)
            self.assertNotIn("https://example.invalid/", first_core)
            self.assertIn('$RESOLVED_PATCH_ROOT/materialized-repos/bore', first_core)
            self.assertIn('$RESOLVED_PATCH_ROOT/materialized-repos/bore_sched_ext_coexistence', first_core)
            self.assertNotIn('VRAM_PATCH_REPO', first_wrapper)
            rewritten_lock = json.loads(lock_path.read_text())
            bore = rewritten_lock["components"]["bore"]
            self.assertRegex(bore["snapshot_commit"], r"^[0-9a-f]{40}$")
            self.assertEqual(bore["commit"], bore["snapshot_commit"])
            self.assertEqual(bore["upstream_commit"], "a" * 40)
            self.assertFalse((tmp / bore["repo_dir"] / ".git/objects/info/alternates").exists())


class Bore73ReviewedEquivalenceTests(unittest.TestCase):
    STABLE_TARGETS = ("7.3", "7.3.0", "7.3.3", "7.3.4", "7.3.5", "7.3.6", "7.3.7", "7.3.10", "7.3.99")
    OTHER_TARGETS = ("7.3-rc1", "7.3-rc8", "7.2.7", "7.4.1", "7.30.7", "8.3.7")

    def test_reviewed_native_beats_r2_for_the_stable_series_but_not_newer_bore(self) -> None:
        config = json.loads((ROOT / "config/patch-sources.json").read_text(encoding="utf-8"))
        pattern = config["components"]["bore"]["project_version_regex"]
        native = resolver_module.BORE_73_EQUIVALENT_NATIVE_PATH
        r2 = resolver_module.BORE_73_LATEST_R2_PATH
        score = resolver_module.latest_first_candidate_score
        for version in self.STABLE_TARGETS:
            with self.subTest(kernel=version):
                kernel = resolver_module.base.KernelVersion.parse(version)
                self.assertGreater(score(native, kernel, pattern), score(r2, kernel, pattern))
                for newer in ("7.0.1r3", "7.0.2"):
                    self.assertGreater(
                        score(r2.replace("7.0.1r2", newer), kernel, pattern),
                        score(native, kernel, pattern),
                    )

    def test_rc6_native_bore_equivalence_is_pinned_and_never_beats_a_newer_revision(self):
        base = resolver_module.base
        native = resolver_module.BORE_74_RC6_NATIVE_PATH
        latest = resolver_module.BORE_73_LATEST_R2_PATH
        pattern = r"bore[-_]?([0-9]+(?:\.[0-9]+)+(?:-rc[0-9]+|r[0-9]+)?)"
        target = base.KernelVersion.parse("7.4-rc6")
        rank = resolver_module.latest_first_candidate_score
        self.assertGreater(rank(native, target, pattern), rank(latest, target, pattern))
        self.assertGreater(rank(latest.replace("r2", "r3"), target, pattern), rank(native, target, pattern))
        rc7 = base.KernelVersion.parse("7.4-rc7")
        self.assertGreater(rank(native, rc7, pattern), rank(latest, rc7, pattern))
        self.assertGreater(rank(latest.replace("r2", "r3"), rc7, pattern), rank(native, rc7, pattern))
        unreviewed_rc = base.KernelVersion.parse("7.4-rc8")
        self.assertGreater(rank(latest, unreviewed_rc, pattern), rank(native, unreviewed_rc, pattern))
        bad = {"components": {"bore": {
            "selected_path": native, "selection": "exact", "project_version": "7.0.1",
            "kernel_target": "7.4-rc4", "sha256": "0" * 64,
        }}}
        with self.assertRaisesRegex(base.ResolverError, "native source changed"):
            resolver_module.audit_bore_rc6_equivalence(bad, Path("."), target)

    def test_rcs_and_other_series_do_not_receive_the_revision_equivalence(self) -> None:
        config = json.loads((ROOT / "config/patch-sources.json").read_text(encoding="utf-8"))
        pattern = config["components"]["bore"]["project_version_regex"]
        native = resolver_module.BORE_73_EQUIVALENT_NATIVE_PATH
        r2 = resolver_module.BORE_73_LATEST_R2_PATH
        for version in self.OTHER_TARGETS:
            with self.subTest(kernel=version), tempfile.TemporaryDirectory() as directory:
                kernel = resolver_module.base.KernelVersion.parse(version)
                self.assertGreater(
                    resolver_module.latest_first_candidate_score(r2, kernel, pattern),
                    resolver_module.latest_first_candidate_score(native, kernel, pattern),
                )
                lock = {"components": {"bore": self.make_record()}}
                with mock.patch.object(resolver_module.base, "read_git_blob") as read_blob:
                    resolver_module.audit_reviewed_bore_73_equivalence(lock, Path(directory), kernel)
                read_blob.assert_not_called()
                self.assertNotIn("latest_reviewed_revision", lock["components"]["bore"])

    def test_real_git_resolution_selects_native_without_hiding_newer_releases(self) -> None:
        native_path = resolver_module.BORE_73_EQUIVALENT_NATIVE_PATH
        r2_path = resolver_module.BORE_73_LATEST_R2_PATH
        native_data = patch("linux7.3-rc2-bore-7.0.1", "kernel/sched/bore")
        r2_data = patch("linux7.2-rc1-bore-7.0.1r2", "kernel/sched/bore")
        for newer in (None, "7.0.1r3", "7.0.2"):
            with self.subTest(newer=newer), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                files = {native_path: native_data, r2_path: r2_data}
                if newer:
                    files[r2_path.replace("7.0.1r2", newer)] = patch(
                        f"linux7.2-rc1-bore-{newer}", "kernel/sched/bore"
                    )
                init_repo(root / "repo", files)
                spec = json.loads((ROOT / "config/patch-sources.json").read_text())["components"]["bore"]
                spec.update(repo=str(root / "repo"), required_markers=["kernel/sched/bore.c"])
                kernel = resolver_module.KernelVersion.parse("7.3.7")
                with (
                    mock.patch.object(resolver_module, "BORE_73_EQUIVALENT_NATIVE_SHA256", hashlib.sha256(native_data.encode()).hexdigest()),
                    mock.patch.object(resolver_module, "BORE_73_LATEST_R2_SHA256", hashlib.sha256(r2_data.encode()).hexdigest()),
                ):
                    lock = resolver_module.resolve({"components": {"bore": spec}}, root / "resolved", kernel, "7.3")
                    resolver_module.audit_reviewed_bore_73_equivalence(lock, root / "resolved", kernel)
                record = lock["components"]["bore"]
                self.assertEqual(record["latest_upstream_version"], newer or "7.0.1r2")
                self.assertEqual(record["project_version"], newer or "7.0.1")
                if newer:
                    self.assertEqual(record["selection"], "fallback")
                    self.assertNotIn("latest_reviewed_revision", record)
                else:
                    self.assertEqual(record["selection"], "exact")
                    self.assertEqual(record["selected_path"], native_path)
                    self.assertEqual(record["latest_reviewed_revision"]["commit"], record["commit"])
                    self.assertEqual(record["latest_reviewed_revision"]["version"], "7.0.1r2")

    def make_record(self) -> dict:
        return {
            "kind": "git_patch", "selection": "exact",
            "kernel_target": "7.3-rc2", "project_version": "7.0.1",
            "selected_path": resolver_module.BORE_73_EQUIVALENT_NATIVE_PATH,
            "sha256": resolver_module.BORE_73_EQUIVALENT_NATIVE_SHA256,
            "repo": "https://github.com/firelzrd/bore-scheduler.git",
            "ref": "main", "commit": "a" * 40, "repo_dir": "repos/bore",
        }

    def test_reviewed_latest_revision_is_locked(self) -> None:
        for version in self.STABLE_TARGETS:
            kernel = resolver_module.base.KernelVersion.parse(version)
            with self.subTest(kernel=version), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                lock = {"kernel": {"version": version}, "components": {"bore": self.make_record()}}
                with (
                    mock.patch.object(resolver_module.base, "read_git_blob", return_value=(
                        b"fixture-r2", resolver_module.BORE_73_LATEST_R2_PATH
                    )),
                    mock.patch.object(resolver_module.hashlib, "sha256") as digest,
                ):
                    digest.return_value.hexdigest.return_value = resolver_module.BORE_73_LATEST_R2_SHA256
                    resolver_module.audit_reviewed_bore_73_equivalence(lock, root, kernel)
                record = lock["components"]["bore"]
                self.assertEqual(record["latest_reviewed_revision"]["version"], "7.0.1r2")
                self.assertEqual(json.loads((root / "patch-lock.json").read_text()), lock)

    def test_native_and_latest_sha_changes_fail_closed(self) -> None:
        for version in ("7.3.7", "7.3.10", "7.3.99"):
            kernel = resolver_module.base.KernelVersion.parse(version)
            with self.subTest(kernel=version), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                record = self.make_record()
                record["sha256"] = "0" * 64
                with self.assertRaisesRegex(resolver_module.base.ResolverError, "native source changed"):
                    resolver_module.audit_reviewed_bore_73_equivalence(
                        {"components": {"bore": record}}, root, kernel
                    )
                record["sha256"] = resolver_module.BORE_73_EQUIVALENT_NATIVE_SHA256
                with mock.patch.object(resolver_module.base, "read_git_blob", return_value=(
                    b"tampered", resolver_module.BORE_73_LATEST_R2_PATH
                )):
                    with self.assertRaisesRegex(resolver_module.base.ResolverError, "upstream source changed"):
                        resolver_module.audit_reviewed_bore_73_equivalence(
                            {"components": {"bore": record}}, root, kernel
                        )

    def test_latest_revision_must_come_from_its_locked_git_path(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            record = self.make_record()
            with (
                mock.patch.object(resolver_module.base, "read_git_blob", return_value=(b"fixture-r2", "unrelated.patch")),
                mock.patch.object(resolver_module.hashlib, "sha256") as digest,
            ):
                digest.return_value.hexdigest.return_value = resolver_module.BORE_73_LATEST_R2_SHA256
                with self.assertRaisesRegex(resolver_module.base.ResolverError, "upstream source changed"):
                    resolver_module.audit_reviewed_bore_73_equivalence(
                        {"components": {"bore": record}}, Path(directory),
                        resolver_module.KernelVersion.parse("7.3.7"),
                    )

    def test_stable_series_validator_requires_equivalence_metadata(self) -> None:
        path = ROOT / "scripts/validate-resolved-patches.py"
        spec = importlib.util.spec_from_file_location("validate_bore_stable_series_lock", path)
        assert spec and spec.loader
        validator = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(validator)
        for version in self.STABLE_TARGETS:
            with self.subTest(kernel=version), tempfile.TemporaryDirectory() as directory:
                record = self.make_record()
                lock = {"kernel": {"version": version}, "components": {"bore": record}}
                with self.assertRaises(validator.IntegrityError):
                    validator.validate_bore_73_revision(lock, "bore", record)
                with (
                    mock.patch.object(resolver_module.base, "read_git_blob", return_value=(
                        b"fixture-r2", resolver_module.BORE_73_LATEST_R2_PATH
                    )),
                    mock.patch.object(resolver_module.hashlib, "sha256") as digest,
                ):
                    digest.return_value.hexdigest.return_value = resolver_module.BORE_73_LATEST_R2_SHA256
                    resolver_module.audit_reviewed_bore_73_equivalence(
                        lock, Path(directory), resolver_module.base.KernelVersion.parse(version)
                    )
                validator.validate_bore_73_revision(lock, "bore", record)
                # Materialization may replace commit with a local snapshot; the
                # equivalence must keep its original immutable upstream commit.
                record["upstream_commit"] = record["commit"]
                record["commit"] = "b" * 40
                validator.validate_bore_73_revision(lock, "bore", record)
                for field, value in (("sha256", "0" * 64), ("commit", "b" * 40), ("selected_path", "unrelated.patch")):
                    original = record["latest_reviewed_revision"][field]
                    record["latest_reviewed_revision"][field] = value
                    with self.subTest(field=field), self.assertRaises(validator.IntegrityError):
                        validator.validate_bore_73_revision(lock, "bore", record)
                    record["latest_reviewed_revision"][field] = original


if __name__ == "__main__":
    unittest.main()
