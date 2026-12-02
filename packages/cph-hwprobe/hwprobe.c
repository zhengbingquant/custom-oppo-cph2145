/*
 * hwprobe - Installable AArch64 hardware & OS capability probe for CPH2145 Portable Linux.
 * Packaged deterministically as cph-hwprobe-0.1-aarch64.cphpkg via scripts/mkpkg.py.
 */

#include <dirent.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <time.h>
#include <unistd.h>

static int read_small(const char *path, char *buf, size_t sz) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, sz - 1);
    close(fd);
    if (n < 0) return -1;
    buf[n] = '\0';
    return (int)n;
}

static int count_entries(const char *dir, const char *prefix) {
    DIR *d = opendir(dir);
    if (!d) return 0;
    int n = 0;
    struct dirent *e;
    while ((e = readdir(d)) != NULL) {
        if (e->d_name[0] == '.') continue;
        if (prefix && strncmp(e->d_name, prefix, strlen(prefix)) != 0) continue;
        n++;
    }
    closedir(d);
    return n;
}

static uint64_t bench_mem_kib_per_sec(void) {
    const size_t sz = 256 * 1024;
    uint8_t *a = malloc(sz);
    uint8_t *b = malloc(sz);
    if (!a || !b) { free(a); free(b); return 0; }
    memset(a, 0x5A, sz);
    struct timespec t0, t1;
    clock_gettime(CLOCK_MONOTONIC, &t0);
    for (int i = 0; i < 16; i++) {
        memcpy(b, a, sz);
        a[i] ^= b[sz - 1 - i];
    }
    clock_gettime(CLOCK_MONOTONIC, &t1);
    free(a);
    free(b);
    uint64_t ns = (uint64_t)(t1.tv_sec - t0.tv_sec) * 1000000000ULL +
                  (uint64_t)(t1.tv_nsec - t0.tv_nsec);
    if (ns == 0) ns = 1;
    return (uint64_t)(16ULL * 256ULL * 1000000000ULL) / ns;
}

int main(void) {
    struct utsname u;
    memset(&u, 0, sizeof(u));
    uname(&u);
    puts("=== cph-hwprobe 0.1 (AArch64 Hardware Capability Probe) ===");
    printf("System: %s %s (%s) host=%s\n", u.sysname, u.release, u.machine, u.nodename);

    char dt[128] = "(none)";
    read_small("/proc/device-tree/model", dt, sizeof(dt));
    printf("DT model: %s\n", dt);

    FILE *f = fopen("/proc/cpuinfo", "r");
    if (f) {
        char line[256];
        while (fgets(line, sizeof(line), f)) {
            if (strncmp(line, "Features", 8) == 0 || strncmp(line, "CPU part", 8) == 0) {
                printf("CPU %s", line);
                if (strncmp(line, "CPU part", 8) == 0) break;
            }
        }
        fclose(f);
    }

    int mods = 0;
    f = fopen("/proc/modules", "r");
    if (f) {
        char line[256];
        while (fgets(line, sizeof(line), f)) mods++;
        fclose(f);
    }
    printf("Subsystems: modules=%d block=%d net=%d drm=%d input=%d sound=%d i2c=%d\n",
           mods,
           count_entries("/sys/block", NULL),
           count_entries("/sys/class/net", NULL),
           count_entries("/sys/class/drm", "card"),
           count_entries("/sys/class/input", "event"),
           count_entries("/dev/snd", "pcm"),
           count_entries("/sys/bus/i2c/devices", NULL));

    printf("Memory copy throughput: %llu KiB/s\n", (unsigned long long)bench_mem_kib_per_sec());
    puts("HWPROBE_OK");
    return 0;
}
