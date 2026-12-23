#!/usr/bin/env python3
"""Compatibility front-end for the BORE stable finalizer.

The implementation is kept in finalize-bore-stable-port-base.py. This front-end
tightens BORE subject validation and performs final generated-core compatibility
rewrites after every earlier source rewriter has completed.
"""
from __future__ import annotations

import importlib.util
import re
import subprocess
import sys
from pathlib import Path

_BASE_PATH = Path(__file__).with_name("finalize-bore-stable-port-base.py")
_spec = importlib.util.spec_from_file_location("_bore_stable_finalizer_base", _BASE_PATH)
if _spec is None or _spec.loader is None:
    raise RuntimeError(f"unable to load BORE finalizer base: {_BASE_PATH}")
_base = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_base)

for _name in dir(_base):
    if not _name.startswith("__"):
        globals()[_name] = getattr(_base, _name)


_RC_VERSION_RE = re.compile(r"^(\d+)\.(\d+)(?:\.(\d+))?(?:-rc(\d+))?$")


def _version_tuple_with_rc(value: str, label: str) -> tuple[int, int, int, int]:
    """Order RCs before the final release while preserving patchlevel ordering."""
    match = _RC_VERSION_RE.fullmatch(value)
    if not match:
        raise _base.FinalizeError(f"invalid {label}: {value!r}")
    major, minor, patch, rc = match.groups()
    if rc is not None:
        return int(major), int(minor), 0, int(rc)
    return int(major), int(minor), 1, int(patch or 0)


# The base finalizer predates RC targets. Keep every finalizer behavior intact,
# replacing only version parsing/comparison so e.g. 7.3-rc2 can be safely
# metadata-ported forward to 7.3-rc3 without selecting an older BORE release.
_base.version_tuple = _version_tuple_with_rc
version_tuple = _version_tuple_with_rc


def _bore_subject_match(text: str, source_target: str, version: str) -> re.Match[str] | None:
    pattern = re.compile(
        rf"^Subject: \[PATCH\] linux{re.escape(source_target)}(?:-rc\d+)?-bore-{re.escape(version)}$",
        re.MULTILINE,
    )
    matches = list(pattern.finditer(text))
    if len(matches) != 1:
        return None
    return matches[0]


# Reviewed one-off bridge: BORE 7.0.0 native 7.3-rc2 -> Linux 7.4-rc1 only.
# Any other kernel release, upstream byte change or unknown patch must fail closed.
LINUX_74_BORE_BASE_SHA256 = "0de0f56c2e3db14b4bb2797aa0362a623d4b7e39643add1da65f91a1cedcdcfd"


def _reviewed_linux74_bore(record, kernel_version: str) -> bool:
    return (
        kernel_version == "7.4-rc1"
        and record.get("selection") == "fallback"
        and record.get("kernel_target") == "7.3-rc2"
        and record.get("project_version") == "7.0.0"
        and record.get("sha256") == LINUX_74_BORE_BASE_SHA256
        and record.get("selected_path") == "patches/stable/0001-linux7.3-rc2-bore-7.0.0.patch"
    )


def _rewrite_linux74_futex_context(source: str) -> str:
    # Kernel 7.4 changed this hunk's preimage; preserve all BORE additions.
    old = "\t\tif (!timeout || timeout->task)"
    new = "\t\tif (!timeout || hrtimer_sleeper_task_get(timeout))"
    if source.count(old) != 1 or new in source:
        raise _base.FinalizeError("Linux 7.4 futex preimage differs from reviewed BORE adapter")
    return source.replace(old, new, 1)


def load_locked_bore(lock_path: Path, kernel_version: str):
    lock, record = _base.load_lock_record(lock_path, "bore")
    if record.get("kind") != "git_patch":
        raise _base.FinalizeError("locked BORE source is not a Git patch record")
    locked_kernel = str(lock.get("kernel", {}).get("version", ""))
    if locked_kernel != kernel_version:
        raise _base.FinalizeError(
            f"BORE lock kernel mismatch: {locked_kernel!r} != {kernel_version!r}"
        )
    reviewed_74 = _reviewed_linux74_bore(record, kernel_version)
    if record.get("selection") != "exact" and not reviewed_74:
        raise _base.FinalizeError(
            "the latest upstream kernel has no exact BORE source; refuse to reuse an older reviewed port"
        )
    source_target = str(record.get("kernel_target", ""))
    source_version = _base.version_tuple(source_target, "locked BORE kernel target")
    target_version = _base.version_tuple(kernel_version, "Linux version for BORE")
    if (source_version[:2] != target_version[:2] or target_version < source_version) and not reviewed_74:
        raise _base.FinalizeError(
            f"BORE target mismatch: {source_target!r} is not a compatible same-series source for {kernel_version!r}"
        )
    version = str(record.get("project_version", ""))
    if not version:
        raise _base.FinalizeError("locked BORE project version is missing")
    patch_path, data = _base.authenticated_patch(lock_path, record, "BORE")
    text = data.decode("utf-8")
    if _bore_subject_match(text, source_target, version) is None:
        raise _base.FinalizeError(
            "locked BORE patch subject does not match the locked kernel target/project version"
        )
    # Upstream revision tags (rN) refine a patch, but the C banner may retain
    # the base version. Do not substitute the banner for the authenticated
    # release version in the lock, subject, or provenance.
    base_version = re.sub(r"r[0-9]+$", "", version)
    allowed_versions = {version, base_version}
    header_versions = re.findall(r'^\+\s*#define\s+SCHED_BORE_VERSION\s+"([^"]+)"\s*$', text, re.MULTILINE)
    if len(header_versions) != 1 or header_versions[0] not in allowed_versions:
        raise _base.FinalizeError("locked BORE runtime header version does not match the release or its base")
    required = (
        "diff --git a/kernel/sched/bore.c b/kernel/sched/bore.c",
        "sched_bore",
    )
    missing = [marker for marker in required if marker not in text]
    if missing:
        raise _base.FinalizeError(f"locked BORE patch is missing markers: {missing}")
    return record, patch_path


BORE_RC7_NATIVE_SHA256 = "2a160a12c5834241d0c3547778263cf14be563efda80a424b8ebaff9db55cbab"


def _uses_rc7_delayed_task_port(record, kernel_version: str) -> bool:
    if kernel_version != "7.4-rc7" or record.get("selected_path") != (
        "patches/testing/0001-linux7.4-rc4-bore-7.0.1.patch"
    ):
        return False
    if (
        record.get("kernel_target") != "7.4-rc4"
        or record.get("project_version") != "7.0.1"
        or record.get("sha256") != BORE_RC7_NATIVE_SHA256
    ):
        raise _base.FinalizeError("Linux 7.4-rc7 BORE adapter input changed")
    return True


def _rewrite_linux74_rc7_delayed_task(source: str) -> str:
    # v7.4-rc7 renamed the helper and its caller without dropping delayed
    # requeue, so preserve BORE's flag propagation through both sites.
    old, new = "requeue_delayed_entity(", "requeue_delayed_task("
    if source.count(old) != 5 or new in source:
        raise _base.FinalizeError("Linux 7.4-rc7 delayed-task preimage changed")
    return source.replace(old, new)


def materialize_bore_patchlevel_port(lock_path, record, upstream_patch, kernel_version):
    source_target = str(record.get("kernel_target", ""))
    source_version = _base.version_tuple(source_target, "locked BORE kernel target")
    target_version = _base.version_tuple(kernel_version, "Linux version for BORE")
    reviewed_74 = _reviewed_linux74_bore(record, kernel_version)
    if source_target == kernel_version:
        return None
    if (source_version[:2] != target_version[:2] or target_version < source_version) and not reviewed_74:
        raise _base.FinalizeError(
            f"BORE target mismatch: {source_target!r} is not a compatible same-series source for {kernel_version!r}"
        )
    project_version = str(record["project_version"])
    source_sha256 = str(record["sha256"])
    source_text = upstream_patch.read_text(encoding="utf-8")
    subject_match = _bore_subject_match(source_text, source_target, project_version)
    if subject_match is None:
        raise _base.FinalizeError(
            "locked BORE patch subject does not match the locked kernel target/project version"
        )
    source_subject = subject_match.group(0)
    target_subject = f"Subject: [PATCH] linux{kernel_version}-bore-{project_version}"
    port = source_text[: subject_match.start()] + target_subject + source_text[subject_match.end() :]
    if reviewed_74:
        port = _rewrite_linux74_futex_context(port)
    rc7_delayed = _uses_rc7_delayed_task_port(record, kernel_version)
    if rc7_delayed:
        port = _rewrite_linux74_rc7_delayed_task(port)
    restored = port.replace(target_subject, source_subject, 1)
    if rc7_delayed:
        restored = restored.replace("requeue_delayed_task(", "requeue_delayed_entity(")
    if reviewed_74:
        restored = restored.replace(
            "\t\tif (!timeout || hrtimer_sleeper_task_get(timeout))",
            "\t\tif (!timeout || timeout->task)", 1
        )
    if restored != source_text:
        raise _base.FinalizeError("generated BORE patch-level port changed content outside its subject")
    output = f"files/01-bore-linux{kernel_version}-patchlevel-port.patch"
    data = port.encode("utf-8")
    _base.write_port(lock_path, output, data)
    port_record = {
        "adapter": ("linux7.4-rc1-bore7.0.0-futex-context"
                    if reviewed_74 else "linux7.4-rc7-bore-delayed-task-context"
                    if rc7_delayed else "same-series-bore-patchlevel-metadata"),
        "kernel_target": kernel_version,
        "source_kernel_target": source_target,
        "output": output,
        "sha256": _base.hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "source_sha256": source_sha256,
    }
    _base.update_compatibility_lock(lock_path, "bore", source_sha256, port_record)
    return port_record


_base.load_locked_bore = load_locked_bore
_base.materialize_bore_patchlevel_port = materialize_bore_patchlevel_port


# Linux 7.3 split the load reweight operation used by the locked upstream
# sched_ext coexistence helper. Keep exact upstream helper copying for older
# kernels, and use the reviewed reweight_task_fair() adapter only for 7.3.
_base_replace_port_function = _base.replace_port_function
_base_reweight_task_implementation = _base.reweight_task_implementation
_base_materialize_sched_ext_port = _base.materialize_sched_ext_port
_semantic_sched_ext_target = False


def _is_linux_73_target(kernel_version: str) -> bool:
    match = _RC_VERSION_RE.fullmatch(kernel_version)
    return bool(match and match.group(1) == "7" and (
        match.group(2) == "3" or kernel_version in {"7.4-rc1", "7.4-rc6", "7.4-rc7", "7.4"}
    ))


def _replace_port_function_semantic(template: str, upstream: str) -> str:
    _base.reweight_task_patch_lines(upstream, "locked BORE sched_ext source")
    if not _semantic_sched_ext_target:
        return _base_replace_port_function(template, upstream)

    implementation = _base_reweight_task_implementation(
        template, "maintained Linux 7.3 BORE sched_ext adapter"
    )
    required = (
        "structload_weightlw={",
        ".weight=scale_load(sched_prio_to_weight[prio]),",
        ".inv_weight=sched_prio_to_wmult[prio],",
        "reweight_task_fair(task_rq(p),p,&lw);",
    )
    missing = [marker for marker in required if marker not in implementation]
    if missing:
        raise _base.FinalizeError(
            f"maintained Linux 7.3 BORE sched_ext adapter lost semantic markers: {missing}"
        )
    return template


def _reweight_task_implementation_semantic(text: str, label: str) -> str:
    implementation = _base_reweight_task_implementation(text, label)
    if not _semantic_sched_ext_target:
        return implementation

    upstream_markers = (
        "unsignedlongweight=scale_load(sched_prio_to_weight[prio]);",
        "reweight_entity(cfs_rq,se,weight);",
        "load->inv_weight=sched_prio_to_wmult[prio];",
    )
    adapter_markers = (
        "structload_weightlw={",
        ".weight=scale_load(sched_prio_to_weight[prio]),",
        ".inv_weight=sched_prio_to_wmult[prio],",
        "reweight_task_fair(task_rq(p),p,&lw);",
    )
    if all(marker in implementation for marker in upstream_markers):
        return "__bore_linux_7_3_reweight_semantics__"
    if all(marker in implementation for marker in adapter_markers):
        return "__bore_linux_7_3_reweight_semantics__"
    raise _base.FinalizeError(
        f"{label} no longer matches the reviewed Linux 7.3 reweight semantics"
    )


# This adapter is for a single pair of authenticated inputs. Future sources
# exposing this ABI must not silently select the pre-7.0.5 nice-table shim.
_BORE705_MAIN = "d6e685a264e7325ad657230cb05c1e25e53ea242ed18e92f517955eff98df3cd"
_BORE705_COEX = "cdf138cdb94fcb4e2988bd7d2873a51522fdb7212ec314fde202facaf8210b5c"
_BORE705_PORT = "a6e5b7e24ac6490dcf04e6c2c50ba82921aa4cd3d888e4ba718bcabc1b6c8d28"
_BORE705_PATH = "patches/testing/0001-linux7.4-rc7-bore-7.0.5.patch"
_BORE706_MAIN = "e7d5730aaf96ccbdbc284d5c7dedfad03ac9adcd38248928c8da5d536557b561"
_BORE706_PORT = "7291d3d2ff93deab4585d43af492e3055b7394ee3ad22dd23eff6e891dff8214"
_BORE706_PATH = "patches/stable/0001-linux7.4-rc7-bore-7.0.6.patch"
_BORE710_MAIN = "b15e75fb33d6524dccaf86bdef4cc5b7b2ada7ab8d5708b2b284236749119e41"
_BORE710_PORT = "d0119f151b95c5edb96dc9f7c54a3f670b747daffa6efd6d5db276f9f2abc725"
_BORE710_PATH = "patches/testing/0001-linux7.4-rc7-bore-7.1.0.patch"

_BORE710R2_MAIN = "53bda10613adc73789baa056f4de18c34ce48b0e24388afc737e0bc420ce9e7c"
_BORE710R2_PORT = "e87fb3b7b953021a8ee6301f67dcc622826adfacffc6782418669a7f4c52cbcb"
_BORE710R2_PATH = "patches/testing/0001-linux7.4-rc7-bore-7.1.0r2.patch"


def _native_weight_port(lock_path, record, upstream_patch, kernel_version):
    if kernel_version != "7.4":
        return None
    bore, bore_file = load_locked_bore(lock_path, kernel_version)
    version = bore["project_version"]
    reviewed = {
        "7.0.5": (_BORE705_MAIN, _BORE705_PATH, _BORE705_PORT),
        "7.0.6": (_BORE706_MAIN, _BORE706_PATH, _BORE706_PORT),
        "7.1.0": (_BORE710_MAIN, _BORE710_PATH, _BORE710_PORT),
        "7.1.0r2": (_BORE710R2_MAIN, _BORE710R2_PATH, _BORE710R2_PORT),
    }.get(version)
    if reviewed is None:
        if any(symbol in bore_file.read_bytes() for symbol in (b"load_weight_of_prio_bore", b"bore_load_weight")):
            raise _base.FinalizeError("unreviewed BORE native weight adapter for Linux 7.4")
        return None

    main_hash, selected_path, port_hash = reviewed
    coex, coex_file = _base.load_locked_sched_ext(lock_path, kernel_version)
    if (bore["sha256"] != main_hash or bore["kernel_target"] != "7.4-rc7"
            or bore.get("selected_path") != selected_path
            or coex["sha256"] != _BORE705_COEX or record != coex
            or upstream_patch.resolve() != coex_file):
        raise _base.FinalizeError(f"Linux 7.4 BORE {version} native weight adapter input changed")

    # r2 replaced the old variable-locality prefetch with upstream x86-64
    # instructions and constant builtin fallbacks. Retain only the reviewed
    # sched_ext declaration and fair.c adapter from the unchanged ABI.
    template_version = "7.1.0" if version == "7.1.0r2" else version
    patch = _base.ROOT / f"patches/bore/sched-ext-linux7.4-bore{template_version}.patch"
    data = patch.read_bytes()
    if version == "7.1.0r2":
        boundary = b"diff --git a/kernel/sched/bore.c b/kernel/sched/bore.c\n"
        if _base.hashlib.sha256(data).hexdigest() != _BORE710_PORT or data.count(boundary) != 1:
            raise _base.FinalizeError("reviewed pre-r2 BORE sched_ext adapter template changed")
        data = (
            data.split(boundary, 1)[0]
            .replace(b"native BORE 7.1.0 weight", b"native BORE 7.1.0r2 weight", 1)
            .replace(b"Also preserve the upstream prefetch hints with literal locality values.",
                     b"Leave the r2 prefetch implementation unchanged.", 1)
            .replace(b"BORE-base-sha256: " + _BORE710_MAIN.encode(),
                     b"BORE-base-version: 7.1.0r2", 1)
        )
    digest = _base.hashlib.sha256(data).hexdigest()
    if digest != port_hash:
        raise _base.FinalizeError(f"reviewed Linux 7.4 BORE {version} sched_ext adapter changed")
    output = "files/01-bore-sched-ext-coexistence-fix-linux7.4-port.patch"
    port = {
        "adapter": f"linux7.4-bore{version}-native-weight-reweight-task-fair",
        "kernel_target": kernel_version, "output": output, "sha256": digest,
        "size": len(data), "source_sha256": coex["sha256"], "bore_sha256": bore["sha256"],
    }
    _base.write_port(lock_path, output, data)
    _base.update_compatibility_lock(lock_path, "bore_sched_ext_coexistence", coex["sha256"], port)
    return port


def materialize_sched_ext_port(lock_path, record, upstream_patch, kernel_version):
    native = _native_weight_port(lock_path, record, upstream_patch, kernel_version)
    if native is not None:
        return native
    global _semantic_sched_ext_target
    previous = _semantic_sched_ext_target
    semantic_target = _is_linux_73_target(kernel_version)
    _semantic_sched_ext_target = semantic_target
    try:
        port_record = _base_materialize_sched_ext_port(
            lock_path, record, upstream_patch, kernel_version
        )
        if semantic_target:
            source_sha256 = str(record["sha256"])
            port_record["adapter"] = (
                f"linux{kernel_version}-sched-ext-reweight-task-fair"
                if kernel_version in {"7.4-rc6", "7.4-rc7", "7.4"}
                else "linux7.3-sched-ext-reweight-task-fair"
            )
            _base.update_compatibility_lock(
                lock_path,
                "bore_sched_ext_coexistence",
                source_sha256,
                port_record,
            )
        return port_record
    finally:
        _semantic_sched_ext_target = previous


_base.replace_port_function = _replace_port_function_semantic
_base.reweight_task_implementation = _reweight_task_implementation_semantic
_base.materialize_sched_ext_port = materialize_sched_ext_port


_base_replace_regex_once = _base.replace_regex_once


def _replace_regex_once_with_rc_subject(
    text: str, pattern: str, replacement: str, label: str
) -> str:
    if label == "BORE subject assertion":
        replacement = (
            '  BORE_EXPECTED_SUBJECT="linux${KERNEL_VERSION}-bore-${BORE_PORT_VERSION}"\n'
            '  BORE_RC_SUBJECT="linux${KERNEL_VERSION}-rc[0-9]+-bore-${BORE_PORT_VERSION}"\n'
            '  grep -Eq "^Subject: \\[PATCH\\] (${BORE_EXPECTED_SUBJECT}|${BORE_RC_SUBJECT})$" "$BORE_PATCH"'
        )
    return _base_replace_regex_once(text, pattern, replacement, label)


_base.replace_regex_once = _replace_regex_once_with_rc_subject


def finalize_locked_bore_whitespace(core: Path) -> None:
    """Keep whitespace repair owned by the authenticated locked BORE finalizer."""
    source = core.read_text(encoding="utf-8")
    old = '  git diff --check | tee "$LOGDIR/01-bore-diff-check.log"\n'
    new = '''  if ! git diff --check > "$LOGDIR/01-bore-diff-check.log" 2>&1; then
    cat "$LOGDIR/01-bore-diff-check.log"
    echo "==> Normalizing whitespace from locked upstream BORE patch"
    normalize_changed_whitespace
    git diff --check | tee "$LOGDIR/01-bore-diff-check-after-fix.log"
  fi
'''
    if new in source:
        return
    if source.count(old) != 1:
        raise _base.FinalizeError(
            f"BORE diff-check anchor changed; expected exactly one, found {source.count(old)}"
        )
    core.write_text(source.replace(old, new, 1), encoding="utf-8")


def finalize_cpu_optimization_fallback() -> None:
    if len(sys.argv) < 2:
        raise _base.FinalizeError("generated core path is missing for final compatibility rewrite")
    core = Path(sys.argv[1])
    helper = Path(__file__).with_name("apply-cpu-optimizations-7.2-port.py")
    try:
        subprocess.run([sys.executable, str(helper), str(core)], check=True)
    except subprocess.CalledProcessError as exc:
        raise _base.FinalizeError("unable to finalize Linux 7.2 CPU optimization fallback") from exc


def main() -> None:
    _base.main()
    if len(sys.argv) < 2:
        raise _base.FinalizeError("generated core path is missing for BORE whitespace finalization")
    finalize_locked_bore_whitespace(Path(sys.argv[1]))
    finalize_cpu_optimization_fallback()


if __name__ == "__main__":
    try:
        main()
    except _base.FinalizeError as exc:
        raise SystemExit(f"BORE finalization failed: {exc}") from exc
