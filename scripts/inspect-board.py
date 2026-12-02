"""Extract a structured hardware inventory from the compiled CPH2145 merged DTBs."""
import hashlib
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[1]
VENDOR = ROOT / "out/vendor"


def parse_fdt(blob):
    magic, _, off_struct, off_strings, _, _, _, _, sz_strings, sz_struct = struct.unpack_from(">10I", blob, 0)
    if magic != 0xD00DFEED:
        raise ValueError("Invalid flattened device tree magic")
    strings = blob[off_strings:off_strings + sz_strings]
    pos, end = off_struct, off_struct + sz_struct
    stack, nodes = [], {}
    while pos < end:
        tok, = struct.unpack_from(">I", blob, pos)
        pos += 4
        if tok == 1:
            nul = blob.index(b"\0", pos)
            name = blob[pos:nul].decode("ascii", "replace")
            pos = (nul + 4) & ~3
            path = "/" if not stack else ("/" + name if stack == ["/"] else stack[-1] + "/" + name)
            stack.append(path)
            nodes.setdefault(path, {})
        elif tok == 2:
            stack.pop()
        elif tok == 3:
            plen, nameoff = struct.unpack_from(">II", blob, pos)
            pos += 8
            key = strings[nameoff:strings.index(b"\0", nameoff)].decode("ascii", "replace")
            nodes[stack[-1]][key] = blob[pos:pos + plen]
            pos = (pos + plen + 3) & ~3
        elif tok == 9:
            break
    return nodes


def strs(raw):
    return [s.decode("ascii", "replace") for s in raw.rstrip(b"\0").split(b"\0") if s]


def u32s(raw):
    return [struct.unpack_from(">I", raw, i)[0] for i in range(0, len(raw) - 3, 4)]


def is_enabled(nodes, path):
    st = strs(nodes.get(path, {}).get("status", b"okay\0"))
    return not st or st[0] not in ("disabled", "disable")


def main():
    variants = [
        "kunlun-20251-v2-mtp-overlay",
        "kunlun-20251_t0-v2-mtp-overlay",
        "kunlun-20251-mtp-overlay",
        "kunlun-20251_t0-mtp-overlay",
    ]
    parsed = {}
    print("CPH2145 compiled merged device tree inventory")
    print("=" * 45)
    for stem in variants:
        name = f"merged-{stem}.dtb"
        blob = (VENDOR / name).read_bytes()
        dtbo = parse_fdt((VENDOR / f"{stem}.dtbo").read_bytes())["/"]
        parsed[name] = parse_fdt(blob)
        root = parsed[name]["/"]
        print(f"  {name}: {len(blob)} bytes, {len(parsed[name])} nodes, sha256={hashlib.sha256(blob).hexdigest()[:16]}...")
        print(f"    model={strs(root.get('model', b''))} overlay_dtsi_no={u32s(dtbo.get('oplus,dtsi_no', b''))} "
              f"overlay_pcb_range={u32s(dtbo.get('oplus,pcb_range', b''))} overlay_msm_id={u32s(dtbo.get('qcom,msm-id', b''))}")

    v2 = parsed["merged-kunlun-20251-v2-mtp-overlay.dtb"]
    t0v2 = parsed["merged-kunlun-20251_t0-v2-mtp-overlay.dtb"]
    phandles = {
        struct.unpack(">I", p["phandle"])[0]: path
        for path, p in v2.items() if "phandle" in p and len(p["phandle"]) == 4
    }

    print("\nLeading candidate (kunlun-20251-v2 on lito-v2):")
    print("  chosen.bootargs:", strs(v2.get("/chosen", {}).get("bootargs", b"")))

    print("\nUART, storage, USB, GPU, wireless, biometrics:")
    for path, props in sorted(v2.items()):
        if not is_enabled(v2, path):
            continue
        compat = strs(props.get("compatible", b""))
        is_direct_node = path.count("/") <= 3 and any(path.startswith(prefix) for prefix in (
            "/soc/qcom,qup_uart@", "/soc/ufshc@", "/soc/ssusb@", "/soc/qcom,kgsl-3d0@",
            "/soc/bt_wcn", "/soc/qcom,icnss@", "/soc/goodix_fp", "/soc/oplus_fp_common",
            "/soc/gpio_keys/"
        ))
        is_child_interest = path.startswith(("/soc/ssusb@a600000/dwc3@", "/soc/oplus_fp_common/", "/soc/gpio_keys/"))
        if is_direct_node or is_child_interest:
            extra = ""
            if "label" in props:
                extra = f" label={strs(props['label'])}"
            if "linux,code" in props and len(props["linux,code"]) == 4:
                extra += f" code={struct.unpack('>I', props['linux,code'])[0]}"
            print(f"  {path}: {compat}{extra}")

    print("\nPrimary display panel:")
    dsi_p = v2.get("/soc/qcom,dsi-display-primary", {})
    if "qcom,dsi-default-panel" in dsi_p and len(dsi_p["qcom,dsi-default-panel"]) == 4:
        panel_path = phandles.get(struct.unpack(">I", dsi_p["qcom,dsi-default-panel"])[0])
        if panel_path:
            pprops = v2[panel_path]
            print(f"  {panel_path}: {strs(pprops.get('qcom,mdss-dsi-panel-name', b''))}")
            for sub, sprops in sorted(v2.items()):
                if sub.startswith(panel_path + "/qcom,mdss-dsi-display-timings/") and "qcom,mdss-dsi-panel-width" in sprops:
                    w = struct.unpack(">I", sprops["qcom,mdss-dsi-panel-width"])[0]
                    h = struct.unpack(">I", sprops["qcom,mdss-dsi-panel-height"])[0]
                    fps = struct.unpack(">I", sprops["qcom,mdss-dsi-panel-framerate"])[0]
                    print(f"    {sub.split('/')[-1]}: {w}x{h} @ {fps}Hz")

    print("\nActive I2C/SPI peripherals:")
    for path, props in sorted(v2.items()):
        parts = path.split("/")
        if len(parts) == 4 and (parts[2].startswith("i2c@") or parts[2].startswith("spi@")):
            if is_enabled(v2, path) and is_enabled(v2, "/".join(parts[:3])):
                print(f"  {path}: {strs(props.get('compatible', b''))}")

    print("\nPMICs on SPMI:")
    for path, props in sorted(v2.items()):
        parts = path.split("/")
        if len(parts) == 4 and parts[2].startswith("qcom,spmi@") and is_enabled(v2, path):
            subs = [
                p.split("/")[-1] for p in sorted(v2)
                if p.startswith(path + "/") and p.count("/") == 4 and is_enabled(v2, p)
            ]
            print(f"  {path}: {strs(props.get('compatible', b''))} -> {', '.join(subs)}")

    print("\nKey reserved-memory regions (static):")
    for path, props in sorted(v2.items()):
        if path.startswith("/reserved-memory/") and len(props.get("reg", b"")) == 16:
            addr, sz = struct.unpack(">QQ", props["reg"])
            print(f"  {path.split('/')[-1]}: 0x{addr:08x} + 0x{sz:x} ({sz // 1024} KiB)")

    print("\nStructural differences vs kunlun-20251_t0-v2 (PCB 0..22):")
    only_v2 = [p for p in sorted(set(v2) - set(t0v2)) if "/strategy_" not in p]
    only_t0 = sorted(set(t0v2) - set(v2))
    print("  Added in v2 (PCB 22..54):", only_v2)
    print("  Only in t0-v2 (PCB 0..22):", only_t0)


if __name__ == "__main__":
    main()
