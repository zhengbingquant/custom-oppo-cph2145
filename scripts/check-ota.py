"""Offline whole-file OTA signature check for the recorded CPH2145 public signer."""
import argparse
import hashlib
import os
from pathlib import Path
import ssl
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OPENSSL = Path(os.environ["ProgramFiles"]) / "Git/mingw64/bin/openssl.exe"
FINGERPRINT = "28e58616f0baef859f43fa81fc29780e221e8e7237ea96dc778790d86988abc6"


def verify(package, certificate):
    package.seek(0, 2)
    length = package.tell()
    if length < 28:
        raise ValueError("Too short for a signed Android OTA ZIP")
    package.seek(-6, 2)
    footer = package.read(6)
    distance = int.from_bytes(footer[:2], "little")
    comment = int.from_bytes(footer[4:], "little")
    if footer[2:4] != b"\xff\xff" or not 6 < distance <= comment <= length - 22:
        raise ValueError("No supported Android whole-file signature footer")
    start = length - comment - 22
    package.seek(start)
    end_record = package.read()
    magic = b"PK\x05\x06"
    if (end_record[:4] != magic or magic in end_record[4:]
            or int.from_bytes(end_record[20:22], "little") != comment):
        raise ValueError("Ambiguous or invalid ZIP end record")
    with tempfile.TemporaryDirectory() as tmp:
        sig = Path(tmp) / "sig.der"
        cert = Path(tmp) / "trusted.pem"
        sig.write_bytes(end_record[-distance:-6])
        cert.write_bytes(certificate)
        content = Path(tmp) / "signed-content"
        cmd = [OPENSSL, "cms", "-verify", "-verify_retcode", "-binary", "-inform", "DER",
               "-in", sig, "-content", content, "-nointern", "-certfile", cert, "-CAfile", cert,
               "-no-CApath", "-no-CAstore", "-partial_chain", "-purpose", "any", "-out", os.devnull]
        with content.open("wb") as dest:
            package.seek(0)
            left = start + 20
            while left:
                chunk = package.read(min(left, 1024 * 1024))
                if not chunk: raise ValueError("Package changed while reading")
                dest.write(chunk)
                left -= len(chunk)
        if subprocess.run(cmd, capture_output=True).returncode:
            raise ValueError("Signature verification failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    with zipfile.ZipFile(ROOT / "evidence/stock-ota-public-certificates.zip") as keys:
        cert = keys.read("local_OTA.x509.pem")
    if hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert.decode())).hexdigest() != FINGERPRINT:
        raise ValueError("Reference certificate fingerprint mismatch")
    with args.package.open("rb") as package:
        verify(package, cert)
        print("Whole-file signature matches the recorded public OTA signer.")
        with zipfile.ZipFile(package) as archive:
            name = "META-INF/com/android/metadata"
            if name in archive.namelist():
                entry = archive.getinfo(name)
                if entry.file_size > 128 * 1024: raise ValueError("Oversized OTA metadata")
                fields = {"pre-device", "pre-build", "post-build", "ota-type",
                          "pre-build-incremental", "post-build-incremental"}
                for line in archive.read(entry).decode().splitlines():
                    if line.partition("=")[0] in fields: print(ascii(line))
    print("Model, region, rollback compatibility, partition coverage and restoration still require review.")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, zipfile.BadZipFile) as err:
        raise SystemExit(f"Unverified: {err}")
