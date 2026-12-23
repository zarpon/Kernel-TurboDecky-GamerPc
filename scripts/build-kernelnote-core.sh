#!/usr/bin/env bash
set -Eeuo pipefail

MODE="${1:-validate}"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORKDIR="$ROOT/work"
LOGDIR="$ROOT/logs"
ARTIFACTS="$ROOT/artifacts"
PATCHDIR="$WORKDIR/patches"
KERNELDIR="$WORKDIR/linux"
CASTDIR="$WORKDIR/lru_cast"
JOBS="${JOBS:-$(nproc --all)}"
MAKE=(make LLVM=1 LLVM_IAS=1)

KERNEL_TAG="__LATEST_UPSTREAM_LINUX_REQUIRED__"
KERNEL_REPO="https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git"
ADIOS_URL="__DYNAMIC_PATCH_LOCK_REQUIRED__"

# Bootstrap anchors for the generated build only. The resolver obtains current
# upstream BORE and sched_ext bytes, then finalize-bore-stable-port.py replaces
# every version, digest and port path from that exact lock before this script is
# executed. These template values must never be treated as an active pin.
BORE_REPO="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_BRANCH="main"
BORE_COMMIT="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_PATCH_PATH="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_DIR="$WORKDIR/bore-scheduler"
BORE_UPSTREAM_PATCH="$PATCHDIR/0001-bore-upstream.patch"
BORE_PATCH="$PATCHDIR/01-bore-current-port.patch"
BORE_PORT_VERSION="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_PORT_UPSTREAM_SHA256="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_SCHED_EXT_REPO="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_SCHED_EXT_COMMIT="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_SCHED_EXT_PATCH_PATH="__DYNAMIC_PATCH_LOCK_REQUIRED__"
BORE_SCHED_EXT_DIR="$WORKDIR/bore-scheduler-sched-ext"
BORE_SCHED_EXT_UPSTREAM_PATCH="$PATCHDIR/0002-bore-sched-ext-upstream.patch"
BORE_SCHED_EXT_PATCH="$PATCHDIR/01-bore-sched-ext-current-port.patch"
BORE_SCHED_EXT_PORT_UPSTREAM_SHA256="__DYNAMIC_PATCH_LOCK_REQUIRED__"

# CAST is fetched from the authenticated current-upstream lock. Only the exact locked patch blob is materialized.
CAST_REPO="__DYNAMIC_PATCH_LOCK_REQUIRED__"
CAST_COMMIT="__DYNAMIC_PATCH_LOCK_REQUIRED__"
CAST_PATCH_PATH="__DYNAMIC_PATCH_LOCK_REQUIRED__"
CAST_PATCH="$PATCHDIR/02-lru-cast.patch"
PATCH_CAST_VERSION="__DYNAMIC_PATCH_LOCK_REQUIRED__"

# Append the canonical TurboDecky built-in arguments.
# CMDLINE_OVERRIDE stays disabled so bootloader parameters
# such as root=, resume= and console= are preserved.
KERNEL_DEFAULT_CMDLINE=(
  "mitigations=off"
  "nowatchdog"
  "intel_pstate=active"
  "amd_pstate=active"
  "zswap.compressor=lz4"
  "zswap.max_pool_percent=40"
)

case "$MODE" in
  validate|package) ;;
  *) echo "Usage: $0 [validate|package]" >&2; exit 2 ;;
esac

rm -rf "$WORKDIR" "$LOGDIR" "$ARTIFACTS"
mkdir -p "$PATCHDIR" "$LOGDIR" "$ARTIFACTS"
exec > >(tee "$LOGDIR/build.log") 2>&1

trap 'status=$?; echo "Build failed with status $status at line $LINENO"; find "$KERNELDIR" \( -name "*.rej" -o -name "*.orig" \) 2>/dev/null | sort || true; exit $status' ERR

download() {
  local url="$1" output="$2"
  curl --fail --location --retry 4 --retry-all-errors --retry-delay 3 \
    --connect-timeout 30 --max-time 600 "$url" -o "$output"
  test -s "$output"
  sha256sum "$output" | tee -a "$LOGDIR/downloads.sha256"
}

fetch_cast_testing_patch() {
  echo "==> Fetching current locked CAST LRU $PATCH_CAST_VERSION source locally"
  rm -rf "$CASTDIR"
  git init --quiet "$CASTDIR"
  git -C "$CASTDIR" remote add origin "$CAST_REPO"
  git -C "$CASTDIR" config remote.origin.promisor true
  git -C "$CASTDIR" config remote.origin.partialclonefilter blob:none
  git -C "$CASTDIR" fetch --no-tags --depth=1 --filter=blob:none origin "$CAST_COMMIT" 2>&1 | tee "$LOGDIR/02-lru-cast-fetch.log"
  git -C "$CASTDIR" show "FETCH_HEAD:$CAST_PATCH_PATH" > "$CAST_PATCH"
  test -s "$CAST_PATCH"
  grep -Fq 'lru_cast' "$CAST_PATCH"
  grep -Fq 'LRU_CAST' "$CAST_PATCH"

  {
    echo "CAST source policy: latest upstream release, native variant first within that release"
    echo "Repository: firelzrd/lru_cast"
    echo "Commit: $CAST_COMMIT"
    echo "Version: $PATCH_CAST_VERSION"
    echo "Path: $CAST_PATCH_PATH"
    echo "SHA256: $(sha256sum "$CAST_PATCH" | awk '{print $1}')"
    echo "Acquisition: authenticated current-upstream lock; no local fallback"
  } | tee "$LOGDIR/02-lru-cast-provenance.txt"
}
validate_bore_runtime_version() {
  # Keep the full patch revision in the lock and subject. Upstream rN
  # revisions may keep the base version in SCHED_BORE_VERSION.
  local base_version="${BORE_PORT_VERSION%r[0-9]*}"
  grep -Fq -e "SCHED_BORE_VERSION  \"$BORE_PORT_VERSION\"" \
    -e "SCHED_BORE_VERSION  \"$base_version\"" "$1"
}

fetch_bore_source() {
  local upstream_sha256

  echo "==> Fetching current locked upstream BORE $BORE_PORT_VERSION source locally"
  rm -rf "$BORE_DIR"
  git init --quiet "$BORE_DIR"
  git -C "$BORE_DIR" remote add origin "$BORE_REPO"
  git -C "$BORE_DIR" config remote.origin.promisor true
  git -C "$BORE_DIR" config remote.origin.partialclonefilter blob:none
  git -C "$BORE_DIR" fetch --no-tags --depth=1 --filter=blob:none origin "$BORE_COMMIT" \
    2>&1 | tee "$LOGDIR/01-bore-fetch.log"

  git -C "$BORE_DIR" show "FETCH_HEAD:$BORE_PATCH_PATH" > "$BORE_UPSTREAM_PATCH"
  test -s "$BORE_UPSTREAM_PATCH"
  grep -Fq 'diff --git a/kernel/sched/bore.c b/kernel/sched/bore.c' "$BORE_UPSTREAM_PATCH"
  validate_bore_runtime_version "$BORE_UPSTREAM_PATCH"
  grep -Fq 'sched_bore' "$BORE_UPSTREAM_PATCH"
  upstream_sha256="$(sha256sum "$BORE_UPSTREAM_PATCH" | awk '{print $1}')"
  if [[ "$upstream_sha256" != "$BORE_PORT_UPSTREAM_SHA256" ]]; then
    echo "BORE upstream SHA-256 $upstream_sha256 no longer matches the reviewed $BORE_PORT_VERSION port ($BORE_PORT_UPSTREAM_SHA256)" >&2
    return 1
  fi

  test -s "$BORE_PATCH"
  grep -Fq "Subject: [PATCH] linux${KERNEL_VERSION}-bore-${BORE_PORT_VERSION}" "$BORE_PATCH"
  grep -Fq 'diff --git a/kernel/sched/bore.c b/kernel/sched/bore.c' "$BORE_PATCH"
  grep -Fq 'SCHED_BORE_VERSION' "$BORE_PATCH"

  {
    echo "Component: BORE scheduler $BORE_PORT_VERSION"
    echo "Repository: $BORE_REPO"
    echo "Branch: $BORE_BRANCH"
    echo "Commit: $BORE_COMMIT"
    echo "Upstream path: $BORE_PATCH_PATH"
    echo "Upstream SHA256: $upstream_sha256"
    echo "Reviewed port upstream SHA256: $BORE_PORT_UPSTREAM_SHA256"
    echo "Linux port: ${BORE_PATCH#$ROOT/}"
    echo "Linux port SHA256: $(sha256sum "$BORE_PATCH" | awk '{print $1}')"
    echo "Acquisition: authenticated current-upstream lock plus target compatibility adapter"
  } | tee "$LOGDIR/01-bore-provenance.txt"
}

fetch_bore_sched_ext_source() {
  local upstream_sha256

  echo "==> Fetching current locked upstream BORE sched_ext coexistence fix"
  rm -rf "$BORE_SCHED_EXT_DIR"
  git init --quiet "$BORE_SCHED_EXT_DIR"
  git -C "$BORE_SCHED_EXT_DIR" remote add origin "$BORE_SCHED_EXT_REPO"
  git -C "$BORE_SCHED_EXT_DIR" config remote.origin.promisor true
  git -C "$BORE_SCHED_EXT_DIR" config remote.origin.partialclonefilter blob:none
  git -C "$BORE_SCHED_EXT_DIR" fetch --no-tags --depth=1 --filter=blob:none origin "$BORE_SCHED_EXT_COMMIT" 2>&1 | tee "$LOGDIR/01-bore-sched-ext-fetch.log"

  git -C "$BORE_SCHED_EXT_DIR" show "FETCH_HEAD:$BORE_SCHED_EXT_PATCH_PATH" > "$BORE_SCHED_EXT_UPSTREAM_PATCH"
  test -s "$BORE_SCHED_EXT_UPSTREAM_PATCH"
  grep -Fq 'Subject: [PATCH] sched-ext-coexistence-fix' "$BORE_SCHED_EXT_UPSTREAM_PATCH"
  grep -Fq 'void reweight_task(struct task_struct *p, int prio)' "$BORE_SCHED_EXT_UPSTREAM_PATCH"
  upstream_sha256="$(sha256sum "$BORE_SCHED_EXT_UPSTREAM_PATCH" | awk '{print $1}')"
  if [[ "$upstream_sha256" != "$BORE_SCHED_EXT_PORT_UPSTREAM_SHA256" ]]; then
    echo "BORE sched_ext upstream SHA-256 $upstream_sha256 no longer matches the reviewed port ($BORE_SCHED_EXT_PORT_UPSTREAM_SHA256)" >&2
    return 1
  fi

  test -s "$BORE_SCHED_EXT_PATCH"
  grep -Fq "Subject: [PATCH] sched: adapt locked sched-ext coexistence fix to Linux $KERNEL_VERSION" "$BORE_SCHED_EXT_PATCH"
  grep -Fq 'extern void reweight_task(struct task_struct *p, int prio);' "$BORE_SCHED_EXT_PATCH"

  {
    echo "Component: BORE sched_ext coexistence fix"
    echo "Repository: $BORE_SCHED_EXT_REPO"
    echo "Commit: $BORE_SCHED_EXT_COMMIT"
    echo "Upstream path: $BORE_SCHED_EXT_PATCH_PATH"
    echo "Upstream SHA256: $upstream_sha256"
    echo "Reviewed port upstream SHA256: $BORE_SCHED_EXT_PORT_UPSTREAM_SHA256"
    echo "Linux port: ${BORE_SCHED_EXT_PATCH#$ROOT/}"
    echo "Linux port SHA256: $(sha256sum "$BORE_SCHED_EXT_PATCH" | awk '{print $1}')"
    echo "Acquisition: authenticated current-upstream lock plus target compatibility adapter"
  } | tee "$LOGDIR/01-bore-sched-ext-provenance.txt"
}

normalize_changed_whitespace() {
  mapfile -d '' -t changed_files < <(git diff --name-only --diff-filter=ACM -z)
  ((${#changed_files[@]})) || return 0

  python3 - "${changed_files[@]}" <<'PY'
from pathlib import Path
import re
import sys

for name in sys.argv[1:]:
    path = Path(name)
    try:
        raw = path.read_text(encoding="utf-8")
    except (UnicodeDecodeError, FileNotFoundError):
        continue

    output = []
    for line in raw.splitlines(keepends=True):
        ending = "\n" if line.endswith("\n") else ""
        body = line[:-1] if ending else line
        body = body.rstrip(" \t")
        match = re.match(r"^[ \t]+", body)
        if match:
            prefix = match.group(0)
            while " \t" in prefix:
                prefix = prefix.replace(" \t", "\t")
            body = prefix + body[match.end():]
        output.append(body + ending)

    path.write_text("".join(output), encoding="utf-8")
PY
}

apply_cast_testing_patch() {
  local file="$1" prepared="$PATCHDIR/02-lru-cast-prepared.patch"
  echo "==> Applying CAST LRU $PATCH_CAST_VERSION (latest locked upstream release)"
  python3 "$ROOT/scripts/port-lru-cast-latest.py" "$file" "$prepared" "$KERNELDIR" \
    | tee "$LOGDIR/02-lru-cast-compatibility-port.log"
  git apply --recount --check "$prepared"
  git apply --recount "$prepared"
  grep -Fq "$PATCH_CAST_VERSION" mm/lru_cast/version.h
  grep -Fq 'config LRU_CAST' mm/Kconfig
  grep -Fq 'CONFIG_LRU_CAST' include/linux/lru_cast.h
  echo "==> CAST LRU $PATCH_CAST_VERSION applied successfully"
}

report_bore_rejects() {
  local label="$1" output="$2"
  {
    echo "==> Unresolved BORE Linux port rejects: $label"
    find "$KERNELDIR" -name '*.rej' -printf '%P\n' | sort
    echo
    while IFS= read -r reject; do
      echo "### ${reject#$KERNELDIR/}"
      cat "$reject"
    done < <(find "$KERNELDIR" -name '*.rej' -type f | sort)
  } | tee "$output"
}

apply_bore_patch() {
  local file="$1"

  echo "==> Applying upstream BORE $BORE_PORT_VERSION for Linux $KERNEL_VERSION"
  if patch --batch --forward --fuzz=0 --strip=1 --dry-run < "$file" \
      > "$LOGDIR/01-bore.dry-run.log" 2>&1; then
    patch --batch --forward --fuzz=0 --strip=1 < "$file" \
      | tee "$LOGDIR/01-bore.apply.log"
  else
    cat "$LOGDIR/01-bore.dry-run.log"
    report_bore_rejects "BORE $BORE_PORT_VERSION for Linux $KERNEL_VERSION" \
      "$LOGDIR/01-bore-port-rejects.log"
    return 1
  fi

  find "$KERNELDIR" \( -name '*.rej' -o -name '*.orig' \) -delete
  git diff --check | tee "$LOGDIR/01-bore-diff-check.log"

  test -s kernel/sched/bore.c
  test -s include/linux/sched/bore.h
  grep -Fq 'struct bore_ctx' include/linux/sched.h
  grep -Fq 'sched_bore' kernel/sched/fair.c
  grep -Fq 'CONFIG_SCHED_BORE' kernel/sched/Makefile
  validate_bore_runtime_version include/linux/sched/bore.h
  echo "==> BORE $BORE_PORT_VERSION Linux port applied successfully"
}

apply_bore_sched_ext_coexistence_fix() {
  local file="$1"

  echo "==> Applying the reviewed BORE sched_ext coexistence fix"
  if patch --batch --forward --fuzz=0 --strip=1 --dry-run < "$file" \
      > "$LOGDIR/01-bore-sched-ext.dry-run.log" 2>&1; then
    patch --batch --forward --fuzz=0 --strip=1 < "$file" \
      | tee "$LOGDIR/01-bore-sched-ext.apply.log"
  else
    cat "$LOGDIR/01-bore-sched-ext.dry-run.log"
    report_bore_rejects "BORE sched_ext coexistence fix for Linux $KERNEL_VERSION" \
      "$LOGDIR/01-bore-sched-ext-port-rejects.log"
    return 1
  fi

  find "$KERNELDIR" \( -name '*.rej' -o -name '*.orig' \) -delete
  git diff --check | tee "$LOGDIR/01-bore-sched-ext-diff-check.log"

  grep -Fq 'void reweight_task(struct task_struct *p, int prio)' kernel/sched/fair.c
  grep -Fq 'extern void reweight_task(struct task_struct *p, int prio);' \
    include/linux/sched/bore.h
  echo "==> BORE sched_ext coexistence fix applied successfully"
}

apply_adios_patch() {
  local file="$1" status
  local -a rejects expected

  echo "==> Applying ADIOS with target-kernel compatibility handling"
  if patch --batch --forward --strip=1 < "$file" > "$LOGDIR/03-adios.apply.log" 2>&1; then
    status=0
  else
    status=$?
  fi
  cat "$LOGDIR/03-adios.apply.log"

  if [[ $status -eq 0 ]]; then
    find "$KERNELDIR" -name '*.orig' -delete
    return 0
  fi

  # ADIOS and CAST both carry the same setlocalversion identity hunk in
  # current upstream releases. Accept that reject only when the ADIOS hunk is
  # provably already present; any real content mismatch still fails closed.
  if [[ -f "$KERNELDIR/scripts/setlocalversion.rej" ]]; then
    if filterdiff -i '*/scripts/setlocalversion' "$file" | \
        patch --batch --reverse --dry-run --strip=1 \
> "$LOGDIR/03-adios-setlocalversion-already-applied.log" 2>&1; then
      echo "==> ADIOS setlocalversion hunk already present; preserving equivalent upstream change"
      rm -f "$KERNELDIR/scripts/setlocalversion.rej" "$KERNELDIR/scripts/setlocalversion.orig"
    else
      cat "$LOGDIR/03-adios-setlocalversion-already-applied.log" >&2 || true
      echo "ADIOS setlocalversion reject is not an already-applied equivalent hunk" >&2
      return 1
    fi
  fi

  mapfile -t rejects < <(find "$KERNELDIR" -name '*.rej' -printf '%P\n' | sort)
  expected=("block/elevator.c.rej")

  # If setlocalversion was the only rejected hunk and it was proven equivalent
  # above, ADIOS itself applied cleanly and no elevator compatibility port is needed.
  if ((${#rejects[@]} == 0)); then
    find "$KERNELDIR" -name '*.orig' -delete
    grep -Fq 'CONFIG_MQ_IOSCHED_DEFAULT_ADIOS' block/elevator.c
    grep -Fq 'ctx.name = "adios"' block/elevator.c
    echo "==> ADIOS applied successfully; equivalent setlocalversion hunk preserved"
    return 0
  fi

  if [[ "${rejects[*]}" != "${expected[*]}" ]]; then
    echo "Unexpected ADIOS rejects: ${rejects[*]:-none}" >&2
    return 1
  fi

  python3 "$ROOT/scripts/apply-adios-default-elevator-port.py" "$KERNELDIR"
  find "$KERNELDIR" \( -name '*.rej' -o -name '*.orig' \) -delete
  git diff --check -- block/elevator.c

  grep -Fq 'CONFIG_MQ_IOSCHED_DEFAULT_ADIOS' block/elevator.c
  grep -Fq 'ctx.name = "adios"' block/elevator.c
  echo "==> ADIOS compatibility layer applied successfully"
}

apply_iommu_perfopt_patch() {
  local file="$1"

  if [[ "$KERNEL_VERSION" == "7.4-rc6" || "$KERNEL_VERSION" == "7.4-rc7" || "$KERNEL_VERSION" == "7.4" ]]; then
    # Linux b32ecac779bba made AMD PerfOpt native for eligible integrated
    # GPUs in the identity domain. Do not reapply v3's unconditional early
    # enable: upstream clears bypass before translated/blocked attachments.
    # Hash the reviewed worktree blobs for v7.4-rc6, v7.4-rc7 and v7.4.
    # In rc7 only the amdgpu driver changed in this set. On v7.4
    # (87b69755cfd3), only the interrupt callback in AMD IOMMU init.c changed
    # from rc7. The native PerfOpt and domain attach behavior stays intact.
    local expected path actual
    while read -r expected path; do
      if [[ "$path" == drivers/gpu/drm/amd/amdgpu/amdgpu_drv.c &&
            ( "$KERNEL_VERSION" == "7.4-rc7" || "$KERNEL_VERSION" == "7.4" ) ]]; then
        expected=5bd34ee2717b13ec3fcae86f7ca485f7a771bee4
      elif [[ "$KERNEL_VERSION" == "7.4" && "$path" == drivers/iommu/amd/init.c ]]; then
        expected=69f38ca8ff87006b0baea57d759baeca0622e4d2
      fi
      if ! actual="$(git hash-object -- "$path")" || [[ "$actual" != "$expected" ]]; then
        echo "Reviewed native AMD IOMMU PerfOpt source changed: $path" >&2
        return 1
      fi
    done <<'PERFOPT_RC6_BLOBS'
f98770db00902ab4f2c1472bd246532ec5513999 drivers/iommu/amd/amd_iommu_types.h
58f63298493b48c3847dd20da69bcc7361e7b4bd drivers/iommu/amd/init.c
0f04013f590d448e97435a7f8eb1e8208bf6d6d8 drivers/iommu/amd/iommu.c
5c9dcf720f846436fa7bd63cc89325e26cf18e02 include/linux/amd-iommu.h
e3b3a2eebd954781a27f088f22aeeaa74bab67eb drivers/gpu/drm/amd/amdgpu/amdgpu_drv.c
PERFOPT_RC6_BLOBS
    echo "==> Verified native AMD IOMMU PerfOpt: Linux $KERNEL_VERSION (b32ecac779bba)" \
      | tee "$LOGDIR/04-iommu-perfopt-native.log"
    return
  fi

  echo "==> Applying the AMD IOMMU PerfOpt v3 patch"
  if git apply --check "$file" > "$LOGDIR/04-iommu-perfopt-check.log" 2>&1; then
    git apply "$file" | tee "$LOGDIR/04-iommu-perfopt-apply.log"
  elif git apply --reverse --check "$file" > "$LOGDIR/04-iommu-perfopt-already-applied.log" 2>&1; then
    echo "==> AMD IOMMU PerfOpt is already present in the selected Linux source"
  else
    cat "$LOGDIR/04-iommu-perfopt-check.log"
    cat "$LOGDIR/04-iommu-perfopt-already-applied.log" >&2 || true
    echo "AMD IOMMU PerfOpt patch does not match the selected Linux source" >&2
    return 1
  fi

  git diff --check -- drivers/iommu/amd/amd_iommu_types.h \
    drivers/iommu/amd/init.c drivers/iommu/amd/iommu.c include/linux/amd-iommu.h
  grep -Fq '#define MMIO_PERF_OPT_OFFSET' drivers/iommu/amd/amd_iommu_types.h
  grep -Fq 'amd_iommu_perfopt_set(iommu, TRUE)' drivers/iommu/amd/init.c
  grep -Fq 'dev_data->perfopt =' drivers/iommu/amd/iommu.c
  echo "==> AMD IOMMU PerfOpt v3 patch applied successfully"
}

assert_config() {
  local expected="$1"
  if ! grep -Fqx "$expected" .config; then
    echo "Required kernel configuration is missing: $expected" >&2
    grep -F "${expected%%=*}" .config || true
    return 1
  fi
}

assert_disabled_or_absent() {
  local symbol="$1"
  if grep -Eq "^CONFIG_${symbol}=[ym]$" .config; then
    echo "Kernel configuration unexpectedly enables CONFIG_${symbol}:" >&2
    grep -E "^CONFIG_${symbol}=" .config >&2 || true
    return 1
  fi
}

configure_builtin_cmdline() {
  local configured token

  configured="$(sed -n 's/^CONFIG_CMDLINE="\(.*\)"$/\1/p' .config)"
  configured="${configured% }"

  for token in "${KERNEL_DEFAULT_CMDLINE[@]}"; do
    case " $configured " in
      *" $token "*) ;;
      *) configured="${configured:+$configured }$token" ;;
    esac
  done

  scripts/config --enable CPU_MITIGATIONS
  scripts/config --enable CMDLINE_BOOL
  scripts/config --set-str CMDLINE "$configured"
  scripts/config --disable CMDLINE_OVERRIDE

  printf '%s\n' "$configured" | tee "$LOGDIR/kernel-command-line.txt"
}

assert_cmdline_token() {
  local token="$1" configured
  configured="$(sed -n 's/^CONFIG_CMDLINE="\(.*\)"$/\1/p' .config)"

  case " $configured " in
    *" $token "*) ;;
    *)
      echo "Required built-in kernel argument is missing: $token" >&2
      echo "CONFIG_CMDLINE=$configured" >&2
      return 1
      ;;
  esac
}

echo "==> Cloning current upstream Linux source tag $KERNEL_TAG"
git clone --no-checkout --depth 1 --single-branch --no-tags --branch "$KERNEL_TAG" "$KERNEL_REPO" "$KERNELDIR"
git -C "$KERNELDIR" checkout --force --detach "$KERNEL_TAG"

fetch_cast_testing_patch
fetch_bore_source
fetch_bore_sched_ext_source
download "$ADIOS_URL" "$PATCHDIR/0003-adios-current.patch"

cd "$KERNELDIR"

# The ZSTD default used by the kernel Crypto API is independent of ZRAM-IR.
# Fail closed if upstream changes its currently expected default of level 3.
python3 "$ROOT/scripts/set-zstd-crypto-default.py" "$KERNELDIR/crypto/zstd.c"
apply_cast_testing_patch "$CAST_PATCH"
apply_bore_patch "$BORE_PATCH"
apply_bore_sched_ext_coexistence_fix "$BORE_SCHED_EXT_PATCH"
apply_adios_patch "$PATCHDIR/0003-adios-current.patch"
apply_iommu_perfopt_patch "$ROOT/patches/iommu-perfopt-consolidado-v3.patch"

# Verify the intended Crypto API default survives patch application.
grep -Eq '^#define[[:blank:]]+ZSTD_DEF_LEVEL[[:blank:]]+1[[:blank:]]*$' crypto/zstd.c
sha256sum crypto/zstd.c | tee "$LOGDIR/crypto-zstd-source.sha256"

echo "==> Generating upstream x86-64 base configuration"
"${MAKE[@]}" x86_64_defconfig
scripts/kconfig/merge_config.sh -m .config "$ROOT/config/kernelnote.config"

# BORE augments CFS/EEVDF. Alternative schedulers remain disabled so
# the BORE implementation selected above is the active fair scheduler path.
scripts/config --disable SCHED_ALT
scripts/config --disable SCHED_PDS
scripts/config --disable SCHED_BMQ
scripts/config --enable SCHED_BORE
scripts/config --set-val MIN_BASE_SLICE_NS 2000000

# Memory and I/O policy for responsive desktop and gaming workloads.
scripts/config --enable LRU_CAST
scripts/config --enable LRU_GEN
scripts/config --enable LRU_GEN_ENABLED
scripts/config --enable MQ_IOSCHED_ADIOS
scripts/config --enable MQ_IOSCHED_DEFAULT_ADIOS
scripts/config --enable ZSWAP
scripts/config --enable ZSWAP_DEFAULT_ON
scripts/config --enable ZSWAP_SHRINKER_DEFAULT_ON
for compressor in DEFLATE LZO 842 LZ4HC ZSTD; do
  scripts/config --disable "ZSWAP_COMPRESSOR_DEFAULT_$compressor"
done
scripts/config --enable ZSWAP_COMPRESSOR_DEFAULT_LZ4
scripts/config --enable ZSMALLOC
scripts/config --enable CRYPTO_LZ4
scripts/config --enable CRYPTO_ZSTD
scripts/config --module BLK_DEV_ZRAM

# Active vendor P-State drivers manage frequency on supported CPUs.
# schedutil is the default for drivers that use generic CPUFreq governors.
scripts/config --enable CPU_FREQ
scripts/config --enable CPU_FREQ_GOV_SCHEDUTIL
scripts/config --disable CPU_FREQ_DEFAULT_GOV_PERFORMANCE
scripts/config --disable CPU_FREQ_DEFAULT_GOV_POWERSAVE
scripts/config --disable CPU_FREQ_DEFAULT_GOV_USERSPACE
scripts/config --disable CPU_FREQ_DEFAULT_GOV_ONDEMAND
scripts/config --disable CPU_FREQ_DEFAULT_GOV_CONSERVATIVE
scripts/config --enable CPU_FREQ_DEFAULT_GOV_SCHEDUTIL
scripts/config --enable X86_INTEL_PSTATE
scripts/config --enable X86_AMD_PSTATE
scripts/config --set-val X86_AMD_PSTATE_DEFAULT_MODE 3

# ThinLTO is mandatory for the final kernel. These symbols only survive
# olddefconfig when Clang, LLD and the LLVM integrated assembler are active.
scripts/config --disable LTO_NONE
scripts/config --disable LTO_CLANG_FULL
scripts/config --enable LTO_CLANG_THIN

# Reproducible generic AMD64 build. Avoid distro certificate paths and
# optional Rust toolchain coupling in the hosted build environment.
scripts/config --set-str LOCALVERSION "-kernelnote-cast-bore-adios-thinlto"
scripts/config --disable LOCALVERSION_AUTO
scripts/config --set-str SYSTEM_TRUSTED_KEYS ""
scripts/config --set-str SYSTEM_REVOCATION_KEYS ""
scripts/config --disable RUST
configure_builtin_cmdline

# PR validation exercises the complete built-in kernel and ThinLTO link, but
# omits DWARF/BTF generation and loadable modules. Full package mode keeps the
# production configuration and builds every configured module.
if [[ "$MODE" == "validate" ]]; then
  scripts/config --disable DEBUG_INFO
  scripts/config --enable DEBUG_INFO_NONE
  scripts/config --disable DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT
  scripts/config --disable DEBUG_INFO_DWARF4
  scripts/config --disable DEBUG_INFO_DWARF5
  scripts/config --disable DEBUG_INFO_BTF
fi

"${MAKE[@]}" olddefconfig
"${MAKE[@]}" -s kernelrelease | tee "$LOGDIR/kernelrelease.txt"

assert_disabled_or_absent SCHED_ALT
assert_disabled_or_absent SCHED_PDS
assert_disabled_or_absent SCHED_BMQ
assert_config "CONFIG_SCHED_BORE=y"
assert_disabled_or_absent LTO_NONE
assert_disabled_or_absent LTO_CLANG_FULL
assert_disabled_or_absent CMDLINE_OVERRIDE
assert_config "CONFIG_CC_IS_CLANG=y"
assert_config "CONFIG_LD_IS_LLD=y"
assert_config "CONFIG_AS_IS_LLVM=y"
assert_config "CONFIG_LTO=y"
assert_config "CONFIG_LTO_CLANG=y"
assert_config "CONFIG_LTO_CLANG_THIN=y"
assert_config "CONFIG_LRU_CAST=y"
assert_config "CONFIG_ZSWAP=y"
assert_config "CONFIG_ZSWAP_DEFAULT_ON=y"
assert_config "CONFIG_ZSWAP_SHRINKER_DEFAULT_ON=y"
assert_config "CONFIG_ZSWAP_COMPRESSOR_DEFAULT_LZ4=y"
assert_config "CONFIG_ZSMALLOC=y"
assert_config "CONFIG_CRYPTO_LZ4=y"
assert_config "CONFIG_CRYPTO_ZSTD=y"
assert_config "CONFIG_MQ_IOSCHED_ADIOS=y"
assert_config "CONFIG_MQ_IOSCHED_DEFAULT_ADIOS=y"
assert_config "CONFIG_CPU_FREQ_GOV_SCHEDUTIL=y"
assert_config "CONFIG_CPU_FREQ_DEFAULT_GOV_SCHEDUTIL=y"
assert_disabled_or_absent CPU_FREQ_GOV_REFLEX
assert_disabled_or_absent CPU_FREQ_DEFAULT_GOV_REFLEX
test ! -e drivers/cpufreq/cpufreq_reflex.c
assert_config "CONFIG_X86_INTEL_PSTATE=y"
assert_config "CONFIG_X86_AMD_PSTATE=y"
assert_config "CONFIG_X86_AMD_PSTATE_DEFAULT_MODE=3"
assert_config "CONFIG_CPU_MITIGATIONS=y"
assert_config "CONFIG_CMDLINE_BOOL=y"
assert_cmdline_token "mitigations=off"
assert_cmdline_token "nowatchdog"
assert_cmdline_token "intel_pstate=active"
assert_cmdline_token "amd_pstate=active"
# Refuse to package conflicting or duplicate built-in vendor P-State options.
for vendor in intel amd; do
  configured="$(sed -n 's/^CONFIG_CMDLINE="\(.*\)"$/\1/p' .config)"
  read -r -a builtin_args <<< "$configured"
  count=0
  for arg in "${builtin_args[@]}"; do
    [[ "$arg" == "${vendor}_pstate="* ]] || continue
    [[ "$arg" == "${vendor}_pstate=active" ]] || { echo "Conflicting built-in option: $arg" >&2; exit 1; }
    count=$((count + 1))
  done
  [[ "$count" -eq 1 ]] || { echo "Expected one ${vendor}_pstate=active option" >&2; exit 1; }
done
assert_cmdline_token "zswap.compressor=lz4"
assert_cmdline_token "zswap.max_pool_percent=40"

if [[ "$MODE" == "validate" ]]; then
  assert_config "CONFIG_DEBUG_INFO_NONE=y"
  assert_disabled_or_absent DEBUG_INFO
  assert_disabled_or_absent DEBUG_INFO_BTF
fi

cp .config "$LOGDIR/final.config"
{
  clang --version | head -n 1
  ld.lld --version | head -n 1
  llvm-ar --version | head -n 1
} | tee "$LOGDIR/llvm-toolchain.txt"

if [[ "$MODE" == "package" ]]; then
  echo "==> Building complete Clang ThinLTO Debian packages with $JOBS parallel jobs"
  "${MAKE[@]}" -j"$JOBS" bindeb-pkg KDEB_PKGVERSION="${KERNEL_DEB_VERSION:?KERNEL_DEB_VERSION must be resolved}"
  image_packages=("$WORKDIR"/linux-image-*.deb)
  [[ "${#image_packages[@]}" -eq 1 && -f "${image_packages[0]}" ]]
  python3 "$ROOT/scripts/validate-module-trust.py" "${image_packages[0]}" "$KERNELDIR/scripts/extract-vmlinux" \
    | tee "$LOGDIR/packaged-module-trust.txt"
  find "$WORKDIR" -maxdepth 1 -type f -name '*.deb' -exec cp -v {} "$ARTIFACTS/" \;
  "$ROOT/scripts/build-tuning-package.sh"
else
  echo "==> Validating built-in kernel and Clang ThinLTO link with $JOBS parallel jobs"
  "${MAKE[@]}" -j"$JOBS" bzImage
  test -s arch/x86/boot/bzImage
  test -s vmlinux
  file arch/x86/boot/bzImage vmlinux | tee "$LOGDIR/build-products.txt"
fi

echo "==> Kernelnote ThinLTO build completed successfully"
