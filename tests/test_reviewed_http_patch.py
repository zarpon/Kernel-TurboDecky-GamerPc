"""Prefer native firmware patches and permit fallback on explicitly reviewed kernel targets only."""
import hashlib
import tempfile
import unittest

from test_dynamic_patch_resolver import Path, mock, patch, resolver_module


class ReviewedHttpPatchTests(unittest.TestCase):
    def setUp(self):
        self.base = resolver_module.base
        self.native = "https://example.invalid/7.4/firmware.patch"
        self.previous = "https://example.invalid/7.3/firmware.patch"
        self.firmware = patch("Firmware").encode()
        self.manifest = {"components": {"firmware_name": {
            "kind": "http_patch", "output": "17-firmware-name.patch",
            "urls": ["https://example.invalid/{series}/firmware.patch"],
            "reviewed_http_fallbacks": {"7.4-rc6": {
                "url": self.previous, "source_series": "7.3",
                "sha256": hashlib.sha256(self.firmware).hexdigest(),
            }},
        }}}
        records = self.manifest["components"]["firmware_name"]["reviewed_http_fallbacks"]
        records["7.4-rc7"] = dict(records["7.4-rc6"])
        records["7.4"] = dict(records["7.4-rc6"])

    def resolve(self, side_effect, version="7.4-rc6"):
        with tempfile.TemporaryDirectory() as d:
            with mock.patch.object(self.base, "fetch_url", side_effect=side_effect) as fetch:
                try:
                    return resolver_module.resolve(
                        self.manifest, Path(d) / "resolved",
                        resolver_module.KernelVersion.parse(version), "7.4",
                    )["components"]["firmware_name"]
                finally:
                    self.urls = [args.args[0] for args in fetch.call_args_list]

    def test_native_is_preferred(self):
        record = self.resolve([self.firmware])
        self.assertEqual(self.urls, [self.native])
        self.assertEqual(record["selection"], "first-valid")

    def test_missing_native_uses_pinned_patch_for_exact_reviewed_targets_only(self):
        record = self.resolve([self.base.PatchNotFound("404"), self.firmware])
        self.assertEqual(self.urls, [self.native, self.previous])
        self.assertEqual(record["selection"], "reviewed-http-fallback")
        self.assertEqual(record["kernel_target"], "7.4-rc6")
        self.assertEqual(record["source_series"], "7.3")
        rc7 = self.resolve([self.base.PatchNotFound("404"), self.firmware], "7.4-rc7")
        self.assertEqual(rc7["kernel_target"], "7.4-rc7")
        self.assertEqual(rc7["selection"], "reviewed-http-fallback")
        final_74 = self.resolve([self.base.PatchNotFound("404"), self.firmware], "7.4")
        self.assertEqual(self.urls, [self.native, self.previous])
        self.assertEqual(final_74["kernel_target"], "7.4")
        self.assertEqual(final_74["selection"], "reviewed-http-fallback")
        for target in ("7.4-rc8", "7.4.1"):
            with self.subTest(target=target), self.assertRaises(self.base.ResolverError):
                self.resolve([self.base.PatchNotFound("404")], target)
        self.assertEqual(self.urls, [self.native])

    def test_transport_errors_and_bad_native_do_not_trigger_fallback(self):
        for value in (self.base.ResolverError("timeout"), b"not a patch"):
            with self.subTest(value=value), self.assertRaises(self.base.ResolverError):
                self.resolve([value])
            self.assertEqual(self.urls, [self.native])

    def test_fallback_digest_change_fails(self):
        with self.assertRaisesRegex(self.base.ResolverError, "fallback digest changed"):
            self.resolve([self.base.PatchNotFound("404"), patch("Changed").encode()])
