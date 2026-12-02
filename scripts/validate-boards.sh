#!/bin/bash
# Build both bases. The Windows checker resolves each overlay with OPPO libfdt.
set -eu -o pipefail
base=${WORK:-"$HOME/cph2145"}
d="$base/vendor/qcom/proprietary/devicetree-4.19"
r="$base/result"
for name in lito lito-v2; do
    cpp -nostdinc -undef -D__DTS__ -x assembler-with-cpp \
        -I "$base/kernel/msm-4.19/include" -I "$d" "$d/oplus/$name.dts" > "$r/$name.pp.dts"
    dtc -@ -I dts -O dtb -o "$r/$name.dtb" "$r/$name.pp.dts" 2>"$r/$name.warnings"
done
sha256sum "$r/lito.dtb" "$r/lito-v2.dtb"
