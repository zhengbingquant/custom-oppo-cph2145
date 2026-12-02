"""Run the vendor build in the local builder; copy its artifacts and diagnostics back."""
import argparse
import os
from pathlib import Path
import subprocess
import sys

os.chdir(Path(__file__).resolve().parents[1])
p = argparse.ArgumentParser()
p.add_argument("--provision", action="store_true", help="install Debian packages in the VM")
p.add_argument("--collect", action="store_true", help="only collect a completed attempt")
p.add_argument("--no-dlkm", action="store_true", help="skip companion out-of-tree DLKM drivers")
args = p.parse_args()
target = "builder@127.0.0.1"
opts = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=accept-new", "-o",
        "UserKnownHostsFile=tools/builder/known_hosts", "-i", "tools/builder/ssh-key"]
ssh = ["ssh", *opts, "-p", "22245", target]
scp = ["scp", "-q", *opts, "-P", "22245"]
result = Path("evidence/vendor")
artifacts = Path("out/vendor")
mainline_out = Path("out/mainline")
for d in (result, artifacts, mainline_out):
    d.mkdir(exist_ok=True, parents=True)
board_status = 0
mainline_status = 0
if not args.collect:
    if args.provision:
        packages = ("build-essential bc bison flex clang binutils-aarch64-linux-gnu "
                    "device-tree-compiler libssl-dev libelf-dev python3 rsync cpio")
        subprocess.run(ssh + ["sudo apt-get update && sudo env DEBIAN_FRONTEND=noninteractive "
                              "apt-get install -y --no-install-recommends " + packages], check=True)
    subprocess.run(scp + ["cache/android11-binutils.tar.gz", "scripts/vendor-build.sh", "scripts/vendor-image.sh",
                          "scripts/vendor-dlkm.sh", "scripts/vendor-compat.py", "scripts/vendor-probe.sh",
                          "scripts/validate-boards.sh", "scripts/validate-mainline.sh", target + ":"], check=True)
    subprocess.run(scp + ["-r", "mainline", target + ":"], check=True)
    prep = ("sudo mkdir -p /mnt/cph2145 && (mountpoint -q /mnt/cph2145 || "
            "sudo mount -o ro /dev/disk/by-label/cidata /mnt/cph2145) && mkdir -p ~/android-tools "
            "&& tar xzf ~/android11-binutils.tar.gz -C ~/android-tools")
    subprocess.run(ssh + [prep], check=True)
    status = subprocess.run(ssh + ["bash ~/vendor-build.sh"]).returncode
    if status:
        subprocess.run(ssh + ["bash ~/vendor-probe.sh"], check=False)
    elif not args.no_dlkm:
        status = subprocess.run(ssh + ["bash ~/vendor-dlkm.sh"]).returncode
    board_status = subprocess.run(ssh + ["bash ~/validate-boards.sh > ~/cph2145/result/board-validation.log 2>&1"]).returncode
    mainline_status = subprocess.run(ssh + ["bash ~/validate-mainline.sh > ~/cph2145/result/mainline-validation.log 2>&1"]).returncode
    status = status or board_status or mainline_status
else:
    status = 0
listing = subprocess.check_output(ssh + ["find ~/cph2145/result -mindepth 1 -maxdepth 1 -type f -printf '%f\\n'"], text=True)
for name in listing.splitlines():
    if name.endswith(".pp.dts"): continue
    folder = artifacts if name.endswith((".dtbo", ".dtb")) else result
    subprocess.run(scp + [target + ":cph2145/result/" + name, str(folder / name)], check=True)
objects = ["init/main.o", "arch/arm64/kernel/head.o", "arch/arm64/kernel/vdso/vgettimeofday.o"]
object_dir = artifacts / "kernel-objects"
object_dir.mkdir(exist_ok=True)
with (result / "object-check.txt").open("wb") as log:
    for name in objects:
        remote = "cph2145/kbuild/" + name
        if subprocess.run(ssh + ["test -s " + remote]).returncode:
            continue
        subprocess.run(ssh + ["readelf -h " + remote + " && sha256sum " + remote], stdout=log, check=True)
        subprocess.run(scp + [target + ":" + remote, str(object_dir / Path(name).name)], check=True)
if subprocess.run(ssh + ["test -s ~/cph2145/kbuild/arch/arm64/boot/Image"]).returncode == 0:
    subprocess.run(scp + [target + ":cph2145/kbuild/arch/arm64/boot/Image", str(artifacts / "Image")], check=True)
    with (result / "image-check.txt").open("w") as log:
        subprocess.run([sys.executable, "scripts/check-vendor-image.py"], stdout=log, check=True)
mod_list = subprocess.check_output(
    ssh + ["find ~/cph2145/kbuild -name '*.ko' -printf '%P\\n' | sort"], text=True
).splitlines()
if mod_list:
    mod_dir = artifacts / "modules"
    mod_dir.mkdir(exist_ok=True)
    with (result / "modules-check.txt").open("wb") as log:
        for rel in mod_list:
            remote = "cph2145/kbuild/" + rel
            subprocess.run(ssh + ["(/sbin/modinfo " + remote + " || modinfo " + remote + ") && sha256sum " + remote],
                           stdout=log, check=True)
            subprocess.run(scp + [target + ":" + remote, str(mod_dir / Path(rel).name)], check=True)
dlkm_list = subprocess.check_output(
    ssh + ["test -d ~/cph2145/dlkm-out/ko && find ~/cph2145/dlkm-out/ko -maxdepth 1 -name '*.ko' -printf '%f\\n' | sort || true"],
    text=True,
).splitlines()
if dlkm_list:
    dlkm_dir = artifacts / "dlkm"
    dlkm_dir.mkdir(exist_ok=True)
    for name in dlkm_list:
        subprocess.run(scp + [target + ":cph2145/dlkm-out/ko/" + name, str(dlkm_dir / name)], check=True)
if subprocess.run(ssh + ["test -s ~/cph2145/result/mainline/sm7250-oppo-cph2145.dtb"]).returncode == 0:
    subprocess.run(scp + [target + ":cph2145/result/mainline/sm7250-oppo-cph2145.dtb",
                          str(mainline_out / "sm7250-oppo-cph2145.dtb")], check=True)
with (result / "packages.txt").open("wb") as f:
    subprocess.run(ssh + ["dpkg-query -W"], stdout=f, check=True)
if not args.collect and board_status == 0:
    with Path("evidence/native-overlay-validation.log").open("w") as log:
        subprocess.run([sys.executable, "scripts/check-overlays.py"], stdout=log, check=True)
    with (result / "board-inventory.txt").open("w") as log:
        subprocess.run([sys.executable, "scripts/inspect-board.py"], stdout=log, check=True)
if (mainline_out / "sm7250-oppo-cph2145.dtb").is_file() and (artifacts / "merged-kunlun-20251-v2-mtp-overlay.dtb").is_file():
    with Path("evidence/mainline-dts-check.txt").open("w") as log:
        subprocess.run([sys.executable, "scripts/check-mainline-dts.py"], stdout=log, check=True)
raise SystemExit(status)
