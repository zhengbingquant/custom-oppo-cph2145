#!/bin/bash
# Preprocess and compile the upstream-shaped SM7250 board DTS against
# offline validation stubs and require zero DTC warnings.
set -eu -o pipefail
base=${WORK:-"$HOME/cph2145"}
src=${MAINLINE:-"$HOME/mainline"}
out="$base/result/mainline"
mkdir -p "$out"
cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
    -I "$src/stubs" "$src/sm7250-oppo-cph2145.dts" \
    > "$out/sm7250-oppo-cph2145.pp.dts"
dtc -I dts -O dtb -W no-unit_address_vs_reg \
    -o "$out/sm7250-oppo-cph2145.dtb" \
    "$out/sm7250-oppo-cph2145.pp.dts" \
    2> "$out/sm7250-oppo-cph2145.warnings"
if [ -s "$out/sm7250-oppo-cph2145.warnings" ]; then
    cat "$out/sm7250-oppo-cph2145.warnings" >&2
    exit 1
fi
sha256sum "$out/sm7250-oppo-cph2145.dtb"
