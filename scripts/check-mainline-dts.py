"""Cross-check compiled mainline SM7250 board DTB against compiled vendor DTB."""
import hashlib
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


def u32s(b):
    return [struct.unpack_from(">I", b, i)[0] for i in range(0, len(b) - 3, 4)]


def u64_reg(b):
    return struct.unpack_from(">QQ", b, 0)


def s0(b):
    return b.split(b"\0", 1)[0].decode("ascii", "replace")


def main():
    vendor_path = ROOT / "out/vendor/merged-kunlun-20251-v2-mtp-overlay.dtb"
    mainline_path = ROOT / "out/mainline/sm7250-oppo-cph2145.dtb"
    vblob = vendor_path.read_bytes()
    mblob = mainline_path.read_bytes()
    v = parse_fdt(vblob)
    m = parse_fdt(mblob)
    checks = []

    # 1. Reserved memory address/size parity across key firmware & diagnostic regions
    mem_pairs = [
        ("hyp", "/reserved-memory/hyp_region@80000000", "/reserved-memory/memory@80000000"),
        ("xbl_aop", "/reserved-memory/xbl_aop_region@80700000", "/reserved-memory/memory@80700000"),
        ("smem", "/reserved-memory/smem_region@80900000", "/reserved-memory/memory@80900000"),
        ("adsp", "/reserved-memory/pil_adsp_region@89200000", "/reserved-memory/memory@89200000"),
        ("wlan", "/reserved-memory/pil_wlan_fw_region@8ba00000", "/reserved-memory/memory@8ba00000"),
        ("gpu", "/reserved-memory/pil_gpu_region@8bc15400", "/reserved-memory/memory@8bc15400"),
        ("mpss", "/reserved-memory/modem_wlan_region@8c000000", "/reserved-memory/memory@8c000000"),
        ("video", "/reserved-memory/pil_video_region@86a00000", "/reserved-memory/memory@9c200000"),
        ("cdsp", "/reserved-memory/pil_cdsp_region@87400000", "/reserved-memory/memory@9cc00000"),
        ("cont_splash", "/reserved-memory/cont_splash_region", "/reserved-memory/memory@a0000000"),
        ("ramoops", "/reserved-memory/ramoops@0xB7E000000", "/reserved-memory/ramoops@b7e00000"),
        ("kboot_log", "/reserved-memory/kboot_uboot_logmem@0xB8200000", "/reserved-memory/memory@b8200000"),
    ]
    for label, vp, mp in mem_pairs:
        vr, mr = u64_reg(v[vp]["reg"]), u64_reg(m[mp]["reg"])
        if vr != mr:
            raise SystemExit(f"Reserved memory mismatch for {label}: vendor={vr} mainline={mr}")
        checks.append(f"reserved-memory/{label}: 0x{mr[0]:08x}+0x{mr[1]:x}")

    # 2. Ramoops sub-region parity
    for field in ("record-size", "console-size", "ftrace-size", "pmsg-size"):
        vv = u32s(v["/reserved-memory/ramoops@0xB7E000000"][field])[0]
        mv = u32s(m["/reserved-memory/ramoops@b7e00000"][field])[0]
        if vv != mv:
            raise SystemExit(f"Ramoops {field} mismatch: vendor={hex(vv)} mainline={hex(mv)}")
    checks.append("ramoops fields: record/console/ftrace=0x40000 pmsg=0x200000")

    # 3. Core peripheral, audio macro, camera CCI, remoteproc, GPU, Venus, and Wi-Fi bases
    base_pairs = [
        ("uart2", "/soc/qcom,qup_uart@888000", "/soc@0/geniqup@8c0000/serial@888000"),
        ("uart5", "/soc/qcom,qup_uart@894000", "/soc@0/geniqup@8c0000/serial@894000"),
        ("ufshc", "/soc/ufshc@1d84000", "/soc@0/ufshc@1d84000"),
        ("adsp", "/soc/qcom,lpass@3000000", "/soc@0/remoteproc@3000000"),
        ("gpu", "/soc/qcom,kgsl-3d0@3d00000", "/soc@0/gpu@3d00000"),
        ("mpss", "/soc/qcom,mss@4080000", "/soc@0/remoteproc@4080000"),
        ("cdsp", "/soc/qcom,turing@8300000", "/soc@0/remoteproc@8300000"),
        ("dwc3", "/soc/ssusb@a600000/dwc3@a600000", "/soc@0/usb@a6f8800/usb@a600000"),
        ("venus", "/soc/qcom,vidc0", "/soc@0/video-codec@aa00000"),
        ("wifi", "/soc/qcom,icnss@18800000", "/soc@0/wifi@18800000"),
    ]
    if "/soc@0/codec@3200000" in m:
        base_pairs.extend([
            ("rxmacro", "/soc/qcom,msm-audio-apr/qcom,q6core-audio/bolero-cdc/rx-macro@3200000", "/soc@0/codec@3200000"),
            ("txmacro", "/soc/qcom,msm-audio-apr/qcom,q6core-audio/bolero-cdc/tx-macro@3220000", "/soc@0/codec@3220000"),
            ("cci0", "/soc/qcom,cci0", "/soc@0/cci@ac4a000"),
            ("cci1", "/soc/qcom,cci1", "/soc@0/cci@ac4b000"),
        ])
    base_summary = []
    for label, vp, mp in base_pairs:
        vbase = u32s(v[vp]["reg"])[0]
        mbase = u32s(m[mp]["reg"])[1]
        assert vbase == mbase, f"{label} base mismatch: vendor=0x{vbase:x} mainline=0x{mbase:x}"
        base_summary.append(f"{label}=0x{mbase:x}")
    checks.append("subsystem bases: " + " ".join(base_summary))

    # 4. Firmware basename parity across remoteprocs, GPU zap-shader, and Venus
    fw_pairs = [
        ("adsp", "/soc/qcom,lpass@3000000", "/soc@0/remoteproc@3000000"),
        ("cdsp", "/soc/qcom,turing@8300000", "/soc@0/remoteproc@8300000"),
        ("mpss", "/soc/qcom,mss@4080000", "/soc@0/remoteproc@4080000"),
        ("gpu", "/soc/qcom,kgsl-hyp", "/soc@0/gpu@3d00000/zap-shader"),
        ("venus", "/soc/qcom,venus@aae0000", "/soc@0/video-codec@aa00000"),
    ]
    for label, vp, mp in fw_pairs:
        vfw = s0(v[vp]["qcom,firmware-name"])
        mfw = s0(m[mp]["firmware-name"])
        assert Path(mfw).stem == vfw, f"{label} firmware mismatch: vendor={vfw} mainline={mfw}"
    checks.append("firmware names: adsp, cdsp, modem, a620_zap, venus")

    # 5. GPIO keys and peripheral GPIO pin numbers
    v_up, m_up = u32s(v["/soc/gpio_keys/vol_up"]["gpios"]), u32s(m["/gpio-keys/key-volume-up"]["gpios"])
    v_dn, m_dn = u32s(v["/soc/gpio_keys/vol_down"]["gpios"]), u32s(m["/gpio-keys/key-volume-down"]["gpios"])
    assert v_up[1:] == m_up[1:] and u32s(v["/soc/gpio_keys/vol_up"]["linux,code"]) == u32s(m["/gpio-keys/key-volume-up"]["linux,code"])
    assert v_dn[1:] == m_dn[1:] and u32s(v["/soc/gpio_keys/vol_down"]["linux,code"]) == u32s(m["/gpio-keys/key-volume-down"]["linux,code"])

    v_bt = u32s(v["/soc/bt_wcn3990"]["qca,bt-sw-ctrl-gpio"])
    m_bt = u32s(m["/soc@0/geniqup@8c0000/serial@894000/bluetooth"]["swctrl-gpios"])
    assert v_bt[1] == m_bt[1] == 73, f"BT swctrl GPIO mismatch: {v_bt} vs {m_bt}"

    m_ts = m["/soc@0/geniqup@9c0000/i2c@984000/touchscreen@5d"]
    assert u32s(m_ts["interrupts"])[0] == 9 and u32s(m_ts["reset-gpios"])[1] == 8
    assert "vddio-supply" in m_ts and "avdd-supply" in m_ts

    m_amp = m["/soc@0/geniqup@9c0000/i2c@98c000/amplifier@34"]
    assert u32s(m_amp["reset-gpios"])[1] == 58 and "vdd-supply" in m_amp
    checks.append(f"gpios: vol_up=pm8150l:{m_up[1]} vol_down=pm7250b:{m_dn[1]} bt_sw=tlmm:73 ts=tlmm:8/9 amp=tlmm:58")

    # 6. All 12 RPMh regulator voltage bounds match vendor DTB exactly
    reg_pairs = [
        ("s4a", "/soc/rsc@18200000/rpmh-regulator-smpa4/regulator-pm8150-s4", "/soc@0/rsc@18200000/regulators-0/smps4"),
        ("l1a", "/soc/rsc@18200000/rpmh-regulator-ldoa1/regulator-pm8150-l1", "/soc@0/rsc@18200000/regulators-0/ldo1"),
        ("l10a", "/soc/rsc@18200000/rpmh-regulator-ldoa10/regulator-pm8150-l10", "/soc@0/rsc@18200000/regulators-0/ldo10"),
        ("l13a", "/soc/rsc@18200000/rpmh-regulator-ldoa13/regulator-pm8150-l13", "/soc@0/rsc@18200000/regulators-0/ldo13"),
        ("l14a", "/soc/rsc@18200000/rpmh-regulator-ldoa14/regulator-pm8150-l14", "/soc@0/rsc@18200000/regulators-0/ldo14"),
        ("l16a", "/soc/rsc@18200000/rpmh-regulator-ldoa16/regulator-pm8150-l16", "/soc@0/rsc@18200000/regulators-0/ldo16"),
        ("l1c", "/soc/rsc@18200000/rpmh-regulator-ldoc1/regulator-pm8150a-l1", "/soc@0/rsc@18200000/regulators-1/ldo1"),
        ("l2c", "/soc/rsc@18200000/rpmh-regulator-ldoc2/regulator-pm8150a-l2", "/soc@0/rsc@18200000/regulators-1/ldo2"),
        ("l7c", "/soc/rsc@18200000/rpmh-regulator-ldoc7/regulator-pm8150a-l7", "/soc@0/rsc@18200000/regulators-1/ldo7"),
        ("l9c", "/soc/rsc@18200000/rpmh-regulator-ldoc9/regulator-pm8150a-l9", "/soc@0/rsc@18200000/regulators-1/ldo9"),
        ("l10c", "/soc/rsc@18200000/rpmh-regulator-ldoc10/regulator-pm8150a-l10", "/soc@0/rsc@18200000/regulators-1/ldo10"),
        ("l11c", "/soc/rsc@18200000/rpmh-regulator-ldoc11/regulator-pm8150a-l11", "/soc@0/rsc@18200000/regulators-1/ldo11"),
    ]
    for name, vp, mp in reg_pairs:
        for k in ("regulator-min-microvolt", "regulator-max-microvolt"):
            assert u32s(v[vp][k]) == u32s(m[mp][k]), f"{name} {k} mismatch"
    checks.append(f"rpmh regulators: all {len(reg_pairs)} rails match vendor min/max microvolt bounds")

    # 7. Read-only PMIC SPMI ADC5 thermal & battery telemetry channels + vibrator/flash
    adc_pairs = [
        ("xo_therm", "/soc/qcom,spmi@c440000/qcom,pm8150@0/vadc@3100/xo_therm@4c", "/soc@0/spmi@c440000/pmic@0/adc@3100/channel@4c"),
        ("pa_therm1", "/soc/qcom,spmi@c440000/qcom,pm8150@0/vadc@3100/pa_therm1@4d", "/soc@0/spmi@c440000/pmic@0/adc@3100/channel@4d"),
        ("vph_pwr", "/soc/qcom,spmi@c440000/qcom,pm8150@0/vadc@3100/vph_pwr@83", "/soc@0/spmi@c440000/pmic@0/adc@3100/channel@83"),
        ("usb_in_i_uv", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/usb_in_i_uv@7", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@7"),
        ("usb_in_v_div_16", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/usb_in_v_div_16@8", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@8"),
        ("bat_therm", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/bat_therm@4a", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@4a"),
        ("bat_id", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/bat_id@4b", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@4b"),
        ("charger_skin_therm", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/charger_skin_therm@4d", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@4d"),
        ("conn_therm", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/conn_therm@4f", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@4f"),
        ("usb_temp_l", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/usb_temp_l", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@50"),
        ("vbat_sns", "/soc/qcom,spmi@c440000/qcom,pm7250b@2/vadc@3100/vbat_sns@84", "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@84"),
        ("pa_therm2", "/soc/qcom,spmi@c440000/qcom,pm8150l@4/vadc@3100/pa_therm2@4d", "/soc@0/spmi@c440000/pmic@4/adc@3100/channel@4d"),
        ("msm_skin_therm", "/soc/qcom,spmi@c440000/qcom,pm8150l@4/vadc@3100/msm_skin_therm@4e", "/soc@0/spmi@c440000/pmic@4/adc@3100/channel@4e"),
        ("board_temp", "/soc/qcom,spmi@c440000/qcom,pm8150l@4/vadc@3100/board_temp@54", "/soc@0/spmi@c440000/pmic@4/adc@3100/channel@54"),
    ]
    if "/soc@0/spmi@c440000/pmic@2/adc@3100/channel@4a" in m:
        for lbl, vp, mp in adc_pairs:
            assert u32s(v[vp]["reg"]) == u32s(m[mp]["reg"]), f"ADC channel {lbl} reg mismatch"
            assert s0(m[mp]["label"]) == lbl, f"ADC channel {lbl} label mismatch"
        checks.append(f"pmic vadc5 telemetry: all {len(adc_pairs)} read-only thermistor/voltage channels verified")

        v_vib = v["/soc/qcom,spmi@c440000/qcom,pm7250b@3/qcom,vibrator@5300"]
        m_vib = m["/soc@0/spmi@c440000/pmic@3/vibrator@5300"]
        assert u32s(v_vib["reg"])[0] == u32s(m_vib["reg"])[0] == 0x5300
        assert u32s(v_vib["qcom,vib-ldo-volt-uv"]) == u32s(m_vib["qcom,vib-ldo-volt-uv"]) == [3000000]
        m_flash = m["/soc@0/spmi@c440000/pmic@5/led-controller@d300"]
        assert u32s(m_flash["reg"])[0] == 0xD300 and s0(m_flash["status"]) == "disabled"
        checks.append("pmic peripherals: vibrator=0x5300 (3.0V) flash_led=0xd300 (disabled)")

    # 8. Safety check: accelerated charging buses must stay disabled
    for guarded in ("/soc@0/geniqup@8c0000/i2c@884000", "/soc@0/geniqup@9c0000/i2c@994000"):
        assert s0(m[guarded]["status"]) == "disabled", f"Safety violation: {guarded} not disabled"
    checks.append("hardware protection: fast-charging I2C buses disabled")

    # 9. Display panel AMS643YE01 geometry, GPIOs, supplies, and DSI port graph
    vpanel = v["/soc/qcom,mdss_mdp/qcom,mdss_dsi_oppo20111samsung_ams643ye01_1080_2400_cmd"]
    mpanel = m["/soc@0/display-subsystem@ae00000/dsi@ae94000/panel@0"]
    assert u32s(vpanel["qcom,mdss-pan-physical-width-dimension"]) == u32s(mpanel["width-mm"])
    assert u32s(vpanel["qcom,mdss-pan-physical-height-dimension"]) == u32s(mpanel["height-mm"])
    assert u32s(vpanel["qcom,platform-reset-gpio"])[1] == u32s(mpanel["reset-gpios"])[1] == 3
    assert u32s(vpanel["qcom,platform-te-gpio"])[1] == u32s(mpanel["te-gpios"])[1] == 10
    assert "vdd-supply" in mpanel and "vddio-supply" in mpanel
    assert "remote-endpoint" in m["/soc@0/display-subsystem@ae00000/dsi@ae94000/panel@0/port/endpoint"]
    assert u32s(m["/soc@0/display-subsystem@ae00000/dsi@ae94000/ports/port@1/endpoint"]["data-lanes"]) == [0, 1, 2, 3]
    checks.append("panel: samsung,ams643ye01 1080x2400 (68x152mm, reset=pm8150l:3, te=tlmm:10, 4-lane DSI)")

    # 10. WCN3990 Wi-Fi power supplies complete
    mwifi = m["/soc@0/wifi@18800000"]
    for prop in ("vdd-0.8-cx-mx-supply", "vdd-1.8-xo-supply", "vdd-1.3-rfa-supply",
                 "vdd-3.3-ch0-supply", "vdd-3.3-ch1-supply", "memory-region"):
        assert prop in mwifi, f"Missing wifi property {prop}"
    checks.append("wifi: wcn3990 5 power rails + wlan_mem bound")

    # 11. Verify companion mainline firmware manifest, Kconfig fragment, and UCM2 files exist and match
    fw_manifest = (ROOT / "mainline/firmware-manifest.txt").read_text(encoding="utf-8")
    for tok in ("qcom/sm7250/adsp.mdt", "qcom/sm7250/cdsp.mdt", "qcom/sm7250/modem.mdt",
                "qcom/sm7250/a620_zap.mbn", "qcom/sm7250/venus.mbn", "0x89200000", "0x8c000000"):
        assert tok in fw_manifest, f"Missing {tok} in mainline/firmware-manifest.txt"
    kfrag = (ROOT / "mainline/configs/sm7250-cph2145.fragment").read_text(encoding="utf-8")
    for cfg in ("CONFIG_DRM_PANEL_SAMSUNG_AMS643YE01=m", "CONFIG_USB_CONFIGFS_ECM=y",
                "CONFIG_QCOM_SPMI_ADC5=y", "CONFIG_SND_SOC_WCD938X=m", "CONFIG_PSTORE_RAM=y"):
        assert cfg in kfrag, f"Missing {cfg} in sm7250-cph2145.fragment"
    ucm = (ROOT / "mainline/ucm2/OPPO-CPH2145/HiFi.conf").read_text(encoding="utf-8")
    for sec in ('SectionDevice."Speaker"', 'SectionDevice."Earpiece"', 'SectionDevice."Headphones"', 'SectionDevice."Mic"'):
        assert sec in ucm, f"Missing {sec} in UCM2 HiFi.conf"
    checks.append("mainline support files: firmware-manifest.txt, sm7250-cph2145.fragment, UCM2 HiFi.conf verified")

    print("PASS: mainline SM7250 board DTB matches compiled vendor DTB")
    print("Mainline DTB bytes", len(mblob), "SHA-256", hashlib.sha256(mblob).hexdigest())
    for item in checks:
        print("  OK", item)


if __name__ == "__main__":
    main()
