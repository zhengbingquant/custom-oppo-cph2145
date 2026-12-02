#!/bin/bash
# Run on a Linux filesystem. The read-only seed contains both release archives.
set -eu -o pipefail
scripts=$(dirname "$(realpath "$0")")
base=${WORK:-"$HOME/cph2145"}
seed=${SEED:-/mnt/cph2145}
mkdir -p "$base/kernel/msm-4.19" "$base/result"
cd "$base"
if [ ! -f .source-ready ]; then
    tar -xzf "$seed/kernel.tgz" -C kernel/msm-4.19 --strip-components=1
    tar -xzf "$seed/vendor.tgz" --strip-components=1
    touch .source-ready
fi
k="$base/kernel/msm-4.19"
d="$base/vendor/qcom/proprietary/devicetree-4.19"
r="$base/result"
export PATH="$HOME/android-tools:$PATH"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-android- CLANG_TRIPLE=aarch64-linux-gnu-
: > "$r/overlay-selectors.txt"
{
    "${STOCK_CC:-clang}" --version
    "${CROSS_COMPILE}ld" --version
    dtc -v
    sha256sum "$seed/stock.config"
    head -n 6 "$k/Makefile"
} > "$r/toolchain.txt"
for src in "$d"/oplus/kunlun-20251*.dts; do
    name=$(basename "$src" .dts)
    cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
        -I "$k/include" -I "$d/include" -I "$d" "$src" > "$r/$name.pp.dts"
    dtc -@ -I dts -O dtb -o "$r/$name.dtbo" "$r/$name.pp.dts" 2>"$r/$name.warnings"
    {
        printf '%s ' "$name"
        fdtget -tu "$r/$name.dtbo" / oplus,dtsi_no
        fdtget -tu "$r/$name.dtbo" / oplus,pcb_range
        fdtget -tu "$r/$name.dtbo" / qcom,msm-id || true
    } >> "$r/overlay-selectors.txt"
done
out="$base/kbuild"
mkdir -p "$out"
cp "$seed/stock.config" "$out/.config"
export KBUILD_BUILD_USER=local KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP='Sun Oct 12 13:07:42 CST 2025'
while IFS='=' read -r key val; do
    [[ -n "$key" && "$key" != \#* ]] && export "$key=$val"
done < "$k/oplus_native_features.mk"
make -C "$k" O="$out" CC="${STOCK_CC:-clang}" olddefconfig >"$r/configure.log" 2>&1
python3 "$k/scripts/diffconfig" "$seed/stock.config" "$out/.config" > "$r/config-delta.txt"
bash "$scripts/vendor-image.sh"
