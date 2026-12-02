"""Verify cached inputs or fetch them, then unpack the portable Windows tools."""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import struct
import subprocess
import zipfile

root = Path(__file__).resolve().parents[1]
os.chdir(root)
p = argparse.ArgumentParser()
p.add_argument("--vendor", action="store_true", help="also verify/fetch handset sources and Debian builder")
p.add_argument("--offline", action="store_true")
args = p.parse_args()
for folder in ("cache", "tools/archive", "out", "evidence"):
    Path(folder).mkdir(parents=True, exist_ok=True)
for line in Path("sources.lock").read_text().splitlines():
    if not line or line.startswith("#"): continue
    group, name, digest, url = line.split("|")
    if group == "vendor" and not args.vendor: continue
    path = Path("cache") / name
    source = path
    if not path.exists():
        if args.offline: raise SystemExit(f"Missing cached input: {path}")
        source = path.with_suffix(path.suffix + ".part")
        subprocess.run(["curl.exe", "-fLsS", "--retry", "2", url, "-o", source], check=True)
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise SystemExit(f"Digest mismatch: {source}")
    if source != path: source.replace(path)
    print("Verified", name)
if not Path("tools/zig/ziglang/zig.exe").exists():
    with zipfile.ZipFile(next(Path("cache").glob("ziglang-0.14.1-*.whl"))) as z:
        z.extractall("tools/zig")
if args.vendor and not Path("tools/python/pycdlib").is_dir():
    with zipfile.ZipFile("cache/pycdlib-1.14.0-py2.py3-none-any.whl") as z:
        z.extractall("tools/python")
if not Path("tools/qemu/qemu-img.exe").exists() or not Path("tools/qemu/qemu-system-aarch64.exe").exists():
    msi = Path("cache/7z2606-x64.msi").read_bytes()
    start = msi.index(b"MSCF")
    length = struct.unpack_from("<I", msi, start + 8)[0]
    cab = Path("cache/7zip.cab")
    cab.write_bytes(msi[start:start + length])
    for name in ("7z.dll", "7z.exe"):
        subprocess.run(["expand.exe", "-F:_" + name, cab, "tools/archive"], check=True)
        shutil.copyfile(Path("tools/archive") / ("_" + name), Path("tools/archive") / name)
    subprocess.run([Path("tools/archive/7z.exe"), "x", "-y", "-otools/qemu",
                    "cache/qemu-w64-setup-20260811.exe", "*.dll", "qemu-system-aarch64.exe",
                    "qemu-system-x86_64.exe", "qemu-img.exe", "share/*"], check=True)
