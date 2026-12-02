"""Inspect and deterministically package Android boot.img (v0-v4) and dtbo.img images.

All generated images are UNSIGNED offline development artifacts for format
verification and future unlocked-hardware bring-up; they must never be flashed
to a locked device.
"""
import argparse
import gzip
import hashlib
from pathlib import Path
import struct

ROOT = Path(__file__).resolve().parents[1]
BOOT_MAGIC = b"ANDROID!"
DT_TABLE_MAGIC = 0xD7B7AB1E
FDT_MAGIC = 0xD00DFEED
PAGE_SIZE = 4096

# Standard Qualcomm SM7250 / Lito boot image v2 load addresses.
SM7250_KERNEL_ADDR = 0x00008000
SM7250_RAMDISK_ADDR = 0x01000000
SM7250_SECOND_ADDR = 0x00000000
SM7250_TAGS_ADDR = 0x00000100
SM7250_DTB_ADDR = 0x01F00000
BOOT_HDR_V2_SIZE = 1660

DEV_CMDLINE = (
    "earlycon=msm_geni_serial,0x888000 console=ttyMSM0,115200n8 "
    "rdinit=/init"
)


def align_up(value, alignment):
    return (value + alignment - 1) & ~(alignment - 1)


def sha256_hex(data):
    return hashlib.sha256(data).hexdigest()


def parse_fdt_root(blob, offset=0):
    if offset + 40 > len(blob):
        return None
    magic, totalsize, off_struct, off_strings, _, _, _, _, sz_strings, sz_struct = (
        struct.unpack_from(">10I", blob, offset)
    )
    if magic != FDT_MAGIC or offset + totalsize > len(blob):
        return None
    sub = blob[offset:offset + totalsize]
    strings = sub[off_strings:off_strings + sz_strings]
    pos, end = off_struct, off_struct + sz_struct
    depth = 0
    root_props = {}
    while pos < end:
        tok, = struct.unpack_from(">I", sub, pos)
        pos += 4
        if tok == 1:
            nul = sub.index(b"\0", pos)
            pos = (nul + 4) & ~3
            depth += 1
        elif tok == 2:
            depth -= 1
            if depth <= 0:
                break
        elif tok == 3:
            plen, nameoff = struct.unpack_from(">II", sub, pos)
            pos += 8
            if depth == 1:
                key = strings[nameoff:strings.index(b"\0", nameoff)].decode("ascii", "replace")
                root_props[key] = sub[pos:pos + plen]
            pos = (pos + plen + 3) & ~3
        elif tok == 9:
            break
    return totalsize, root_props


def fdt_u32s(raw):
    return [struct.unpack_from(">I", raw, i)[0] for i in range(0, len(raw) - 3, 4)]


def fdt_str(raw):
    return raw.split(b"\0", 1)[0].decode("ascii", "replace") if raw else ""


def scan_dtbs(blob):
    dtbs = []
    pos = 0
    while pos + 40 <= len(blob):
        magic, = struct.unpack_from(">I", blob, pos)
        if magic != FDT_MAGIC:
            break
        parsed = parse_fdt_root(blob, pos)
        if parsed is None:
            break
        size, props = parsed
        dtbs.append((pos, size, props))
        pos += size
    return dtbs


def compute_boot_v2_id(kernel, ramdisk, second, recovery_dtbo, dtb):
    h = hashlib.sha1()
    for chunk in (kernel, ramdisk, second, recovery_dtbo, dtb):
        h.update(chunk)
        h.update(struct.pack("<I", len(chunk)))
    return h.digest() + b"\x00" * 12


def decode_os_version(os_ver):
    if os_ver == 0:
        return "unset"
    ver = os_ver >> 11
    patch = os_ver & 0x7FF
    a = (ver >> 14) & 0x7F
    b = (ver >> 7) & 0x7F
    c = ver & 0x7F
    year = 2000 + ((patch >> 4) & 0x7F)
    month = patch & 0xF
    return f"OS {a}.{b}.{c}, patch {year:04d}-{month:02d}"


def parse_boot_image(data):
    if len(data) < 64 or data[:8] != BOOT_MAGIC:
        raise ValueError("Not an Android boot image (missing ANDROID! magic)")
    header_version, = struct.unpack_from("<I", data, 40)
    if header_version in (0, 1, 2):
        (
            kernel_size, kernel_addr, ramdisk_size, ramdisk_addr,
            second_size, second_addr, tags_addr, page_size,
            hdr_ver, os_version,
        ) = struct.unpack_from("<10I", data, 8)
        name = data[48:64].split(b"\0", 1)[0].decode("ascii", "replace")
        cmdline = data[64:576].split(b"\0", 1)[0].decode("ascii", "replace")
        img_id = data[576:608]
        extra_cmdline = data[608:1632].split(b"\0", 1)[0].decode("ascii", "replace")
        recovery_dtbo_size = 0
        recovery_dtbo_offset = 0
        header_size = 1632
        dtb_size = 0
        dtb_addr = 0
        if hdr_ver >= 1:
            recovery_dtbo_size, recovery_dtbo_offset, header_size = struct.unpack_from("<IQI", data, 1632)
        if hdr_ver >= 2:
            dtb_size, dtb_addr = struct.unpack_from("<IQ", data, 1648)
        off = page_size
        kernel = data[off:off + kernel_size]
        off += align_up(kernel_size, page_size)
        ramdisk = data[off:off + ramdisk_size]
        off += align_up(ramdisk_size, page_size)
        second = data[off:off + second_size]
        off += align_up(second_size, page_size)
        recovery_dtbo = data[off:off + recovery_dtbo_size]
        off += align_up(recovery_dtbo_size, page_size)
        dtb = data[off:off + dtb_size]
        return {
            "header_version": hdr_ver,
            "header_size": header_size,
            "page_size": page_size,
            "os_version": os_version,
            "name": name,
            "cmdline": (cmdline + " " + extra_cmdline).strip(),
            "kernel_addr": kernel_addr,
            "ramdisk_addr": ramdisk_addr,
            "second_addr": second_addr,
            "tags_addr": tags_addr,
            "dtb_addr": dtb_addr,
            "id": img_id,
            "kernel": kernel,
            "ramdisk": ramdisk,
            "second": second,
            "recovery_dtbo": recovery_dtbo,
            "dtb": dtb,
        }
    if header_version in (3, 4):
        kernel_size, ramdisk_size, os_version, header_size = struct.unpack_from("<4I", data, 8)
        cmdline = data[44:1580].split(b"\0", 1)[0].decode("ascii", "replace")
        page_size = 4096
        off = page_size
        kernel = data[off:off + kernel_size]
        off += align_up(kernel_size, page_size)
        ramdisk = data[off:off + ramdisk_size]
        return {
            "header_version": header_version,
            "header_size": header_size,
            "page_size": page_size,
            "os_version": os_version,
            "name": "",
            "cmdline": cmdline,
            "kernel_addr": 0,
            "ramdisk_addr": 0,
            "second_addr": 0,
            "tags_addr": 0,
            "dtb_addr": 0,
            "id": b"",
            "kernel": kernel,
            "ramdisk": ramdisk,
            "second": b"",
            "recovery_dtbo": b"",
            "dtb": b"",
        }
    raise ValueError(f"Unsupported Android boot header version {header_version}")


def inspect_boot(path):
    data = Path(path).read_bytes()
    info = parse_boot_image(data)
    print(f"Boot image: {path} ({len(data)} bytes, SHA-256 {sha256_hex(data)})")
    print(f"  Header version: v{info['header_version']} (header_size={info['header_size']}, page_size={info['page_size']})")
    print(f"  Product name:   {info['name'] or '(none)'}")
    print(f"  OS version:     {decode_os_version(info['os_version'])}")
    print(f"  Cmdline:        {info['cmdline']}")
    if info["header_version"] <= 2:
        print(
            f"  Load addrs:     kernel=0x{info['kernel_addr']:08x} ramdisk=0x{info['ramdisk_addr']:08x} "
            f"tags=0x{info['tags_addr']:08x} dtb=0x{info['dtb_addr']:08x}"
        )
        expected_id = compute_boot_v2_id(
            info["kernel"], info["ramdisk"], info["second"], info["recovery_dtbo"], info["dtb"]
        )
        id_ok = info["id"][:20] == expected_id[:20]
        print(f"  Header SHA-1:   {info['id'][:20].hex()} ({'OK' if id_ok else 'MISMATCH'})")
    k = info["kernel"]
    k_kind = "unknown"
    raw_k = k
    if k[:2] == b"\x1f\x8b":
        raw_k = gzip.decompress(k)
        k_kind = "gzip->ARM64" if raw_k[56:60] == b"ARM\x64" else "gzip"
    elif k[56:60] == b"ARM\x64":
        k_kind = "raw ARM64"
    print(f"  Kernel:         {len(k)} bytes ({k_kind}, raw={len(raw_k)} bytes, raw SHA-256 {sha256_hex(raw_k)})")
    r = info["ramdisk"]
    r_kind = "gzip" if r[:2] == b"\x1f\x8b" else ("cpio" if r[:6] == b"070701" else "empty/raw")
    print(f"  Ramdisk:        {len(r)} bytes ({r_kind}, SHA-256 {sha256_hex(r)})")
    if info["dtb"]:
        dtbs = scan_dtbs(info["dtb"])
        print(f"  Appended DTB:   {len(info['dtb'])} bytes ({len(dtbs)} FDT blob(s), SHA-256 {sha256_hex(info['dtb'])})")
        for idx, (off, sz, props) in enumerate(dtbs):
            model = fdt_str(props.get("model", b""))
            msm = [hex(x) for x in fdt_u32s(props.get("qcom,msm-id", b""))]
            brd = [hex(x) for x in fdt_u32s(props.get("qcom,board-id", b""))]
            print(f"    [{idx}] offset=0x{off:x} size={sz} model={model!r} msm-id={msm} board-id={brd}")
    return info


def parse_dtbo_image(data):
    if len(data) < 32:
        raise ValueError("DTBO image too small")
    magic, total_size, header_size, entry_size, entry_count, entries_off, page_size, version = (
        struct.unpack_from(">8I", data, 0)
    )
    if magic != DT_TABLE_MAGIC:
        raise ValueError(f"Invalid DTBO magic 0x{magic:08x} (expected 0x{DT_TABLE_MAGIC:08x})")
    entries = []
    for idx in range(entry_count):
        eo = entries_off + idx * entry_size
        dt_size, dt_offset, eid, rev, c0, c1, c2, c3 = struct.unpack_from(">8I", data, eo)
        blob = data[dt_offset:dt_offset + dt_size]
        parsed = parse_fdt_root(blob, 0)
        props = parsed[1] if parsed else {}
        entries.append({
            "index": idx,
            "size": dt_size,
            "offset": dt_offset,
            "id": eid,
            "rev": rev,
            "custom": (c0, c1, c2, c3),
            "blob": blob,
            "props": props,
        })
    return {
        "total_size": total_size,
        "header_size": header_size,
        "entry_size": entry_size,
        "entry_count": entry_count,
        "entries_offset": entries_off,
        "page_size": page_size,
        "version": version,
        "entries": entries,
    }


def inspect_dtbo(path, only_entry=None):
    data = Path(path).read_bytes()
    info = parse_dtbo_image(data)
    print(f"DTBO image: {path} ({len(data)} bytes, SHA-256 {sha256_hex(data)})")
    print(
        f"  Table header:   v{info['version']} total_size={info['total_size']} "
        f"page_size={info['page_size']} entries={info['entry_count']}"
    )
    for e in info["entries"]:
        if only_entry is not None and e["index"] != only_entry:
            continue
        p = e["props"]
        model = fdt_str(p.get("model", b""))
        dtsi_no = fdt_u32s(p.get("oplus,dtsi_no", b""))
        pcb = fdt_u32s(p.get("oplus,pcb_range", b""))
        msm = [hex(x) for x in fdt_u32s(p.get("qcom,msm-id", b""))]
        print(
            f"  [{e['index']:02d}] offset=0x{e['offset']:06x} size={e['size']:6d} "
            f"id=0x{e['id']:x} rev=0x{e['rev']:x} custom={[hex(x) for x in e['custom']]} "
            f"dtsi_no={dtsi_no} pcb={pcb} msm={msm} model={model!r} "
            f"sha256={sha256_hex(e['blob'])[:16]}"
        )
    return info


def pack_boot_v2(kernel_path, ramdisk_path, dtb_path, out_path, cmdline=DEV_CMDLINE, name="cph2145-dev"):
    raw_kernel = Path(kernel_path).read_bytes()
    if raw_kernel[56:60] != b"ARM\x64":
        raise ValueError(f"Expected raw ARM64 Image at {kernel_path}")
    kernel_gz = gzip.compress(raw_kernel, compresslevel=9, mtime=0)
    ramdisk = Path(ramdisk_path).read_bytes()
    dtb = Path(dtb_path).read_bytes()
    if struct.unpack_from(">I", dtb, 0)[0] != FDT_MAGIC:
        raise ValueError(f"Expected compiled FDT blob at {dtb_path}")

    cmd_bytes = cmdline.encode("ascii")
    if len(cmd_bytes) > 511:
        raise ValueError("cmdline exceeds 511 bytes")
    name_bytes = name.encode("ascii")[:15]
    img_id = compute_boot_v2_id(kernel_gz, ramdisk, b"", b"", dtb)

    hdr = bytearray(PAGE_SIZE)
    struct.pack_into(
        "<8s10I", hdr, 0,
        BOOT_MAGIC,
        len(kernel_gz), SM7250_KERNEL_ADDR,
        len(ramdisk), SM7250_RAMDISK_ADDR,
        0, SM7250_SECOND_ADDR,
        SM7250_TAGS_ADDR, PAGE_SIZE,
        2, 0,
    )
    hdr[48:48 + len(name_bytes)] = name_bytes
    hdr[64:64 + len(cmd_bytes)] = cmd_bytes
    hdr[576:608] = img_id
    struct.pack_into("<IQIIQ", hdr, 1632, 0, 0, BOOT_HDR_V2_SIZE, len(dtb), SM7250_DTB_ADDR)

    image = bytearray(hdr)
    for section in (kernel_gz, ramdisk, dtb):
        image.extend(section)
        pad = align_up(len(section), PAGE_SIZE) - len(section)
        image.extend(b"\x00" * pad)

    Path(out_path).write_bytes(image)
    return bytes(image), raw_kernel, ramdisk, dtb


def pack_dtbo(dtbo_paths, out_path):
    blobs = []
    for p in dtbo_paths:
        blob = Path(p).read_bytes()
        parsed = parse_fdt_root(blob, 0)
        if parsed is None:
            raise ValueError(f"Invalid DTBO overlay FDT: {p}")
        _, props = parsed
        msm = fdt_u32s(props.get("qcom,msm-id", b""))
        brd = fdt_u32s(props.get("qcom,board-id", b""))
        dtsi_no = fdt_u32s(props.get("oplus,dtsi_no", b""))
        pcb = fdt_u32s(props.get("oplus,pcb_range", b""))
        eid = msm[0] if len(msm) >= 1 else 0
        rev = msm[1] if len(msm) >= 2 else 0
        c0 = dtsi_no[0] if len(dtsi_no) >= 1 else 0
        c1 = pcb[0] if len(pcb) >= 1 else 0
        c2 = pcb[1] if len(pcb) >= 2 else 0
        c3 = brd[0] if len(brd) >= 1 else 0
        blobs.append((Path(p), blob, eid, rev, (c0, c1, c2, c3)))

    header_size = 32
    entry_size = 32
    entries_offset = header_size
    data_offset = align_up(header_size + entry_size * len(blobs), PAGE_SIZE)
    cur_off = data_offset
    entry_table = bytearray()
    payload = bytearray()
    for _, blob, eid, rev, custom in blobs:
        entry_table.extend(struct.pack(">8I", len(blob), cur_off, eid, rev, *custom))
        payload.extend(blob)
        pad = align_up(len(blob), PAGE_SIZE) - len(blob)
        payload.extend(b"\x00" * pad)
        cur_off += len(blob) + pad

    total_size = cur_off
    hdr = struct.pack(
        ">8I",
        DT_TABLE_MAGIC, total_size, header_size, entry_size,
        len(blobs), entries_offset, PAGE_SIZE, 0,
    )
    out = bytearray(hdr)
    out.extend(entry_table)
    out.extend(b"\x00" * (data_offset - len(out)))
    out.extend(payload)
    Path(out_path).write_bytes(out)
    return bytes(out), blobs


def pack_dev():
    out_dir = ROOT / "out/vendor"
    boot_out = out_dir / "cph2145-dev-boot.img"
    dtbo_out = out_dir / "cph2145-dev-dtbo.img"
    dtbo_inputs = sorted(out_dir.glob("kunlun-20251*.dtbo"))
    if len(dtbo_inputs) != 4:
        raise SystemExit(f"Expected 4 kunlun-20251*.dtbo overlays in {out_dir}, found {len(dtbo_inputs)}")
    boot_bytes, raw_k, ramdisk, dtb = pack_boot_v2(
        out_dir / "Image", ROOT / "out/initramfs.cpio.gz", out_dir / "lito-v2.dtb", boot_out
    )
    dtbo_bytes, dtbo_blobs = pack_dtbo(dtbo_inputs, dtbo_out)
    print(sha256_hex(boot_bytes), boot_out.relative_to(ROOT))
    print(sha256_hex(dtbo_bytes), dtbo_out.relative_to(ROOT))
    return boot_out, dtbo_out, raw_k, ramdisk, dtb, dtbo_blobs


def run_test():
    boot_out, dtbo_out, raw_k, ramdisk, dtb, dtbo_blobs = pack_dev()
    print()
    binfo = inspect_boot(boot_out)
    assert binfo["header_version"] == 2
    assert binfo["header_size"] == BOOT_HDR_V2_SIZE
    assert binfo["page_size"] == PAGE_SIZE
    assert gzip.decompress(binfo["kernel"]) == raw_k, "Kernel round-trip mismatch"
    assert binfo["ramdisk"] == ramdisk, "Ramdisk round-trip mismatch"
    assert binfo["dtb"] == dtb, "DTB round-trip mismatch"
    expected_id = compute_boot_v2_id(binfo["kernel"], binfo["ramdisk"], b"", b"", binfo["dtb"])
    assert binfo["id"][:20] == expected_id[:20], "Boot header SHA-1 ID mismatch"

    print()
    dinfo = inspect_dtbo(dtbo_out)
    assert dinfo["entry_count"] == len(dtbo_blobs) == 4
    matched_v2_prod = False
    for entry, (src_path, src_blob, eid, rev, custom) in zip(dinfo["entries"], dtbo_blobs):
        assert entry["blob"] == src_blob, f"DTBO round-trip mismatch for {src_path.name}"
        assert (entry["id"], entry["rev"], entry["custom"]) == (eid, rev, custom)
        if src_path.name == "kunlun-20251-v2-mtp-overlay.dtbo":
            assert eid == 0x190 and rev == 0x20000 and custom[:3] == (20251, 22, 54)
            matched_v2_prod = True
    assert matched_v2_prod, "Missing Lito v2 production overlay entry"
    print("\nPASS: Android boot.img v2 and dtbo.img round-trip verified (unsigned dev images)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_ib = sub.add_parser("inspect-boot", help="Inspect an Android boot.img")
    p_ib.add_argument("path")
    p_id = sub.add_parser("inspect-dtbo", help="Inspect an Android dtbo.img")
    p_id.add_argument("path")
    p_id.add_argument("--entry", type=int, default=None, help="Inspect only one DTBO entry index")
    sub.add_parser("pack-dev", help="Build deterministic unsigned dev boot.img and dtbo.img")
    sub.add_parser("test", help="Build and round-trip verify dev boot.img and dtbo.img")
    args = parser.parse_args()
    if args.cmd == "inspect-boot":
        inspect_boot(args.path)
    elif args.cmd == "inspect-dtbo":
        inspect_dtbo(args.path, args.entry)
    elif args.cmd == "pack-dev":
        pack_dev()
    elif args.cmd == "test":
        run_test()


if __name__ == "__main__":
    main()
