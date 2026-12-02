CPH2145 native Linux development workspace | 25 November 2026

Boot the ARM64 Linux image on this laptop (Portable Linux 0.3)
  From this directory in PowerShell, using Python 3.11:
    python scripts/guest.py run
  Wait for the arm64# prompt. Try cphctl info, cphctl service list,
  cphctl power, sysdiag, uname -m, lsmod or cat /etc/os-release. Type exit
  to power off cleanly. The prompt belongs to the virtual machine; the
  phone can be unplugged. By default the guest uses modern VirtIO 1.0
  (virtio-mmio.force-legacy=false) with virtio-rng entropy and no disk,
  network adapter or USB passthrough.

  Persistent storage with writable overlayfs (/etc & /opt) and snapshots:
    python scripts/guest.py run --persistent
    python scripts/guest.py test --persistent
  Creates out/state.raw on first use from the 32 MiB ext4 seed, mounts it
  at /state, and mounts writable overlayfs layers on /etc and /opt backed
  by /state/overlay/{etc,opt}/. Persistent settings (hostname, motd,
  whitelisted sysctl.*, httpd.enable) are managed via `cphctl config` and
  `/etc/cph2145.conf`, and `/etc` snapshots/rollbacks are managed via
  `cphctl snapshot create|list|restore <name>`. The automated test proves
  cold-boot persistence of hostname and /opt files, snapshot rollback, and
  clean overlay + ext4 unmount (evidence/state-write.log, state-read.log).

  Isolated virtual networking and local diagnostics HTTP service:
    python scripts/guest.py run --net
    python scripts/guest.py test --net
  Attaches QEMU user-net with restrict=on (no host/internet access), loads
  virtio_net/af_packet, configures eth0 via udhcpc (10.0.2.15), verifies
  gateway reachability (10.0.2.2), and exercises `cphctl service start
  httpd` (loopback 127.0.0.1:8080 serving /health and /status.json) in
  evidence/net-test.log.

  Graphical framebuffer dashboard and virtual input (--gui):
    python scripts/guest.py run --gui [--resolution 540x1200]
    python scripts/guest.py test --gui
  Attaches virtio-gpu-device (default 540x1200 portrait matching CPH2145's
  9:20 aspect ratio), virtio-keyboard-device and virtio-tablet-device,
  loads the verified Alpine DRM/fbdev/virtio-gpu/simpledrm/evdev stack,
  exposes /dev/dri/card0, /dev/fb0 and /dev/input/event0..1, and runs
  /bin/fbui (use `fbui --watch` in interactive GUI runs; `fbui --once`
  verifies deterministic framebuffer CRC32 in evidence/gui-test.log).

Rebuild and test without network access
    python scripts/setup.py --offline
    python scripts/verify-apks.py
    python scripts/guest.py build
    python scripts/guest.py test
    python scripts/guest.py test --persistent
    python scripts/guest.py test --net
    python scripts/guest.py test --gui
    python scripts/bootimg.py test
    python scripts/check-mainline-dts.py
    python scripts/check-panel-driver.py
  On a new Windows x64 host with Python 3.11 and curl.exe, omit --offline
  once to populate cache/. The optional Alpine package-signature check uses
  OpenSSL from Git for Windows. Cached release files are pinned by SHA-256
  in sources.lock. Setup extracts binaries into tools/ with no MSI install.
  For the Linux Kbuild VM, add --vendor to setup.py.

What booted
  QEMU 11.1.0, machine virt-11.1, Cortex-A57, TCG, 1 CPU, 256 MiB RAM,
  modern VirtIO 1.0 MMIO. out/Image is the raw ARM64 Linux 6.12.119-0-virt
  kernel extracted from a verified Alpine binary package.
  out/initramfs.cpio.gz is project-built. guest/init.c, guest/sysdiag.c,
  guest/cphctl.c and guest/fbui.c compile as static AArch64 ELFs with Zig
  0.14.1/musl (-Wall -Wextra -Werror -Wl,--build-id=none). BusyBox
  1.37.0-r20 supplies 102 verified applets alongside 30 RSA-verified
  kernel modules (storage, ext4, overlayfs, RNG, networking, DRM/fbdev,
  virtio-gpu, simpledrm, evdev). See docs/portable-os-architecture.txt for
  the full OS design and SM7250 transition path.

Recorded tests
  All five guest suites (arm64-serial.log, state-write.log, state-read.log,
  net-test.log, gui-test.log) pass cleanly. Two independent builds with
  fresh Zig cache directories reproduced all six SHA-256 hashes (Image,
  initramfs.cpio.gz, init, sysdiag, cphctl, fbui; see
  evidence/rebuild-sha256.txt). scripts/bootimg.py packs and round-trip
  verifies unsigned offline development images (out/vendor/cph2145-dev-boot.img
  header v2 and out/vendor/cph2145-dev-dtbo.img containing all 4 compiled
  project-20251 overlays; see evidence/vendor/bootimg-check.txt) and also
  provides inspect-boot / inspect-dtbo tools for auditing any future
  authentic stock images (including DTBO entry 28).

Handset research, mainline prep and vendor compilation
  docs/portable-os-architecture.txt documents Portable Linux 0.3, cphctl,
  fbui, overlayfs/snapshots and the QEMU-to-SM7250 hardware bring-up path.
  docs/recovery-and-eligibility.txt records recovery by failure mode, exact
  firmware-region identifiers, OTA verification and an unsent OPPO inquiry.
  docs/vendor-results.txt records source compatibility, strict-modpost
  vendor kernel Image + 42 verified modules (6 in-tree + 36 companion DLKMs)
  and offline Android boot/DTBO packaging results.
  docs/mainline-bringup.txt, mainline/sm7250-oppo-cph2145.dts and
  mainline/drivers/panel-samsung-ams643ye01.c record the expanded zero-
  warning SM7250 board description and Samsung AMS643YE01 DRM panel driver
  (cross-checked against the compiled vendor DTB by check-mainline-dts.py
  and check-panel-driver.py, with fast-charging hardware protections kept
  strictly disabled).
  CPH2145-development-roadmap.txt retains the original read-only inventory
  and bring-up milestones.

  For Linux-only Kbuild tasks, this project includes a separate Debian 12
  x86_64 QEMU VM (tools/builder/, SSH 127.0.0.1:22245, WHPX EPYC default
  or `python scripts/builder.py tcg` on other hosts):
    python scripts/setup.py --vendor --offline
    python scripts/builder.py
    python scripts/vendor.py          # add --provision once on a fresh disk
  Shut down cleanly when done:
    ssh -p 22245 -i tools/builder/ssh-key -o UserKnownHostsFile=tools/builder/known_hosts builder@127.0.0.1 "sudo poweroff"

  Project scripts operate strictly offline on emulator files and Linux
  sources; they contain no handset flashing or security-bypass steps.
