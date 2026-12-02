#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <unistd.h>

static int read_small(const char *path, char *buf, size_t size) {
    int fd = open(path, O_RDONLY);
    if (fd < 0) return -1;
    ssize_t n = read(fd, buf, size - 1);
    close(fd);
    if (n < 0) return -1;
    buf[n] = '\0';
    return (int)n;
}

static void trim_nl(char *s) {
    size_t n = strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r')) s[--n] = '\0';
}

static void print_dt_strings(const char *label, const char *path) {
    char buf[512];
    int n = read_small(path, buf, sizeof(buf));
    if (n <= 0) return;
    printf("%s: ", label);
    int first = 1;
    for (int i = 0; i < n;) {
        size_t len = strlen(buf + i);
        if (len > 0) {
            if (!first) printf(", ");
            printf("%s", buf + i);
            first = 0;
        }
        i += (int)len + 1;
    }
    putchar('\n');
}

static void print_filtered(const char *path, const char *const *prefixes, size_t count) {
    FILE *f = fopen(path, "r");
    if (!f) return;
    char line[256];
    while (fgets(line, sizeof(line), f)) {
        for (size_t i = 0; i < count; i++) {
            if (strncmp(line, prefixes[i], strlen(prefixes[i])) == 0) {
                fputs(line, stdout);
                break;
            }
        }
    }
    fclose(f);
}

static void print_block_devices(void) {
    DIR *dir = opendir("/sys/block");
    if (!dir) return;
    puts("Block devices:");
    struct dirent *ent;
    int found = 0;
    while ((ent = readdir(dir)) != NULL) {
        if (ent->d_name[0] == '.') continue;
        char path[160], sectors[64];
        snprintf(path, sizeof(path), "/sys/block/%s/size", ent->d_name);
        if (read_small(path, sectors, sizeof(sectors)) > 0) {
            trim_nl(sectors);
            unsigned long long sec = strtoull(sectors, NULL, 10);
            printf("  %s: %llu sectors (%llu KiB)\n", ent->d_name, sec, sec / 2);
            found = 1;
        }
    }
    if (!found) puts("  (none)");
    closedir(dir);
}

static void print_net_devices(void) {
    DIR *dir = opendir("/sys/class/net");
    if (!dir) return;
    puts("Network interfaces:");
    struct dirent *ent;
    while ((ent = readdir(dir)) != NULL) {
        if (ent->d_name[0] == '.') continue;
        char p_state[160], p_addr[160], state[32] = "unknown", addr[64] = "-";
        snprintf(p_state, sizeof(p_state), "/sys/class/net/%s/operstate", ent->d_name);
        snprintf(p_addr, sizeof(p_addr), "/sys/class/net/%s/address", ent->d_name);
        if (read_small(p_state, state, sizeof(state)) > 0) trim_nl(state);
        if (read_small(p_addr, addr, sizeof(addr)) > 0) trim_nl(addr);
        printf("  %s: state=%s mac=%s\n", ent->d_name, state, addr);
    }
    closedir(dir);
}

int main(void) {
    struct utsname u;
    puts("=== CPH2145 Portable Linux System Diagnostics ===");
    if (uname(&u) == 0) {
        printf("Kernel: %s %s (%s) host=%s\n", u.sysname, u.release, u.machine, u.nodename);
    }
    print_dt_strings("DT model", "/proc/device-tree/model");
    print_dt_strings("DT compatible", "/proc/device-tree/compatible");

    char buf[512];
    if (read_small("/proc/cmdline", buf, sizeof(buf)) > 0) {
        trim_nl(buf);
        printf("Cmdline: %s\n", buf);
    }
    if (read_small("/proc/sys/kernel/random/entropy_avail", buf, sizeof(buf)) > 0) {
        trim_nl(buf);
        printf("Entropy: %s bits\n", buf);
    }

    static const char *const mem_keys[] = {"MemTotal:", "MemFree:", "MemAvailable:"};
    puts("Memory:");
    print_filtered("/proc/meminfo", mem_keys, sizeof(mem_keys) / sizeof(mem_keys[0]));

    long cpus = sysconf(_SC_NPROCESSORS_ONLN);
    printf("CPUs online: %ld\n", cpus);

    print_block_devices();
    print_net_devices();

    puts("Mounts:");
    FILE *m = fopen("/proc/mounts", "r");
    if (m) {
        char line[256];
        while (fgets(line, sizeof(line), m)) printf("  %s", line);
        fclose(m);
    }
    return 0;
}
