#!/usr/bin/env python3
"""Restore TurboDecky's persistence contract on the reviewed new NAP model."""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE_SHA = "16446d4cb41b5d68f8e55ed15201eee4a0429d56bc04507a6c58adaaba7cd13e"
HEADER_SHA = "5d9dd132bac5404190c42cbbcc5bd648b97b25e10ddea1031dd7d4593a58aceb"


def insert(text, anchor, addition, *, after=False):
    if text.count(anchor) != 1:
        raise SystemExit(f"NAP state port: ambiguous anchor {anchor!r}")
    return text.replace(anchor, anchor + addition if after else addition + anchor, 1)


def port(path):
    source = path / "nap.c"
    data = source.read_bytes()
    if b"NAPWGT01" in data and b"weights_cpu" in data:
        print("NAP state: existing upstream ABI retained")
        return
    if hashlib.sha256(data).hexdigest() != SOURCE_SHA:
        raise SystemExit("NAP state: unknown source contract; review persistence and viewer before packaging")
    if hashlib.sha256((path / "nap.h").read_bytes()).hexdigest() != HEADER_SHA:
        raise SystemExit("NAP state: model layout differs from the reviewed source")
    code = data.decode()
    code = insert(code, '#include "nap.h"\n',
                  '#include <linux/capability.h>\n#include <linux/fs.h>\n'
                  '#include <linux/miscdevice.h>\n#include <linux/uaccess.h>\n'
                  '#include <linux/unaligned.h>\n')
    code = insert(code, 'struct nap_cpu {\n', '''/* NAP 0.7's persistent correction coefficients, on the wire as LE floats. */
struct nap_state_record {
	u8 magic[8];
	__le32 w1[NAP_NF * NAP_HID], b1[NAP_HID];
	__le32 w2[NAP_HID * NAP_NO], b2[NAP_NO];
	__le32 wl[NAP_NF * NAP_NO], bl[NAP_NO];
};
static_assert(sizeof(struct nap_state_record) == 5448);

''')
    code = insert(code, 'struct nap_model m;\n',
                  '\tstruct nap_state_record saved;\n\tbool state_pending;\n', after=True)
    code = insert(code, 'static struct nap_cpu **nap_cpus;\n',
                  '\n#include "nap-state-v7.inc"\n', after=True)
    anchor = '\tkernel_fpu_begin();\n\tif (d->have_end)\n'
    if code.count(anchor) != 1:
        raise SystemExit("NAP state: unexpected FPU update path")
    code = code.replace(anchor, '\tkernel_fpu_begin();\n\tif (d->state_pending)\n'
                        '\t\tnap_state_apply(d, ops, dev->cpu);\n\tif (d->have_end)\n', 1)
    code = insert(code, '\tpr_info("%s v%s by %s registered', '\tnap_state_ready = true;\n')
    inc = (ROOT / "patches/nap/nap-state-v7.inc").read_bytes()
    (path / "nap-state-v7.inc").write_bytes(inc)
    source.write_text(code)
    print("NAP state: versioned 0.7 model persistence attached")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("usage: port-nap-state.py <NAP source directory>")
    port(Path(sys.argv[1]))
