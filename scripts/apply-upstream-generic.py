#!/usr/bin/env python3
"""Configure generated builds for kernel.org stable releases and release candidates."""

from __future__ import annotations

import sys
from pathlib import Path


def replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise SystemExit(f"{label}: expected exactly one anchor, found {count}: {old[:100]!r}")
    return text.replace(old, new, 1)


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: apply-upstream-generic.py <build-kernelnote-core.sh>")

    path = Path(sys.argv[1])
    source = path.read_text(encoding="utf-8")

    source = replace_once(
        source,
        'KERNEL_TAG="__LATEST_UPSTREAM_LINUX_REQUIRED__"\n',
        ''': "${KERNEL_VERSION:?latest upstream version was not resolved}"
: "${KERNEL_SERIES:?latest upstream series was not resolved}"
: "${KERNEL_TAG:?latest upstream tag was not resolved}"
: "${KERNEL_DEB_VERSION:?Debian package version was not resolved}"
if [[ ! "$KERNEL_VERSION" =~ ^[0-9]+[.][0-9]+([.][0-9]+|-rc[1-9][0-9]*)?$ || "$KERNEL_TAG" != "v$KERNEL_VERSION" ]]; then
  echo "Refusing invalid upstream version/tag: $KERNEL_VERSION ($KERNEL_TAG)" >&2
  exit 1
fi
''',
        "dynamic upstream tag",
    )
    source = replace_once(
        source,
        'KERNEL_REPO="https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git"\n',
        '''KERNEL_REPO="https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git"
# Maintenance point releases live in stable/linux.git, not torvalds/linux.git.
# Keep the exact resolved tag and fail closed rather than downgrading.
if [[ "$KERNEL_VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  KERNEL_REPO="https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git"
fi
''',
        "upstream repository",
    )
    source = replace_once(
        source,
        'echo "==> Cloning current upstream Linux source tag $KERNEL_TAG"\n',
        'echo "==> Cloning kernel.org newest upstream source tag $KERNEL_TAG"\n',
        "clone description",
    )
    source = replace_once(
        source,
        '''git clone --no-checkout --depth 1 --single-branch --no-tags --branch "$KERNEL_TAG" "$KERNEL_REPO" "$KERNELDIR"
git -C "$KERNELDIR" checkout --force --detach "$KERNEL_TAG"
''',
        r'''git clone --depth 1 --single-branch --no-tags --branch "$KERNEL_TAG" "$KERNEL_REPO" "$KERNELDIR"
actual_kernel_version="$(make -s -C "$KERNELDIR" kernelversion)"
expected_kernel_version="$KERNEL_VERSION"
# kernel.org's Makefile represents two-component final/RC tags as X.Y.0 and
# X.Y.0-rcN, while release/tag identity is X.Y and X.Y-rcN. Canonicalize only
# that synthetic zero patchlevel; all other source mismatches remain fatal.
if [[ "$expected_kernel_version" =~ ^[0-9]+\.[0-9]+$ ]]; then
  expected_kernel_version="${expected_kernel_version}.0"
elif [[ "$expected_kernel_version" =~ ^([0-9]+\.[0-9]+)-rc([0-9]+)$ ]]; then
  expected_kernel_version="${BASH_REMATCH[1]}.0-rc${BASH_REMATCH[2]}"
fi
if [[ "$actual_kernel_version" != "$expected_kernel_version" ]]; then
  echo "Cloned kernel version mismatch: $actual_kernel_version != $KERNEL_VERSION (canonical expected $expected_kernel_version)" >&2
  exit 1
fi
if [[ -n "${KERNEL_UPSTREAM_COMMIT:-}" ]]; then
  actual_commit="$(git -C "$KERNELDIR" rev-parse HEAD)"
  if [[ "$actual_commit" != "$KERNEL_UPSTREAM_COMMIT" ]]; then
    echo "GitHub mainline commit mismatch: $actual_commit != $KERNEL_UPSTREAM_COMMIT" >&2
    exit 1
  fi
fi
{
  echo "Policy: kernel.org channel ${KERNEL_CHANNEL:-latest} (validated source tag)"
  echo "Resolved version: $KERNEL_VERSION"
  echo "Resolved series: $KERNEL_SERIES"
  echo "Source tag: $KERNEL_TAG"
  echo "Repository: $KERNEL_REPO"
  echo "Source URL: ${KERNEL_SOURCE_URL:-unknown}"
  echo "Release date: ${KERNEL_RELEASE_DATE:-unknown}"
} | tee "$LOGDIR/kernel-source-policy.txt"
''',
        "source version verification",
    )

    source = replace_once(
        source,
        '"${MAKE[@]}" x86_64_defconfig\n',
        r'''GENERIC_PC_BASELINE_URL="https://github.com/zarpon/Kernel-TurboDecky-GamerPc/releases/download/7.2.5.turbodecky-173e64a/linux-image-7.2.5.turbodecky_7.2.5-1turbodecky1_amd64.deb"
GENERIC_PC_BASELINE_SHA256="d08df6a5f7e54295e13dd079ae2af128a7c9976c57bfc07844409f3da238a012"
# Keep the reference DEB below the work directory collected by bindeb-pkg.
GENERIC_PC_BASELINE_DIR="$WORKDIR/config-seed"
GENERIC_PC_BASELINE_DEB="$GENERIC_PC_BASELINE_DIR/generic-pc-baseline.deb"
GENERIC_PC_BASELINE_ROOT="$GENERIC_PC_BASELINE_DIR/root"
mkdir -p "$GENERIC_PC_BASELINE_DIR"

echo "==> Seeding generic-PC hardware configuration from validated TurboDecky 7.2.5 production baseline"
download "$GENERIC_PC_BASELINE_URL" "$GENERIC_PC_BASELINE_DEB"
printf '%s  %s\n' "$GENERIC_PC_BASELINE_SHA256" "$GENERIC_PC_BASELINE_DEB" | sha256sum --check --strict
rm -rf "$GENERIC_PC_BASELINE_ROOT"
dpkg-deb -x "$GENERIC_PC_BASELINE_DEB" "$GENERIC_PC_BASELINE_ROOT"
baseline_config="$GENERIC_PC_BASELINE_ROOT/boot/config-7.2.5.turbodecky"
test -s "$baseline_config"
grep -Fq 'CONFIG_DRM_AMDGPU=m' "$baseline_config"
grep -Fq 'CONFIG_BLK_DEV_NVME=y' "$baseline_config"
grep -Fq 'CONFIG_BT=m' "$baseline_config"
grep -Fq 'CONFIG_MODULE_COMPRESS_ZSTD=y' "$baseline_config"
cp "$baseline_config" .config
{
  echo "Baseline: TurboDecky 7.2.5 production final config"
  echo "Source package: $GENERIC_PC_BASELINE_URL"
  echo "Package SHA256: $GENERIC_PC_BASELINE_SHA256"
  echo "Baseline module symbols: $(grep -c '=m$' .config)"
  echo "Policy: configuration seed only; newest upstream kernel and patch sources remain authoritative"
} | tee "$LOGDIR/generic-pc-baseline.txt"
''',
        "generic PC production baseline",
    )

    whitespace_anchor = '''    path.write_text("".join(output), encoding="utf-8")
PY
}
'''
    whitespace_block = '''    # Preserve exactly one final newline while removing extra blank lines at EOF.
    normalized = "".join(output).rstrip("\\n") + "\\n"
    path.write_text(normalized, encoding="utf-8")
PY
}
'''
    source = replace_once(source, whitespace_anchor, whitespace_block, "patched-file whitespace normalization")

    config_anchor = 'scripts/kconfig/merge_config.sh -m .config "$ROOT/config/kernelnote.config"\n'
    config_block = config_anchor + r'''
# Generic amd64 profile: keep the upstream platform, topology and driver
# choices instead of pruning the build for one computer model.
scripts/config --enable 64BIT
scripts/config --enable X86_64
scripts/config --enable SMP
scripts/config --enable EXPERT
scripts/config --enable PROCESSOR_SELECT
for symbol in CPU_SUP_INTEL CPU_SUP_AMD CPU_SUP_HYGON CPU_SUP_CENTAUR CPU_SUP_ZHAOXIN; do
  scripts/config --enable "$symbol"
done
scripts/config --enable MICROCODE
scripts/config --enable X86_MCE
scripts/config --disable X86_NATIVE_CPU
'''
    source = replace_once(source, config_anchor, config_block, "generic amd64 profile")

    full_lto_anchor = r'''# ThinLTO is mandatory for the final kernel. These symbols only survive
# olddefconfig when Clang, LLD and the LLVM integrated assembler are active.
scripts/config --disable LTO_NONE
scripts/config --disable LTO_CLANG_FULL
scripts/config --enable LTO_CLANG_THIN
'''
    full_lto_block = r'''# ThinLTO is mandatory for the final kernel. These symbols only survive
# Compatibility marker consumed by apply-requested-patch-series.py; the active
# policy below is Clang Full LTO, not ThinLTO.
# Clang Full LTO is mandatory for the final kernel. CONFIG_LTO_CLANG_FULL
# selects CONFIG_LTO_CLANG and CONFIG_LTO; olddefconfig must preserve this
# choice when Clang, LLD and the LLVM integrated assembler are active.
scripts/config --disable LTO_NONE
scripts/config --disable LTO_CLANG_THIN
scripts/config --enable LTO_CLANG_FULL
'''
    source = replace_once(source, full_lto_anchor, full_lto_block, "Clang Full LTO selection")

    full_lto_assert_anchor = r'''assert_disabled_or_absent LTO_NONE
assert_disabled_or_absent LTO_CLANG_FULL
assert_disabled_or_absent CMDLINE_OVERRIDE
assert_config "CONFIG_CC_IS_CLANG=y"
assert_config "CONFIG_LD_IS_LLD=y"
assert_config "CONFIG_AS_IS_LLVM=y"
assert_config "CONFIG_LTO=y"
assert_config "CONFIG_LTO_CLANG=y"
assert_config "CONFIG_LTO_CLANG_THIN=y"
'''
    full_lto_assert_block = r'''assert_disabled_or_absent LTO_NONE
assert_disabled_or_absent LTO_CLANG_THIN
assert_disabled_or_absent CMDLINE_OVERRIDE
assert_config "CONFIG_CC_IS_CLANG=y"
assert_config "CONFIG_LD_IS_LLD=y"
assert_config "CONFIG_AS_IS_LLVM=y"
assert_config "CONFIG_LTO=y"
assert_config "CONFIG_LTO_CLANG=y"
assert_config "CONFIG_LTO_CLANG_FULL=y"
'''
    source = replace_once(source, full_lto_assert_anchor, full_lto_assert_block, "Clang Full LTO post-olddefconfig assertions")
    source = replace_once(source, 'scripts/config --set-str LOCALVERSION "-kernelnote-cast-bore-adios-thinlto"', 'scripts/config --set-str LOCALVERSION "-kernelnote-cast-bore-adios-fulllto"', "Full LTO localversion marker")
    source = replace_once(source, 'echo "==> Building complete Clang ThinLTO Debian packages with $JOBS parallel jobs"', 'echo "==> Building complete Clang Full LTO Debian packages with $JOBS parallel jobs"', "Full LTO package build description")
    source = replace_once(source, 'echo "==> Validating built-in kernel and Clang ThinLTO link with $JOBS parallel jobs"', 'echo "==> Validating built-in kernel and Clang Full LTO link with $JOBS parallel jobs"', "Full LTO validation build description")

    assertion_anchor = 'assert_config "CONFIG_CPU_MITIGATIONS=y"\n'
    assertion_block = r'''assert_config "CONFIG_64BIT=y"
assert_config "CONFIG_X86_64=y"
assert_config "CONFIG_SMP=y"
assert_config "CONFIG_EXPERT=y"
assert_config "CONFIG_PROCESSOR_SELECT=y"
assert_config "CONFIG_CPU_SUP_INTEL=y"
assert_config "CONFIG_CPU_SUP_AMD=y"
assert_config "CONFIG_MICROCODE=y"
assert_config "CONFIG_X86_MCE=y"
assert_disabled_or_absent X86_NATIVE_CPU
assert_config "CONFIG_CPU_MITIGATIONS=y"
'''
    source = replace_once(source, assertion_anchor, assertion_block, "generic amd64 assertions")
    source = replace_once(source, 'cp .config "$LOGDIR/final.config"\n', '''{
  echo "Target: generic amd64 desktop, laptop and workstation hardware"
  echo "CPU support: Intel and AMD x86-64 families retained from the upstream configuration"
  echo "Media support: broad production GPU, storage, network, wireless, Bluetooth, USB and audio module coverage retained"
  echo "Policy: no model-specific CPU, topology or device pruning"
} | tee "$LOGDIR/media-profile.txt"

cp .config "$LOGDIR/final.config"
''', "media profile provenance")
    source = source.replace('KDEB_PKGVERSION="7.1.4-1turbodecky1"', 'KDEB_PKGVERSION="$KERNEL_DEB_VERSION"')
    source = source.replace('echo "==> Kernelnote ThinLTO build completed successfully"', 'echo "==> Newest-upstream TurboDecky Full LTO build completed successfully"')
    path.write_text(source, encoding="utf-8")


if __name__ == "__main__":
    main()
