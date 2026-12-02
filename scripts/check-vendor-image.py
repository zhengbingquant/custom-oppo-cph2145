"""Check a raw ARM64 kernel, its embedded configuration and ELF build provenance."""
import hashlib
from pathlib import Path
import re
import struct
import zlib

root = Path(__file__).resolve().parents[1]
image = root / "out/vendor/Image"
blob = image.read_bytes()
if len(blob) < 64 or blob[56:60] != b"ARM\x64":
    raise SystemExit("Missing ARM64 Linux Image header")
marker = b"IKCFG_ST\x1f\x8b"
index = blob.index(marker) + len(b"IKCFG_ST")
inflate = zlib.decompressobj(31)
live = inflate.decompress(blob[index:])
if not inflate.eof or not inflate.unused_data.startswith(b"IKCFG_ED"):
    raise SystemExit("Incomplete embedded kernel config")
def config(data):
    values = {}
    for line in data.decode().splitlines():
        m = re.fullmatch(r"(CONFIG_\w+)=(.*)", line)
        off = re.fullmatch(r"# (CONFIG_\w+) is not set", line)
        if m: values[m[1]] = m[2]
        if off: values[off[1]] = "n"
    return values
stock = config((root / "CPH2145-13.1.0.631-kernel.config").read_bytes())
built = config(live)
diff = {key: (stock.get(key), built.get(key)) for key in stock.keys() | built.keys()
        if stock.get(key) != built.get(key)}
if diff not in ({}, {"CONFIG_CLANG_VERSION": ("100007", "140006")}):
    raise SystemExit(f"Unexpected configuration differences: {diff}")
banner = re.search(rb"Linux version 4\.19\.157-perf[^\0\n]+", blob)
if not banner: raise SystemExit("Expected Linux release banner missing")
print("ARM64 Image bytes", len(blob))
print("ARM64 header text offset and image size", struct.unpack_from("<QQ", blob, 8))
print("SHA-256", hashlib.sha256(blob).hexdigest())
print("Banner", banner.group().decode())
print("Stock configuration symbols", len(stock), "differences", diff)
print("Module signature enforcement", built["CONFIG_MODULE_SIG_FORCE"])
