#!/usr/bin/env python3
"""Test the installer entry point with local GitHub response fixtures only."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/install-latest-release.sh"
REPO = "zarpon/Kernel-TurboDecky-GamerPc"


def release(version, build=1, **flags):
    tag = f"{version}.turbodecky-abcd123-run{build}-attempt1"
    name = f"turbodecky-linux-{version}.turbodecky.zip"
    return {
        "tag_name": tag, "draft": False, "published_at": "2026-12-08T12:00:00Z",
        "prerelease": "-rc" in version,
        "assets": [{"name": name, "state": "uploaded", "size": 1,
                    "browser_download_url": f"https://github.com/{REPO}/releases/download/{tag}/{name}"}],
        **flags,
    }


class InstallerTests(unittest.TestCase):
    def resolve(self, *pages):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for n, page in enumerate(pages, 1):
                (root / f"page-{n}.json").write_text(json.dumps(page))
            curl = root / "curl"
            curl.write_text("""#!/bin/sh
set -eu
while [ "$#" -gt 0 ]; do
    case "$1" in
      *'?per_page=100&page='*) page=${1##*=};;
      -o) shift; out=$1;;
    esac
    shift
done
cp "$FIXTURES/page-$page.json" "$out"
""")
            curl.chmod(0o755)
            env = {**os.environ, "FIXTURES": d, "PATH": f"{d}:{os.environ['PATH']}"}
            for name in ("TURBODECKY_RELEASE_API", "KERNELNOTE_RELEASE_API",
                         "TURBODECKY_REPOSITORY", "KERNELNOTE_REPOSITORY",
                         "GH_TOKEN", "GITHUB_TOKEN"):
                env.pop(name, None)
            return subprocess.run(["sh", str(SCRIPT), "--print-release"],
                                  env=env, capture_output=True, text=True)

    def assert_selects(self, expected, *pages):
        result = self.resolve(*pages)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), expected["tag_name"])

    def test_latest_includes_rc_even_if_older_stable_was_rebuilt_more_recently(self):
        rc = release("7.4-rc6", 20)
        self.assert_selects(rc, [release("7.3.8", 100), rc])

    def test_page_two_and_numeric_rc_comparison(self):
        rc = release("7.4-rc10")
        self.assert_selects(rc, [release("7.4-rc9")] * 100, [rc])

    def test_final_beats_rc_in_same_series_and_drafts_are_ignored(self):
        final = release("7.4")
        self.assert_selects(final, [release("7.5-rc1", draft=True), release("7.4-rc10"), final])

    def test_incomplete_wrong_origin_and_other_assets_are_ignored(self):
        good = release("7.3.8")
        bad = release("7.5")
        bad["assets"][0]["browser_download_url"] = "https://example.invalid/fake.zip"
        incomplete = release("7.6")
        incomplete["assets"][0]["state"] = "new"
        self.assert_selects(good, [release("8.0", assets=[]), bad, incomplete, good])

    def test_equal_version_uses_most_recent_build_attempt(self):
        good = release("7.4-rc6", 12)
        self.assert_selects(good, [release("7.4-rc6", 11), good])

    def test_listing_failure_does_not_fall_back_to_stable(self):
        result = self.resolve([release("7.3.8")] * 100)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout.strip())

    def resolve_limited(self, latest, feed, *, status="403", assets_html=None,
                        latest_url=None, partial_page=None, override=None,
                        repo=REPO, install=False):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            official = f"https://github.com/{REPO}/releases"
            conf = {"latest_url": latest_url or f"{official}/tag/{latest['tag_name']}",
                    "status": status, "partial": partial_page}
            (root / "config.json").write_text(json.dumps(conf))
            xml = '<feed xmlns="http://www.w3.org/2005/Atom">'
            for item in feed:
                xml += (f'<entry><link rel="alternate" '
                        f'href="{official}/tag/{item["tag_name"]}"/></entry>')
            xml += "</feed>"
            (root / "feed.xml").write_text(xml)
            name = latest['assets'][0]['name']
            link = f"/{REPO}/releases/download/{latest['tag_name']}/{name}"
            default_asset = f'<li><a href="{link}">ZIP</a><clipboard-copy value="sha256:{"f"*64}"></clipboard-copy></li>'
            (root / "assets.html").write_text(default_asset if assets_html is None else assets_html)
            (root / "zip").write_bytes(b"intentionally mismatched bundle")
            cmd = root / "curl"
            cmd.write_text("""#!/usr/bin/env python3
import json, os, pathlib, sys
root = pathlib.Path(os.environ['FIXTURES'])
c = json.loads((root/'config.json').read_text())
a = sys.argv[1:]
out = pathlib.Path(a[a.index('-o')+1])
url = next(x for x in a if x.startswith('https://'))
(root/'calls').open('a').write(url+'\\n')
if 'api.github.com/' in url or 'mock.invalid' in url:
    if url.endswith('page=1') and c['partial'] is not None:
        out.write_text(json.dumps(c['partial']))
        print('200', end='')
        sys.exit(0)
    print(c['status'], end='')
    sys.exit(22 if c['status'] != '000' else 7)
assert not any(x.startswith('Authorization:') for x in a), a
if url.endswith('/latest'):
    print(c['latest_url'], end='')
elif url.endswith('/releases.atom'):
    out.write_bytes((root/'feed.xml').read_bytes())
elif '/releases/expanded_assets/' in url:
    out.write_bytes((root/'assets.html').read_bytes())
elif url.endswith('.zip'):
    out.write_bytes((root/'zip').read_bytes())
else:
    sys.exit(99)
""")
            cmd.chmod(0o755)
            for n, body in {
                "id": "echo 1000",
                "dpkg": "echo amd64",
                "sudo": 'echo unexpected-privilege >>"$FIXTURES/calls"; exit 99',
                "apt-get": 'echo unexpected-install >>"$FIXTURES/calls"; exit 99',
                "unzip": 'echo unexpected-extract >>"$FIXTURES/calls"; exit 99',
            }.items():
                (root / n).write_text(f"#!/bin/sh\n{body}\n")
                (root / n).chmod(0o755)
            env = {**os.environ, "FIXTURES": d, "PATH": f"{d}:{os.environ['PATH']}",
                   "TURBODECKY_REPOSITORY": repo, "GH_TOKEN": "test-not-a-real-token"}
            for n in ("GITHUB_TOKEN", "TURBODECKY_RELEASE_API", "KERNELNOTE_RELEASE_API",
                      "KERNELNOTE_REPOSITORY"):
                env.pop(n, None)
            if override is not None:
                env["TURBODECKY_RELEASE_API"] = override
            args = ["sh"] if install else ["sh", "-s", "--", "--print-release"]
            result = subprocess.run(args, input=SCRIPT.read_text(), env=env,
                                    capture_output=True, text=True)
            return result, (root / "calls").read_text().splitlines()

    def test_public_lookup_on_403_or_429_selects_current_rc(self):
        latest = release("7.4-rc7", 822)
        for status in ("403", "429"):
            with self.subTest(status=status):
                r, calls = self.resolve_limited(latest, [release("7.3.9", 900), latest],
                                                status=status)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(r.stdout.strip(), latest["tag_name"])
                self.assertEqual(len(calls), 4)
                self.assertNotIn(".zip", "\n".join(calls))

    def test_public_lookup_refuses_older_latest_even_if_listed_first(self):
        old = release("7.4-rc9")
        for newer in (release("7.4-rc10"), release("7.4"), release("7.4-rc9", 2)):
            with self.subTest(newer=newer["tag_name"]):
                r, calls = self.resolve_limited(old, [old, newer])
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(r.stdout.strip())
                self.assertFalse(any("/expanded_assets/" in x for x in calls))

    def test_partial_api_page_is_a_veto(self):
        old = release("7.4-rc7", 822)
        r, calls = self.resolve_limited(old, [old], partial_page=[release("7.5-rc1", 823)] * 100)
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(r.stdout.strip())
        self.assertEqual(len(calls), 4)

    def test_public_lookup_fails_closed_on_foreign_missing_or_stale_pointer(self):
        latest = release("7.4-rc7")
        for pointer, feed in (("https://example.invalid/releases/tag/" + latest["tag_name"], [latest]),
                              (None, [release("7.4-rc6")])):
            with self.subTest(pointer=pointer):
                r, calls = self.resolve_limited(latest, feed, latest_url=pointer)
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(r.stdout.strip())
                self.assertFalse(any("/expanded_assets/" in x for x in calls))

    def test_public_lookup_not_used_for_custom_source_or_other_api_error(self):
        latest = release("7.4-rc7")
        for opts in ({"repo": "other/project"}, {"override": "https://mock.invalid/releases"},
                     {"status": "404"}, {"status": "000"}):
            with self.subTest(opts=opts):
                r, calls = self.resolve_limited(latest, [latest], **opts)
                self.assertNotEqual(r.returncode, 0)
                self.assertEqual(len(calls), 1)

    def test_public_lookup_requires_exact_unique_zip_checksum(self):
        latest = release("7.4-rc7")
        name = latest['assets'][0]['name']
        path = f"/{REPO}/releases/download/{latest['tag_name']}/{name}"
        anchor = f'<a href="{path}">ZIP</a>'
        value = f'<clipboard-copy value="sha256:{"f"*64}"></clipboard-copy>'
        row = f"<li>{anchor}{value}</li>"
        cases = (f"<li>{anchor}</li><li>{value}</li>", row*2,
                 f"<li>{anchor}{value}{value}</li>",
                 row.replace("7.4-rc7.turbodecky.zip", "7.4-rc6.turbodecky.zip"))
        for page in cases:
            with self.subTest(page=page):
                r, calls = self.resolve_limited(latest, [latest], assets_html=page)
                self.assertNotEqual(r.returncode, 0)
                self.assertFalse(r.stdout.strip())
                self.assertFalse(any(x.endswith(".zip") for x in calls))

    def test_public_lookup_refuses_zip_corruption_before_package_actions(self):
        latest = release("7.4-rc7")
        r, calls = self.resolve_limited(latest, [latest], install=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("não corresponde ao checksum", r.stderr)
        self.assertFalse(any(x.startswith("unexpected-") for x in calls))
        self.assertEqual(sum(x.endswith(".zip") for x in calls), 1)


class InstallerPayloadTests(unittest.TestCase):
    """Real ZIP and Debian payloads; privileged operations use a fake host."""
    def run_case(self, installed_module, repair=True, include_module=True,
                 baseline=True, extra_image=False, duplicate_image=False, include_image=True):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            kver = "7.3.8.turbodecky"
            image = f"boot/vmlinuz-{kver}"
            module = f"lib/modules/{kver}/kernel/drivers/md/dm-crypt.ko.zst"
            selected = {image: b"same vmlinuz", module: b"new signing certificate"}
            debs = []
            image_name = f"linux-image-{kver}"
            packages = [("gaming-swap", "gaming-swap", {"usr/lib/example": b"tuning"})]
            if include_image:
                packages.append((image_name, image_name, selected))
            if baseline:
                packages.append(("generic-pc-baseline", "linux-image-7.2.5.turbodecky",
                                 {"boot/vmlinuz-7.2.5.turbodecky": b"configuration seed"}))
            if extra_image:
                packages.append(("unexpected", "linux-image-7.3.9.turbodecky", {}))
            if duplicate_image:
                packages.append(("duplicate", image_name, selected))
            for filename, name, payload in packages:
                tree = root / filename
                control = tree / "DEBIAN/control"
                control.parent.mkdir(parents=True)
                control.write_text(f"Package: {name}\nVersion: 7.3.8-1turbodecky1\n"
                                   "Architecture: amd64\nMaintainer: Test <test@example.invalid>\n"
                                   "Description: scenario fixture\n")
                for path, data in payload.items():
                    if not include_module and path == module:
                        continue
                    target = tree / path
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(data)
                out = root / f"{filename}.deb"
                subprocess.run(["dpkg-deb", "--build", str(tree), str(out)],
                               check=True, capture_output=True)
                debs.append(out)
            with zipfile.ZipFile(root / "selected.zip", "w") as archive:
                checksums = ""
                for deb in debs:
                    archive.write(deb, deb.name)
                    checksums += hashlib.sha256(deb.read_bytes()).hexdigest() + "  " + deb.name + "\n"
                archive.writestr("SHA256SUMS", checksums)
            (root / "releases.json").write_text(json.dumps([release("7.3.8")]))
            (root / "selected.json").write_text(json.dumps(
                {path: data.decode() for path, data in selected.items()}))
            (root / "installed.json").write_text(json.dumps(
                {image: selected[image].decode(), module: installed_module,
                 "boot/vmlinuz-7.3.7.turbodecky": "working fallback"}))
            mocks = {
                "curl": """#!/bin/sh
while [ "$#" -gt 0 ]; do
    case "$1" in
      *github.com/repos/*) file=releases.json;;
      *.zip) file=selected.zip;;
      -o) shift; out=$1;;
    esac
    shift
done
cp "$FIXTURES/$file" "$out"
""",
                "id": "#!/bin/sh\necho 1000\n",
                "dpkg": "#!/bin/sh\necho amd64\n",
                "dpkg-query": """#!/bin/sh
[ "$3" = linux-image-7.3.8.turbodecky ] || exit 1
printf 'installed 7.3.8-1turbodecky1'
""",
                "sudo": r"""#!/usr/bin/env python3
import hashlib, json, os, pathlib, sys
root = pathlib.Path(os.environ["FIXTURES"])
argv = sys.argv[1:]
with (root / "privileged.jsonl").open("a") as f:
    f.write(json.dumps(argv) + "\n")
installed = root / "installed.json"
data = json.loads(installed.read_text())
if argv[0] == "apt-get" and "--reinstall" in argv and os.environ["REPAIR"] == "yes":
    data.update(json.loads((root / "selected.json").read_text()))
    installed.write_text(json.dumps(data))
if argv[0] == "sha256sum":
    for line in pathlib.Path(argv[-1]).read_text().splitlines():
        digest, name = line.split("  /", 1)
        if name not in data or hashlib.sha256(data[name].encode()).hexdigest() != digest:
            sys.exit(1)
""",
            }
            for name, code in mocks.items():
                command = root / name
                command.write_text(code)
                command.chmod(0o755)
            env = {**os.environ, "FIXTURES": d, "PATH": f"{d}:{os.environ['PATH']}",
                   "REPAIR": "yes" if repair else "no"}
            for name in ("TURBODECKY_RELEASE_API", "KERNELNOTE_RELEASE_API",
                         "TURBODECKY_REPOSITORY", "KERNELNOTE_REPOSITORY",
                         "GH_TOKEN", "GITHUB_TOKEN"):
                env.pop(name, None)
            result = subprocess.run(["sh"], input=SCRIPT.read_text(), env=env,
                                    capture_output=True, text=True)
            log = root / "privileged.jsonl"
            calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
            self.assertEqual(json.loads((root / "installed.json").read_text())[
                "boot/vmlinuz-7.3.7.turbodecky"], "working fallback")
            return result, calls

    def test_same_version_wrong_module_reinstalls_only_image(self):
        result, calls = self.run_case("old signing certificate")
        self.assertEqual(result.returncode, 0, result.stderr)
        apt = [call for call in calls if call[0] == "apt-get"]
        self.assertEqual(len(apt), 2)
        self.assertIn("--no-remove", apt[0])
        self.assertNotIn("--reinstall", apt[0])
        self.assertEqual(apt[1][1:-1], ["install", "--no-remove", "--reinstall", "-y"])
        self.assertEqual(Path(apt[1][-1]).name, "linux-image-7.3.8.turbodecky.deb")

    def test_config_seed_is_not_installed(self):
        result, calls = self.run_case("new signing certificate")
        self.assertEqual(result.returncode, 0, result.stderr)
        apt, = [call for call in calls if call[0] == "apt-get"]
        self.assertEqual([Path(path).name for path in apt[4:]],
                         ["gaming-swap.deb", "linux-image-7.3.8.turbodecky.deb"])

    def test_seed_alone_cannot_replace_expected_image(self):
        result, calls = self.run_case("new signing certificate", include_image=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("imagem esperada não encontrada", result.stderr)
        self.assertEqual(calls, [])

    def test_unexpected_image_fails_before_apt(self):
        result, calls = self.run_case("new signing certificate", extra_image=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("imagem inesperada", result.stderr)
        self.assertEqual(calls, [])

    def test_duplicate_selected_image_fails_before_apt(self):
        result, calls = self.run_case("new signing certificate", duplicate_image=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("mais de uma cópia", result.stderr)
        self.assertEqual(calls, [])

    def test_identical_image_is_not_reinstalled(self):
        result, calls = self.run_case("new signing certificate", baseline=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(any("--reinstall" in call for call in calls))

    def test_postinstall_mismatch_is_fatal(self):
        result, calls = self.run_case("old signing certificate", repair=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("não corresponde", result.stderr)
        self.assertFalse(any(call[0] in ("update-grub", "/usr/lib/gaming-swap/configure")
                             for call in calls))

    def test_missing_expected_module_fails_before_apt(self):
        result, calls = self.run_case("old signing certificate", include_module=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("dm-crypt ausente", result.stderr)
        self.assertEqual(calls, [])


if __name__ == "__main__":
    unittest.main()
