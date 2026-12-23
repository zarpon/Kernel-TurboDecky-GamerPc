#!/usr/bin/env python3
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
FINALIZER_PATH = ROOT / "scripts/finalize-bore-stable-port.py"
WORKFLOW = ROOT / ".github/workflows/validate-kernel.yml"


def load_module(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


finalizer = load_module("finalize_bore_stable_port", FINALIZER_PATH)


class BoreStableFinalizerTests(unittest.TestCase):
    def make_lock(
        self, directory: Path, *, kernel_version: str = "7.1.5",
        source_target: str = "7.1.5", project_version: str = "6.8.0",
        runtime_version: str | None = None,
    ) -> tuple[Path, dict[str, object], dict[str, object]]:
        resolved = directory / ".resolved-patches"
        patch = resolved / "files/01-bore.patch"
        sched_ext_patch = resolved / "files/01-bore-sched-ext-coexistence-fix.patch"
        patch.parent.mkdir(parents=True)
        data = (
            "From 1 Mon Sep 17 00:00:00 2001\n"
            f"Subject: [PATCH] linux{source_target}-bore-{project_version}\n\n"
            "diff --git a/kernel/sched/bore.c b/kernel/sched/bore.c\n"
            f'+#define SCHED_BORE_VERSION  "{runtime_version or project_version}"\n'
            "+sched_bore\n"
        ).encode()
        patch.write_bytes(data)
        sched_ext_data = (
            "From 2 Mon Sep 17 00:00:00 2001\n"
            "Subject: [PATCH] sched-ext-coexistence-fix\n\n"
            "diff --git a/kernel/sched/fair.c b/kernel/sched/fair.c\n"
            "+void reweight_task(struct task_struct *p, int prio)\n"
            "+{\n"
            "+\tstruct sched_entity *se = &p->se;\n"
            "+\tstruct cfs_rq *cfs_rq = cfs_rq_of(se);\n"
            "+\tstruct load_weight *load = &se->load;\n"
            "+\tunsigned long weight = scale_load(sched_prio_to_weight[prio]);\n"
            "+\n"
            "+\treweight_entity(cfs_rq, se, weight);\n"
            "+\tload->inv_weight = sched_prio_to_wmult[prio];\n"
            "+}\n"
        ).encode()
        sched_ext_patch.write_bytes(sched_ext_data)
        record: dict[str, object] = {
            "kind": "git_patch",
            "selection": "exact",
            "kernel_target": source_target,
            "project_version": project_version,
            "output": "files/01-bore.patch",
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
        }
        sched_ext_record: dict[str, object] = {
            "kind": "git_patch",
            "selection": "exact",
            "output": "files/01-bore-sched-ext-coexistence-fix.patch",
            "sha256": hashlib.sha256(sched_ext_data).hexdigest(),
            "size": len(sched_ext_data),
        }
        lock = {
            "schema": 1,
            "kernel": {"version": kernel_version, "series": ".".join(kernel_version.split(".")[:2])},
            "components": {
                "bore": record,
                "bore_sched_ext_coexistence": sched_ext_record,
            },
        }
        lock_path = resolved / "patch-lock.json"
        lock_path.write_text(json.dumps(lock), encoding="utf-8")
        return lock_path, record, sched_ext_record

    def make_core(self, root: Path) -> Path:
        core = root / "build-core.sh"
        core.write_text(
            'BORE_PATCH="$PATCHDIR/01-bore-current-port.patch"\n'
            'BORE_PORT_VERSION="__DYNAMIC_PATCH_LOCK_REQUIRED__"\n'
            'BORE_PORT_UPSTREAM_SHA256="__DYNAMIC_PATCH_LOCK_REQUIRED__"\n'
            'BORE_SCHED_EXT_PORT_UPSTREAM_SHA256="__DYNAMIC_PATCH_LOCK_REQUIRED__"\n'
            'BORE_SCHED_EXT_PATCH="$PATCHDIR/01-bore-sched-ext-current-port.patch"\n'
            'grep -Fq "SCHED_BORE_VERSION  \\\"$BORE_PORT_VERSION\\\"" "$BORE_UPSTREAM_PATCH"\n'
            'grep -Fq "Subject: [PATCH] linux${KERNEL_VERSION}-bore-${BORE_PORT_VERSION}" "$BORE_PATCH"\n'
            'grep -Fq "Subject: [PATCH] sched: adapt locked sched-ext coexistence fix to Linux $KERNEL_VERSION" "$BORE_SCHED_EXT_PATCH"\n'
            'echo "==> Applying upstream BORE $BORE_PORT_VERSION for Linux $KERNEL_VERSION"\n'
            'echo "==> BORE $BORE_PORT_VERSION Linux port applied successfully"\n',
            encoding="utf-8",
        )
        return core

    def test_exact_locked_patch_is_validated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path, expected, _sched_ext = self.make_lock(Path(directory))
            record, patch = finalizer.load_locked_bore(lock_path, "7.1.5")
            self.assertEqual(record, expected)
            self.assertEqual(patch.name, "01-bore.patch")

    def test_revision_stays_in_lock_and_subject_when_banner_retains_base(self) -> None:
        for banner, accepted in (("7.1.0", True), ("7.1.0r2", True), ("7.1.0r3", False), ("7.0.9", False)):
            with self.subTest(banner=banner), tempfile.TemporaryDirectory() as directory:
                lock, expected, _coexistence = self.make_lock(
                    Path(directory), kernel_version="7.4", source_target="7.4-rc7",
                    project_version="7.1.0r2", runtime_version=banner,
                )
                if not accepted:
                    with self.assertRaisesRegex(finalizer.FinalizeError, "runtime header version"):
                        finalizer.load_locked_bore(lock, "7.4")
                    continue
                record, source = finalizer.load_locked_bore(lock, "7.4")
                self.assertEqual(record, expected)
                self.assertEqual(record["project_version"], "7.1.0r2")
                port = finalizer.materialize_bore_patchlevel_port(lock, record, source, "7.4")
                patched = (lock.parent / port["output"]).read_text()
                self.assertEqual(
                    patched,
                    source.read_text().replace("Subject: [PATCH] linux7.4-rc7-bore-7.1.0r2",
                                               "Subject: [PATCH] linux7.4-bore-7.1.0r2"),
                )

    def test_exact_sched_ext_patch_is_validated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path, _bore, expected = self.make_lock(Path(directory))
            record, patch = finalizer.load_locked_sched_ext(lock_path, "7.1.5")
            self.assertEqual(record, expected)
            self.assertEqual(patch.name, "01-bore-sched-ext-coexistence-fix.patch")
            port = finalizer.materialize_sched_ext_port(
                lock_path, record, patch, "7.1.5"
            )
            self.assertEqual(port["source_sha256"], expected["sha256"])
            self.assertEqual(port["kernel_target"], "7.1.5")
            generated = lock_path.parent / port["output"]
            self.assertTrue(generated.is_file())
            self.assertIn(
                "Subject: [PATCH] sched: adapt locked sched-ext coexistence fix to Linux 7.1.5",
                generated.read_text(encoding="utf-8"),
            )
            updated = json.loads(lock_path.read_text(encoding="utf-8"))
            self.assertEqual(
                updated["components"]["bore_sched_ext_coexistence"]["compatibility_port"],
                port,
            )

    def test_fallback_source_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path, _record, _sched_ext = self.make_lock(Path(directory))
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            lock["components"]["bore"]["selection"] = "fallback"
            lock_path.write_text(json.dumps(lock), encoding="utf-8")
            with self.assertRaisesRegex(finalizer.FinalizeError, "no exact BORE source"):
                finalizer.load_locked_bore(lock_path, "7.1.5")

    def test_finalizer_prepares_future_stable_targets_without_altering_bore_hunks(self) -> None:
        for target in ("7.3.7", "7.3.10", "7.3.99"):
            with self.subTest(kernel=target), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                lock_path, record, _sched_ext = self.make_lock(
                    root, kernel_version=target, source_target="7.3-rc2", project_version="7.0.1",
                )
                source = lock_path.parent / str(record["output"])
                original = source.read_bytes()
                core = self.make_core(root)
                with (
                    mock.patch.object(finalizer._base, "ROOT", root),
                    mock.patch.object(finalizer._base, "LOCK_PATH", lock_path),
                    mock.patch.dict(os.environ, {"KERNEL_VERSION": target}),
                    mock.patch.object(sys, "argv", [str(FINALIZER_PATH), str(core)]),
                ):
                    finalizer._base.main()
                updated = json.loads(lock_path.read_text())
                port = updated["components"]["bore"]["compatibility_port"]
                prepared = (lock_path.parent / port["output"]).read_bytes()
                self.assertEqual(source.read_bytes(), original)
                self.assertEqual(port["source_sha256"], record["sha256"])
                self.assertEqual(port["sha256"], hashlib.sha256(prepared).hexdigest())
                self.assertEqual(port["size"], len(prepared))
                self.assertEqual(port["kernel_target"], target)
                self.assertEqual(port["source_kernel_target"], "7.3-rc2")
                self.assertEqual(
                    prepared.replace(
                        f"Subject: [PATCH] linux{target}-bore-7.0.1".encode(),
                        b"Subject: [PATCH] linux7.3-rc2-bore-7.0.1", 1,
                    ),
                    original,
                )
                self.assertIn(f'BORE_PATCH="$RESOLVED_PATCH_ROOT/{port["output"]}"', core.read_text())
                self.assertIn(f'BORE_PORT_UPSTREAM_SHA256="{record["sha256"]}"', core.read_text())
                sched_ext = updated["components"]["bore_sched_ext_coexistence"]["compatibility_port"]
                self.assertEqual(sched_ext["adapter"], "linux7.3-sched-ext-reweight-task-fair")
                self.assertIn(
                    "reweight_task_fair(task_rq(p), p, &lw);",
                    (lock_path.parent / sched_ext["output"]).read_text(),
                )

    def test_linux72_source_cannot_bypass_the_linux73_series_check(self) -> None:
        for selection in ("fallback", "exact"):
            with self.subTest(selection=selection), tempfile.TemporaryDirectory() as directory:
                lock_path, record, _sched_ext = self.make_lock(
                    Path(directory), kernel_version="7.3.7", source_target="7.2-rc1", project_version="7.0.1r2",
                )
                lock = json.loads(lock_path.read_text())
                lock["components"]["bore"]["selection"] = selection
                lock_path.write_text(json.dumps(lock))
                original_lock = lock_path.read_bytes()
                source = lock_path.parent / str(record["output"])
                original_source = source.read_bytes()
                reason = "no exact BORE source" if selection == "fallback" else "target mismatch"
                with self.assertRaisesRegex(finalizer.FinalizeError, reason):
                    finalizer.load_locked_bore(lock_path, "7.3.7")
                self.assertEqual(lock_path.read_bytes(), original_lock)
                self.assertEqual(source.read_bytes(), original_source)

    def test_future_stable_target_still_authenticates_source_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path, record, _sched_ext = self.make_lock(
                Path(directory), kernel_version="7.3.7", source_target="7.3-rc2", project_version="7.0.1",
            )
            source = lock_path.parent / str(record["output"])
            source.write_bytes(source.read_bytes().replace(b"+sched_bore", b"+sched_fake"))
            with self.assertRaisesRegex(finalizer.FinalizeError, "SHA-256 no longer matches"):
                finalizer.load_locked_bore(lock_path, "7.3.7")

    def test_final_rewrite_uses_locked_upstream_patch(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock_path, record, sched_ext_record = self.make_lock(root)
            _loaded, upstream = finalizer.load_locked_sched_ext(lock_path, "7.1.5")
            sched_ext_port = finalizer.materialize_sched_ext_port(
                lock_path, sched_ext_record, upstream, "7.1.5"
            )
            core = self.make_core(root)
            finalizer.rewrite_core(core, record, sched_ext_record, sched_ext_port, "7.1.5")
            result = core.read_text(encoding="utf-8")
            self.assertIn('BORE_PATCH="$RESOLVED_PATCH_ROOT/files/01-bore.patch"', result)
            self.assertIn('BORE_PORT_VERSION="6.8.0"', result)
            self.assertIn(str(record["sha256"]), result)
            self.assertIn(str(sched_ext_record["sha256"]), result)
            self.assertIn('files/01-bore-sched-ext-coexistence-fix-linux7.1.5-port.patch', result)
            self.assertNotIn("6.8.0-rc1", result)
            self.assertNotIn("7.1.4-sched-ext", result)

    def test_final_linux_74_reuses_reviewed_sched_ext_semantics(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            lock, _, record = self.make_lock(root, kernel_version="7.4",
                                            source_target="7.4-rc7", project_version="7.0.4")
            source = lock.parent / str(record["output"])
            port = finalizer.materialize_sched_ext_port(lock, record, source, "7.4")
            self.assertEqual(port["adapter"], "linux7.4-sched-ext-reweight-task-fair")
            self.assertEqual(port["source_sha256"], record["sha256"])
            self.assertIn("reweight_task_fair(task_rq(p), p, &lw)", (lock.parent / port["output"]).read_text())

    def test_linux74_native_weight_port_is_bound_to_both_inputs(self) -> None:
        for version, suffix in (("7.0.5", "705"), ("7.0.6", "706"), ("7.1.0", "710"), ("7.1.0r2", "710R2")):
            with self.subTest(version=version):
                self.check_linux74_native_weight_port(version, suffix)

    def check_linux74_native_weight_port(self, version: str, suffix: str) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock, bore, coex = self.make_lock(Path(directory), kernel_version="7.4",
                                              source_target="7.4-rc7", project_version=version)
            records = json.loads(lock.read_text())
            records["components"]["bore"]["selected_path"] = getattr(finalizer, f"_BORE{suffix}_PATH")
            lock.write_text(json.dumps(records))
            cofile = lock.parent / str(coex["output"])
            # A valid, internally consistent lock for unreviewed bytes is not enough.
            with self.assertRaisesRegex(finalizer.FinalizeError, "input changed"):
                finalizer.materialize_sched_ext_port(lock, coex, cofile, "7.4")
            with mock.patch.object(finalizer, f"_BORE{suffix}_MAIN", bore["sha256"]):
                with self.assertRaisesRegex(finalizer.FinalizeError, "input changed"):
                    finalizer.materialize_sched_ext_port(lock, coex, cofile, "7.4")
                with mock.patch.object(finalizer, "_BORE705_COEX", coex["sha256"]):
                    with mock.patch.object(finalizer, f"_BORE{suffix}_PORT", "0" * 64):
                        with self.assertRaisesRegex(finalizer.FinalizeError, "adapter changed"):
                            finalizer.materialize_sched_ext_port(lock, coex, cofile, "7.4")
                    port = finalizer.materialize_sched_ext_port(lock, coex, cofile, "7.4")
            self.assertEqual(port["adapter"], f"linux7.4-bore{version}-native-weight-reweight-task-fair")
            self.assertEqual(port["bore_sha256"], bore["sha256"])
            self.assertEqual(port["source_sha256"], coex["sha256"])
            out = (lock.parent / port["output"]).read_bytes()
            self.assertEqual(hashlib.sha256(out).hexdigest(), getattr(finalizer, f"_BORE{suffix}_PORT"))
            helper = b"bore_load_weight" if version.startswith("7.1.0") else b"load_weight_of_prio_bore"
            self.assertIn(helper + b"(clamp_t(int, prio, 0, last), &lw)", out)
            self.assertIn(b"reweight_task_fair(task_rq(p), p, &lw)", out)
            self.assertNotIn(b"sched_prio_to_weight[prio]", out)
            if version == "7.1.0r2":
                self.assertNotIn(b"diff --git a/kernel/sched/bore.c", out)
            self.assertEqual(json.loads(lock.read_text())["components"]
                             ["bore_sched_ext_coexistence"]["compatibility_port"], port)

    @unittest.skipUnless(shutil.which("cc"), "C compiler required for the fair adapter contract")
    def test_native_shim_dispatches_arch_specific_priority_and_weight_pair(self) -> None:
        # Compile the actual checked-in shim with a narrow scheduler test double.
        patch = (ROOT / "patches/bore/sched-ext-linux7.4-bore7.0.5.patch").read_text()
        fair = finalizer._base.patch_section(patch, "kernel/sched/fair.c", "test")
        helper = "\n".join(line[1:] for line in fair.splitlines()
                           if line.startswith("+") and not line.startswith("+++"))
        preamble = """
#define CONFIG_SCHED_BORE 1
#define IS_ENABLED(x) (x)
#define NICE_WIDTH 40
#define clamp_t(t,x,l,h) ((t)(x) < (t)(l) ? (t)(l) : (t)(x) > (t)(h) ? (t)(h) : (t)(x))
struct load_weight { unsigned long weight; unsigned inv_weight; };
struct rq { int id; }; struct task_struct { struct rq rq; };
#define task_rq(p) (&(p)->rq)
static unsigned issued, consumed;
static int seen_prio;
static struct task_struct *seen_task;
static struct rq *seen_rq;
static struct load_weight seen_weight;
static void load_weight_of_prio_bore(int i, struct load_weight *v)
{
    issued++; seen_prio=i; v->weight=1000+i; v->inv_weight=2000+i;
}
static void reweight_task_fair(struct rq *rq, struct task_struct *p, const struct load_weight *v)
{
    consumed++; seen_task=p; seen_rq=rq; seen_weight=*v;
}
"""
        checks = """
int main(void) {
    struct task_struct p = {{0}}; int hi = CONFIG_64BIT ? 46 : 39;
    for (int i=-1; i<=hi+1; ++i) {
        int expect=i<0?0:i>hi?hi:i;
        reweight_task(&p,i);
        if (issued!=(unsigned)(i+2) || consumed!=issued || seen_task!=&p ||
            seen_rq!=&p.rq || seen_prio!=expect ||
            seen_weight.weight!=1000u+(unsigned)expect ||
            seen_weight.inv_weight!=2000u+(unsigned)expect) return 1;
    }
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "contract.c"
            path.write_text(preamble + helper + checks)
            exe = path.with_suffix("")
            for config64 in (0, 1):
                with self.subTest(config64=config64):
                    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror",
                                    f"-DCONFIG_64BIT={config64}", str(path), "-o", str(exe)], check=True)
                    subprocess.run([str(exe)], check=True)

    def test_new_native_weight_abi_does_not_inherit_legacy_adapter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock, bore, coex = self.make_lock(Path(directory), kernel_version="7.4",
                                              source_target="7.4-rc7", project_version="7.0.7")
            path = lock.parent / str(bore["output"])
            data = path.read_bytes() + b"+extern void load_weight_of_prio_bore(int, void *);\n"
            path.write_bytes(data)
            records = json.loads(lock.read_text())
            records["components"]["bore"].update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
            lock.write_text(json.dumps(records))
            with self.assertRaisesRegex(finalizer.FinalizeError, "unreviewed BORE native weight"):
                finalizer.materialize_sched_ext_port(lock, coex, lock.parent / str(coex["output"]), "7.4")

    def test_sched_ext_structural_change_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path, _record, _sched_ext = self.make_lock(Path(directory))
            patch = lock_path.parent / "files/01-bore-sched-ext-coexistence-fix.patch"
            data = patch.read_bytes().replace(
                b"+void reweight_task(struct task_struct *p, int prio)",
                b"+void reweight_task(struct task_struct *p, int prio)\n"
                b"+void reweight_task(struct task_struct *p, int prio)",
            )
            patch.write_bytes(data)
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            record = lock["components"]["bore_sched_ext_coexistence"]
            record["sha256"] = hashlib.sha256(data).hexdigest()
            record["size"] = len(data)
            lock_path.write_text(json.dumps(lock), encoding="utf-8")

            _loaded, upstream = finalizer.load_locked_sched_ext(lock_path, "7.1.5")
            with self.assertRaisesRegex(finalizer.FinalizeError, "exactly one reweight_task"):
                finalizer.materialize_sched_ext_port(
                    lock_path, _loaded, upstream, "7.1.5"
                )

    def test_sched_ext_port_carries_the_current_locked_helper_body(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock_path, _record, _sched_ext = self.make_lock(Path(directory))
            patch = lock_path.parent / "files/01-bore-sched-ext-coexistence-fix.patch"
            data = patch.read_bytes().replace(
                b"+\tload->inv_weight = sched_prio_to_wmult[prio];",
                b"+\tload->inv_weight = 0;",
            )
            patch.write_bytes(data)
            lock = json.loads(lock_path.read_text(encoding="utf-8"))
            record = lock["components"]["bore_sched_ext_coexistence"]
            record["sha256"] = hashlib.sha256(data).hexdigest()
            record["size"] = len(data)
            lock_path.write_text(json.dumps(lock), encoding="utf-8")

            loaded, upstream = finalizer.load_locked_sched_ext(lock_path, "7.1.5")
            port = finalizer.materialize_sched_ext_port(
                lock_path, loaded, upstream, "7.1.5"
            )
            generated = (lock_path.parent / port["output"]).read_text(encoding="utf-8")
            self.assertIn("+\tload->inv_weight = 0;", generated)
            self.assertNotIn("+\tload->inv_weight = sched_prio_to_wmult[prio];", generated)

    def test_workflow_finalizes_bore_after_dynamic_resolution(self) -> None:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        dynamic = (
            "python3 scripts/apply-zarpon-generic-name.py "
            "scripts/build-kernelnote-core.sh scripts/build-kernelnote.sh"
        )
        final = (
            "python3 scripts/finalize-bore-stable-port.py "
            "scripts/build-kernelnote-core.sh"
        )
        self.assertIn(final, workflow)
        self.assertLess(workflow.index(dynamic), workflow.index(final))
        self.assertIn("sched_ext['sha256']", workflow)
        validation = "python3 scripts/validate-resolved-patches.py --lock .resolved-patches/patch-lock.json"
        self.assertGreater(workflow.rindex(validation), workflow.index(final))


if __name__ == "__main__":
    unittest.main()
