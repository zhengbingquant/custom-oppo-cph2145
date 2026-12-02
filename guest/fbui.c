/*
 * fbui - Self-contained Linux framebuffer mobile dashboard for CPH2145 Portable Linux.
 *
 * Targets both QEMU virtio-gpu (/dev/fb0 via drm_fbdev_emulation) and real
 * SM7250 simple-framebuffer / DRM fbdev (1080x2400). Zero external libraries.
 */

#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/utsname.h>
#include <unistd.h>

static volatile sig_atomic_t g_stop = 0;

static void on_sig(int s) {
    (void)s;
    g_stop = 1;
}

/* Compact 5x7 uppercase/digit/symbol bitmap font (5 columns, 7 rows LSB=top). */
static const uint8_t FONT5X7[][5] = {
    [' ' - 32] = {0x00, 0x00, 0x00, 0x00, 0x00},
    ['!' - 32] = {0x00, 0x00, 0x5F, 0x00, 0x00},
    ['"' - 32] = {0x00, 0x07, 0x00, 0x07, 0x00},
    ['#' - 32] = {0x14, 0x7F, 0x14, 0x7F, 0x14},
    ['$' - 32] = {0x24, 0x2A, 0x7F, 0x2A, 0x12},
    ['%' - 32] = {0x23, 0x13, 0x08, 0x64, 0x62},
    ['&' - 32] = {0x36, 0x49, 0x55, 0x22, 0x50},
    ['\'' - 32] = {0x00, 0x05, 0x03, 0x00, 0x00},
    ['(' - 32] = {0x00, 0x1C, 0x22, 0x41, 0x00},
    [')' - 32] = {0x00, 0x41, 0x22, 0x1C, 0x00},
    ['*' - 32] = {0x14, 0x08, 0x3E, 0x08, 0x14},
    ['+' - 32] = {0x08, 0x08, 0x3E, 0x08, 0x08},
    [',' - 32] = {0x00, 0x50, 0x30, 0x00, 0x00},
    ['-' - 32] = {0x08, 0x08, 0x08, 0x08, 0x08},
    ['.' - 32] = {0x00, 0x60, 0x60, 0x00, 0x00},
    ['/' - 32] = {0x20, 0x10, 0x08, 0x04, 0x02},
    ['0' - 32] = {0x3E, 0x51, 0x49, 0x45, 0x3E},
    ['1' - 32] = {0x00, 0x42, 0x7F, 0x40, 0x00},
    ['2' - 32] = {0x42, 0x61, 0x51, 0x49, 0x46},
    ['3' - 32] = {0x21, 0x41, 0x45, 0x4B, 0x31},
    ['4' - 32] = {0x18, 0x14, 0x12, 0x7F, 0x10},
    ['5' - 32] = {0x27, 0x45, 0x45, 0x45, 0x39},
    ['6' - 32] = {0x3C, 0x4A, 0x49, 0x49, 0x30},
    ['7' - 32] = {0x01, 0x71, 0x09, 0x05, 0x03},
    ['8' - 32] = {0x36, 0x49, 0x49, 0x49, 0x36},
    ['9' - 32] = {0x06, 0x49, 0x49, 0x29, 0x1E},
    [':' - 32] = {0x00, 0x36, 0x36, 0x00, 0x00},
    [';' - 32] = {0x00, 0x56, 0x36, 0x00, 0x00},
    ['<' - 32] = {0x08, 0x14, 0x22, 0x41, 0x00},
    ['=' - 32] = {0x14, 0x14, 0x14, 0x14, 0x14},
    ['>' - 32] = {0x00, 0x41, 0x22, 0x14, 0x08},
    ['?' - 32] = {0x02, 0x01, 0x51, 0x09, 0x06},
    ['@' - 32] = {0x32, 0x49, 0x79, 0x41, 0x3E},
    ['A' - 32] = {0x7E, 0x11, 0x11, 0x11, 0x7E},
    ['B' - 32] = {0x7F, 0x49, 0x49, 0x49, 0x36},
    ['C' - 32] = {0x3E, 0x41, 0x41, 0x41, 0x22},
    ['D' - 32] = {0x7F, 0x41, 0x41, 0x22, 0x1C},
    ['E' - 32] = {0x7F, 0x49, 0x49, 0x49, 0x41},
    ['F' - 32] = {0x7F, 0x09, 0x09, 0x09, 0x01},
    ['G' - 32] = {0x3E, 0x41, 0x49, 0x49, 0x7A},
    ['H' - 32] = {0x7F, 0x08, 0x08, 0x08, 0x7F},
    ['I' - 32] = {0x00, 0x41, 0x7F, 0x41, 0x00},
    ['J' - 32] = {0x20, 0x40, 0x41, 0x3F, 0x01},
    ['K' - 32] = {0x7F, 0x08, 0x14, 0x22, 0x41},
    ['L' - 32] = {0x7F, 0x40, 0x40, 0x40, 0x40},
    ['M' - 32] = {0x7F, 0x02, 0x0C, 0x02, 0x7F},
    ['N' - 32] = {0x7F, 0x04, 0x08, 0x10, 0x7F},
    ['O' - 32] = {0x3E, 0x41, 0x41, 0x41, 0x3E},
    ['P' - 32] = {0x7F, 0x09, 0x09, 0x09, 0x06},
    ['Q' - 32] = {0x3E, 0x41, 0x51, 0x21, 0x5E},
    ['R' - 32] = {0x7F, 0x09, 0x19, 0x29, 0x46},
    ['S' - 32] = {0x46, 0x49, 0x49, 0x49, 0x31},
    ['T' - 32] = {0x01, 0x01, 0x7F, 0x01, 0x01},
    ['U' - 32] = {0x3F, 0x40, 0x40, 0x40, 0x3F},
    ['V' - 32] = {0x1F, 0x20, 0x40, 0x20, 0x1F},
    ['W' - 32] = {0x3F, 0x40, 0x38, 0x40, 0x3F},
    ['X' - 32] = {0x63, 0x14, 0x08, 0x14, 0x63},
    ['Y' - 32] = {0x07, 0x08, 0x70, 0x08, 0x07},
    ['Z' - 32] = {0x61, 0x51, 0x49, 0x45, 0x43},
    ['[' - 32] = {0x00, 0x7F, 0x41, 0x41, 0x00},
    ['\\' - 32] = {0x02, 0x04, 0x08, 0x10, 0x20},
    [']' - 32] = {0x00, 0x41, 0x41, 0x7F, 0x00},
    ['^' - 32] = {0x04, 0x02, 0x01, 0x02, 0x04},
    ['_' - 32] = {0x40, 0x40, 0x40, 0x40, 0x40},
};

struct fb_ctx {
    int fd;
    uint8_t *mem;
    size_t mem_len;
    struct fb_var_screeninfo vinfo;
    struct fb_fix_screeninfo finfo;
};

static uint32_t pack_rgb(const struct fb_ctx *fb, uint8_t r, uint8_t g, uint8_t b) {
    if (fb->vinfo.bits_per_pixel == 16) {
        uint32_t rv = (r >> (8 - fb->vinfo.red.length)) << fb->vinfo.red.offset;
        uint32_t gv = (g >> (8 - fb->vinfo.green.length)) << fb->vinfo.green.offset;
        uint32_t bv = (b >> (8 - fb->vinfo.blue.length)) << fb->vinfo.blue.offset;
        return rv | gv | bv;
    }
    return ((uint32_t)r << fb->vinfo.red.offset) |
           ((uint32_t)g << fb->vinfo.green.offset) |
           ((uint32_t)b << fb->vinfo.blue.offset) |
           (fb->vinfo.transp.length ? ((uint32_t)0xFF << fb->vinfo.transp.offset) : 0);
}

static void put_px(const struct fb_ctx *fb, uint32_t x, uint32_t y, uint32_t color) {
    if (x >= fb->vinfo.xres || y >= fb->vinfo.yres) return;
    size_t off = (size_t)y * fb->finfo.line_length + (size_t)x * (fb->vinfo.bits_per_pixel / 8);
    if (off + 4 > fb->mem_len) return;
    if (fb->vinfo.bits_per_pixel == 32) {
        *(uint32_t *)(fb->mem + off) = color;
    } else if (fb->vinfo.bits_per_pixel == 16) {
        *(uint16_t *)(fb->mem + off) = (uint16_t)color;
    }
}

static void fill_rect(const struct fb_ctx *fb, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t color) {
    for (uint32_t dy = 0; dy < h; dy++) {
        for (uint32_t dx = 0; dx < w; dx++) {
            put_px(fb, x + dx, y + dy, color);
        }
    }
}

static void draw_border(const struct fb_ctx *fb, uint32_t x, uint32_t y, uint32_t w, uint32_t h, uint32_t t, uint32_t color) {
    fill_rect(fb, x, y, w, t, color);
    fill_rect(fb, x, y + h - t, w, t, color);
    fill_rect(fb, x, y, t, h, color);
    fill_rect(fb, x + w - t, y, t, h, color);
}

static void draw_char(const struct fb_ctx *fb, uint32_t x, uint32_t y, char ch, uint32_t scale, uint32_t color) {
    unsigned char uc = (unsigned char)toupper((unsigned char)ch);
    if (uc < 32 || uc > 95) uc = ' ';
    const uint8_t *cols = FONT5X7[uc - 32];
    for (uint32_t cx = 0; cx < 5; cx++) {
        uint8_t bits = cols[cx];
        for (uint32_t cy = 0; cy < 7; cy++) {
            if (bits & (1u << cy)) {
                fill_rect(fb, x + cx * scale, y + cy * scale, scale, scale, color);
            }
        }
    }
}

static void draw_text(const struct fb_ctx *fb, uint32_t x, uint32_t y, const char *s, uint32_t scale, uint32_t color) {
    uint32_t cx = x;
    while (*s && cx + 6 * scale <= fb->vinfo.xres) {
        draw_char(fb, cx, y, *s++, scale, color);
        cx += 6 * scale;
    }
}

static int read_small(const char *path, char *buf, size_t size) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, size - 1);
    close(fd);
    if (n < 0) return -1;
    buf[n] = '\0';
    return (int)n;
}

static int has_mount(const char *mnt, const char *fs) {
    FILE *f = fopen("/proc/mounts", "r");
    if (!f) return 0;
    char line[256], a[96], b[96], c[48];
    int ok = 0;
    while (fgets(line, sizeof(line), f)) {
        if (sscanf(line, "%95s %95s %47s", a, b, c) == 3 &&
            strcmp(b, mnt) == 0 && strcmp(c, fs) == 0) {
            ok = 1;
            break;
        }
    }
    fclose(f);
    return ok;
}

static int count_inputs(void) {
    DIR *d = opendir("/sys/class/input");
    if (!d) return 0;
    int n = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (strncmp(e->d_name, "event", 5) == 0) n++;
    }
    closedir(d);
    return n;
}

static void render_dashboard(const struct fb_ctx *fb, const char *last_input) {
    uint32_t W = fb->vinfo.xres;
    uint32_t H = fb->vinfo.yres;
    uint32_t sc = W / 260;
    if (sc < 1) sc = 1;
    if (sc > 4) sc = 4;

    uint32_t bg = pack_rgb(fb, 15, 23, 42);
    uint32_t card = pack_rgb(fb, 30, 41, 59);
    uint32_t border = pack_rgb(fb, 56, 189, 248);
    uint32_t accent = pack_rgb(fb, 34, 211, 238);
    uint32_t fg = pack_rgb(fb, 241, 245, 249);
    uint32_t muted = pack_rgb(fb, 148, 163, 184);
    uint32_t green = pack_rgb(fb, 74, 222, 128);
    uint32_t bar_bg = pack_rgb(fb, 51, 65, 85);

    fill_rect(fb, 0, 0, W, H, bg);

    uint32_t pad = 10 * sc;
    uint32_t hdr_h = 26 * sc;
    fill_rect(fb, 0, 0, W, hdr_h, pack_rgb(fb, 12, 74, 110));
    draw_text(fb, pad, 9 * sc, "CPH2145 PORTABLE LINUX 0.3", sc, fg);

    struct utsname u;
    memset(&u, 0, sizeof(u));
    uname(&u);

    char dt_model[96] = "UNKNOWN";
    read_small("/proc/device-tree/model", dt_model, sizeof(dt_model));

    unsigned long mem_total = 0, mem_avail = 0;
    FILE *mf = fopen("/proc/meminfo", "r");
    if (mf) {
        char line[128];
        while (fgets(line, sizeof(line), mf)) {
            sscanf(line, "MemTotal: %lu kB", &mem_total);
            sscanf(line, "MemAvailable: %lu kB", &mem_avail);
        }
        fclose(mf);
    }
    unsigned long mem_used = (mem_total > mem_avail) ? (mem_total - mem_avail) : 0;

    uint32_t y = hdr_h + pad;
    uint32_t cw = W - 2 * pad;
    uint32_t lh = 11 * sc;

    /* Card 1: System */
    uint32_t c1h = 6 * lh + 10 * sc;
    fill_rect(fb, pad, y, cw, c1h, card);
    draw_border(fb, pad, y, cw, c1h, sc, border);
    draw_text(fb, pad + 6 * sc, y + 6 * sc, "SYSTEM IDENTITY", sc, accent);
    char line[128];
    snprintf(line, sizeof(line), "HOST: %s", u.nodename);
    draw_text(fb, pad + 6 * sc, y + 6 * sc + lh, line, sc, fg);
    snprintf(line, sizeof(line), "KERN: %s %s", u.release, u.machine);
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 2 * lh, line, sc, fg);
    snprintf(line, sizeof(line), "DT:   %s", dt_model);
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 3 * lh, line, sc, muted);
    snprintf(line, sizeof(line), "FS:   STATE=%s OVERLAY=%s",
             has_mount("/state", "ext4") ? "EXT4" : "RAM",
             has_mount("/etc", "overlay") ? "ON" : "OFF");
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 4 * lh, line, sc, green);
    y += c1h + pad;

    /* Card 2: Resources */
    uint32_t c2h = 5 * lh + 10 * sc;
    fill_rect(fb, pad, y, cw, c2h, card);
    draw_border(fb, pad, y, cw, c2h, sc, border);
    draw_text(fb, pad + 6 * sc, y + 6 * sc, "RESOURCES", sc, accent);
    snprintf(line, sizeof(line), "CPUS ONLINE: %ld", sysconf(_SC_NPROCESSORS_ONLN));
    draw_text(fb, pad + 6 * sc, y + 6 * sc + lh, line, sc, fg);
    snprintf(line, sizeof(line), "RAM: %lu / %lu MIB", mem_used / 1024, mem_total / 1024);
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 2 * lh, line, sc, fg);
    uint32_t bx = pad + 6 * sc, by = y + 6 * sc + 3 * lh, bw = cw - 12 * sc, bh = 8 * sc;
    fill_rect(fb, bx, by, bw, bh, bar_bg);
    uint32_t used_w = mem_total ? (uint32_t)((unsigned long long)bw * mem_used / mem_total) : 0;
    if (used_w > bw) used_w = bw;
    fill_rect(fb, bx, by, used_w, bh, green);
    y += c2h + pad;

    /* Card 3: Display, Input & Hardware Safety */
    uint32_t c3h = 6 * lh + 10 * sc;
    fill_rect(fb, pad, y, cw, c3h, card);
    draw_border(fb, pad, y, cw, c3h, sc, border);
    draw_text(fb, pad + 6 * sc, y + 6 * sc, "HARDWARE & SAFETY", sc, accent);
    snprintf(line, sizeof(line), "FB0:  %ux%u %ubpp (%s)", W, H, fb->vinfo.bits_per_pixel, fb->finfo.id);
    draw_text(fb, pad + 6 * sc, y + 6 * sc + lh, line, sc, fg);
    snprintf(line, sizeof(line), "DRM:  %s  INPUTS: %d",
             access("/dev/dri/card0", F_OK) == 0 ? "CARD0" : "NONE", count_inputs());
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 2 * lh, line, sc, fg);
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 3 * lh, "POWER: READ-ONLY PROTECTED", sc, green);
    snprintf(line, sizeof(line), "LAST INPUT: %s", last_input ? last_input : "NONE");
    draw_text(fb, pad + 6 * sc, y + 6 * sc + 4 * lh, line, sc, muted);
    y += c3h + pad;

    /* Bottom SMPTE-style 8-color verification bar */
    uint32_t bar_h = 20 * sc;
    if (y + bar_h + pad <= H) {
        uint32_t bar_y = H - bar_h - pad;
        const uint8_t palette[8][3] = {
            {239, 68, 68}, {34, 197, 94}, {59, 130, 246}, {6, 182, 212},
            {217, 70, 239}, {234, 179, 8}, {248, 250, 252}, {100, 116, 139},
        };
        uint32_t sw = cw / 8;
        for (uint32_t i = 0; i < 8; i++) {
            uint32_t col = pack_rgb(fb, palette[i][0], palette[i][1], palette[i][2]);
            fill_rect(fb, pad + i * sw, bar_y, sw, bar_h, col);
        }
    }

    msync(fb->mem, fb->mem_len, MS_SYNC);
    ioctl(fb->fd, FBIOPAN_DISPLAY, &fb->vinfo);
}

static uint32_t crc32_fb(const struct fb_ctx *fb, uint64_t *nonzero_out) {
    uint32_t crc = 0xFFFFFFFFu;
    uint64_t nz = 0;
    uint32_t bpp_bytes = fb->vinfo.bits_per_pixel / 8;
    for (uint32_t y = 0; y < fb->vinfo.yres; y++) {
        const uint8_t *row = fb->mem + (size_t)y * fb->finfo.line_length;
        uint32_t row_bytes = fb->vinfo.xres * bpp_bytes;
        for (uint32_t i = 0; i < row_bytes; i++) {
            uint8_t b = row[i];
            if (b) nz++;
            crc ^= b;
            for (int k = 0; k < 8; k++) {
                crc = (crc & 1u) ? ((crc >> 1) ^ 0xEDB88320u) : (crc >> 1);
            }
        }
    }
    *nonzero_out = nz;
    return ~crc;
}

int main(int argc, char **argv) {
    const char *dev = "/dev/fb0";
    int watch = 0;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--watch") == 0) watch = 1;
        else if (strcmp(argv[i], "--once") == 0) watch = 0;
        else if (strcmp(argv[i], "--dev") == 0 && i + 1 < argc) dev = argv[++i];
    }

    struct fb_ctx fb;
    memset(&fb, 0, sizeof(fb));
    fb.fd = open(dev, O_RDWR);
    if (fb.fd < 0) { perror(dev); return 1; }
    if (ioctl(fb.fd, FBIOGET_VSCREENINFO, &fb.vinfo) < 0 ||
        ioctl(fb.fd, FBIOGET_FSCREENINFO, &fb.finfo) < 0) {
        perror("fb ioctl");
        close(fb.fd);
        return 1;
    }
    if (fb.vinfo.bits_per_pixel != 32 && fb.vinfo.bits_per_pixel != 16) {
        fprintf(stderr, "Unsupported bpp: %u\n", fb.vinfo.bits_per_pixel);
        close(fb.fd);
        return 1;
    }
    fb.mem_len = fb.finfo.smem_len;
    fb.mem = mmap(NULL, fb.mem_len, PROT_READ | PROT_WRITE, MAP_SHARED, fb.fd, 0);
    if (fb.mem == MAP_FAILED) {
        perror("mmap fb");
        close(fb.fd);
        return 1;
    }

    if (!watch) {
        render_dashboard(&fb, "HEADLESS-ONCE");
        uint64_t nz = 0;
        uint32_t crc = crc32_fb(&fb, &nz);
        printf("FBUI_OK dev=%s res=%ux%u bpp=%u stride=%u nonzero=%llu crc32=0x%08x\n",
               dev, fb.vinfo.xres, fb.vinfo.yres, fb.vinfo.bits_per_pixel,
               fb.finfo.line_length, (unsigned long long)nz, crc);
        munmap(fb.mem, fb.mem_len);
        close(fb.fd);
        return (nz > 0) ? 0 : 1;
    }

    signal(SIGINT, on_sig);
    signal(SIGTERM, on_sig);
    struct pollfd pfds[9];
    int nfds = 0;
    pfds[nfds].fd = STDIN_FILENO;
    pfds[nfds].events = POLLIN;
    nfds++;
    for (int i = 0; i < 8; i++) {
        char ep[32];
        snprintf(ep, sizeof(ep), "/dev/input/event%d", i);
        int efd = open(ep, O_RDONLY | O_NONBLOCK);
        if (efd >= 0) {
            pfds[nfds].fd = efd;
            pfds[nfds].events = POLLIN;
            nfds++;
        }
    }

    char last_ev[64] = "READY (Q TO QUIT)";
    while (!g_stop) {
        render_dashboard(&fb, last_ev);
        int r = poll(pfds, (nfds_t)nfds, 1000);
        if (r > 0) {
            if (pfds[0].revents & POLLIN) {
                char c = 0;
                if (read(STDIN_FILENO, &c, 1) == 1 && (c == 'q' || c == 'Q' || c == 27)) break;
            }
            for (int i = 1; i < nfds; i++) {
                if (pfds[i].revents & POLLIN) {
                    struct input_event ev;
                    while (read(pfds[i].fd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
                        if (ev.type == EV_KEY && ev.value == 1) {
                            snprintf(last_ev, sizeof(last_ev), "KEY %u", ev.code);
                            if (ev.code == KEY_ESC || ev.code == KEY_Q) g_stop = 1;
                        } else if (ev.type == EV_ABS) {
                            snprintf(last_ev, sizeof(last_ev), "ABS %u=%d", ev.code, ev.value);
                        }
                    }
                }
            }
        }
    }

    for (int i = 1; i < nfds; i++) close(pfds[i].fd);
    munmap(fb.mem, fb.mem_len);
    close(fb.fd);
    return 0;
}
