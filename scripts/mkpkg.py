"""Deterministically build SHA-256-verified .cphpkg AArch64 packages for Portable Linux."""
import gzip
import hashlib
import io
import os
from pathlib import Path
import subprocess
import tarfile

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
ZIG = Path("tools/zig/ziglang/zig.exe")
OUT_PKGS = Path("out/pkgs")


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def zig_build(src, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([
        ZIG, "cc", "-target", "aarch64-linux-musl", "-static", "-Os",
        "-Wall", "-Wextra", "-Werror", "-s", "-Wl,--build-id=none",
        str(src), "-o", str(dest),
    ], check=True)


def make_cphpkg(name, version, desc, files_map, out_path):
    """Build a deterministic .cphpkg tar.gz archive with per-file SHA-256 manifest.

    files_map: dict of relpath under /opt (e.g. 'bin/hwprobe') -> (mode, bytes)
    """
    pkginfo_lines = [
        f"name={name}",
        f"version={version}",
        "arch=aarch64",
        f"desc={desc}",
    ]
    for rel, (mode, data) in sorted(files_map.items()):
        pkginfo_lines.append(f"file={rel}:{mode:o}:{sha256_hex(data)}:{len(data)}")
    pkginfo = ("\n".join(pkginfo_lines) + "\n").encode("utf-8")

    tar_buf = io.BytesIO()
    with tarfile.open(fileobj=tar_buf, mode="w", format=tarfile.USTAR_FORMAT) as tf:
        def add_bytes(arcname, mode, data):
            ti = tarfile.TarInfo(name=arcname)
            ti.size = len(data)
            ti.mode = mode
            ti.uid = 0
            ti.gid = 0
            ti.uname = "root"
            ti.gname = "root"
            ti.mtime = 0
            tf.addfile(ti, io.BytesIO(data))

        add_bytes("PKGINFO", 0o644, pkginfo)
        for rel, (mode, data) in sorted(files_map.items()):
            add_bytes("files/" + rel, mode, data)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    compressed = gzip.compress(tar_buf.getvalue(), compresslevel=9, mtime=0)
    out_path.write_bytes(compressed)
    print(sha256_hex(compressed), out_path)
    return out_path


def build_all():
    OUT_PKGS.mkdir(parents=True, exist_ok=True)
    hwprobe_bin = OUT_PKGS / "hwprobe"
    zig_build(Path("packages/cph-hwprobe/hwprobe.c"), hwprobe_bin)
    hwprobe_bytes = hwprobe_bin.read_bytes()
    make_cphpkg(
        name="cph-hwprobe",
        version="0.1",
        desc="AArch64 hardware capability and memory throughput probe",
        files_map={
            "bin/hwprobe": (0o755, hwprobe_bytes),
        },
        out_path=OUT_PKGS / "cph-hwprobe-0.1-aarch64.cphpkg",
    )


if __name__ == "__main__":
    build_all()
