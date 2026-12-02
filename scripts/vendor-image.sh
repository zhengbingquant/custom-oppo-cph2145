#!/bin/bash
# Build the development Image with the extracted config and archived binutils.
set -eu -o pipefail
scripts=$(dirname "$(realpath "$0")")
cd "${WORK:-$HOME/cph2145}"
export PATH="$HOME/android-tools:$PATH"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-android- CLANG_TRIPLE=aarch64-linux-gnu-
export KBUILD_BUILD_USER=local KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP='Sun Oct 12 13:07:42 CST 2025'
# Replicate OPPO's buildkernel.sh sourcing of oplus_native_features.sh so
# sub-Makefiles (UFS, net, mm) receive the Soong-generated product flags.
while IFS='=' read -r key val; do
    [[ -n "$key" && "$key" != \#* ]] && export "$key=$val"
done < kernel/msm-4.19/oplus_native_features.mk
cc=${STOCK_CC:-clang}
flags=()
if [[ $("$cc" -dumpversion) == 14.* ]]; then
    python3 "$scripts/vendor-compat.py" "$PWD"
    flags+=(KCFLAGS=-gdwarf-4)
    # Keep the original charger source and emit its two legacy prototype warnings.
    flags+=(CFLAGS_oplus_battery_msm7250_R.o=-Wno-error=strict-prototypes)
fi
make -C kernel/msm-4.19 O="$PWD/kbuild" CC="$cc" "${flags[@]}" \
    -j"${JOBS:-8}" Image modules > result/development-image.log 2>&1
if [ -s kbuild/vmlinux.o ]; then
    (cd kbuild && ./scripts/mod/modpost -m -a -o /dev/null vmlinux.o) \
        > result/section-mismatches.txt 2>&1 || true
fi
