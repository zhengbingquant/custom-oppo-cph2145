"""Verify Alpine v2 package signatures and the signed digest of the data stream."""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import zlib

root = Path(__file__).resolve().parents[1]
os.chdir(root)
openssl = Path(os.environ["ProgramFiles"]) / "Git/mingw64/bin/openssl.exe"
for name in ("linux-virt-6.12.119-r0.apk", "busybox-static-1.37.0-r20.apk"):
    data = (Path("cache") / name).read_bytes()
    header = zlib.decompressobj(31)
    signature_tar = header.decompress(data)
    control_and_payload = header.unused_data
    decoder = zlib.decompressobj(31)
    metadata = decoder.decompress(control_and_payload)
    payload = decoder.unused_data
    control = control_and_payload[:len(control_and_payload) - len(payload)]
    with tarfile.open(fileobj=io.BytesIO(signature_tar)) as archive:
        entry = archive.getmembers()[0]
        signature = archive.extractfile(entry).read()
    assert entry.name == ".SIGN.RSA.alpine-devel@lists.alpinelinux.org-616ae350.rsa.pub"
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / "signature"
        sig.write_bytes(signature)
        subprocess.run([openssl, "dgst", "-sha1", "-verify", "evidence/alpine-aarch64.rsa.pub",
                        "-signature", sig], input=control, check=True)
    with tarfile.open(fileobj=io.BytesIO(metadata)) as archive:
        info = archive.extractfile(".PKGINFO").read().decode().splitlines()
    expected = next(line.split(" = ")[1] for line in info if line.startswith("datahash = "))
    if hashlib.sha256(payload).hexdigest() != expected: raise ValueError("APK data checksum mismatch")
    print(name, "signature and signed datahash OK", flush=True)
