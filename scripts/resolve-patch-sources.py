#!/usr/bin/env python3
"""Resolve latest upstream patch releases first for stable and RC Linux kernels."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import re
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
BASE_PATH = HERE / "resolve-patch-sources-base.py"
PORT_PATH = HERE.parent / "patches" / "ports" / "zram-ir-1.3-linux7.2.patch"
ZRAM_PORT_VERSION = "1.3"
BORE_73_EQUIVALENT_NATIVE_PATH = "patches/testing/0001-linux7.3-rc2-bore-7.0.1.patch"
BORE_73_EQUIVALENT_NATIVE_SHA256 = "59349771e5cde001b5456b29b9d302f5dca9cdbe60beb43d1161a85b21c1a82d"
BORE_73_LATEST_R2_PATH = "patches/testing/0001-linux7.2-rc1-bore-7.0.1r2.patch"
BORE_73_LATEST_R2_SHA256 = "2139a85722763041400ed609c27e598e4242cfe11342fe9b983d79fc515dc91d"

# The 7.2 r2 delta only removes localversion/setlocalversion changes, which
# are absent from the 7.4 native patch. The native source passed a strict dry
# run on rc6. The rc7 port only updates the delayed-task helper rename.
# Do not assume equivalence on other targets.
BORE_74_REVIEWED_TARGETS = {"7.4-rc6", "7.4-rc7"}
BORE_74_RC6_NATIVE_PATH = "patches/testing/0001-linux7.4-rc4-bore-7.0.1.patch"
BORE_74_RC6_NATIVE_SHA256 = "2a160a12c5834241d0c3547778263cf14be563efda80a424b8ebaff9db55cbab"

ZRAM_PORT_UPSTREAM_SHA256 = "1620f45f0fbab1173c8693a2afc0ada37920c78fdde2d0cbff6afe28545128f4"

spec = importlib.util.spec_from_file_location("turbodecky_patch_resolver_base", BASE_PATH)
if spec is None or spec.loader is None:
    raise SystemExit(f"unable to load resolver base: {BASE_PATH}")
base = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = base
spec.loader.exec_module(base)


def _parse_kernel_version(cls: type[Any], value: str) -> Any:
    """Parse final and release-candidate Linux versions without losing RC identity."""
    text = value.strip()
    match = re.fullmatch(r"(\d+)\.(\d+)(?:\.(\d+))?(?:-rc(\d+))?", text)
    if not match:
        raise base.ResolverError(f"invalid kernel version: {value!r}")
    major, minor, patch, rc = match.groups()
    parts: tuple[int, ...]
    if rc is not None:
        # Keep RC identity in the tuple while retaining the first three numeric
        # components used by the base distance calculation. This distinguishes
        # 7.3-rc1 from 7.3-rc3 without changing stable-version semantics.
        parts = (int(major), int(minor), int(patch or 0), int(rc))
    elif patch is not None:
        parts = (int(major), int(minor), int(patch))
    else:
        parts = (int(major), int(minor))
    return cls(text, parts)


base.KernelVersion.parse = classmethod(_parse_kernel_version)


def extract_kernel_target_rc(path: str) -> Any | None:
    """Extract a target kernel including an optional -rcN suffix from a path."""
    candidates: list[Any] = []
    pattern = r"(?<!\d)(\d+\.\d+(?:\.\d+)?(?:-rc\d+)?)"
    for match in re.finditer(pattern, path):
        text = match.group(1)
        major = int(text.split(".", 1)[0])
        if major < 5:
            continue
        candidates.append(base.KernelVersion.parse(text))
    return candidates[0] if candidates else None


base.extract_kernel_target = extract_kernel_target_rc

_ORIGINAL_PROJECT_VERSION = base.project_version


def semantic_project_version(path: str, pattern: str | None) -> str | None:
    """Normalize permissive manifest captures without changing version ordering."""
    version = _ORIGINAL_PROJECT_VERSION(path, pattern)
    return version.rstrip(".") if version else version


base.project_version = semantic_project_version


def upstream_release_key(version: str) -> tuple[int, ...]:
    """Order all stable/testing versions, including RC and post-release rN.

    The release version is determined before comparing kernel targets. For one
    release, a matching kernel series outranks a foreign kernel requiring port.
    """
    match = re.fullmatch(
        r"(?P<base>\d+(?:\.\d+)*)(?P<suffix>-rc\d+|r\d+)?",
        version.lower().removeprefix("v"),
    )
    if match is None:
        raise base.ResolverError(f"unsupported upstream patch release version: {version!r}")
    numbers = [int(item) for item in match.group("base").split(".")]
    numbers = (numbers + [0] * 8)[:8]
    suffix = match.group("suffix") or ""
    if suffix.startswith("-rc"):
        stage, revision = 1, int(suffix[3:])
    elif suffix.startswith("r"):
        stage, revision = 3, int(suffix[1:])
    else:
        stage, revision = 2, 0
    return tuple(numbers + [stage, revision])


def candidate_release_key(
    path: str, kernel: Any, version_pattern: str
) -> tuple[int, ...]:
    """Use the same authenticated revision equivalence for ranking and the freshness gate."""
    version = base.project_version(path, version_pattern)
    if not version:
        raise base.ResolverError(
            f"versioned component candidate has no project version: {path}"
        )
    release = upstream_release_key(version)
    # Upstream 7.0.1r2 removes only localversion/setlocalversion from
    # Linux 7.2; the authenticated 7.3 native variant already omits them.
    # This is a property of those two upstream patches, not of a Linux
    # patchlevel. Both hashes are authenticated below for every stable 7.3
    # target; actual target compatibility is checked when applying/building.
    if re.fullmatch(r"7\.3(?:\.\d+)?", kernel.text) and path == BORE_73_EQUIVALENT_NATIVE_PATH:
        release = upstream_release_key("7.0.1r2")
    if kernel.text in BORE_74_REVIEWED_TARGETS and path == BORE_74_RC6_NATIVE_PATH:
        release = upstream_release_key("7.0.1r2")
    return release


base.candidate_release_key = candidate_release_key


def latest_first_candidate_score(
    path: str, kernel: Any, version_pattern: str | None
) -> tuple[Any, ...]:
    """Compare complete latest release, then its native kernel variant."""
    if not version_pattern:
        return _ORIGINAL_CANDIDATE_SCORE(path, kernel, version_pattern)
    target = base.extract_kernel_target(path)
    compat_rank, distance_rank = base.compatibility_score(target, kernel)
    target_parts = target.parts if target else ()
    if target and target.series == kernel.series and len(target.parts) == len(kernel.parts) == 4:
        distance_rank = -abs(target.parts[3] - kernel.parts[3])
    channel_rank = (
        2 if "/stable/" in f"/{path}"
        else 1 if "/testing/" in f"/{path}"
        else 0
    )
    release = candidate_release_key(path, kernel, version_pattern)
    native_series = int(target is not None and target.series == kernel.series)
    return (
        release,         # Latest complete release, including RC/rN revisions
        native_series,   # Prefer this kernel's variant within that version
        compat_rank,
        distance_rank,
        target_parts,
        channel_rank,
        path,
    )


_ORIGINAL_CANDIDATE_SCORE = base.candidate_score
base.candidate_score = latest_first_candidate_score


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def port_zram_ir_if_needed(
    lock: dict[str, Any], output_dir: Path, kernel: Any, kernel_series: str
) -> None:
    if kernel_series != "7.2":
        return
    record = lock.get("components", {}).get("zram_ir")
    if not isinstance(record, dict):
        raise base.ResolverError("zram_ir is missing from patch lock")

    selected_version = str(record.get("project_version") or "")
    if selected_version != ZRAM_PORT_VERSION:
        raise base.ResolverError(
            "newest ZRAM-IR release is "
            f"{selected_version or 'unknown'}, but the reviewed Linux 7.2 port is "
            f"{ZRAM_PORT_VERSION}; port the newest release before building"
        )

    upstream_sha = str(record.get("sha256") or "")
    if upstream_sha != ZRAM_PORT_UPSTREAM_SHA256:
        raise base.ResolverError(
            "ZRAM-IR upstream bytes changed for version "
            f"{ZRAM_PORT_VERSION}: {upstream_sha} != {ZRAM_PORT_UPSTREAM_SHA256}; "
            "review and refresh the Linux 7.2 port"
        )

    target = base.extract_kernel_target(str(record.get("selected_path") or ""))
    if target is not None and target.series == kernel.series:
        return

    port = PORT_PATH.read_bytes()
    base.validate_patch(
        port,
        "zram_ir",
        ["zram_recomp_immediate", 'ZRAM_IR_VERSION "1.3"', "last_prio", "ZRAM_INCOMPRESSIBLE"],
    )
    output = output_dir / str(record["output"])
    upstream = {
        key: value
        for key, value in record.items()
        if key not in {"sha256", "size", "selection", "origin", "port_path", "upstream"}
    }
    upstream["sha256"] = upstream_sha
    upstream["size"] = output.stat().st_size
    output.write_bytes(port)
    record.update(
        {
            "origin": "local-port",
            "selection": "latest-upstream-port",
            "port_path": str(PORT_PATH.relative_to(HERE.parent)),
            "port_for_kernel": kernel.text,
            "upstream": upstream,
            "sha256": sha256(port),
            "size": len(port),
        }
    )
    (output_dir / "patch-lock.json").write_text(
        json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def audit_reviewed_bore_73_equivalence(
    lock: dict[str, Any], output_dir: Path, kernel: Any,
) -> None:
    """Prove a locked r2 source exists before selecting its native 7.3 equivalent."""
    if not re.fullmatch(r"7\.3(?:\.\d+)?", kernel.text):
        return
    record = lock["components"]["bore"]
    if record.get("selected_path") != BORE_73_EQUIVALENT_NATIVE_PATH:
        return
    if (
        record.get("selection") != "exact"
        or record.get("project_version") != "7.0.1"
        or record.get("kernel_target") != "7.3-rc2"
        or record.get("sha256") != BORE_73_EQUIVALENT_NATIVE_SHA256
    ):
        raise base.ResolverError("reviewed BORE 7.3 native source changed; re-review required")
    repo_dir = (output_dir / str(record["repo_dir"])).resolve()
    latest, actual_path = base.read_git_blob(
        repo_dir, str(record["commit"]), BORE_73_LATEST_R2_PATH,
    )
    if (
        actual_path != BORE_73_LATEST_R2_PATH
        or hashlib.sha256(latest).hexdigest() != BORE_73_LATEST_R2_SHA256
    ):
        raise base.ResolverError("reviewed BORE 7.0.1r2 upstream source changed; re-review required")
    record["latest_reviewed_revision"] = {
        "version": "7.0.1r2",
        "repo": str(record["repo"]),
        "ref": str(record["ref"]),
        "commit": str(record["commit"]),
        "selected_path": BORE_73_LATEST_R2_PATH,
        "sha256": BORE_73_LATEST_R2_SHA256,
        "native_path": BORE_73_EQUIVALENT_NATIVE_PATH,
        "native_sha256": BORE_73_EQUIVALENT_NATIVE_SHA256,
        "basis": "r2-removes-only-localversion-and-setlocalversion; native-7.3-already-excludes-both",
    }
    (output_dir / "patch-lock.json").write_text(
        json.dumps(lock, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def audit_bore_rc6_equivalence(lock: dict, output_dir: Path, kernel: Any) -> None:
    if kernel.text not in BORE_74_REVIEWED_TARGETS:
        return
    record = lock["components"]["bore"]
    if record.get("selected_path") != BORE_74_RC6_NATIVE_PATH:
        return
    if (
        record.get("selection") != "exact"
        or record.get("project_version") != "7.0.1"
        or record.get("kernel_target") != "7.4-rc4"
        or record.get("sha256") != BORE_74_RC6_NATIVE_SHA256
    ):
        raise base.ResolverError("reviewed BORE 7.4 native source changed; re-review required")
    latest, path = base.read_git_blob(
        (output_dir / str(record["repo_dir"])).resolve(),
        str(record["commit"]), BORE_73_LATEST_R2_PATH,
    )
    if path != BORE_73_LATEST_R2_PATH or sha256(latest) != BORE_73_LATEST_R2_SHA256:
        raise base.ResolverError("reviewed BORE r2 bytes changed; re-review required")
    record["latest_reviewed_revision"] = {
        "version": "7.0.1r2",
        "repo": record["repo"], "ref": record["ref"], "commit": record["commit"],
        "selected_path": path, "sha256": sha256(latest),
        "native_path": BORE_74_RC6_NATIVE_PATH, "native_sha256": record["sha256"],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--kernel-version", required=True)
    parser.add_argument("--kernel-series", required=True)
    parser.add_argument("--summary", type=Path)
    args = parser.parse_args()

    kernel = base.KernelVersion.parse(args.kernel_version)
    expected_series = f"{kernel.series[0]}.{kernel.series[1]}"
    if args.kernel_series != expected_series:
        raise SystemExit(
            f"kernel series mismatch: {args.kernel_series} != {expected_series}"
        )

    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest.get("schema") != 1 or not isinstance(manifest.get("components"), dict):
        raise SystemExit("unsupported patch source manifest")

    try:
        lock = base.resolve(
            manifest,
            args.output_dir.resolve(),
            kernel,
            args.kernel_series,
            manifest_root=args.manifest.resolve().parent,
        )
        audit_reviewed_bore_73_equivalence(lock, args.output_dir.resolve(), kernel)
        audit_bore_rc6_equivalence(lock, args.output_dir.resolve(), kernel)
        port_zram_ir_if_needed(lock, args.output_dir.resolve(), kernel, args.kernel_series)
        # The downstream finalizer reads the lock from disk. Persist audit
        # metadata even when no compatibility port needed to rewrite the lock.
        lock_path = args.output_dir.resolve() / "patch-lock.json"
        pending_lock = lock_path.with_suffix(".json.tmp")
        pending_lock.write_text(json.dumps(lock, indent=2, sort_keys=True) + "\n",
                                encoding="utf-8")
        pending_lock.replace(lock_path)
    except base.ResolverError as exc:
        raise SystemExit(f"patch source resolution failed: {exc}") from exc

    lines = [
        f"Kernel: {args.kernel_version} ({args.kernel_series})",
        f"Resolved components: {len(lock['components'])}",
    ]
    for name, record in lock["components"].items():
        location = record.get("port_path") or record.get("path") or record.get("url")
        version = record.get("project_version") or "unversioned"
        lines.append(
            f"{name}: {version}; {record['selection']}; {location}; "
            f"sha256={record['sha256']}"
        )
    summary = "\n".join(lines) + "\n"
    print(summary, end="")
    if args.summary:
        args.summary.parent.mkdir(parents=True, exist_ok=True)
        args.summary.write_text(summary, encoding="utf-8")


# Preserve the original resolver module API for validation helpers and callers.
# Wrapper-owned names win, while base helpers remain available at top level.
for name in dir(base):
    if not name.startswith("__"):
        globals().setdefault(name, getattr(base, name))


if __name__ == "__main__":
    main()
