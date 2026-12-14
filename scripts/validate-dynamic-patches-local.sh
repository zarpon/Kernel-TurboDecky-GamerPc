#!/usr/bin/env bash
set -Eeuo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
mkdir -p "$ROOT/logs"
exec > >(tee "$ROOT/logs/local-validation.log") 2>&1

python3 -m py_compile \
  "$ROOT/scripts/resolve-latest-stable.py" \
  "$ROOT/scripts/resolve-patch-sources.py" \
  "$ROOT/scripts/resolve-zen-interactive.py" \
  "$ROOT/scripts/validate-resolved-patches.py" \
  "$ROOT/scripts/apply-dynamic-patch-sources.py" \
  "$ROOT/scripts/apply-validation-modules.py" \
  "$ROOT/scripts/apply-ath11k-rekey-fix.py" \
  "$ROOT/scripts/apply-libbpf-upstream-fix.py" \
  "$ROOT/scripts/patch-external-module-toolchain.py" \
  "$ROOT/scripts/apply-zarpon-generic-name.py" \
  "$ROOT/scripts/apply-latest-stable-series.py" \
  "$ROOT/scripts/fix-nap-kernel-api.py" \
  "$ROOT/scripts/set-zstd-crypto-default.py" \
  "$ROOT/scripts/finalize-bore-stable-port.py" \
  "$ROOT/scripts/normalize-cpu-optimizations-generic.py" \
  "$ROOT/scripts/apply-zen-interactive.py"
python3 -m json.tool "$ROOT/config/patch-sources.json" >/dev/null
python3 -m py_compile "$ROOT/scripts/port-lru-cast-latest.py"
python3 -m unittest -v \
  "$ROOT/tests/test_latest_stable_identity.py" \
  "$ROOT/tests/test_upstream_kernel_repository.py" \
  "$ROOT/tests/test_virtualbox_host_compat.py" \
  "$ROOT/tests/test_external_module_toolchain.py" \
  "$ROOT/tests/test_dynamic_patch_resolver.py" \
  "$ROOT/tests/test_dynamic_patch_symlinks.py" \
  "$ROOT/tests/test_dynamic_patch_indirections.py" \
  "$ROOT/tests/test_ath11k_rekey_fix.py" \
  "$ROOT/tests/test_libbpf_upstream_fix.py" \
  "$ROOT/tests/test_firmware_info.py" \
  "$ROOT/tests/test_cast_version_reporting.py" \
  "$ROOT/tests/test_cast_policy.py" \
  "$ROOT/tests/test_bore_port.py" \
  "$ROOT/tests/test_bore_stable_port.py" \
  "$ROOT/tests/test_bore_stable_rc_subject.py" \
  "$ROOT/tests/test_bore_stable_finalizer.py" \
  "$ROOT/tests/test_validation_modules.py" \
  "$ROOT/tests/test_cpu_optimizations_72_port.py" \
  "$ROOT/tests/test_cpu_optimizations_generic_normalization.py" \
  "$ROOT/tests/test_manual_workflow_contract.py" \
  "$ROOT/tests/test_dmemcg_build_order.py" \
  "$ROOT/tests/test_zstd_crypto_default.py" \
  "$ROOT/tests/test_nap_kernel_api.py" \
  "$ROOT/tests/test_zen_interactive_rewriter.py"
PYTHONPATH="$ROOT/tests${PYTHONPATH:+:$PYTHONPATH}" python3 -m unittest -v \
  "$ROOT/tests/test_reviewed_http_patch.py" \
  "$ROOT/tests/test_iommu_perfopt_native.py" \
  "$ROOT/tests/test_rc6_lock_round_trip.py" \
  "$ROOT/tests/test_bore_rc7_delayed_task.py"
bash "$ROOT/tests/test_runtime_tuning.sh"

grep -Fq '"bore"' "$ROOT/config/patch-sources.json"
grep -Fq '"bore_sched_ext_coexistence"' "$ROOT/config/patch-sources.json"
grep -Fq 'firelzrd/bore-scheduler' "$ROOT/config/patch-sources.json"
grep -Fq '__DYNAMIC_PATCH_LOCK_REQUIRED__' "$ROOT/scripts/build-kernelnote-core.sh"
! grep -Fq 'approved_sha256' "$ROOT/config/patch-sources.json"
grep -Fq 'CONFIG_SCHED_BORE=y' "$ROOT/config/kernelnote.config"
grep -Fq 'CONFIG_ZEN_INTERACTIVE=y' "$ROOT/config/kernelnote.config"
grep -Fq 'KERNEL_SERIES' "$ROOT/scripts/resolve-zen-interactive.py"
grep -Fq 'compatibility_sources' "$ROOT/scripts/resolve-zen-interactive.py"
grep -Fq 'intel_pstate=active' "$ROOT/scripts/build-kernelnote-core.sh"
grep -Fq 'amd_pstate=active' "$ROOT/scripts/build-kernelnote-core.sh"
grep -Fq 'CONFIG_X86_INTEL_PSTATE=y' "$ROOT/config/kernelnote.config"
grep -Fq 'CONFIG_X86_AMD_PSTATE=y' "$ROOT/config/kernelnote.config"
grep -Fq 'CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3' "$ROOT/config/kernelnote.config"
grep -Fq '# CONFIG_X86_NATIVE_CPU is not set' "$ROOT/config/kernelnote.config"
grep -Fq 'intel_pstate=active' "$ROOT/config/kernelnote.config"
grep -Fq 'amd_pstate=active' "$ROOT/config/kernelnote.config"
grep -Fq 'resolve-patch-sources.py' "$ROOT/scripts/apply-zarpon-generic-name.py"
grep -Fq 'patch-external-module-toolchain.py' "$ROOT/scripts/apply-zarpon-generic-name.py"
if grep -Fq 'patch-external-module-toolchain.py' "$ROOT/scripts/apply-latest-stable-series.py"; then
  echo "external module helper must not be owned by apply-latest-stable-series.py" >&2
  exit 1
fi
grep -Fq 'drivers/gpu/drm/amd/amdgpu/amdgpu.ko' "$ROOT/scripts/apply-validation-modules.py"
! grep -Fq '"vram"' "$ROOT/config/patch-sources.json"
! grep -Fq 'fallback_refs' "$ROOT/config/patch-sources.json"
! grep -Fq 'local_fallback_patch' "$ROOT/config/patch-sources.json"
! grep -Fq 'local_fallback_metadata' "$ROOT/config/patch-sources.json"
test ! -e "$ROOT/patches/fallback/lru_cast.patch"
test ! -e "$ROOT/patches/fallback/lru_cast.json"
! grep -Fq 'CAST_FALLBACK_' "$ROOT/scripts/build-kernelnote-core.sh"
! grep -Fq 'using maintained local fallback' "$ROOT/scripts/build-kernelnote-core.sh"
grep -Fq 'historical patch fallback is forbidden' "$ROOT/scripts/resolve-patch-sources-base.py"
grep -Fq 'patch-lock.json' "$ROOT/scripts/apply-dynamic-patch-sources.py"
grep -Fq '__LATEST_UPSTREAM_LINUX_REQUIRED__' "$ROOT/scripts/build-kernelnote-core.sh"
grep -Fq '__DYNAMIC_PATCH_LOCK_REQUIRED__' "$ROOT/scripts/build-kernelnote.sh"
! grep -Fq 'zram-ir-1.2' "$ROOT/scripts/build-kernelnote.sh"
! grep -Fq 'poc-selector-v2.6.2r2' "$ROOT/scripts/build-kernelnote.sh"
! grep -Fq '6.18.3-nap-v0.5.0' "$ROOT/scripts/build-kernelnote.sh"
! grep -Fq 'emergency fallbacks' "$ROOT/scripts/apply-zarpon-generic-name.py"
! grep -Eq 'https?://' "$ROOT/scripts/apply-requested-patch-series.py"
grep -Fq 'locked project version is missing' "$ROOT/scripts/apply-dynamic-patch-sources.py"
grep -Fq 'KERNEL_VERSION' "$ROOT/scripts/apply-zarpon-generic-name.py"
grep -Fq 'patch-source-resolution.log' "$ROOT/scripts/apply-zarpon-generic-name.py"
grep -Fq 'turbodecky-snapshot' "$ROOT/scripts/apply-dynamic-patch-sources.py"
grep -Fq 'kvm.enable_virt_at_load=0' "$ROOT/config/kernelnote.config"
grep -Fq 'CONFIG_KVM_INTEL=m' "$ROOT/config/kernelnote.config"
grep -Fq 'CONFIG_KVM_AMD=m' "$ROOT/config/kernelnote.config"
# Require the supported tuning version without pinning this check to an obsolete release.
tuning_version="$(sed -n 's/^TUNING_VERSION="\([^"]*\)"$/\1/p' "$ROOT/scripts/build-tuning-package.sh")"
[[ "$tuning_version" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
dpkg --compare-versions "$tuning_version" ge 1.5.2
grep -Fq 'Version: ${TUNING_VERSION}' "$ROOT/scripts/build-tuning-package.sh"
grep -Fq 'Depends: clang, llvm, lld, make' "$ROOT/scripts/build-tuning-package.sh"
if grep -RIn --binary-files=without-match \
  --exclude-dir=.git \
  --exclude-dir=work \
  --exclude-dir=logs \
  --exclude-dir=__pycache__ \
  -e 'infin'"ity" "$ROOT"; then
  echo "Legacy scheduler references remain in the TurboDecky tree" >&2
  exit 1
fi

# Exercise the exact CI pre-build rewrite chain on disposable script copies.
# The source resolver still writes its lock beneath ROOT, so those temporary
# resolver products are removed before the real CI rewrite chain starts.
if [[ -n "${KERNEL_VERSION:-}" && -n "${KERNEL_SERIES:-}" ]]; then
  preflight_dir="$(mktemp -d)"
  trap 'rm -rf "$preflight_dir"' EXIT
  cp "$ROOT/scripts/build-kernelnote-core.sh" "$preflight_dir/core.sh"
  cp "$ROOT/scripts/build-kernelnote.sh" "$preflight_dir/build-kernelnote.sh"

  run_rewriter() {
    local label="$1"
    shift
    echo "==> Preflight rewriter: $label"
    "$@"
  }

  run_rewriter upstream-generic \
    python3 "$ROOT/scripts/apply-upstream-generic.py" "$preflight_dir/core.sh"
  run_rewriter requested-series \
    python3 "$ROOT/scripts/apply-requested-patch-series.py" "$preflight_dir/core.sh"
  run_rewriter latest-stable \
    python3 "$ROOT/scripts/apply-latest-stable-series.py" "$preflight_dir/core.sh"
  run_rewriter zen-interactive \
    python3 "$ROOT/scripts/apply-zen-interactive.py" "$preflight_dir/core.sh"
  run_rewriter generic-name-and-dynamic-sources \
    python3 "$ROOT/scripts/apply-zarpon-generic-name.py" \
      "$preflight_dir/core.sh" "$preflight_dir/build-kernelnote.sh"
  run_rewriter final-bore-port \
    python3 "$ROOT/scripts/finalize-bore-stable-port.py" "$preflight_dir/core.sh"
  run_rewriter validate-materialized-bore-port \
    python3 "$ROOT/scripts/validate-resolved-patches.py" \
      --lock "$ROOT/.resolved-patches/patch-lock.json"
  bash -n "$preflight_dir/core.sh" "$preflight_dir/build-kernelnote.sh"

  rm -rf "$preflight_dir" "$ROOT/.resolved-patches"
  rm -f "$ROOT"/patches/bore/.resolved-*-bore-*.patch
  rm -f \
    "$ROOT/logs/patch-source-resolution.log" \
    "$ROOT/logs/patch-source-rewrite.log" \
    "$ROOT/logs/known-warning-fixes-rewrite.log" \
    "$ROOT/logs/validation-modules-rewrite.log"
  trap - EXIT
fi

echo "Dynamic patch source validation passed"
