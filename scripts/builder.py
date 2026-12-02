"""Launch a project-local Debian build VM. Its only host forward is loopback SSH."""
import io
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
sys.path.insert(0, str(ROOT / "tools/python"))
import pycdlib

vm = Path("tools/builder")
vm.mkdir(exist_ok=True)
key = vm / "ssh-key"
if not key.exists():
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
overlay = vm / "work.qcow2"
if not overlay.exists():
    subprocess.run([Path("tools/qemu/qemu-img.exe"), "create", "-f", "qcow2", "-F", "qcow2",
                    "-b", Path("cache/debian-builder.qcow2").resolve(), overlay, "22G"], check=True)
iso = pycdlib.PyCdlib()
iso.new(vol_ident="cidata", rock_ridge="1.09")
cloud = """#cloud-config
users:
  - name: builder
    shell: /bin/bash
    sudo: ALL=(ALL) NOPASSWD:ALL
    ssh_authorized_keys:
      - %s
ssh_pwauth: false
""" % key.with_suffix(".pub").read_text().strip()
for name, data in [("user-data", cloud), ("meta-data", "instance-id: cph2145-build-1\nlocal-hostname: arm-builder\n")]:
    raw = data.encode()
    iso.add_fp(io.BytesIO(raw), len(raw), iso_path="/"+name.replace("-","").upper()+".;1", rr_name=name)
for path, name in [(Path("cache/kernel-oppo.tar.gz"), "kernel.tgz"),
                   (Path("cache/vendor-oppo.tar.gz"), "vendor.tgz"),
                   (Path("CPH2145-13.1.0.631-kernel.config"), "stock.config")]:
    iso.add_file(str(path), iso_path="/"+name.split(".")[0].upper()+".BIN;1", rr_name=name)
seed = vm / "seed.iso"
iso.write(str(seed))
iso.close()
accel = sys.argv[1] if len(sys.argv)>1 else "whpx"
cpu = ["-cpu", "EPYC,topoext=on,l3-cache=off"] if accel == "whpx" else []
cmd = [Path("tools/qemu/qemu-system-x86_64.exe"), "-L", "tools/qemu/share", "-machine", "pc",
       "-accel", accel, *cpu, "-m", "6144", "-smp", "8", "-display", "none", "-monitor", "none",
       "-serial", "file:evidence/builder-console.log", "-drive", f"file={overlay},if=virtio,format=qcow2",
       "-drive", f"file={seed},media=cdrom,readonly=on", "-nic",
       "user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:22245-:22", "-no-reboot"]
raise SystemExit(subprocess.call(cmd))
