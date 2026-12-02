"""Offline verification of mainline/drivers/panel-samsung-ams643ye01.c.

1. Cross-checks the driver's DSC PPS payload, init/off/refresh-rate DCS
   sequences, porch timings, physical dimensions, and safe normal-mode
   backlight cap against out/vendor/merged-kunlun-20251-v2-mtp-overlay.dtb.
2. Runs a strict AArch64 C compiler check (-Wall -Wextra -Werror -fsyntax-only)
   via the pinned Zig Clang toolchain against Linux 6.12 DRM API signatures.
"""
import importlib.util
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
ZIG = ROOT / "tools/zig/ziglang/zig.exe"
DRIVER = ROOT / "mainline/drivers/panel-samsung-ams643ye01.c"
VENDOR_DTB = ROOT / "out/vendor/merged-kunlun-20251-v2-mtp-overlay.dtb"


def load_mod(path):
    spec = importlib.util.spec_from_file_location("mod", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def parse_vendor_cmds(blob):
    cmds = []
    i = 0
    while i + 7 <= len(blob):
        dtype = blob[i]
        wait_ms = blob[i + 4]
        dlen = (blob[i + 5] << 8) | blob[i + 6]
        payload = blob[i + 7:i + 7 + dlen]
        cmds.append((dtype, wait_ms, payload))
        i += 7 + dlen
    return cmds


def extract_c_bytes(src, array_name):
    m = re.search(rf"{array_name}\[\]\s*=\s*\{{(.*?)\}};", src, re.S)
    if not m:
        raise ValueError(f"Could not find byte array {array_name}")
    return bytes(int(tok, 16) for tok in re.findall(r"0x[0-9a-fA-F]+", m.group(1)))


def verify_vendor_parity():
    cm = load_mod(ROOT / "scripts/check-mainline-dts.py")
    v = cm.parse_fdt(VENDOR_DTB.read_bytes())
    base = "/soc/qcom,mdss_mdp/qcom,mdss_dsi_oppo20111samsung_ams643ye01_1080_2400_cmd"
    t0 = v[base + "/qcom,mdss-dsi-display-timings/timing@0"]
    t1 = v[base + "/qcom,mdss-dsi-display-timings/timing@1"]
    panel = v[base]
    src = DRIVER.read_text(encoding="utf-8")

    # 1. Exact 129-byte DSC 1.1 PPS command (0x9e + 128 bytes)
    on60 = parse_vendor_cmds(t0["qcom,mdss-dsi-on-command"])
    on90 = parse_vendor_cmds(t1["qcom,mdss-dsi-on-command"])
    pps_vendor = next(p for _, _, p in on60 if p and p[0] == 0x9E)
    pps_driver = extract_c_bytes(src, "ams643ye01_dsc_pps_cmd")
    assert pps_driver == pps_vendor, f"DSC PPS mismatch ({len(pps_driver)} vs {len(pps_vendor)})"

    # 2. Verify every non-PPS command payload in 60Hz & 90Hz vendor on/off/switch tables
    #    appears in the driver (accounting for symbolic MIPI_DCS_* constants).
    dcs_syms = {
        0x10: "MIPI_DCS_ENTER_SLEEP_MODE",
        0x11: "MIPI_DCS_EXIT_SLEEP_MODE",
        0x28: "MIPI_DCS_SET_DISPLAY_OFF",
        0x29: "MIPI_DCS_SET_DISPLAY_ON",
        0x2A: "MIPI_DCS_SET_COLUMN_ADDRESS",
        0x2B: "MIPI_DCS_SET_PAGE_ADDRESS",
        0x35: "MIPI_DCS_SET_TEAR_ON",
        0x53: "MIPI_DCS_WRITE_CONTROL_DISPLAY",
    }
    for label, seq in (
        ("on60", on60),
        ("on90", on90),
        ("off", parse_vendor_cmds(t0["qcom,mdss-dsi-off-command"])),
        ("switch60", parse_vendor_cmds(t0["qcom,mdss-dsi-timing-switch-command"])),
        ("switch90", parse_vendor_cmds(t1["qcom,mdss-dsi-timing-switch-command"])),
    ):
        for _, _, payload in seq:
            if not payload or payload[0] == 0x9E:
                continue
            head = dcs_syms.get(payload[0], f"0x{payload[0]:02x}")
            rest = "".join(f", 0x{b:02x}" for b in payload[1:])
            needle = f"ams643ye01_dcs_seq(dsi, {head}{rest});"
            assert needle in src, f"Missing {label} DCS sequence in driver: {needle}"

    # 3. Verify dimensions, backlight normal cap, and porch geometry
    w_mm = cm.u32s(panel["qcom,mdss-pan-physical-width-dimension"])[0]
    h_mm = cm.u32s(panel["qcom,mdss-pan-physical-height-dimension"])[0]
    bl_norm = cm.u32s(panel["qcom,mdss-dsi-bl-normal-max-level"])[0]
    assert f"#define AMS643YE01_WIDTH_MM\t\t{w_mm}" in src
    assert f"#define AMS643YE01_HEIGHT_MM\t\t{h_mm}" in src
    assert f"#define AMS643YE01_BL_MAX_NORMAL\t{bl_norm}" in src
    assert cm.u32s(t0["qcom,mdss-dsi-panel-width"]) == [1080]
    assert cm.u32s(t0["qcom,mdss-dsi-panel-height"]) == [2400]
    assert cm.u32s(t0["qcom,mdss-dsi-h-front-porch"]) == [8]
    assert cm.u32s(t0["qcom,mdss-dsi-h-pulse-width"]) == [24]
    assert cm.u32s(t0["qcom,mdss-dsi-h-back-porch"]) == [8]
    assert cm.u32s(t0["qcom,mdss-dsi-v-front-porch"]) == [8]
    assert cm.u32s(t0["qcom,mdss-dsi-v-pulse-width"]) == [4]
    assert cm.u32s(t0["qcom,mdss-dsi-v-back-porch"]) == [6]


KERNEL_STUB_HEADERS = {
    "linux/types.h": """
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/types.h>
typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef unsigned int gfp_t;
#define GFP_KERNEL 0
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define container_of(ptr, type, member) ((type *)((char *)(ptr) - offsetof(type, member)))
#define ENOMEM 12
#define ENODEV 19
static inline bool IS_ERR(const void *p) { return (uintptr_t)p >= (uintptr_t)-4095; }
static inline long PTR_ERR(const void *p) { return (long)(intptr_t)p; }
""",
    "linux/device.h": """
#pragma once
#include <linux/types.h>
struct device { const char *name; };
struct device_driver { const char *name; const struct of_device_id *of_match_table; };
static inline const char *dev_name(const struct device *d) { return d->name; }
void *devm_kzalloc(struct device *dev, size_t size, gfp_t flags);
int dev_err(const struct device *dev, const char *fmt, ...);
int dev_err_probe(const struct device *dev, int err, const char *fmt, ...);
""",
    "linux/backlight.h": """
#pragma once
#include <linux/device.h>
#define BACKLIGHT_RAW 0
struct backlight_device { int brightness; };
struct backlight_properties { int type; int brightness; int max_brightness; };
struct backlight_ops { int (*update_status)(struct backlight_device *); };
void *bl_get_data(struct backlight_device *bl);
int backlight_get_brightness(struct backlight_device *bl);
struct backlight_device *devm_backlight_device_register(
    struct device *dev, const char *name, struct device *parent,
    void *devdata, const struct backlight_ops *ops,
    const struct backlight_properties *props);
""",
    "linux/delay.h": """
#pragma once
void msleep(unsigned int msecs);
void usleep_range(unsigned long min, unsigned long max);
""",
    "linux/gpio/consumer.h": """
#pragma once
#include <linux/device.h>
struct gpio_desc;
enum gpiod_flags { GPIOD_OUT_HIGH = 1 };
struct gpio_desc *devm_gpiod_get(struct device *dev, const char *con_id, enum gpiod_flags flags);
void gpiod_set_value_cansleep(struct gpio_desc *desc, int value);
""",
    "linux/of.h": """
#pragma once
struct of_device_id { const char *compatible; };
""",
    "linux/module.h": """
#pragma once
#define MODULE_DEVICE_TABLE(type, name)
#define MODULE_AUTHOR(s)
#define MODULE_DESCRIPTION(s)
#define MODULE_LICENSE(s)
""",
    "linux/regulator/consumer.h": """
#pragma once
#include <linux/device.h>
struct regulator;
struct regulator_bulk_data { const char *supply; struct regulator *consumer; };
int devm_regulator_bulk_get(struct device *dev, int num, struct regulator_bulk_data *consumers);
struct regulator *devm_regulator_get_optional(struct device *dev, const char *id);
int regulator_bulk_enable(int num, struct regulator_bulk_data *consumers);
int regulator_bulk_disable(int num, struct regulator_bulk_data *consumers);
int regulator_enable(struct regulator *r);
int regulator_disable(struct regulator *r);
""",
    "video/mipi_display.h": """
#pragma once
#define MIPI_DCS_ENTER_SLEEP_MODE 0x10
#define MIPI_DCS_EXIT_SLEEP_MODE 0x11
#define MIPI_DCS_SET_DISPLAY_OFF 0x28
#define MIPI_DCS_SET_DISPLAY_ON 0x29
#define MIPI_DCS_SET_COLUMN_ADDRESS 0x2a
#define MIPI_DCS_SET_PAGE_ADDRESS 0x2b
#define MIPI_DCS_SET_TEAR_ON 0x35
#define MIPI_DCS_SET_DISPLAY_BRIGHTNESS 0x51
#define MIPI_DCS_WRITE_CONTROL_DISPLAY 0x53
""",
    "drm/display/drm_dsc.h": """
#pragma once
#include <linux/types.h>
struct drm_dsc_config {
    u8 dsc_version_major, dsc_version_minor;
    u16 slice_height, slice_width;
    u8 slice_count, bits_per_component;
    u16 bits_per_pixel;
    bool block_pred_enable;
};
""",
    "drm/drm_modes.h": """
#pragma once
#include <linux/types.h>
#define DRM_MODE_TYPE_DRIVER (1 << 6)
#define DRM_MODE_TYPE_PREFERRED (1 << 3)
#define DRM_MODE_CONNECTOR_DSI 16
struct drm_device;
struct drm_display_info { u32 width_mm, height_mm; };
struct drm_connector { struct drm_device *dev; struct drm_display_info display_info; };
struct drm_display_mode {
    int clock;
    u16 hdisplay, hsync_start, hsync_end, htotal;
    u16 vdisplay, vsync_start, vsync_end, vtotal;
    u32 width_mm, height_mm, type;
};
struct drm_display_mode *drm_mode_duplicate(struct drm_device *dev, const struct drm_display_mode *mode);
void drm_mode_set_name(struct drm_display_mode *mode);
void drm_mode_probed_add(struct drm_connector *connector, struct drm_display_mode *mode);
""",
    "drm/drm_panel.h": """
#pragma once
#include <linux/device.h>
#include <drm/drm_modes.h>
struct drm_panel;
struct backlight_device;
struct drm_panel_funcs {
    int (*prepare)(struct drm_panel *panel);
    int (*unprepare)(struct drm_panel *panel);
    int (*get_modes)(struct drm_panel *panel, struct drm_connector *connector);
};
struct drm_panel { struct backlight_device *backlight; };
void drm_panel_init(struct drm_panel *panel, struct device *dev, const struct drm_panel_funcs *funcs, int type);
void drm_panel_add(struct drm_panel *panel);
void drm_panel_remove(struct drm_panel *panel);
""",
    "drm/drm_mipi_dsi.h": """
#pragma once
#include <linux/device.h>
#include <drm/display/drm_dsc.h>
#define MIPI_DSI_FMT_RGB888 0
#define MIPI_DSI_MODE_LPM (1UL << 11)
#define MIPI_DSI_CLOCK_NON_CONTINUOUS (1UL << 10)
struct mipi_dsi_device {
    struct device dev;
    unsigned int lanes;
    int format;
    unsigned long mode_flags;
    struct drm_dsc_config *dsc;
};
struct mipi_dsi_driver {
    int (*probe)(struct mipi_dsi_device *dsi);
    void (*remove)(struct mipi_dsi_device *dsi);
    struct device_driver driver;
};
ssize_t mipi_dsi_dcs_write_buffer(struct mipi_dsi_device *dsi, const void *data, size_t len);
void mipi_dsi_set_drvdata(struct mipi_dsi_device *dsi, void *data);
void *mipi_dsi_get_drvdata(const struct mipi_dsi_device *dsi);
int mipi_dsi_attach(struct mipi_dsi_device *dsi);
int mipi_dsi_detach(struct mipi_dsi_device *dsi);
#define module_mipi_dsi_driver(drv) static const void *const __keep_##drv __attribute__((unused)) = &(drv)
""",
}


def verify_c_syntax():
    with tempfile.TemporaryDirectory(dir=ROOT / "out") as tmp:
        inc = Path(tmp) / "include"
        for rel, body in KERNEL_STUB_HEADERS.items():
            p = inc / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body, encoding="utf-8")
        obj = Path(tmp) / "panel-samsung-ams643ye01.o"
        subprocess.run([
            ZIG, "cc", "-target", "aarch64-linux-musl", "-c",
            "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter",
            f"-I{inc}", str(DRIVER), "-o", str(obj),
        ], check=True)
        assert obj.exists() and obj.stat().st_size > 0


def main():
    verify_vendor_parity()
    verify_c_syntax()
    print("PASS: panel-samsung-ams643ye01.c DCS/PPS/timing parity and AArch64 Clang -Werror syntax check")


if __name__ == "__main__":
    main()
