#!/usr/bin/env python3
"""Guard the manual build/release contract without external YAML dependencies."""

from __future__ import annotations

import os
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = (ROOT / ".github/workflows/validate-kernel.yml").read_text(
    encoding="utf-8"
)
DISPATCHER = (ROOT / ".github/workflows/release-on-main.yml").read_text(
    encoding="utf-8"
)
CONFIG = (ROOT / "config/kernelnote.config").read_text(encoding="utf-8")
BUILD_CORE = (ROOT / "scripts/build-kernelnote-core.sh").read_text(encoding="utf-8")
UPSTREAM_REWRITER = (ROOT / "scripts/apply-upstream-generic.py").read_text(encoding="utf-8")
ZEN_REWRITER = (ROOT / "scripts/apply-zen-interactive.py").read_text(encoding="utf-8")
FINALIZER = (
    (ROOT / "scripts/finalize-bore-stable-port.py").read_text(encoding="utf-8")
    + (ROOT / "scripts/finalize-bore-stable-port-base.py").read_text(encoding="utf-8")
)


class ManualWorkflowContractTests(unittest.TestCase):
    def test_manual_runs_package_artifacts_and_gate_release_to_main(self) -> None:
        self.assertIn(
            "workflow_dispatch:\n"
            "    inputs:\n"
            "      publish_release:\n"
            "        description: Publish the compiled packages as a GitHub release (main only)\n"
            "        required: true\n"
            "        default: true\n"
            "        type: boolean",
            WORKFLOW,
        )
        self.assertNotIn("\n      mode:\n        description: Build mode", WORKFLOW)
        self.assertIn(
            "BUILD_MODE: ${{ github.event_name == 'pull_request' && startsWith(github.head_ref, 'validation/') && 'package' || github.event_name == 'pull_request' && 'validate' || 'package' }}",
            WORKFLOW,
        )

        package_artifact = WORKFLOW.split("      - name: Upload Debian packages", 1)[1].split(
            "      - name: Publish GitHub release", 1
        )[0]
        self.assertIn("logs/patch-lock.json", package_artifact)
        self.assertIn("retention-days: 14", package_artifact)

        release_step = WORKFLOW.split("      - name: Publish GitHub release", 1)[1].split(
            "      - name: Upload validation logs", 1
        )[0]
        self.assertIn("github.event_name == 'workflow_dispatch'", release_step)
        self.assertIn("github.ref_name == 'main'", release_step)
        self.assertIn("inputs.publish_release", release_step)
        self.assertIn("github.ref_name == 'integration/bore-7.1'", release_step)
        self.assertNotIn("env.BUILD_MODE == 'package'", release_step)

    def test_every_successful_build_creates_a_distinct_complete_release(self) -> None:
        release_step = WORKFLOW.split("      - name: Publish GitHub release", 1)[1].split(
            "      - name: Upload validation logs", 1
        )[0]
        self.assertIn(
            'tag="${KERNEL_RELEASE_NAME}-${short_sha}-run${GITHUB_RUN_ID}-attempt${GITHUB_RUN_ATTEMPT}"',
            release_step,
        )
        self.assertIn('release_title="${KERNEL_RELEASE_NAME} — build #${GITHUB_RUN_NUMBER}', release_step)
        self.assertIn('git push origin "refs/tags/${tag}"', release_step)
        self.assertIn('gh release create "$tag" --repo "$GITHUB_REPOSITORY"', release_step)
        self.assertIn('--notes-file logs/release-notes.md --verify-tag --draft', release_step)
        self.assertIn('gh release upload "$tag" --repo "$GITHUB_REPOSITORY" "${assets[@]}"', release_step)
        self.assertIn('gh release edit "$tag" --repo "$GITHUB_REPOSITORY" --draft=false', release_step)
        self.assertNotIn('gh release view "$tag"', release_step)
        self.assertNotIn('--clobber', release_step)

    def test_cached_clang_bypasses_all_assembly_including_x86_payload(self) -> None:
        wrapper = WORKFLOW.split("<<'CLANG'\n", 1)[1].split("          CLANG\n", 1)[0]
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name in ("clang-18", "ccache"):
                stub = root / name
                stub.write_text(f"#!/bin/sh\nprintf '%s\\n' {name} \"$@\"\n")
                stub.chmod(0o755)
            wrapper = textwrap.dedent(wrapper).replace("/usr/bin/clang-18", str(root / "clang-18"))
            env = dict(os.environ, PATH=f"{root}:{os.environ['PATH']}")
            for args in (
                ["-c", "certs/system_certificates.S"],
                ["-c", "arch/x86/boot/compressed/piggy.S"],
                ["-c", "/build/arch/x86/boot/compressed/piggy.S"],
                ["-c", "some/file.s"],
                ["-x", "assembler-with-cpp", "-c", "-"],
                ["-xassembler", "-c", "-"],
            ):
                with self.subTest(args=args):
                    actual = subprocess.check_output(["bash", "-c", wrapper, "clang", *args], env=env, text=True)
                    self.assertEqual(actual.splitlines(), ["clang-18", *args])
            args = ["-c", "kernel/sched/core.c"]
            actual = subprocess.check_output(["bash", "-c", wrapper, "clang", *args], env=env, text=True)
            self.assertEqual(actual.splitlines(), ["ccache", str(root / "clang-18"), *args])

    def test_wrapper_retains_zswap_parameters_during_nap_injection(self) -> None:
        wrapper = (ROOT / "scripts/build-kernelnote.sh").read_text(encoding="utf-8")
        source_tokens = (
            '  "amd_pstate=active"\n'
            '  "zswap.compressor=lz4"\n'
            '  "zswap.max_pool_percent=40"\n'
        )
        self.assertEqual(wrapper.count(source_tokens), 2)
        self.assertIn(source_tokens, BUILD_CORE)
        self.assertIn(source_tokens + '  "cpuidle.governor=nap"\n', wrapper)

    def test_main_dispatcher_uses_the_current_manual_input_contract(self) -> None:
        self.assertIn("gh workflow run validate-kernel.yml", DISPATCHER)
        self.assertIn("--field publish_release=true", DISPATCHER)
        self.assertNotIn("--field mode=package", DISPATCHER)

    def test_python_validation_allows_an_empty_optional_glob(self) -> None:
        self.assertIn("shopt -s nullglob", WORKFLOW)
        self.assertIn(
            "python_sources=(scripts/apply-*.py scripts/resolve-*.py scripts/validate-*.py scripts/finalize-*.py scripts/generate-release-notes.py)",
            WORKFLOW,
        )
        self.assertIn('python3 -m py_compile "${python_sources[@]}"', WORKFLOW)

    def test_full_lto_is_mandatory_and_verified_after_olddefconfig(self) -> None:
        self.assertIn("CONFIG_LTO_CLANG_FULL=y", CONFIG)
        self.assertIn("# CONFIG_LTO_CLANG_THIN is not set", CONFIG)
        self.assertNotIn("CONFIG_LTO_CLANG_THIN=y", CONFIG)
        self.assertIn("scripts/config --disable LTO_CLANG_THIN", UPSTREAM_REWRITER)
        self.assertIn("scripts/config --enable LTO_CLANG_FULL", UPSTREAM_REWRITER)
        self.assertIn("assert_config", UPSTREAM_REWRITER)
        self.assertIn("CONFIG_LTO_CLANG_FULL=y", UPSTREAM_REWRITER)
        self.assertIn("assert_disabled_or_absent LTO_CLANG_THIN", UPSTREAM_REWRITER)
        self.assertIn("Full LTO", UPSTREAM_REWRITER)

    def test_two_component_stable_kernel_version_is_normalized(self) -> None:
        self.assertIn('expected_kernel_version="$KERNEL_VERSION"', UPSTREAM_REWRITER)
        self.assertIn('expected_kernel_version="${expected_kernel_version}.0"', UPSTREAM_REWRITER)
        self.assertIn('actual_kernel_version" != "$expected_kernel_version', UPSTREAM_REWRITER)

    def test_zen_interactive_is_persistent_and_verified(self) -> None:
        self.assertIn("CONFIG_ZEN_INTERACTIVE=y", CONFIG)
        self.assertIn(
            "python3 scripts/apply-zen-interactive.py scripts/build-kernelnote-core.sh",
            WORKFLOW,
        )
        self.assertIn("grep -Fq 'CONFIG_ZEN_INTERACTIVE=y' logs/final.config", WORKFLOW)

    def test_active_pstate_without_external_governor(self) -> None:
        self.assertIn("CONFIG_X86_INTEL_PSTATE=y", CONFIG)
        self.assertIn("CONFIG_X86_AMD_PSTATE=y", CONFIG)
        self.assertIn("CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3", CONFIG)
        self.assertIn("intel_pstate=active", CONFIG)
        self.assertIn("amd_pstate=active", CONFIG)
        for token in ("intel_pstate=active", "amd_pstate=active"):
            self.assertIn(token, BUILD_CORE)
            self.assertIn(f"grep -Fq '{token}' logs/final.config", WORKFLOW)
        self.assertIn('assert_cmdline_token "intel_pstate=active"', BUILD_CORE)
        self.assertIn('assert_cmdline_token "amd_pstate=active"', BUILD_CORE)
        self.assertIn("CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3", WORKFLOW)
        self.assertIn("CONFIG_CPU_FREQ_DEFAULT_GOV_SCHEDUTIL=y", CONFIG)
        self.assertNotIn("CONFIG_CPU_FREQ_GOV_REFLEX=y", CONFIG)
        self.assertNotIn("CONFIG_CPU_FREQ_DEFAULT_GOV_REFLEX=y", CONFIG)
        self.assertNotIn("apply-reflex-core.py", WORKFLOW)
        for driver in ("amd_pstate", "intel_pstate"):
            cmdline = next(line for line in CONFIG.splitlines() if line.startswith("CONFIG_CMDLINE="))
            args = cmdline.split('"')[1].split()
            self.assertEqual([arg for arg in args if arg.startswith(driver + "=")], [driver + "=active"])

    def test_zen_source_follows_the_resolved_kernel_series(self) -> None:
        self.assertIn('KERNEL_SERIES:-7.1', ZEN_REWRITER)
        self.assertIn("compatibility commits", ZEN_REWRITER)
        self.assertNotIn('ZEN_INTERACTIVE_REF="7.0/zen-sauce"', ZEN_REWRITER)

    def test_bore_port_is_finalized_after_dynamic_source_resolution(self) -> None:
        dynamic = (
            "python3 scripts/apply-zarpon-generic-name.py "
            "scripts/build-kernelnote-core.sh scripts/build-kernelnote.sh"
        )
        final = (
            "python3 scripts/finalize-bore-stable-port.py "
            "scripts/build-kernelnote-core.sh"
        )
        self.assertIn(final, WORKFLOW)
        self.assertLess(WORKFLOW.index(dynamic), WORKFLOW.index(final))

        self.assertIn("patch-lock.json", FINALIZER)
        self.assertIn('record.get("selection") != "exact"', FINALIZER)
        self.assertIn('record.get("kernel_target", "")', FINALIZER)
        self.assertIn('BORE_PATCH="$RESOLVED_PATCH_ROOT/{output}"', FINALIZER)
        self.assertIn('authenticated_patch(lock_path, record, "BORE")', FINALIZER)
        self.assertIn('authenticated_patch(lock_path, record, "BORE sched_ext")', FINALIZER)
        self.assertIn('f"locked {label} patch SHA-256 no longer matches the lock"', FINALIZER)
        self.assertNotIn("materialize_bore_port", FINALIZER)
        self.assertNotIn("6.8.0-rc1", FINALIZER)


if __name__ == "__main__":
    unittest.main()
