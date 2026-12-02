"""Extract and decode Samsung AMS643YE01 MIPI-DSI DCS command sequences from compiled vendor DTB."""
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[1]


def parse_fdt(blob):
    magic, _, off_struct, off_strings, _, _, _, _, sz_strings, sz_struct = struct.unpack_from(">10I", blob, 0)
    if magic != 0xD00DFEED:
        raise ValueError("Invalid FDT magic")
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


def decode_qcom_dcs(raw):
    """Decode Qualcomm qcom,mdss-dsi-*-command packet stream.
    Header per command (7 bytes): dtype, last, vc, ack, wait_ms, dlen_hi, dlen_lo.
    """
    cmds = []
    pos = 0
    while pos + 7 <= len(raw):
        dtype, last, vc, ack, wait_ms, dlen = struct.unpack_from(">BBBBBH", raw, pos)
        pos += 7
        payload = raw[pos:pos + dlen]
        pos += dlen
        cmds.append((dtype, wait_ms, payload))
    if pos != len(raw):
        raise ValueError(f"Trailing bytes in DCS stream: {len(raw) - pos}")
    return cmds


def main():
    v2 = parse_fdt((ROOT / "out/vendor/merged-kunlun-20251-v2-mtp-overlay.dtb").read_bytes())
    panel = "/soc/qcom,mdss_mdp/qcom,mdss_dsi_oppo20111samsung_ams643ye01_1080_2400_cmd"
    p = v2[panel]
    print("Samsung AMS643YE01 (CPH2145) MIPI-DSI command extraction")
    print("=" * 56)
    print("Panel node:", panel)
    rst = [struct.unpack_from(">I", p["qcom,mdss-dsi-reset-sequence"], i)[0]
           for i in range(0, len(p["qcom,mdss-dsi-reset-sequence"]), 4)]
    print("Reset sequence (level, ms):", rst)
    print("Backlight min/normal_max/max:",
          struct.unpack(">I", p["qcom,mdss-dsi-bl-min-level"])[0],
          struct.unpack(">I", p["qcom,mdss-dsi-bl-normal-max-level"])[0],
          struct.unpack(">I", p["qcom,mdss-dsi-bl-max-level"])[0])

    for tname, fps_label in (("timing@0", "60Hz"), ("timing@1", "90Hz")):
        t = v2[f"{panel}/qcom,mdss-dsi-display-timings/{tname}"]
        print(f"\n--- {tname} ({fps_label}) ---")
        for prop in ("qcom,mdss-dsi-on-command", "qcom,mdss-dsi-off-command",
                     "qcom,mdss-dsi-timing-switch-command",
                     "qcom,mdss-dsi-hbm-on-command", "qcom,mdss-dsi-hbm-off-command"):
            if prop not in t:
                continue
            cmds = decode_qcom_dcs(t[prop])
            print(f"  {prop} ({len(cmds)} commands, {len(t[prop])} bytes):")
            for dtype, wait_ms, payload in cmds:
                hx = ", ".join(f"0x{b:02x}" for b in payload)
                wait = f"  /* wait {wait_ms}ms */" if wait_ms else ""
                print(f"    dtype=0x{dtype:02x}: {hx}{wait}")


if __name__ == "__main__":
    main()
