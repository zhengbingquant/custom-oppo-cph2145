// SPDX-License-Identifier: GPL-2.0-only
/*
 * Samsung AMS643YE01 6.43" 1080x2400 60/90Hz AMOLED MIPI-DSI panel driver
 * Target board: OPPO Reno5 5G / Find X3 Lite 5G (CPH2145, SM7250 / project 20251)
 *
 * DCS initialization, DSC 1.1 PPS payload, reset timing, and 60/90Hz mode
 * switch commands were extracted offline from the compiled vendor DTB
 * (out/vendor/merged-kunlun-20251-v2-mtp-overlay.dtb, see
 * evidence/vendor/ams643ye01-dcs.txt).
 *
 * Status: Offline-developed, NOT YET TESTED ON PHYSICAL HARDWARE (locked
 * bootloader; no verified official unlock or full MY restore image).
 */

#include <linux/backlight.h>
#include <linux/delay.h>
#include <linux/gpio/consumer.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/regulator/consumer.h>

#include <video/mipi_display.h>

#include <drm/display/drm_dsc.h>
#include <drm/drm_mipi_dsi.h>
#include <drm/drm_modes.h>
#include <drm/drm_panel.h>

#define AMS643YE01_WIDTH_MM		68
#define AMS643YE01_HEIGHT_MM		152
#define AMS643YE01_BL_DEFAULT		400
/*
 * Keep default backlight cap at the vendor normal-mode maximum (0x7ff / 2047).
 * High-brightness mode (0xfff / 4095, DCS 0x53=0xe0) should remain gated until
 * thermal and AMOLED current limits are validated on real hardware.
 */
#define AMS643YE01_BL_MAX_NORMAL	2047

struct ams643ye01 {
	struct drm_panel panel;
	struct mipi_dsi_device *dsi;
	struct regulator_bulk_data supplies[2];
	struct regulator *vout;
	struct gpio_desc *reset_gpio;
	struct drm_dsc_config dsc;
	unsigned int refresh_hz;
	bool prepared;
};

static inline struct ams643ye01 *to_ams643ye01(struct drm_panel *panel)
{
	return container_of(panel, struct ams643ye01, panel);
}

static int ams643ye01_dcs_write(struct mipi_dsi_device *dsi, const u8 *seq, size_t len)
{
	ssize_t ret;

	ret = mipi_dsi_dcs_write_buffer(dsi, seq, len);
	if (ret < 0) {
		dev_err(&dsi->dev, "DCS write 0x%02x (%zu bytes) failed: %zd\n",
			seq[0], len, ret);
		return ret;
	}
	return 0;
}

#define ams643ye01_dcs_seq(dsi, seq...)					\
	do {								\
		static const u8 d[] = { seq };				\
		int __ret = ams643ye01_dcs_write((dsi), d, ARRAY_SIZE(d)); \
		if (__ret < 0)						\
			return __ret;					\
	} while (0)

/*
 * Vendor DSC 1.1 PPS command (0x9e + 128-byte payload) from AMS643YE01
 * timing@0/timing@1: 8 bpc, 8 bpp, 1080x2400, 2 slices/line (540x30).
 */
static const u8 ams643ye01_dsc_pps_cmd[] = {
	0x9e,
	0x11, 0x00, 0x00, 0x89, 0x30, 0x80, 0x09, 0x60,
	0x04, 0x38, 0x00, 0x1e, 0x02, 0x1c, 0x02, 0x1c,
	0x02, 0x00, 0x02, 0x0e, 0x00, 0x20, 0x02, 0xe3,
	0x00, 0x07, 0x00, 0x0c, 0x03, 0x50, 0x03, 0x64,
	0x18, 0x00, 0x10, 0xf0, 0x03, 0x0c, 0x20, 0x00,
	0x06, 0x0b, 0x0b, 0x33, 0x0e, 0x1c, 0x2a, 0x38,
	0x46, 0x54, 0x62, 0x69, 0x70, 0x77, 0x79, 0x7b,
	0x7d, 0x7e, 0x01, 0x02, 0x01, 0x00, 0x09, 0x40,
	0x09, 0xbe, 0x19, 0xfc, 0x19, 0xfa, 0x19, 0xf8,
	0x1a, 0x38, 0x1a, 0x78, 0x1a, 0xb6, 0x2a, 0xf6,
	0x2b, 0x34, 0x2b, 0x74, 0x3b, 0x74, 0x6b, 0xf4,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
	0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};

static void ams643ye01_reset(struct ams643ye01 *ctx)
{
	/*
	 * Vendor reset sequence [1, 10, 0, 10, 1, 10] on active-high pin
	 * maps to active-low logical sequence: deassert (10ms) -> assert
	 * (10ms) -> deassert (10ms).
	 */
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	usleep_range(10000, 11000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	usleep_range(10000, 11000);
	gpiod_set_value_cansleep(ctx->reset_gpio, 0);
	usleep_range(10000, 11000);
}

static int ams643ye01_set_refresh_rate(struct mipi_dsi_device *dsi, unsigned int hz)
{
	ams643ye01_dcs_seq(dsi, 0xf0, 0x5a, 0x5a);
	if (hz >= 90)
		ams643ye01_dcs_seq(dsi, 0x60, 0x08, 0x00);
	else
		ams643ye01_dcs_seq(dsi, 0x60, 0x00, 0x00);
	ams643ye01_dcs_seq(dsi, 0xf7, 0x0f);
	ams643ye01_dcs_seq(dsi, 0xf0, 0xa5, 0xa5);
	return 0;
}

static int ams643ye01_on(struct ams643ye01 *ctx)
{
	struct mipi_dsi_device *dsi = ctx->dsi;
	int ret;

	dsi->mode_flags |= MIPI_DSI_MODE_LPM;

	/* Pre-DSC panel register configuration */
	ams643ye01_dcs_seq(dsi, 0xf0, 0x5a, 0x5a);
	ams643ye01_dcs_seq(dsi, 0xb0, 0x09, 0xb5);
	ams643ye01_dcs_seq(dsi, 0xb5, 0x00, 0x00);
	ams643ye01_dcs_seq(dsi, 0xb0, 0x07, 0xb5);
	ams643ye01_dcs_seq(dsi, 0xb5, 0x28);
	ams643ye01_dcs_seq(dsi, 0xf0, 0xa5, 0xa5);
	msleep(32);

	/* DSC 1.1 PPS table + compression enable */
	ret = ams643ye01_dcs_write(dsi, ams643ye01_dsc_pps_cmd,
				   sizeof(ams643ye01_dsc_pps_cmd));
	if (ret < 0)
		return ret;
	ams643ye01_dcs_seq(dsi, 0xc2, 0x14);
	ams643ye01_dcs_seq(dsi, 0x9d, 0x01);

	/* AMOLED bias / oscillator tuning */
	ams643ye01_dcs_seq(dsi, 0xf0, 0x5a, 0x5a);
	ams643ye01_dcs_seq(dsi, 0xfc, 0x5a, 0x5a);
	ams643ye01_dcs_seq(dsi, 0xb0, 0x66, 0xc5);
	ams643ye01_dcs_seq(dsi, 0xc5, 0x00, 0x8c);
	ams643ye01_dcs_seq(dsi, 0xb0, 0x2a, 0xc5);
	ams643ye01_dcs_seq(dsi, 0xc5, 0x0d, 0x10, 0x80, 0x45);
	ams643ye01_dcs_seq(dsi, 0xb0, 0x3e, 0xc5);
	ams643ye01_dcs_seq(dsi, 0xc5, 0x4d, 0x3d);
	ams643ye01_dcs_seq(dsi, 0xf0, 0xa5, 0xa5);
	ams643ye01_dcs_seq(dsi, 0xfc, 0xa5, 0xa5);

	/* Sleep out */
	ams643ye01_dcs_seq(dsi, MIPI_DCS_EXIT_SLEEP_MODE);
	msleep(128);

	/* Active window: columns 0..1079 (0x0437), rows 0..2399 (0x095f) */
	ams643ye01_dcs_seq(dsi, MIPI_DCS_SET_COLUMN_ADDRESS, 0x00, 0x00, 0x04, 0x37);
	ams643ye01_dcs_seq(dsi, MIPI_DCS_SET_PAGE_ADDRESS, 0x00, 0x00, 0x09, 0x5f);

	/* TE sync and refresh-rate selection */
	ams643ye01_dcs_seq(dsi, 0xf0, 0x5a, 0x5a);
	ams643ye01_dcs_seq(dsi, 0xb0, 0x27, 0xf2);
	ams643ye01_dcs_seq(dsi, 0xf2, 0x00);
	ams643ye01_dcs_seq(dsi, 0xf0, 0xa5, 0xa5);
	ams643ye01_dcs_seq(dsi, MIPI_DCS_SET_TEAR_ON, 0x00);

	ret = ams643ye01_set_refresh_rate(dsi, ctx->refresh_hz);
	if (ret < 0)
		return ret;

	/* Enable backlight dimming control (normal mode, HBM off) and display on */
	ams643ye01_dcs_seq(dsi, MIPI_DCS_WRITE_CONTROL_DISPLAY, 0x20);
	ams643ye01_dcs_seq(dsi, MIPI_DCS_SET_DISPLAY_ON);

	return 0;
}

static int ams643ye01_off(struct ams643ye01 *ctx)
{
	struct mipi_dsi_device *dsi = ctx->dsi;

	dsi->mode_flags &= ~MIPI_DSI_MODE_LPM;

	ams643ye01_dcs_seq(dsi, MIPI_DCS_SET_DISPLAY_OFF);
	msleep(10);
	ams643ye01_dcs_seq(dsi, MIPI_DCS_ENTER_SLEEP_MODE);
	msleep(150);

	return 0;
}

static int ams643ye01_prepare(struct drm_panel *panel)
{
	struct ams643ye01 *ctx = to_ams643ye01(panel);
	int ret;

	if (ctx->prepared)
		return 0;

	ret = regulator_bulk_enable(ARRAY_SIZE(ctx->supplies), ctx->supplies);
	if (ret < 0)
		return ret;

	if (ctx->vout) {
		ret = regulator_enable(ctx->vout);
		if (ret < 0)
			goto err_vout;
	}

	ams643ye01_reset(ctx);

	ret = ams643ye01_on(ctx);
	if (ret < 0)
		goto err_on;

	ctx->prepared = true;
	return 0;

err_on:
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	if (ctx->vout)
		regulator_disable(ctx->vout);
err_vout:
	regulator_bulk_disable(ARRAY_SIZE(ctx->supplies), ctx->supplies);
	return ret;
}

static int ams643ye01_unprepare(struct drm_panel *panel)
{
	struct ams643ye01 *ctx = to_ams643ye01(panel);

	if (!ctx->prepared)
		return 0;

	ams643ye01_off(ctx);
	gpiod_set_value_cansleep(ctx->reset_gpio, 1);
	if (ctx->vout)
		regulator_disable(ctx->vout);
	regulator_bulk_disable(ARRAY_SIZE(ctx->supplies), ctx->supplies);

	ctx->prepared = false;
	return 0;
}

static const struct drm_display_mode ams643ye01_mode_60 = {
	.clock = (1080 + 8 + 24 + 8) * (2400 + 8 + 4 + 6) * 60 / 1000,
	.hdisplay = 1080,
	.hsync_start = 1080 + 8,
	.hsync_end = 1080 + 8 + 24,
	.htotal = 1080 + 8 + 24 + 8,
	.vdisplay = 2400,
	.vsync_start = 2400 + 8,
	.vsync_end = 2400 + 8 + 4,
	.vtotal = 2400 + 8 + 4 + 6,
	.width_mm = AMS643YE01_WIDTH_MM,
	.height_mm = AMS643YE01_HEIGHT_MM,
	.type = DRM_MODE_TYPE_DRIVER | DRM_MODE_TYPE_PREFERRED,
};

static const struct drm_display_mode ams643ye01_mode_90 = {
	.clock = (1080 + 8 + 24 + 8) * (2400 + 8 + 4 + 6) * 90 / 1000,
	.hdisplay = 1080,
	.hsync_start = 1080 + 8,
	.hsync_end = 1080 + 8 + 24,
	.htotal = 1080 + 8 + 24 + 8,
	.vdisplay = 2400,
	.vsync_start = 2400 + 8,
	.vsync_end = 2400 + 8 + 4,
	.vtotal = 2400 + 8 + 4 + 6,
	.width_mm = AMS643YE01_WIDTH_MM,
	.height_mm = AMS643YE01_HEIGHT_MM,
	.type = DRM_MODE_TYPE_DRIVER,
};

static int ams643ye01_get_modes(struct drm_panel *panel,
				struct drm_connector *connector)
{
	struct drm_display_mode *m60, *m90;

	m60 = drm_mode_duplicate(connector->dev, &ams643ye01_mode_60);
	if (!m60)
		return -ENOMEM;
	drm_mode_set_name(m60);
	drm_mode_probed_add(connector, m60);

	m90 = drm_mode_duplicate(connector->dev, &ams643ye01_mode_90);
	if (!m90)
		return 1;
	drm_mode_set_name(m90);
	drm_mode_probed_add(connector, m90);

	connector->display_info.width_mm = AMS643YE01_WIDTH_MM;
	connector->display_info.height_mm = AMS643YE01_HEIGHT_MM;

	return 2;
}

static const struct drm_panel_funcs ams643ye01_panel_funcs = {
	.prepare = ams643ye01_prepare,
	.unprepare = ams643ye01_unprepare,
	.get_modes = ams643ye01_get_modes,
};

static int ams643ye01_bl_update_status(struct backlight_device *bl)
{
	struct mipi_dsi_device *dsi = bl_get_data(bl);
	u16 brightness = backlight_get_brightness(bl);
	u8 payload[3];

	if (brightness > AMS643YE01_BL_MAX_NORMAL)
		brightness = AMS643YE01_BL_MAX_NORMAL;

	/* 12-bit big-endian DCS brightness write (matches vendor 0x51 format) */
	payload[0] = MIPI_DCS_SET_DISPLAY_BRIGHTNESS;
	payload[1] = (brightness >> 8) & 0x0f;
	payload[2] = brightness & 0xff;

	return ams643ye01_dcs_write(dsi, payload, sizeof(payload));
}

static const struct backlight_ops ams643ye01_bl_ops = {
	.update_status = ams643ye01_bl_update_status,
};

static int ams643ye01_probe(struct mipi_dsi_device *dsi)
{
	struct device *dev = &dsi->dev;
	struct ams643ye01 *ctx;
	struct backlight_properties bl_props = {
		.type = BACKLIGHT_RAW,
		.brightness = AMS643YE01_BL_DEFAULT,
		.max_brightness = AMS643YE01_BL_MAX_NORMAL,
	};
	int ret;

	ctx = devm_kzalloc(dev, sizeof(*ctx), GFP_KERNEL);
	if (!ctx)
		return -ENOMEM;

	ctx->dsi = dsi;
	ctx->refresh_hz = 60;
	mipi_dsi_set_drvdata(dsi, ctx);

	ctx->supplies[0].supply = "vdd";
	ctx->supplies[1].supply = "vddio";
	ret = devm_regulator_bulk_get(dev, ARRAY_SIZE(ctx->supplies), ctx->supplies);
	if (ret < 0)
		return dev_err_probe(dev, ret, "Failed to get panel regulators\n");

	ctx->vout = devm_regulator_get_optional(dev, "vout");
	if (IS_ERR(ctx->vout)) {
		if (PTR_ERR(ctx->vout) == -ENODEV)
			ctx->vout = NULL;
		else
			return dev_err_probe(dev, PTR_ERR(ctx->vout), "Failed to get vout regulator\n");
	}

	ctx->reset_gpio = devm_gpiod_get(dev, "reset", GPIOD_OUT_HIGH);
	if (IS_ERR(ctx->reset_gpio))
		return dev_err_probe(dev, PTR_ERR(ctx->reset_gpio), "Failed to get reset-gpios\n");

	dsi->lanes = 4;
	dsi->format = MIPI_DSI_FMT_RGB888;
	dsi->mode_flags = MIPI_DSI_CLOCK_NON_CONTINUOUS | MIPI_DSI_MODE_LPM;

	ctx->dsc.dsc_version_major = 1;
	ctx->dsc.dsc_version_minor = 1;
	ctx->dsc.slice_height = 30;
	ctx->dsc.slice_width = 540;
	ctx->dsc.slice_count = 2;
	ctx->dsc.bits_per_component = 8;
	ctx->dsc.bits_per_pixel = 8 << 4;
	ctx->dsc.block_pred_enable = true;
	dsi->dsc = &ctx->dsc;

	drm_panel_init(&ctx->panel, dev, &ams643ye01_panel_funcs,
		       DRM_MODE_CONNECTOR_DSI);

	ctx->panel.backlight = devm_backlight_device_register(
		dev, dev_name(dev), dev, dsi, &ams643ye01_bl_ops, &bl_props);
	if (IS_ERR(ctx->panel.backlight))
		return dev_err_probe(dev, PTR_ERR(ctx->panel.backlight),
				     "Failed to register backlight device\n");

	drm_panel_add(&ctx->panel);

	ret = mipi_dsi_attach(dsi);
	if (ret < 0) {
		drm_panel_remove(&ctx->panel);
		return dev_err_probe(dev, ret, "Failed to attach DSI host\n");
	}

	return 0;
}

static void ams643ye01_remove(struct mipi_dsi_device *dsi)
{
	struct ams643ye01 *ctx = mipi_dsi_get_drvdata(dsi);

	mipi_dsi_detach(dsi);
	drm_panel_remove(&ctx->panel);
}

static const struct of_device_id ams643ye01_of_match[] = {
	{ .compatible = "samsung,ams643ye01" },
	{ /* sentinel */ }
};
MODULE_DEVICE_TABLE(of, ams643ye01_of_match);

static struct mipi_dsi_driver ams643ye01_driver = {
	.probe = ams643ye01_probe,
	.remove = ams643ye01_remove,
	.driver = {
		.name = "panel-samsung-ams643ye01",
		.of_match_table = ams643ye01_of_match,
	},
};
module_mipi_dsi_driver(ams643ye01_driver);

MODULE_AUTHOR("CPH2145 Linux Bring-up");
MODULE_DESCRIPTION("DRM driver for Samsung AMS643YE01 1080x2400 AMOLED DSI panel");
MODULE_LICENSE("GPL");
