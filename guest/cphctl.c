/*
 * cphctl - System control, configuration, service, snapshot, and hardware
 * telemetry utility for CPH2145 Portable Linux.
 *
 * Hardware protection policy:
 * - Power supply telemetry (/sys/class/power_supply) is strictly READ-ONLY.
 * - Backlight writes enforce 0 <= level <= max_brightness.
 * - Sysctl writes via config apply are restricted to safe prefixes.
 * - Built-in diagnostics HTTP server binds to 127.0.0.1 by default.
 */

#include <arpa/inet.h>
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/fb.h>
#include <linux/input.h>
#include <netinet/in.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/time.h>
#include <sys/utsname.h>
#include <sys/wait.h>
#include <unistd.h>

#define CONF_PATH "/etc/cph2145.conf"
#define SERVICES_DIR "/etc/services.d"
#define SNAPSHOTS_DIR "/state/snapshots"

static volatile sig_atomic_t g_httpd_stop = 0;

static void handle_stop(int sig) {
    (void)sig;
    g_httpd_stop = 1;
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

static int write_small(const char *path, const char *data) {
    int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0) return -1;
    size_t len = strlen(data);
    ssize_t n = write(fd, data, len);
    close(fd);
    return (n == (ssize_t)len) ? 0 : -1;
}

static void trim_nl(char *s) {
    size_t n = strlen(s);
    while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r')) s[--n] = '\0';
}

static int is_safe_name(const char *s) {
    if (!s || !*s || strlen(s) > 64) return 0;
    if (strcmp(s, ".") == 0 || strcmp(s, "..") == 0) return 0;
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        if (!(isalnum(*p) || *p == '_' || *p == '-' || *p == '.')) return 0;
    }
    return 1;
}

static int is_safe_key(const char *s) {
    return is_safe_name(s);
}

static int check_mount_type(const char *target, const char *fstype) {
    FILE *f = fopen("/proc/mounts", "r");
    if (!f) return 0;
    char line[512];
    int found = 0;
    while (fgets(line, sizeof(line), f)) {
        char dev[128], mnt[128], fs[64];
        if (sscanf(line, "%127s %127s %63s", dev, mnt, fs) == 3) {
            if (strcmp(mnt, target) == 0 && (!fstype || strcmp(fs, fstype) == 0)) {
                found = 1;
                break;
            }
        }
    }
    fclose(f);
    return found;
}

static int count_input_events(void) {
    DIR *d = opendir("/sys/class/input");
    if (!d) return 0;
    int count = 0;
    struct dirent *ent;
    while ((ent = readdir(d)) != NULL) {
        if (strncmp(ent->d_name, "event", 5) == 0) count++;
    }
    closedir(d);
    return count;
}

static int run_exec(const char *path, char *const argv[]) {
    pid_t pid = fork();
    if (pid < 0) return -1;
    if (pid == 0) {
        setenv("PATH", "/bin:/sbin:/usr/bin:/usr/sbin", 1);
        execv(path, argv);
        _exit(127);
    }
    int status = 0;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR) {}
    return WIFEXITED(status) ? WEXITSTATUS(status) : -1;
}

/* ---------- info ---------- */
static int cmd_info(void) {
    struct utsname u;
    char buf[256];
    puts("=== CPH2145 System Control Info ===");
    if (read_small("/etc/os-release", buf, sizeof(buf)) > 0) {
        char *p = strstr(buf, "PRETTY_NAME=");
        if (p) {
            p += 12;
            char *nl = strchr(p, '\n');
            if (nl) *nl = '\0';
            printf("OS: %s\n", p);
        }
    }
    if (uname(&u) == 0) {
        printf("Kernel: %s %s (%s)\n", u.sysname, u.release, u.machine);
        printf("Hostname: %s\n", u.nodename);
    }
    if (read_small("/proc/device-tree/model", buf, sizeof(buf)) > 0) {
        printf("DT model: %s\n", buf);
    }
    if (read_small("/proc/uptime", buf, sizeof(buf)) > 0) {
        double up = 0.0;
        if (sscanf(buf, "%lf", &up) == 1) printf("Uptime: %.1fs\n", up);
    }
    printf("Storage: state=%s overlay_etc=%s overlay_opt=%s\n",
           check_mount_type("/state", "ext4") ? "ext4" : "ephemeral",
           check_mount_type("/etc", "overlay") ? "yes" : "no",
           check_mount_type("/opt", "overlay") ? "yes" : "no");
    printf("Graphics: fb0=%s drm=%s input_events=%d\n",
           access("/dev/fb0", F_OK) == 0 ? "present" : "absent",
           access("/dev/dri/card0", F_OK) == 0 ? "present" : "absent",
           count_input_events());
    return 0;
}

/* ---------- cpu ---------- */
static int cmd_cpu(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[0], "governor") == 0) {
        const char *gov = argv[1];
        if (!is_safe_name(gov)) {
            fprintf(stderr, "Invalid governor name\n");
            return 1;
        }
        int updated = 0;
        DIR *d = opendir("/sys/devices/system/cpu");
        if (!d) { perror("/sys/devices/system/cpu"); return 1; }
        struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            if (strncmp(ent->d_name, "cpu", 3) != 0 || !isdigit((unsigned char)ent->d_name[3])) continue;
            char p_avail[160], p_gov[160], avail[256];
            snprintf(p_avail, sizeof(p_avail), "/sys/devices/system/cpu/%s/cpufreq/scaling_available_governors", ent->d_name);
            snprintf(p_gov, sizeof(p_gov), "/sys/devices/system/cpu/%s/cpufreq/scaling_governor", ent->d_name);
            if (read_small(p_avail, avail, sizeof(avail)) < 0) continue;
            if (!strstr(avail, gov)) {
                fprintf(stderr, "%s: governor %s not in available list (%s)\n", ent->d_name, gov, avail);
                closedir(d);
                return 1;
            }
            if (write_small(p_gov, gov) == 0) updated++;
        }
        closedir(d);
        if (updated == 0) {
            puts("cpufreq not exposed on this platform (virtual or fixed clock)");
            return 0;
        }
        printf("Updated governor to %s on %d CPU(s)\n", gov, updated);
        return 0;
    }

    long ncpu = sysconf(_SC_NPROCESSORS_ONLN);
    printf("CPUs online: %ld\n", ncpu);
    DIR *d = opendir("/sys/devices/system/cpu");
    if (!d) return 0;
    struct dirent *ent;
    while ((ent = readdir(d)) != NULL) {
        if (strncmp(ent->d_name, "cpu", 3) != 0 || !isdigit((unsigned char)ent->d_name[3])) continue;
        char p_gov[160], p_freq[160], gov[64] = "n/a", freq[64] = "n/a";
        snprintf(p_gov, sizeof(p_gov), "/sys/devices/system/cpu/%s/cpufreq/scaling_governor", ent->d_name);
        snprintf(p_freq, sizeof(p_freq), "/sys/devices/system/cpu/%s/cpufreq/scaling_cur_freq", ent->d_name);
        if (read_small(p_gov, gov, sizeof(gov)) > 0) trim_nl(gov);
        if (read_small(p_freq, freq, sizeof(freq)) > 0) trim_nl(freq);
        printf("  %s: governor=%s freq_khz=%s\n", ent->d_name, gov, freq);
    }
    closedir(d);
    return 0;
}

/* ---------- thermal ---------- */
static int cmd_thermal(void) {
    puts("Thermal zones:");
    DIR *d = opendir("/sys/class/thermal");
    int found = 0;
    if (d) {
        struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            if (strncmp(ent->d_name, "thermal_zone", 12) != 0) continue;
            char p_type[160], p_temp[160], ttype[64] = "unknown", tval[64] = "0";
            snprintf(p_type, sizeof(p_type), "/sys/class/thermal/%s/type", ent->d_name);
            snprintf(p_temp, sizeof(p_temp), "/sys/class/thermal/%s/temp", ent->d_name);
            if (read_small(p_type, ttype, sizeof(ttype)) > 0) trim_nl(ttype);
            if (read_small(p_temp, tval, sizeof(tval)) > 0) trim_nl(tval);
            long milli = strtol(tval, NULL, 10);
            printf("  %s (%s): %.1f C\n", ent->d_name, ttype, milli / 1000.0);
            found = 1;
        }
        closedir(d);
    }
    if (!found) puts("  (no thermal zones exposed)");
    return 0;
}

/* ---------- power (strictly read-only) ---------- */
static int cmd_power(void) {
    puts("Power supplies [read-only hardware-protected telemetry]:");
    DIR *d = opendir("/sys/class/power_supply");
    int found = 0;
    if (d) {
        struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            char p[192], typ[64] = "-", st[64] = "-", cap[32] = "-", uv[32] = "-", ua[32] = "-";
            snprintf(p, sizeof(p), "/sys/class/power_supply/%s/type", ent->d_name);
            if (read_small(p, typ, sizeof(typ)) > 0) trim_nl(typ);
            snprintf(p, sizeof(p), "/sys/class/power_supply/%s/status", ent->d_name);
            if (read_small(p, st, sizeof(st)) > 0) trim_nl(st);
            snprintf(p, sizeof(p), "/sys/class/power_supply/%s/capacity", ent->d_name);
            if (read_small(p, cap, sizeof(cap)) > 0) trim_nl(cap);
            snprintf(p, sizeof(p), "/sys/class/power_supply/%s/voltage_now", ent->d_name);
            if (read_small(p, uv, sizeof(uv)) > 0) trim_nl(uv);
            snprintf(p, sizeof(p), "/sys/class/power_supply/%s/current_now", ent->d_name);
            if (read_small(p, ua, sizeof(ua)) > 0) trim_nl(ua);
            printf("  %s: type=%s status=%s capacity=%s%% uV=%s uA=%s\n",
                   ent->d_name, typ, st, cap, uv, ua);
            found = 1;
        }
        closedir(d);
    }
    if (!found) puts("  (no power supplies exposed)");
    return 0;
}

/* ---------- display ---------- */
static int cmd_display(int argc, char **argv) {
    if (argc >= 2 && strcmp(argv[0], "brightness") == 0) {
        long target = strtol(argv[1], NULL, 10);
        DIR *d = opendir("/sys/class/backlight");
        if (!d) { puts("No backlight device present"); return 1; }
        struct dirent *ent;
        int set_any = 0;
        while ((ent = readdir(d)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            char p_max[192], p_br[192], maxs[32];
            snprintf(p_max, sizeof(p_max), "/sys/class/backlight/%s/max_brightness", ent->d_name);
            snprintf(p_br, sizeof(p_br), "/sys/class/backlight/%s/brightness", ent->d_name);
            if (read_small(p_max, maxs, sizeof(maxs)) < 0) continue;
            long maxv = strtol(maxs, NULL, 10);
            if (target < 0 || target > maxv) {
                fprintf(stderr, "Brightness %ld out of safe range 0..%ld\n", target, maxv);
                closedir(d);
                return 1;
            }
            char out[32];
            snprintf(out, sizeof(out), "%ld\n", target);
            if (write_small(p_br, out) == 0) {
                printf("Set %s brightness to %ld/%ld\n", ent->d_name, target, maxv);
                set_any = 1;
            }
        }
        closedir(d);
        if (!set_any) { puts("No writable backlight device found"); return 1; }
        return 0;
    }

    puts("Display devices:");
    int fd = open("/dev/fb0", O_RDONLY);
    if (fd >= 0) {
        struct fb_var_screeninfo vinfo;
        struct fb_fix_screeninfo finfo;
        if (ioctl(fd, FBIOGET_VSCREENINFO, &vinfo) == 0 &&
            ioctl(fd, FBIOGET_FSCREENINFO, &finfo) == 0) {
            printf("  fb0: id=%s %ux%u %ubpp stride=%u smem=%u\n",
                   finfo.id, vinfo.xres, vinfo.yres, vinfo.bits_per_pixel,
                   finfo.line_length, finfo.smem_len);
        }
        close(fd);
    } else {
        puts("  fb0: absent");
    }

    DIR *drm = opendir("/sys/class/drm");
    int drm_found = 0;
    if (drm) {
        struct dirent *ent;
        while ((ent = readdir(drm)) != NULL) {
            if (strncmp(ent->d_name, "card", 4) != 0) continue;
            char p_st[192], st[32] = "";
            snprintf(p_st, sizeof(p_st), "/sys/class/drm/%s/status", ent->d_name);
            if (read_small(p_st, st, sizeof(st)) > 0) {
                trim_nl(st);
                printf("  drm/%s: %s\n", ent->d_name, st);
            } else {
                printf("  drm/%s\n", ent->d_name);
            }
            drm_found = 1;
        }
        closedir(drm);
    }
    if (!drm_found) puts("  drm: absent");

    DIR *bl = opendir("/sys/class/backlight");
    int bl_found = 0;
    if (bl) {
        struct dirent *ent;
        while ((ent = readdir(bl)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            char p_cur[192], p_max[192], cur[32] = "?", mx[32] = "?";
            snprintf(p_cur, sizeof(p_cur), "/sys/class/backlight/%s/brightness", ent->d_name);
            snprintf(p_max, sizeof(p_max), "/sys/class/backlight/%s/max_brightness", ent->d_name);
            if (read_small(p_cur, cur, sizeof(cur)) > 0) trim_nl(cur);
            if (read_small(p_max, mx, sizeof(mx)) > 0) trim_nl(mx);
            printf("  backlight/%s: %s/%s\n", ent->d_name, cur, mx);
            bl_found = 1;
        }
        closedir(bl);
    }
    if (!bl_found) puts("  backlight: absent");
    return 0;
}

/* ---------- input ---------- */
static int cmd_input(void) {
    puts("Input devices:");
    DIR *d = opendir("/sys/class/input");
    int found = 0;
    if (d) {
        struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            if (strncmp(ent->d_name, "event", 5) != 0) continue;
            char p_name[192], name[128] = "unknown";
            snprintf(p_name, sizeof(p_name), "/sys/class/input/%s/device/name", ent->d_name);
            if (read_small(p_name, name, sizeof(name)) > 0) {
                trim_nl(name);
            } else {
                char devp[64];
                snprintf(devp, sizeof(devp), "/dev/input/%s", ent->d_name);
                int fd = open(devp, O_RDONLY);
                if (fd >= 0) {
                    if (ioctl(fd, EVIOCGNAME(sizeof(name)), name) < 0) strcpy(name, "unknown");
                    close(fd);
                }
            }
            printf("  /dev/input/%s: %s\n", ent->d_name, name);
            found = 1;
        }
        closedir(d);
    }
    if (!found) puts("  (no input event devices)");
    return 0;
}

/* ---------- service supervisor ---------- */
struct svc_spec {
    char cmd[256];
    char desc[128];
    char pidfile[128];
    char logfile[128];
};

static int load_service(const char *name, struct svc_spec *spec) {
    if (!is_safe_name(name)) return -1;
    char path[160];
    snprintf(path, sizeof(path), "%s/%s", SERVICES_DIR, name);
    FILE *f = fopen(path, "r");
    if (!f) return -1;
    memset(spec, 0, sizeof(*spec));
    snprintf(spec->pidfile, sizeof(spec->pidfile), "/run/%s.pid", name);
    snprintf(spec->logfile, sizeof(spec->logfile), "/run/%s.log", name);
    char line[320];
    while (fgets(line, sizeof(line), f)) {
        trim_nl(line);
        if (line[0] == '#' || line[0] == '\0') continue;
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = '\0';
        const char *k = line, *v = eq + 1;
        if (strcmp(k, "cmd") == 0) snprintf(spec->cmd, sizeof(spec->cmd), "%s", v);
        else if (strcmp(k, "desc") == 0) snprintf(spec->desc, sizeof(spec->desc), "%s", v);
        else if (strcmp(k, "pidfile") == 0) snprintf(spec->pidfile, sizeof(spec->pidfile), "%s", v);
        else if (strcmp(k, "logfile") == 0) snprintf(spec->logfile, sizeof(spec->logfile), "%s", v);
    }
    fclose(f);
    return spec->cmd[0] ? 0 : -1;
}

static pid_t service_pid(const struct svc_spec *spec) {
    char buf[32];
    if (read_small(spec->pidfile, buf, sizeof(buf)) <= 0) return -1;
    long p = strtol(buf, NULL, 10);
    if (p <= 1) return -1;
    if (kill((pid_t)p, 0) == 0) return (pid_t)p;
    return -1;
}

static int service_start(const char *name) {
    struct svc_spec spec;
    if (load_service(name, &spec) < 0) {
        fprintf(stderr, "Unknown service: %s\n", name);
        return 1;
    }
    pid_t existing = service_pid(&spec);
    if (existing > 0) {
        printf("service %s: already running (pid %d)\n", name, (int)existing);
        return 0;
    }
    char cmdcopy[256];
    snprintf(cmdcopy, sizeof(cmdcopy), "%s", spec.cmd);
    char *argv[20];
    int argc = 0;
    char *tok = strtok(cmdcopy, " \t");
    while (tok && argc < 19) {
        argv[argc++] = tok;
        tok = strtok(NULL, " \t");
    }
    argv[argc] = NULL;
    if (argc == 0) return 1;

    pid_t pid = fork();
    if (pid < 0) { perror("fork"); return 1; }
    if (pid == 0) {
        setsid();
        int nullfd = open("/dev/null", O_RDONLY);
        int logfd = open(spec.logfile, O_WRONLY | O_CREAT | O_APPEND, 0644);
        if (nullfd >= 0) { dup2(nullfd, 0); if (nullfd > 2) close(nullfd); }
        if (logfd >= 0) { dup2(logfd, 1); dup2(logfd, 2); if (logfd > 2) close(logfd); }
        setenv("PATH", "/bin:/sbin:/usr/bin:/usr/sbin", 1);
        execv(argv[0], argv);
        _exit(127);
    }
    char pidbuf[32];
    snprintf(pidbuf, sizeof(pidbuf), "%d\n", (int)pid);
    write_small(spec.pidfile, pidbuf);
    usleep(50000);
    if (kill(pid, 0) != 0) {
        fprintf(stderr, "service %s: failed to stay running\n", name);
        unlink(spec.pidfile);
        return 1;
    }
    printf("service %s: started (pid %d)\n", name, (int)pid);
    return 0;
}

static int service_stop(const char *name) {
    struct svc_spec spec;
    if (load_service(name, &spec) < 0) {
        fprintf(stderr, "Unknown service: %s\n", name);
        return 1;
    }
    pid_t pid = service_pid(&spec);
    if (pid <= 0) {
        unlink(spec.pidfile);
        printf("service %s: stopped\n", name);
        return 0;
    }
    kill(pid, SIGTERM);
    for (int i = 0; i < 20 && kill(pid, 0) == 0; i++) usleep(50000);
    if (kill(pid, 0) == 0) kill(pid, SIGKILL);
    unlink(spec.pidfile);
    printf("service %s: stopped (was pid %d)\n", name, (int)pid);
    return 0;
}

static int cmd_service(int argc, char **argv) {
    if (argc == 0 || strcmp(argv[0], "list") == 0) {
        DIR *d = opendir(SERVICES_DIR);
        if (!d) { puts("(no services configured)"); return 0; }
        struct dirent *ent;
        while ((ent = readdir(d)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            struct svc_spec spec;
            if (load_service(ent->d_name, &spec) < 0) continue;
            pid_t pid = service_pid(&spec);
            if (pid > 0)
                printf("  %-10s running (pid %d) - %s\n", ent->d_name, (int)pid, spec.desc);
            else
                printf("  %-10s stopped - %s\n", ent->d_name, spec.desc);
        }
        closedir(d);
        return 0;
    }
    if (argc < 2) {
        fprintf(stderr, "Usage: cphctl service list|status|start|stop|restart <name>\n");
        return 1;
    }
    const char *act = argv[0], *name = argv[1];
    if (strcmp(act, "status") == 0) {
        struct svc_spec spec;
        if (load_service(name, &spec) < 0) { fprintf(stderr, "Unknown service: %s\n", name); return 1; }
        pid_t pid = service_pid(&spec);
        printf("service %s: %s", name, pid > 0 ? "running" : "stopped");
        if (pid > 0) printf(" (pid %d)", (int)pid);
        putchar('\n');
        return pid > 0 ? 0 : 3;
    }
    if (strcmp(act, "start") == 0) return service_start(name);
    if (strcmp(act, "stop") == 0) return service_stop(name);
    if (strcmp(act, "restart") == 0) {
        service_stop(name);
        return service_start(name);
    }
    fprintf(stderr, "Unknown service action: %s\n", act);
    return 1;
}

/* ---------- persistent config ---------- */
struct kv_entry {
    char key[65];
    char val[192];
};

static int load_config(struct kv_entry *out, int max_n) {
    FILE *f = fopen(CONF_PATH, "r");
    if (!f) return 0;
    int count = 0;
    char line[300];
    while (count < max_n && fgets(line, sizeof(line), f)) {
        trim_nl(line);
        if (line[0] == '#' || line[0] == '\0') continue;
        char *eq = strchr(line, '=');
        if (!eq) continue;
        *eq = '\0';
        if (!is_safe_key(line)) continue;
        snprintf(out[count].key, sizeof(out[count].key), "%s", line);
        snprintf(out[count].val, sizeof(out[count].val), "%s", eq + 1);
        count++;
    }
    fclose(f);
    return count;
}

static int save_config(const struct kv_entry *items, int count) {
    FILE *f = fopen(CONF_PATH, "w");
    if (!f) { perror(CONF_PATH); return -1; }
    fputs("# CPH2145 Portable Linux persistent configuration\n", f);
    for (int i = 0; i < count; i++) {
        fprintf(f, "%s=%s\n", items[i].key, items[i].val);
    }
    fclose(f);
    return 0;
}

static int apply_config(void) {
    struct kv_entry items[64];
    int n = load_config(items, 64);
    for (int i = 0; i < n; i++) {
        if (strcmp(items[i].key, "hostname") == 0 && is_safe_name(items[i].val)) {
            sethostname(items[i].val, strlen(items[i].val));
            char hn[80];
            snprintf(hn, sizeof(hn), "%s\n", items[i].val);
            write_small("/etc/hostname", hn);
        } else if (strcmp(items[i].key, "motd") == 0) {
            char m[210];
            snprintf(m, sizeof(m), "%s\n", items[i].val);
            write_small("/etc/motd", m);
        } else if (strncmp(items[i].key, "sysctl.", 7) == 0) {
            const char *sub = items[i].key + 7;
            if (strncmp(sub, "kernel.", 7) == 0 ||
                strncmp(sub, "vm.", 3) == 0 ||
                strncmp(sub, "net.ipv4.", 9) == 0) {
                char path[160] = "/proc/sys/";
                size_t j = strlen(path);
                for (const char *p = sub; *p && j < sizeof(path) - 1; p++) {
                    path[j++] = (*p == '.') ? '/' : *p;
                }
                path[j] = '\0';
                write_small(path, items[i].val);
            }
        } else if (strcmp(items[i].key, "httpd.enable") == 0 && strcmp(items[i].val, "1") == 0) {
            service_start("httpd");
        }
    }
    return 0;
}

static int cmd_config(int argc, char **argv) {
    struct kv_entry items[64];
    int n = load_config(items, 64);
    if (argc == 0 || strcmp(argv[0], "list") == 0) {
        for (int i = 0; i < n; i++) printf("%s=%s\n", items[i].key, items[i].val);
        return 0;
    }
    if (strcmp(argv[0], "get") == 0 && argc >= 2) {
        for (int i = 0; i < n; i++) {
            if (strcmp(items[i].key, argv[1]) == 0) {
                puts(items[i].val);
                return 0;
            }
        }
        return 1;
    }
    if (strcmp(argv[0], "set") == 0 && argc >= 3) {
        if (!is_safe_key(argv[1]) || strchr(argv[2], '\n') || strchr(argv[2], '\r')) {
            fprintf(stderr, "Invalid config key or value\n");
            return 1;
        }
        int found = 0;
        for (int i = 0; i < n; i++) {
            if (strcmp(items[i].key, argv[1]) == 0) {
                snprintf(items[i].val, sizeof(items[i].val), "%s", argv[2]);
                found = 1;
                break;
            }
        }
        if (!found) {
            if (n >= 64) { fprintf(stderr, "Config table full\n"); return 1; }
            snprintf(items[n].key, sizeof(items[n].key), "%s", argv[1]);
            snprintf(items[n].val, sizeof(items[n].val), "%s", argv[2]);
            n++;
        }
        if (save_config(items, n) < 0) return 1;
        printf("set %s=%s\n", argv[1], argv[2]);
        return 0;
    }
    if (strcmp(argv[0], "apply") == 0) {
        return apply_config();
    }
    fprintf(stderr, "Usage: cphctl config list|get <k>|set <k> <v>|apply\n");
    return 1;
}

/* ---------- snapshots ---------- */
static int cmd_snapshot(int argc, char **argv) {
    if (!check_mount_type("/state", "ext4")) {
        fprintf(stderr, "Snapshots require persistent /state storage\n");
        return 1;
    }
    mkdir(SNAPSHOTS_DIR, 0755);
    if (argc == 0 || strcmp(argv[0], "list") == 0) {
        DIR *d = opendir(SNAPSHOTS_DIR);
        if (!d) return 0;
        struct dirent *ent;
        int found = 0;
        while ((ent = readdir(d)) != NULL) {
            if (ent->d_name[0] == '.') continue;
            char p[192];
            struct stat st;
            snprintf(p, sizeof(p), "%s/%s", SNAPSHOTS_DIR, ent->d_name);
            if (stat(p, &st) == 0) {
                printf("  %s (%lld bytes)\n", ent->d_name, (long long)st.st_size);
                found = 1;
            }
        }
        if (!found) puts("  (no snapshots)");
        closedir(d);
        return 0;
    }
    if (argc < 2 || !is_safe_name(argv[1])) {
        fprintf(stderr, "Usage: cphctl snapshot list|create <name>|restore <name>\n");
        return 1;
    }
    char archive[192];
    snprintf(archive, sizeof(archive), "%s/%s.tar.gz", SNAPSHOTS_DIR, argv[1]);
    if (strcmp(argv[0], "create") == 0) {
        char *tar_argv[] = {"/bin/tar", "-czf", archive, "-C", "/", "etc", NULL};
        int rc = run_exec("/bin/tar", tar_argv);
        if (rc != 0) { fprintf(stderr, "Snapshot create failed (%d)\n", rc); return 1; }
        sync();
        printf("snapshot created: %s\n", archive);
        return 0;
    }
    if (strcmp(argv[0], "restore") == 0) {
        if (access(archive, R_OK) != 0) {
            fprintf(stderr, "Snapshot not found: %s\n", archive);
            return 1;
        }
        char *tar_argv[] = {"/bin/tar", "-xzf", archive, "-C", "/", NULL};
        int rc = run_exec("/bin/tar", tar_argv);
        if (rc != 0) { fprintf(stderr, "Snapshot restore failed (%d)\n", rc); return 1; }
        apply_config();
        sync();
        printf("snapshot restored: %s\n", archive);
        return 0;
    }
    fprintf(stderr, "Unknown snapshot action: %s\n", argv[0]);
    return 1;
}

/* ---------- built-in loopback diagnostics HTTP server ---------- */
static void build_status_json(char *out, size_t size) {
    struct utsname u;
    memset(&u, 0, sizeof(u));
    uname(&u);
    double up = 0.0;
    char tmp[128];
    if (read_small("/proc/uptime", tmp, sizeof(tmp)) > 0) sscanf(tmp, "%lf", &up);
    unsigned long mem_total = 0, mem_avail = 0;
    FILE *f = fopen("/proc/meminfo", "r");
    if (f) {
        char line[128];
        while (fgets(line, sizeof(line), f)) {
            sscanf(line, "MemTotal: %lu kB", &mem_total);
            sscanf(line, "MemAvailable: %lu kB", &mem_avail);
        }
        fclose(f);
    }
    snprintf(
        out, size,
        "{\"os\":\"cph2145-linux\",\"version\":\"0.3\",\"hostname\":\"%s\","
        "\"kernel\":\"%s\",\"arch\":\"%s\",\"uptime_s\":%.1f,"
        "\"mem_total_kb\":%lu,\"mem_avail_kb\":%lu,"
        "\"persist\":%s,\"overlay_etc\":%s,\"fb0\":%s,\"input_events\":%d}\n",
        u.nodename, u.release, u.machine, up, mem_total, mem_avail,
        check_mount_type("/state", "ext4") ? "true" : "false",
        check_mount_type("/etc", "overlay") ? "true" : "false",
        access("/dev/fb0", F_OK) == 0 ? "true" : "false",
        count_input_events()
    );
}

static int cmd_httpd(int argc, char **argv) {
    const char *bind_ip = argc >= 1 ? argv[0] : "127.0.0.1";
    int port = argc >= 2 ? atoi(argv[1]) : 8080;
    if (port <= 0 || port > 65535) port = 8080;

    signal(SIGTERM, handle_stop);
    signal(SIGINT, handle_stop);
    signal(SIGPIPE, SIG_IGN);

    int srv = socket(AF_INET, SOCK_STREAM, 0);
    if (srv < 0) { perror("socket"); return 1; }
    int opt = 1;
    setsockopt(srv, SOL_SOCKET, SO_REUSEADDR, &opt, sizeof(opt));

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    if (inet_pton(AF_INET, bind_ip, &addr.sin_addr) != 1) {
        fprintf(stderr, "Invalid bind IP: %s\n", bind_ip);
        close(srv);
        return 1;
    }
    if (bind(srv, (struct sockaddr *)&addr, sizeof(addr)) < 0) {
        perror("bind");
        close(srv);
        return 1;
    }
    if (listen(srv, 8) < 0) {
        perror("listen");
        close(srv);
        return 1;
    }

    while (!g_httpd_stop) {
        int cli = accept(srv, NULL, NULL);
        if (cli < 0) {
            if (errno == EINTR) continue;
            break;
        }
        struct timeval tv = {2, 0};
        setsockopt(cli, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
        char req[512];
        ssize_t n = read(cli, req, sizeof(req) - 1);
        if (n > 0) {
            req[n] = '\0';
            char method[16] = "", path[128] = "/";
            sscanf(req, "%15s %127s", method, path);
            char body[1024], resp[1400];
            const char *ctype = "text/plain";
            const char *status = "200 OK";
            if (strcmp(method, "GET") != 0) {
                status = "405 Method Not Allowed";
                snprintf(body, sizeof(body), "Method Not Allowed\n");
            } else if (strcmp(path, "/health") == 0) {
                snprintf(body, sizeof(body), "OK\n");
            } else if (strcmp(path, "/status.json") == 0) {
                ctype = "application/json";
                build_status_json(body, sizeof(body));
            } else if (strcmp(path, "/") == 0) {
                struct utsname u;
                uname(&u);
                snprintf(body, sizeof(body),
                         "CPH2145 Portable Linux 0.3 (%s %s)\n"
                         "Endpoints: /health /status.json\n",
                         u.nodename, u.release);
            } else {
                status = "404 Not Found";
                snprintf(body, sizeof(body), "Not Found\n");
            }
            int len = snprintf(
                resp, sizeof(resp),
                "HTTP/1.0 %s\r\nContent-Type: %s\r\nContent-Length: %zu\r\nConnection: close\r\n\r\n%s",
                status, ctype, strlen(body), body
            );
            if (len > 0) {
                ssize_t ignored = write(cli, resp, (size_t)len);
                (void)ignored;
            }
        }
        close(cli);
    }
    close(srv);
    return 0;
}

static void usage(void) {
    puts("Usage: cphctl <command> [args...]");
    puts("  info                             System, storage, graphics, and service overview");
    puts("  cpu [governor <name>]            Inspect CPUs or set cpufreq governor");
    puts("  thermal                          Inspect thermal zones");
    puts("  power                            Read-only power supply telemetry");
    puts("  display [brightness <val>]       Inspect DRM/fb/backlight or set safe brightness");
    puts("  input                            List evdev input devices");
    puts("  config list|get|set|apply        Manage persistent /etc/cph2145.conf");
    puts("  service list|status|start|stop|restart <name>");
    puts("  snapshot list|create|restore <name>");
    puts("  httpd [bind_ip] [port]           Run local diagnostics HTTP server (default 127.0.0.1:8080)");
}

int main(int argc, char **argv) {
    if (argc < 2) { usage(); return 1; }
    const char *cmd = argv[1];
    if (strcmp(cmd, "info") == 0) return cmd_info();
    if (strcmp(cmd, "cpu") == 0) return cmd_cpu(argc - 2, argv + 2);
    if (strcmp(cmd, "thermal") == 0) return cmd_thermal();
    if (strcmp(cmd, "power") == 0) return cmd_power();
    if (strcmp(cmd, "display") == 0) return cmd_display(argc - 2, argv + 2);
    if (strcmp(cmd, "input") == 0) return cmd_input();
    if (strcmp(cmd, "config") == 0) return cmd_config(argc - 2, argv + 2);
    if (strcmp(cmd, "service") == 0) return cmd_service(argc - 2, argv + 2);
    if (strcmp(cmd, "snapshot") == 0) return cmd_snapshot(argc - 2, argv + 2);
    if (strcmp(cmd, "httpd") == 0) return cmd_httpd(argc - 2, argv + 2);
    usage();
    return 1;
}
