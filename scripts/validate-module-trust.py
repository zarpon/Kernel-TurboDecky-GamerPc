#!/usr/bin/env python3
"""Verify the packaged dm-crypt module with the module-signing certificate embedded in the packaged kernel."""
import argparse
from pathlib import Path, PurePosixPath
import hashlib
import struct
import subprocess
import tarfile
import tempfile

MARKER = b"~Module signature appended~\n"

def packaged_files(package, tmp):
    copies = {}
    with subprocess.Popen(["dpkg-deb", "--fsys-tarfile", str(package)], stdout=subprocess.PIPE) as proc:
        with tarfile.open(fileobj=proc.stdout, mode="r|*") as archive:
            for member in archive:
                p = PurePosixPath(member.name.lstrip("./"))
                k = None
                if p.parent == PurePosixPath("boot"):
                    if p.name.startswith("vmlinuz-"):
                        k = "image"
                    elif p.name.startswith("System.map-"):
                        k = "map"
                if str(p).startswith(("lib/modules/", "usr/lib/modules/")) and str(p).endswith("/kernel/drivers/md/dm-crypt.ko.zst"):
                    k = "module"
                if k and member.isfile():
                    if k in copies:
                        raise ValueError(f"duplicate {k} in package")
                    copies[k] = tmp / k
                    with copies[k].open("wb") as dst:
                        with archive.extractfile(member) as src:
                            dst.write(src.read())
        if proc.wait():
            raise ValueError("failed to read image package")
    if set(copies) != {"image", "map", "module"}:
        raise ValueError(f"missing expected package files: {sorted(copies)}")
    return copies

def section(elf, start, end):
    if elf[:6] != b"\x7fELF\x02\x01":
        raise ValueError("expected little-endian ELF64 bzImage payload")
    phoff, = struct.unpack_from("<Q", elf, 32)
    entsize, count = struct.unpack_from("<HH", elf, 54)
    for i in range(count):
        typ, _, off, addr, _, n, _, _ = struct.unpack_from("<IIQQQQQQ", elf, phoff + i * entsize)
        if typ == 1 and addr <= start < end <= addr + n:
            return elf[off + start - addr:off + end - addr]
    raise ValueError("module certificate outside a file-backed segment")

def split_signature(module):
    if not module.endswith(MARKER):
        raise ValueError("packaged dm-crypt lacks an appended module signature")
    data = module[:-len(MARKER)]
    length, = struct.unpack(">I", data[-4:])
    if not 0 < length < len(data) - 12:
        raise ValueError("invalid module signature length")
    return data[:-12-length], data[-12-length:-12]

def validate(package, extractor):
    with tempfile.TemporaryDirectory(prefix="packaged-module-trust-") as d:
        tmp = Path(d)
        f = packaged_files(package, tmp)
        elf = subprocess.check_output(["sh", str(extractor), str(f["image"])])
        symbols = {}
        for line in f["map"].read_text().splitlines():
            address, _, name = line.split(maxsplit=2)
            if name in {"__module_cert_start", "__module_cert_end"}:
                symbols[name] = int(address, 16)
        if len(symbols) != 2:
            raise ValueError("System.map lacks module certificate bounds")
        cert = section(elf, symbols["__module_cert_start"], symbols["__module_cert_end"])
        pem = tmp / "module-cert.pem"
        pem.write_bytes(subprocess.check_output(["openssl","x509","-inform","DER"], input=cert))
        module = subprocess.check_output(["zstd","-q","-d","-c",str(f["module"])])
        body, sig = split_signature(module)
        (tmp / "module.elf").write_bytes(body)
        (tmp / "module.p7").write_bytes(sig)
        subprocess.run(["openssl","cms","-verify","-binary","-inform","DER","-in",str(tmp/"module.p7"),
                        "-content",str(tmp/"module.elf"),"-certfile",str(pem),"-nointern","-noverify","-out","/dev/null"],check=True)
        print(f"Packaged dm-crypt matches built-in module certificate sha256:{hashlib.sha256(cert).hexdigest()}")

if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("image_deb",type=Path); p.add_argument("extract_vmlinux",type=Path)
    args=p.parse_args()
    try:
        validate(args.image_deb.resolve(), args.extract_vmlinux.resolve())
    except (OSError, ValueError, KeyError, struct.error, subprocess.CalledProcessError) as err:
        p.exit(1,f"Packaged module trust verification failed: {err}\n")
