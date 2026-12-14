"""Carry BORE's delayed-task flags across the exact upstream rc7 rename."""
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "scripts/finalize-bore-stable-port.py"
spec = importlib.util.spec_from_file_location("bore_rc7_test_finalizer", path)
f = importlib.util.module_from_spec(spec)
spec.loader.exec_module(f)


class BoreRc7DelayedTaskTest(unittest.TestCase):
    def test_port_preserves_flag_propagation_and_rejects_drift(self):
        patch = """-requeue_delayed_entity(struct cfs_rq *rq, struct sched_entity *se)
+requeue_delayed_entity(struct cfs_rq *rq, struct sched_entity *se, int flags)
@@ -12,1 +12,2 @@ requeue_delayed_entity(
-\t\trequeue_delayed_entity(cfs_rq, se);
+\t\trequeue_delayed_entity(cfs_rq, se, flags);
"""
        result = f._rewrite_linux74_rc7_delayed_task(patch)
        self.assertIn("+\t\trequeue_delayed_task(cfs_rq, se, flags);", result)
        self.assertEqual(result.replace("requeue_delayed_task(", "requeue_delayed_entity("), patch)
        with self.assertRaises(f.FinalizeError):
            f._rewrite_linux74_rc7_delayed_task(patch.replace("requeue_delayed_entity(", "renamed(", 1))

    def test_only_reviewed_rc7_input_uses_rename(self):
        record = {
            "selected_path": "patches/testing/0001-linux7.4-rc4-bore-7.0.1.patch",
            "kernel_target": "7.4-rc4",
            "project_version": "7.0.1",
            "sha256": f.BORE_RC7_NATIVE_SHA256,
        }
        self.assertTrue(f._uses_rc7_delayed_task_port(record, "7.4-rc7"))
        self.assertFalse(f._uses_rc7_delayed_task_port(record, "7.4-rc8"))
        with self.assertRaises(f.FinalizeError):
            f._uses_rc7_delayed_task_port(dict(record, sha256="0" * 64), "7.4-rc7")
