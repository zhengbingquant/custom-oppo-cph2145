"""Build a deterministic ARM64 initramfs, launch a console/GUI, or exercise it over serial."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import tarfile
import tempfile
import zlib

ROOT = Path(__file__).resolve().parents[1]
os.chdir(ROOT)
OUT = Path("out")
KERNEL = OUT / "Image"
RAMDISK = OUT / "initramfs.cpio.gz"
QEMU = Path("tools/qemu/qemu-system-aarch64.exe")
ZIG = Path("tools/zig/ziglang/zig.exe")

APPLETS = sorted({
    "sh", "ash", "cat", "cp", "mv", "rm", "mkdir", "rmdir", "ln", "ls", "stat",
    "chmod", "chown", "touch", "dd", "sync", "df", "du", "mount", "umount",
    "lsmod", "insmod", "rmmod", "uname", "hostname", "id", "whoami", "ps", "top",
    "kill", "killall", "pidof", "free", "uptime", "dmesg", "sysctl", "env",
    "printenv", "echo", "printf", "test", "[", "expr", "true", "false", "sleep",
    "usleep", "date", "head", "tail", "cut", "sort", "uniq", "tr", "wc", "grep",
    "egrep", "fgrep", "sed", "awk", "find", "xargs", "diff", "cmp", "tee", "tar",
    "gzip", "gunzip", "zcat", "sha256sum", "md5sum", "hexdump", "strings", "vi",
    "more", "less", "basename", "dirname", "mktemp", "readlink", "realpath",
    "seq", "stty", "tty", "timeout", "watch", "fbset",
    "ip", "ifconfig", "route", "ping", "udhcpc", "nc", "wget", "nslookup",
    "syslogd", "klogd", "mdev", "poweroff", "reboot", "clear", "reset",
})

ETC_FILES = {
    "etc/os-release": (
        0o644,
        b'NAME="CPH2145 Portable Linux"\n'
        b'ID=cph2145-linux\n'
        b'VERSION_ID="0.3"\n'
        b'PRETTY_NAME="CPH2145 Portable Linux 0.3 (AArch64)"\n',
    ),
    "etc/hostname": (0o644, b"cph2145-linux\n"),
    "etc/hosts": (0o644, b"127.0.0.1 localhost cph2145-linux\n::1 localhost\n"),
    "etc/passwd": (0o644, b"root:x:0:0:root:/root:/bin/sh\n"),
    "etc/group": (0o644, b"root:x:0:\ntty:x:5:\n"),
    "etc/cph2145.conf": (
        0o644,
        b"# CPH2145 Portable Linux persistent configuration\n"
        b"hostname=cph2145-linux\n"
        b"httpd.enable=0\n",
    ),
    "etc/services.d/syslogd": (
        0o644,
        b"desc=BusyBox system logger\n"
        b"cmd=/bin/syslogd -n -O /run/syslog -s 64\n"
        b"pidfile=/run/syslogd.pid\n"
        b"logfile=/run/syslogd.log\n",
    ),
    "etc/services.d/klogd": (
        0o644,
        b"desc=BusyBox kernel logger\n"
        b"cmd=/bin/klogd -n\n"
        b"pidfile=/run/klogd.pid\n"
        b"logfile=/run/klogd.log\n",
    ),
    "etc/services.d/httpd": (
        0o644,
        b"desc=Loopback diagnostics HTTP server (127.0.0.1:8080)\n"
        b"cmd=/bin/cphctl httpd 127.0.0.1 8080\n"
        b"pidfile=/run/httpd.pid\n"
        b"logfile=/run/httpd.log\n",
    ),
    "etc/profile": (
        0o644,
        b"export PATH=/bin:/sbin:/usr/bin:/usr/sbin\n"
        b"export PS1='arm64# '\n",
    ),
    "etc/udhcpc.script": (
        0o755,
        b"#!/bin/sh\n"
        b"case \"$1\" in\n"
        b"  deconfig)\n"
        b"    ip addr flush dev \"$interface\"\n"
        b"    ip link set \"$interface\" up\n"
        b"    ;;\n"
        b"  bound|renew)\n"
        b"    ip addr flush dev \"$interface\"\n"
        b"    ip addr add \"$ip/$mask\" dev \"$interface\"\n"
        b"    if [ -n \"$router\" ]; then\n"
        b"      for r in $router; do ip route replace default via \"$r\" dev \"$interface\"; break; done\n"
        b"    fi\n"
        b"    if [ -n \"$dns\" ]; then\n"
        b"      : > /run/resolv.conf\n"
        b"      for d in $dns; do echo \"nameserver $d\" >> /run/resolv.conf; done\n"
        b"    fi\n"
        b"    ;;\n"
        b"esac\n",
    ),
    "etc/rc.boot": (
        0o755,
        b"#!/bin/sh\n"
        b"mode=\"$1\"\n"
        b"net=\"$2\"\n"
        b"gui=\"$3\"\n"
        b"ip link set lo up\n"
        b"ip addr add 127.0.0.1/8 dev lo 2>/dev/null || true\n"
        b"cphctl config apply >/dev/null 2>&1 || true\n"
        b"cphctl service start syslogd >/dev/null 2>&1 || true\n"
        b"cphctl service start klogd >/dev/null 2>&1 || true\n"
        b"if [ \"$net\" = \"net\" ]; then\n"
        b"  ip link set eth0 up\n"
        b"  udhcpc -n -q -t 5 -T 1 -s /etc/udhcpc.script -i eth0 >/run/udhcpc.log 2>&1 || true\n"
        b"fi\n"
        b"if [ \"$gui\" = \"gui\" ] && [ -e /dev/fb0 ]; then\n"
        b"  fbui --once >/run/fbui-boot.log 2>&1 || true\n"
        b"fi\n",
    ),
}

MODULES = (
    # Virtio bus, storage, filesystem, overlayfs, RNG, networking
    "virtio_mmio",
    "virtio_blk",
    "crc16",
    "crc32c_generic",
    "mbcache",
    "jbd2",
    "ext4",
    "rng-core",
    "virtio-rng",
    "failover",
    "net_failover",
    "virtio_net",
    "af_packet",
    "overlay",
    # DRM, framebuffer, virtio-gpu, simpledrm (hardware bring-up), evdev input
    "i2c-core",
    "fb",
    "backlight",
    "drm_panel_orientation_quirks",
    "drm",
    "drm_kms_helper",
    "fb_sys_fops",
    "sysimgblt",
    "sysfillrect",
    "syscopyarea",
    "drm_shmem_helper",
    "virtio_dma_buf",
    "virtio-gpu",
    "simpledrm",
    "virtio_input",
    "evdev",
)

GUEST_BINARIES = (
    ("guest/init.c", "init", "init"),
    ("guest/sysdiag.c", "sysdiag", "bin/sysdiag"),
    ("guest/cphctl.c", "cphctl", "bin/cphctl"),
    ("guest/fbui.c", "fbui", "bin/fbui"),
)


def apk_file(package, name):
    with tarfile.open(Path("cache") / package, "r:gz", ignore_zeros=True) as archive:
        return archive.extractfile(name).read()


def zig_build(src, dest):
    subprocess.run([
        ZIG, "cc", "-target", "aarch64-linux-musl", "-static", "-Os",
        "-Wall", "-Wextra", "-Werror", "-s", "-Wl,--build-id=none",
        src, "-o", dest,
    ], check=True)


def build():
    for src, out_name, _ in GUEST_BINARIES:
        zig_build(src, OUT / out_name)

    kernel = apk_file("linux-virt-6.12.119-r0.apk", "boot/vmlinuz-virt")
    if kernel[4:8] == b"zimg" and kernel[24:28] == b"gzip":
        start, size = struct.unpack_from("<II", kernel, 8)
        kernel = zlib.decompress(kernel[start:start + size], wbits=31)
    if kernel[56:60] != b"ARM\x64":
        raise ValueError("Expected a raw ARM64 Linux Image")
    KERNEL.write_bytes(kernel)

    busybox = apk_file("busybox-static-1.37.0-r20.apk", "bin/busybox.static")
    dirs = (
        "bin", "sbin", "usr", "usr/bin", "usr/sbin", "etc", "etc/services.d",
        "opt", "dev", "proc", "sys", "tmp", "run", "root", "mnt", "var",
        "var/log", "state", "modules",
    )
    entries = [(d, stat.S_IFDIR | 0o755, b"") for d in dirs]

    needed = set(MODULES)
    found_mods = {}
    with tarfile.open("cache/linux-virt-6.12.119-r0.apk", ignore_zeros=True) as archive:
        for item in archive:
            name = Path(item.name).name.removesuffix(".ko.gz")
            if name in needed and item.name.endswith(".ko.gz"):
                found_mods[name] = gzip.decompress(archive.extractfile(item).read())
                needed.remove(name)
    if needed:
        raise ValueError(f"Missing kernel modules: {sorted(needed)}")
    for name in MODULES:
        entries.append(("modules/" + name + ".ko", stat.S_IFREG | 0o444, found_mods[name]))

    entries.append(("dev/console", stat.S_IFCHR | 0o600, b""))
    for _, out_name, cpio_path in GUEST_BINARIES:
        entries.append((cpio_path, stat.S_IFREG | 0o755, (OUT / out_name).read_bytes()))
    entries.extend([
        ("bin/busybox", stat.S_IFREG | 0o755, busybox),
        ("etc/resolv.conf", stat.S_IFLNK | 0o777, b"/run/resolv.conf"),
    ])
    for rel, (mode, content) in sorted(ETC_FILES.items()):
        entries.append((rel, stat.S_IFREG | mode, content))
    entries.extend(("bin/" + cmd, stat.S_IFLNK | 0o777, b"busybox") for cmd in APPLETS)
    entries.append(("TRAILER!!!", 0, b""))

    archive = bytearray()
    for ino, (name, mode, data) in enumerate(entries, 1):
        major, minor = (5, 1) if name == "dev/console" else (0, 0)
        fields = [ino, mode, 0, 0, 1, 0, len(data), 0, 0, major, minor, len(name) + 1, 0]
        archive.extend(("070701" + "".join(f"{n:08x}" for n in fields) + name).encode() + b"\0")
        archive.extend(b"\0" * (-len(archive) % 4))
        archive.extend(data)
        archive.extend(b"\0" * (-len(archive) % 4))
    RAMDISK.write_bytes(gzip.compress(archive, compresslevel=9, mtime=0))

    outputs = [KERNEL, RAMDISK] + [OUT / out_name for _, out_name, _ in GUEST_BINARIES]
    for path in outputs:
        print(hashlib.sha256(path.read_bytes()).hexdigest(), path)


def create_disk(path):
    seed = Path("guest/state-seed.ext4.gz").read_bytes()
    if hashlib.sha256(seed).hexdigest() != "4a3aec0d9bcf35b43cb536f2330138e0dfec69fde1838e30405e0bddb70413f7":
        raise ValueError("Invalid state disk template")
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        staged = Path(tmp) / "seed.raw"
        staged.write_bytes(gzip.decompress(seed))
        try:
            os.link(staged, path)
        except FileExistsError:
            pass


def parse_resolution(spec):
    w_s, h_s = spec.lower().split("x", 1)
    w, h = int(w_s), int(h_s)
    if w < 320 or h < 240 or w > 3840 or h > 3840:
        raise ValueError(f"Unsupported resolution: {spec}")
    return w, h


def machine(serial, disk=None, net=False, gui=False, headless=True, resolution="540x1200"):
    extra = ["-global", "virtio-mmio.force-legacy=false", "-device", "virtio-rng-device"]
    init_args = []
    if disk is not None:
        if disk.is_symlink() or not disk.is_file():
            raise ValueError("Expected a regular project state disk")
        with disk.open("rb") as f:
            f.seek(1024)
            superblock = f.read(136)
        if (superblock[56:58] != b"\x53\xef" or
                superblock[104:120].hex() != "c44859a3589a498282efa9123d1d1e2d"):
            raise ValueError("State disk identity mismatch")
        extra.extend(["-drive", f"file={disk},format=raw,if=none,id=state",
                      "-device", "virtio-blk-device,drive=state"])
        init_args.append("persist")
    if net:
        extra.extend(["-netdev", "user,id=net0,restrict=on",
                      "-device", "virtio-net-device,netdev=net0"])
        init_args.append("net")
    else:
        extra.extend(["-nic", "none"])
    if gui:
        w, h = parse_resolution(resolution)
        extra.extend([
            "-device", f"virtio-gpu-device,xres={w},yres={h}",
            "-device", "virtio-keyboard-device",
            "-device", "virtio-tablet-device",
        ])
        init_args.append("gui")
    display_args = ["-display", "none"] if (headless or not gui) else []
    cmdline = "console=ttyAMA0 rdinit=/init"
    if init_args:
        cmdline += " -- " + " ".join(init_args)
    return [QEMU, "-L", "tools/qemu/share", "-machine", "virt-11.1", "-cpu", "cortex-a57",
            "-accel", "tcg", "-m", "256M", "-smp", "1", "-nodefaults",
            *display_args, "-monitor", "none", "-serial", serial, "-no-reboot",
            *extra, "-kernel", KERNEL, "-initrd", RAMDISK, "-append", cmdline]


def test(disk=None, net=False, gui=False, command=b"", expected_extra=(),
         expected_substrings=(), log="arm64-serial.log", check_default_hostname=True,
         resolution="540x1200"):
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(60)
        port = listener.getsockname()[1]
        proc = subprocess.Popen(
            machine(f"tcp:127.0.0.1:{port}", disk=disk, net=net, gui=gui,
                    headless=True, resolution=resolution)
        )
        transcript = bytearray()
        try:
            conn, _ = listener.accept()
            with conn:
                conn.settimeout(60)
                while b"arm64# " not in transcript:
                    buf = conn.recv(8192)
                    if not buf:
                        raise RuntimeError("console closed before shell")
                    transcript.extend(buf)
                base_cmd = (
                    b"uname -m; uname -r; id; cat /proc/1/comm; "
                    b"cat /sys/class/tty/ttyAMA0/dev; grep ^VERSION_ID= /etc/os-release; "
                    b"sysdiag | grep -E '^(===|DT model:|  lo:)'; "
                    b"cphctl info; cphctl power; cphctl service list; "
                    b"echo SHELL_OK; exit\n"
                )
                conn.sendall(command + base_cmd)
                try:
                    while buf := conn.recv(8192):
                        transcript.extend(buf)
                except ConnectionResetError:
                    pass  # QEMU on Windows may reset the serial socket at poweroff.
            text = transcript.decode(errors="replace")
            lines = text.splitlines()
            expected = [
                "aarch64", "6.12.119-0-virt", "init", "204:64",
                'VERSION_ID="0.3"',
                "=== CPH2145 Portable Linux System Diagnostics ===",
                "DT model: linux,dummy-virt",
                "=== CPH2145 System Control Info ===",
                "Power supplies [read-only hardware-protected telemetry]:",
                "SHELL_OK",
                *expected_extra,
            ]
            if check_default_hostname:
                expected.append("Hostname: cph2145-linux")
            for item in expected:
                if item not in lines:
                    raise RuntimeError(f"missing guest output {item!r}")
            for sub in expected_substrings:
                if sub not in text:
                    raise RuntimeError(f"missing expected substring {sub!r}")
            if not any(line.startswith("uid=0(root)") or line.startswith("uid=0 ") for line in lines):
                raise RuntimeError("missing guest id")
            if proc.wait(timeout=15) or b"reboot: Power down" not in transcript:
                raise RuntimeError("guest exited abnormally")
            if disk is not None and b"EXT4-fs (vda): unmounting filesystem" not in transcript:
                raise RuntimeError("persistent filesystem unmount was not observed")
            print(f"PASS ({log}): AArch64 OS 0.3 verified cleanly")
        finally:
            Path("evidence", log).write_bytes(transcript)
            if proc.poll() is None:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("build", "test", "run"))
    parser.add_argument("--persistent", action="store_true", help="mount ext4 disk at /state with overlayfs on /etc & /opt")
    parser.add_argument("--net", action="store_true", help="attach isolated virtio-net (restrict=on)")
    parser.add_argument("--gui", action="store_true", help="attach virtio-gpu framebuffer and virtio input devices")
    parser.add_argument("--resolution", default="540x1200", help="virtio-gpu WxH resolution (default: 540x1200)")
    args = parser.parse_args()
    action = args.action
    OUT.mkdir(exist_ok=True)
    if action == "build":
        build()
    elif action == "test" and args.persistent:
        with tempfile.TemporaryDirectory(dir=OUT) as tmp:
            disk = Path(tmp) / "state.raw"
            create_disk(disk)
            test(
                disk=disk, net=args.net, gui=args.gui, resolution=args.resolution,
                command=(
                    b"echo cold-boot-proof > /state/probe; "
                    b"echo overlay-opt-ok > /opt/marker.txt; "
                    b"cphctl snapshot create baseline; "
                    b"cphctl config set hostname cph2145-custom; "
                    b"cphctl config apply; "
                    b"hostname; "
                ),
                expected_extra=("cph2145-custom", "Storage: state=ext4 overlay_etc=yes overlay_opt=yes"),
                expected_substrings=("snapshot created: /state/snapshots/baseline.tar.gz",),
                log="state-write.log",
                check_default_hostname=False,
            )
            test(
                disk=disk, net=args.net, gui=args.gui, resolution=args.resolution,
                command=(
                    b"hostname; cat /state/probe; cat /opt/marker.txt; "
                    b"cphctl snapshot list; "
                    b"cphctl snapshot restore baseline; "
                    b"hostname; "
                ),
                expected_extra=(
                    "cph2145-custom", "cold-boot-proof", "overlay-opt-ok",
                    "cph2145-linux", "Storage: state=ext4 overlay_etc=yes overlay_opt=yes",
                ),
                expected_substrings=("baseline.tar.gz", "snapshot restored: /state/snapshots/baseline.tar.gz"),
                log="state-read.log",
                check_default_hostname=True,
            )
    elif action == "test" and args.gui:
        w, h = parse_resolution(args.resolution)
        test(
            disk=None, net=args.net, gui=True, resolution=args.resolution,
            command=(
                b"cphctl display; cphctl input; "
                b"fbui --once; "
            ),
            expected_extra=("Graphics: fb0=present drm=present input_events=2",),
            expected_substrings=(
                f"{w}x{h} 32bpp",
                "QEMU Virtio Keyboard",
                "QEMU Virtio Tablet",
                f"FBUI_OK dev=/dev/fb0 res={w}x{h} bpp=32",
            ),
            log="gui-test.log",
        )
    elif action == "test" and args.net:
        test(
            disk=None, net=True, gui=args.gui, resolution=args.resolution,
            command=(
                b"ip -4 addr show dev eth0 | grep -o '10\\.0\\.2\\.15'; "
                b"ping -c 1 -W 2 10.0.2.2 >/dev/null && echo NET_OK; "
                b"cphctl service start httpd; "
                b"wget -qO- http://127.0.0.1:8080/health; "
                b"wget -qO- http://127.0.0.1:8080/status.json; "
                b"cphctl service stop httpd; "
            ),
            expected_extra=("10.0.2.15", "NET_OK", "OK"),
            expected_substrings=('"os":"cph2145-linux"', '"version":"0.3"'),
            log="net-test.log",
        )
    elif action == "test":
        test(
            command=b"cphctl cpu; cphctl thermal; cphctl display; cphctl input; ",
            expected_substrings=("syslogd", "klogd", "running (pid "),
            log="arm64-serial.log",
        )
    else:
        disk = OUT / "state.raw" if args.persistent else None
        if disk is not None and not disk.exists():
            create_disk(disk)
        raise SystemExit(
            subprocess.call(
                machine("stdio", disk=disk, net=args.net, gui=args.gui,
                        headless=False, resolution=args.resolution)
            )
        )
