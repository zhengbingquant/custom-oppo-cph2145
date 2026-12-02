#!/bin/bash
# Build and validate the companion out-of-tree Lito DLKM drivers:
#   - vendor/qcom/opensource/data-kernel (rmnet_perf, rmnet_shs)
#   - vendor/qcom/opensource/audio-kernel (Lito ASoC/Q6/Bolero/WCD938x/WSA883x)
#   - vendor/oplus/kernel_4.19/audio (tfa98xx-v6, ak4376, sia81xx, audio_extend)
#   - vendor/qcom/opensource/wlan/qcacld-3.0 (qca_cld3_wlan)
set -eu -o pipefail
cd "${WORK:-$HOME/cph2145}"
export PATH="$HOME/android-tools:$PATH"
export ARCH=arm64 CROSS_COMPILE=aarch64-linux-android- CLANG_TRIPLE=aarch64-linux-gnu-
export KBUILD_BUILD_USER=local KBUILD_BUILD_HOST=offline
export KBUILD_BUILD_TIMESTAMP='Sun Oct 12 13:07:42 CST 2025'
while IFS='=' read -r key val; do
    [[ -n "$key" && "$key" != \#* ]] && export "$key=$val"
done < kernel/msm-4.19/oplus_native_features.mk

cc=${STOCK_CC:-clang}
kcflags=""
if [[ $("$cc" -dumpversion) == 14.* ]]; then
    # Clang 14 defaults to DWARF-5 and promotes newer warnings (-Wunused-but-set-variable,
    # -Wvla-extension, -Wstrict-prototypes) under DLKM Kbuilds' -Werror.
    kcflags="-gdwarf-4 -Wno-error=unused-but-set-variable -Wno-error=vla-extension -Wno-error=strict-prototypes"
fi
kmake() {
    make -C kernel/msm-4.19 O="$PWD/kbuild" CC="$cc" KCFLAGS="$kcflags" -j"${JOBS:-8}" "$@"
}

export OUT="$PWD/dlkm-out"
KO_DIR="$OUT/ko"
rm -rf "$KO_DIR"
mkdir -p "$KO_DIR"
LOG="$PWD/result/dlkm-build.log"
: > "$LOG"
UNDEF_LOG="$OUT/final-modpost.log"
: > "$UNDEF_LOG"

echo "=== 1. data-kernel (rmnet_perf, rmnet_shs) ===" >> "$LOG"
DATA_ROOT="$PWD/vendor/qcom/opensource/data-kernel/drivers/rmnet"
for pair in "perf:RMNET_PERF=m" "shs:MODNAME=rmnet_shs"; do
    sub="${pair%%:*}"
    opt="${pair##*:}"
    step="$OUT/data-${sub}.log"
    kmake M="$DATA_ROOT/$sub" RMNET_SHS_ROOT="$DATA_ROOT/shs" "$opt" modules > "$step" 2>&1
    cat "$step" >> "$LOG"
    cat "$step" >> "$UNDEF_LOG"
done
cp -f "$DATA_ROOT"/perf/*.ko "$DATA_ROOT"/shs/*.ko "$KO_DIR/"

echo "=== 2. audio-kernel core + codecs (Lito) ===" >> "$LOG"
AUDIO_ROOT="$PWD/vendor/qcom/opensource/audio-kernel"
OPLUS_AUDIO="$PWD/vendor/oplus/kernel_4.19/audio"
declare -A MODNAMES=(
    [soc]=pinctrl_lpi_dlkm
    [ipc]=apr_dlkm
    [dsp]=q6_dlkm
    [dsp/codecs]=native_dlkm
    [asoc/codecs]=wcd_core_dlkm
    [asoc/codecs/bolero]=bolero_cdc_dlkm
    [asoc/codecs/wcd938x]=wcd938x_dlkm
    [asoc/codecs/wcd937x]=wcd937x_dlkm
    [asoc/codecs/wsa883x]=wsa883x_dlkm
    [asoc]=machine_dlkm
)
# Build soc before ipc/dsp and OPLUS audio codecs (sia81xx) before asoc so
# snd_event_* and soc_sia81xx_* symbols resolve cleanly.
AUDIO_BASE=(soc ipc dsp dsp/codecs asoc/codecs asoc/codecs/bolero asoc/codecs/wcd938x asoc/codecs/wcd937x asoc/codecs/wsa883x)
OPLUS_PAIRS=(
    "codecs/tfa98xx-v6:tfa98xx-v6_dlkm"
    "codecs/ak4376:ak4376_dlkm"
    "codecs/sia81xx:sia81xx_dlkm"
    "driver:audio_extend_dlkm"
)
SYMVERS_ALL=()
for sub in "${AUDIO_BASE[@]}" asoc; do
    mkdir -p "$OUT/obj/vendor/qcom/opensource/audio-kernel/$sub"
    touch "$OUT/obj/vendor/qcom/opensource/audio-kernel/$sub/Module.symvers"
    SYMVERS_ALL+=("$OUT/obj/vendor/qcom/opensource/audio-kernel/$sub/Module.symvers")
done
for pair in "${OPLUS_PAIRS[@]}"; do
    sub="${pair%%:*}"
    mkdir -p "$OUT/obj/vendor/oplus/kernel_4.19/audio/$sub"
    touch "$OUT/obj/vendor/oplus/kernel_4.19/audio/$sub/Module.symvers"
    SYMVERS_ALL+=("$OUT/obj/vendor/oplus/kernel_4.19/audio/$sub/Module.symvers")
done
EXTRA_SYMS="${SYMVERS_ALL[*]}"

NEED_PASS2=()
for sub in "${AUDIO_BASE[@]}"; do
    step="$OUT/audio-${sub//\//-}.log"
    echo "--- audio-kernel/$sub ---" >> "$LOG"
    kmake M="$AUDIO_ROOT/$sub" AUDIO_ROOT="$AUDIO_ROOT" MODNAME="${MODNAMES[$sub]}" \
        BOARD_PLATFORM=lito CONFIG_SND_SOC_LITO=m OUT="$OUT" \
        KBUILD_EXTRA_SYMBOLS="$EXTRA_SYMS" modules > "$step" 2>&1
    cp -f "$AUDIO_ROOT/$sub/Module.symvers" "$OUT/obj/vendor/qcom/opensource/audio-kernel/$sub/Module.symvers"
    cat "$step" >> "$LOG"
    if grep -q "undefined!" "$step"; then
        NEED_PASS2+=("$AUDIO_ROOT/$sub:${MODNAMES[$sub]}:$OUT/obj/vendor/qcom/opensource/audio-kernel/$sub/Module.symvers")
    else
        cat "$step" >> "$UNDEF_LOG"
    fi
done

echo "=== 3. OPLUS audio codec & extend DLKMs ===" >> "$LOG"
for pair in "${OPLUS_PAIRS[@]}"; do
    sub="${pair%%:*}"
    mod="${pair##*:}"
    step="$OUT/oplus-audio-${mod}.log"
    echo "--- oplus/audio/$sub ($mod) ---" >> "$LOG"
    kmake M="$OPLUS_AUDIO/$sub" AUDIO_ROOT="$AUDIO_ROOT" MODNAME="$mod" \
        BOARD_PLATFORM=lito CONFIG_SND_SOC_LITO=m OUT="$OUT" \
        KBUILD_EXTRA_SYMBOLS="$EXTRA_SYMS" modules > "$step" 2>&1
    cp -f "$OPLUS_AUDIO/$sub/Module.symvers" "$OUT/obj/vendor/oplus/kernel_4.19/audio/$sub/Module.symvers"
    cat "$step" >> "$LOG"
    if grep -q "undefined!" "$step"; then
        NEED_PASS2+=("$OPLUS_AUDIO/$sub:$mod:$OUT/obj/vendor/oplus/kernel_4.19/audio/$sub/Module.symvers")
    else
        cat "$step" >> "$UNDEF_LOG"
    fi
done

echo "=== 4. audio-kernel/asoc (machine_dlkm / platform_dlkm) ===" >> "$LOG"
step="$OUT/audio-asoc.log"
kmake M="$AUDIO_ROOT/asoc" AUDIO_ROOT="$AUDIO_ROOT" MODNAME="${MODNAMES[asoc]}" \
    BOARD_PLATFORM=lito CONFIG_SND_SOC_LITO=m OUT="$OUT" \
    KBUILD_EXTRA_SYMBOLS="$EXTRA_SYMS" modules > "$step" 2>&1
cp -f "$AUDIO_ROOT/asoc/Module.symvers" "$OUT/obj/vendor/qcom/opensource/audio-kernel/asoc/Module.symvers"
cat "$step" >> "$LOG"
if grep -q "undefined!" "$step"; then
    NEED_PASS2+=("$AUDIO_ROOT/asoc:${MODNAMES[asoc]}:$OUT/obj/vendor/qcom/opensource/audio-kernel/asoc/Module.symvers")
else
    cat "$step" >> "$UNDEF_LOG"
fi

for entry in "${NEED_PASS2[@]}"; do
    IFS=':' read -r dir mod symdest <<< "$entry"
    step="$OUT/pass2-${mod}.log"
    echo "--- pass 2: $dir ($mod) ---" >> "$LOG"
    rm -f "$dir"/*.ko "$dir"/*.mod.c "$dir"/*.mod.o
    kmake M="$dir" AUDIO_ROOT="$AUDIO_ROOT" MODNAME="$mod" \
        BOARD_PLATFORM=lito CONFIG_SND_SOC_LITO=m OUT="$OUT" \
        KBUILD_EXTRA_SYMBOLS="$EXTRA_SYMS" modules > "$step" 2>&1
    cp -f "$dir/Module.symvers" "$symdest"
    cat "$step" >> "$LOG"
    cat "$step" >> "$UNDEF_LOG"
done

find "$AUDIO_ROOT" -name '*.ko' -exec cp -f {} "$KO_DIR/" \;
for pair in "${OPLUS_PAIRS[@]}"; do
    sub="${pair%%:*}"
    cp -f "$OPLUS_AUDIO/$sub"/*.ko "$KO_DIR/"
done

echo "=== 5. wlan/qcacld-3.0 (qca_cld3_wlan) ===" >> "$LOG"
WLAN_ROOT="$PWD/vendor/qcom/opensource/wlan/qcacld-3.0"
step="$OUT/wlan-qcacld.log"
kmake M="$WLAN_ROOT" \
    WLAN_ROOT="$WLAN_ROOT" \
    WLAN_COMMON_ROOT="../qca-wifi-host-cmn" \
    WLAN_COMMON_INC="$PWD/vendor/qcom/opensource/wlan/qca-wifi-host-cmn" \
    WLAN_FW_API="$PWD/vendor/qcom/opensource/wlan/fw-api" \
    WLAN_PROFILE=default \
    MODNAME=qca_cld3_wlan \
    BOARD_PLATFORM=lito \
    CONFIG_QCA_CLD_WLAN=m \
    modules > "$step" 2>&1
cat "$step" >> "$LOG"
cat "$step" >> "$UNDEF_LOG"
cp -f "$WLAN_ROOT"/*.ko "$KO_DIR/"

if grep -q "undefined!" "$UNDEF_LOG"; then
    echo "ERROR: Unresolved symbols in final DLKM modpost:" >&2
    grep "undefined!" "$UNDEF_LOG" >&2
    exit 1
fi

CHECK="$PWD/result/dlkm-check.txt"
: > "$CHECK"
MODINFO=$(command -v modinfo || echo /sbin/modinfo)
expected_vermagic="4.19.157-perf SMP preempt mod_unload modversions aarch64"
count=0
for ko in $(find "$KO_DIR" -maxdepth 1 -name '*.ko' | sort); do
    count=$((count + 1))
    mach=$(readelf -h "$ko" | awk '/Machine:/ {print $2}')
    vm=$("$MODINFO" -F vermagic "$ko" | xargs)
    if [ "$mach" != "AArch64" ] || [ "$vm" != "$expected_vermagic" ]; then
        echo "DLKM check failed for $ko: machine=$mach vermagic=$vm" >&2
        exit 1
    fi
    {
        "$MODINFO" "$ko"
        sha256sum "$ko"
    } >> "$CHECK"
done
echo "Verified $count companion DLKMs (AArch64, vermagic OK, 0 unresolved symbols)"
