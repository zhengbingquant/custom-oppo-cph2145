"""Exercise the offline checker with disposable certificates and ZIP files."""
import io
from pathlib import Path
import runpy
import struct
import subprocess
import tempfile
import zipfile

checker = runpy.run_path(str(Path(__file__).with_name("check-ota.py")))
verify = checker["verify"]
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    def openssl(*args, data=None):
        return subprocess.run([checker["OPENSSL"], *args], cwd=folder, input=data,
                              capture_output=True, check=True).stdout
    for name in ("signer", "other"):
        openssl("req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1", "-subj",
                "/CN=Local-Test-" + name, "-keyout", name + ".key", "-out", name + ".pem")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z: z.writestr("payload", "fixture")
    unsigned = buf.getvalue()
    content = unsigned[:-2]
    sig = openssl("cms", "-sign", "-binary", "-signer", "signer.pem", "-inkey", "signer.key",
                  "-outform", "DER", data=content)
    n = len(sig) + 6
    package = content + struct.pack("<H", n) + sig + struct.pack("<HHH", n, 65535, n)
    changed = bytearray(package)
    changed[unsigned.index(b"fixture")] ^= 1
    for name, blob, cert, expected in [
        ("signed fixture", package, "signer", True),
        ("changed payload", changed, "signer", False),
        ("untrusted signer", package, "other", False),
        ("unsigned ZIP", unsigned, "signer", False),
    ]:
        try:
            verify(io.BytesIO(blob), (folder / (cert + ".pem")).read_bytes())
            accepted = True
        except (ValueError, BrokenPipeError):
            accepted = False
        if accepted != expected: raise RuntimeError(name)
        print("PASS", name)
