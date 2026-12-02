#!/bin/bash
# Compile representative ARM64 code while the exact vendor compiler is unavailable.
set -eu -o pipefail
base=${WORK:-"$HOME/cph2145"}
cd "$base"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-android- CLANG_TRIPLE=aarch64-linux-gnu-
export PATH="$HOME/android-tools:$PATH"
export KBUILD_BUILD_USER=local KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP='Sun Oct 12 13:07:42 CST 2025'
: > result/arm64-probe.log
for target in arch/arm64/kernel/head.o init/main.o; do
    make -C kernel/msm-4.19 O="$base/kbuild" CC=clang KCFLAGS=-gdwarf-4 -j4 \
        "$target" >> result/arm64-probe.log 2>&1
done
for f in arch/arm64/kernel/head.o init/main.o arch/arm64/kernel/vdso/vgettimeofday.o; do
    readelf -h "$base/kbuild/$f" | grep -E 'Class:|Machine:|Type:'
    sha256sum "$base/kbuild/$f"
done >> result/arm64-probe.log
