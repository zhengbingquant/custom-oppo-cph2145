"""Validate OPPO base/overlay fixups locally using libfdt from the pinned kernel tree."""
import ctypes
import os
from pathlib import Path
import struct
import subprocess
import tarfile

os.chdir(Path(__file__).resolve().parents[1])
src = Path("tools/oppo-libfdt")
src.mkdir(exist_ok=True)
with tarfile.open("cache/kernel-oppo.tar.gz", "r|gz") as archive:
    for entry in archive:
        if "/scripts/dtc/libfdt/" in entry.name and entry.isfile() and entry.name.endswith((".h", ".c")):
            (src / Path(entry.name).name).write_bytes(archive.extractfile(entry).read())
dll = src / "libfdt.dll"
files = sorted(src.glob("fdt*.c"))
subprocess.run([Path("tools/zig/ziglang/zig.exe"), "cc", "-O2", "-shared", "-I", src,
                "-Wl,--export-all-symbols", *files, "-o", dll], check=True)
fdt = ctypes.CDLL(str(dll.resolve()))
fdt.fdt_strerror.restype = ctypes.c_char_p

def check(code, stage):
    if code:
        raise RuntimeError(f"{stage}: {fdt.fdt_strerror(code).decode()}")

folder = Path("out/vendor")
expected = ["kunlun-20251%s%s-mtp-overlay.dtbo" % (pcb, soc)
            for pcb in ("", "_t0") for soc in ("", "-v2")]
for path in (folder / name for name in expected):
    base = folder / ("lito-v2.dtb" if "-v2-" in path.name else "lito.dtb")
    raw = base.read_bytes()
    overlay = ctypes.create_string_buffer(path.read_bytes())
    merged = ctypes.create_string_buffer((len(raw) + len(overlay)) * 2)
    check(fdt.fdt_open_into(raw, merged, len(merged)), "open")
    check(fdt.fdt_overlay_apply(merged, overlay), path.name)
    check(fdt.fdt_pack(merged), "pack")
    size, = struct.unpack_from(">I", merged.raw, 4)
    (folder / ("merged-" + path.stem + ".dtb")).write_bytes(merged.raw[:size])
    print("Applied", path.name, "to", base.name, flush=True)
