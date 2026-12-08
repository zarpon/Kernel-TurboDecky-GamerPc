#!/usr/bin/env python3
"""Resolve the newest downloadable Linux release from kernel.org."""

from __future__ import annotations

import argparse
import json
import re
import urllib.request
from pathlib import Path

RELEASES_URL = "https://www.kernel.org/releases.json"
RC_RE = re.compile(r"^([0-9]+)\.([0-9]+)-rc([1-9][0-9]*)$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+(?:\.[0-9]+)?$")
DEBIAN_KERNEL_RELEASE_RE = re.compile(r"^[0-9][A-Za-z0-9.+~_-]*$")


def append_key_value(path: Path | None, values: dict[str, str]) -> None:
    if path is None:
        return
    with path.open("a", encoding="utf-8") as handle:
        for key, value in values.items():
            handle.write(f"{key}={value}\n")


def version_key(version: str) -> tuple[int, int, int, int]:
    """A final beats an RC of the same series, not an RC of a newer series."""
    rc = RC_RE.fullmatch(version)
    if rc:
        return int(rc[1]), int(rc[2]), 1, int(rc[3])
    final = re.fullmatch(r"([0-9]+)\.([0-9]+)(?:\.([0-9]+))?", version)
    if not final:
        raise ValueError(version)
    # Stable X.Y.Z has higher precedence than X.Y in the same base series.
    patch = int(final.group(3) or 0)
    return int(final.group(1)), int(final.group(2)), 2, patch


def select_latest_release(payload: dict, channel: str = "latest") -> dict:
    candidates = []
    for release in payload.get("releases", []):
        version = str(release.get("version", "")).strip()
        if release.get("iseol", False) or not release.get("source"):
            continue
        moniker = release.get("moniker")
        stable = moniker == "stable" and VERSION_RE.fullmatch(version)
        mainline = moniker == "mainline" and (RC_RE.fullmatch(version) or VERSION_RE.fullmatch(version))
        if stable or (channel == "latest" and mainline):
            candidates.append({**release, "version": version})
    if not candidates:
        kind = "stable final release" if channel == "stable" else "upstream release (stable or RC)"
        raise SystemExit(f"kernel.org returned no downloadable non-EOL {kind}")

    return max(candidates, key=lambda release: (version_key(release["version"]), release["moniker"] == "stable"))



def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--github-env", type=Path)
    parser.add_argument("--github-output", type=Path)
    parser.add_argument("--log-dir", type=Path, default=Path("logs"))
    parser.add_argument("--channel", choices=("latest", "stable"), default="latest")
    args = parser.parse_args()

    request = urllib.request.Request(
        RELEASES_URL,
        headers={"User-Agent": "TurboDecky-GamerPc-upstream-resolver/4.0"},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        raw = response.read()

    payload = json.loads(raw)
    release = select_latest_release(payload, args.channel)
    version = str(release["version"]).strip()
    series = ".".join(version.split("-")[0].split(".")[:2])
    kernel_release = f"{version}.turbodecky"
    publish_name = f"linux.{kernel_release}"
    if not DEBIAN_KERNEL_RELEASE_RE.fullmatch(kernel_release):
        raise SystemExit(f"invalid Debian-compatible kernel release: {kernel_release!r}")

    is_rc = RC_RE.fullmatch(version) is not None
    # Debian treats ~ as older than the corresponding final release.
    deb_upstream = version.replace("-rc", "~rc") if is_rc else version
    values = {
        "KERNEL_CHANNEL": args.channel,
        "KERNEL_IS_PRERELEASE": "true" if is_rc else "false",
        "KERNEL_VERSION": version,
        "KERNEL_SERIES": series,
        "KERNEL_TAG": f"v{version}",
        "KERNEL_RELEASE_NAME": kernel_release,
        "KERNEL_PUBLISH_NAME": publish_name,
        "KERNEL_ARTIFACT_NAME": f"{publish_name}-debs",
        "KERNEL_DEB_VERSION": f"{deb_upstream}-1turbodecky1",
        "KERNEL_SOURCE_URL": str(release.get("source") or ""),
        "KERNEL_GITWEB_URL": str(release.get("gitweb") or ""),
        "KERNEL_RELEASE_DATE": str(release.get("released", {}).get("isodate") or ""),
        "KERNEL_UPSTREAM_COMMIT": str(release.get("_github_commit") or ""),
        "KERNEL_UPSTREAM_TAG_SHA": str(release.get("_github_ref_sha") or ""),
    }

    args.log_dir.mkdir(parents=True, exist_ok=True)
    (args.log_dir / "kernel.org-releases.json").write_bytes(raw)
    (args.log_dir / "torvalds-linux-tag-reconciliation.json").write_text(
        json.dumps({"policy": "stable-only" if args.channel == "stable" else "latest", "refs": [], "selected": release["version"],
                    "tag_ref": None, "tag_sha": None, "commit_sha": None}, indent=2) + "\n",
        encoding="utf-8",
    )
    (args.log_dir / "latest-upstream-kernel.txt").write_text(
        "\n".join(f"{key}={value}" for key, value in values.items()) + "\n",
        encoding="utf-8",
    )

    append_key_value(args.github_env, values)
    append_key_value(
        args.github_output,
        {
            "version": version,
            "series": series,
            "tag": values["KERNEL_TAG"],
            "kernel_release": kernel_release,
            "release_name": publish_name,
            "publish_name": publish_name,
            "artifact_name": values["KERNEL_ARTIFACT_NAME"],
        },
    )

    print(f"Latest upstream Linux ({args.channel}): {version}")
    print(f"Kernel identity: {kernel_release}")
    print(f"Publish identity: {publish_name}")
    print(f"Source: {values['KERNEL_SOURCE_URL']}")


if __name__ == "__main__":
    main()
