#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mount.h>
#include <sys/reboot.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <sys/wait.h>
#include <unistd.h>

static void mount_fs(const char *src, const char *path, const char *type,
                     unsigned long flags, const char *opts) {
    if (mount(src, path, type, flags, opts) < 0 && errno != EBUSY)
        perror(path);
}

static void mkdir_p(const char *path) {
    char tmp[160];
    snprintf(tmp, sizeof(tmp), "%s", path);
    for (char *p = tmp + 1; *p; p++) {
        if (*p == '/') {
            *p = '\0';
            mkdir(tmp, 0755);
            *p = '/';
        }
    }
    mkdir(tmp, 0755);
}

static int load_module(const char *name) {
    char path[96];
    snprintf(path, sizeof(path), "/modules/%s.ko", name);
    int fd = open(path, O_RDONLY);
    if (fd < 0) { perror(path); return -1; }
    int rc = 0;
    if (syscall(SYS_finit_module, fd, "", 0) < 0 && errno != EEXIST) {
        perror(path);
        rc = -1;
    }
    close(fd);
    return rc;
}

static int load_modules(const char *const *mods, size_t count) {
    for (size_t i = 0; i < count; i++) {
        if (load_module(mods[i]) < 0) return -1;
    }
    return 0;
}

static int run_helper(const char *path, char *const argv[]) {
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

static int mount_state(int *ovl_etc, int *ovl_opt) {
    static const char *const mods[] = {
        "virtio_mmio", "virtio_blk", "crc16", "crc32c_generic",
        "mbcache", "jbd2", "ext4", "overlay"
    };
    if (load_modules(mods, sizeof(mods) / sizeof(mods[0])) < 0) return -1;
    for (int i = 0; i < 50 && access("/dev/vda", F_OK); i++) usleep(100000);
    if (mount("/dev/vda", "/state", "ext4", MS_NODEV | MS_NOSUID, NULL) < 0) return -1;

    mkdir_p("/state/home");
    mkdir_p("/state/log");
    mkdir_p("/state/snapshots");
    mkdir_p("/state/overlay/etc/upper");
    mkdir_p("/state/overlay/etc/work");
    mkdir_p("/state/overlay/opt/upper");
    mkdir_p("/state/overlay/opt/work");

    if (mount("overlay", "/etc", "overlay", 0,
              "lowerdir=/etc,upperdir=/state/overlay/etc/upper,workdir=/state/overlay/etc/work") == 0) {
        *ovl_etc = 1;
    } else {
        perror("overlay /etc");
    }
    if (mount("overlay", "/opt", "overlay", 0,
              "lowerdir=/opt,upperdir=/state/overlay/opt/upper,workdir=/state/overlay/opt/work") == 0) {
        *ovl_opt = 1;
    } else {
        perror("overlay /opt");
    }
    return 0;
}

static int enable_net(void) {
    static const char *const mods[] = {
        "virtio_mmio", "failover", "net_failover", "virtio_net", "af_packet"
    };
    if (load_modules(mods, sizeof(mods) / sizeof(mods[0])) < 0) return -1;
    for (int i = 0; i < 50 && access("/sys/class/net/eth0", F_OK); i++) usleep(100000);
    return access("/sys/class/net/eth0", F_OK) == 0 ? 0 : -1;
}

static int enable_gui(void) {
    static const char *const mods[] = {
        "virtio_mmio", "i2c-core", "fb", "backlight",
        "drm_panel_orientation_quirks", "drm", "drm_kms_helper",
        "fb_sys_fops", "sysimgblt", "sysfillrect", "syscopyarea",
        "drm_shmem_helper", "virtio_dma_buf", "virtio-gpu",
        "simpledrm", "virtio_input", "evdev"
    };
    if (load_modules(mods, sizeof(mods) / sizeof(mods[0])) < 0) return -1;
    for (int i = 0; i < 50 && access("/dev/fb0", F_OK); i++) usleep(100000);
    return access("/dev/fb0", F_OK) == 0 ? 0 : -1;
}

static const char *pick_console(void) {
    if (access("/dev/ttyAMA0", R_OK | W_OK) == 0) return "/dev/ttyAMA0";
    if (access("/dev/ttyMSM0", R_OK | W_OK) == 0) return "/dev/ttyMSM0";
    return "/dev/console";
}

int main(int argc, char **argv) {
    int persistent = 0;
    int net = 0;
    int gui = 0;
    int ovl_etc = 0;
    int ovl_opt = 0;

    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "persist") == 0) persistent = 1;
        else if (strcmp(argv[i], "net") == 0) net = 1;
        else if (strcmp(argv[i], "gui") == 0) gui = 1;
    }

    mount_fs("devtmpfs", "/dev", "devtmpfs", 0, NULL);
    mkdir("/dev/pts", 0755);
    mount_fs("devpts", "/dev/pts", "devpts", 0, "gid=5,mode=620");
    mount_fs("proc", "/proc", "proc", MS_NODEV | MS_NOEXEC | MS_NOSUID, NULL);
    mount_fs("sysfs", "/sys", "sysfs", MS_NODEV | MS_NOEXEC | MS_NOSUID, NULL);
    mount_fs("tmpfs", "/tmp", "tmpfs", MS_NODEV | MS_NOSUID, "mode=1777");
    mount_fs("tmpfs", "/run", "tmpfs", MS_NODEV | MS_NOSUID, "mode=0755");
    sethostname("cph2145-linux", 13);

    /* Best-effort virtio-rng entropy source for virt machines. */
    static const char *const rng_mods[] = {"virtio_mmio", "rng-core", "virtio-rng"};
    load_modules(rng_mods, sizeof(rng_mods) / sizeof(rng_mods[0]));

    if (persistent && mount_state(&ovl_etc, &ovl_opt) < 0) {
        perror("mount /state");
        reboot(RB_POWER_OFF);
        return 1;
    }
    if (net && enable_net() < 0) {
        perror("enable eth0");
        reboot(RB_POWER_OFF);
        return 1;
    }
    if (gui && enable_gui() < 0) {
        perror("warning: gui framebuffer unavailable");
    }

    if (access("/etc/rc.boot", X_OK) == 0) {
        char *rc_argv[] = {
            "/bin/sh", "/etc/rc.boot",
            persistent ? "persist" : "ephemeral",
            net ? "net" : "nonet",
            gui ? "gui" : "nogui",
            NULL
        };
        run_helper("/bin/sh", rc_argv);
    }

    pid_t shell = fork();
    if (shell == 0) {
        if (setsid() < 0) _exit(126);
        int fd = open(pick_console(), O_RDWR);
        if (fd < 0 || ioctl(fd, TIOCSCTTY, 0) < 0) _exit(126);
        for (int i = 0; i < 3; i++) if (dup2(fd, i) < 0) _exit(126);
        if (fd > 2) close(fd);
        setenv("PATH", "/bin:/sbin:/usr/bin:/usr/sbin", 1);
        setenv("HOME", persistent ? "/state/home" : "/root", 1);
        setenv("TERM", "vt100", 1);
        setenv("PS1", "arm64# ", 1);
        puts("CPH2145 Portable Linux 0.3 ready. Run cphctl, sysdiag, fbui, or exit to power off.");
        execl("/bin/sh", "sh", "-i", (char *)NULL);
        _exit(127);
    }
    if (shell < 0) perror("fork");
    while (shell > 0) {
        pid_t pid = wait(NULL);
        if (pid == shell || (pid < 0 && errno != EINTR)) break;
    }

    kill(-1, SIGTERM);
    usleep(200000);
    while (waitpid(-1, NULL, WNOHANG) > 0) {}
    kill(-1, SIGKILL);
    while (waitpid(-1, NULL, WNOHANG) > 0) {}
    sync();
    if (ovl_opt && umount("/opt") < 0) perror("unmount /opt");
    if (ovl_etc && umount("/etc") < 0) perror("unmount /etc");
    if (persistent && umount("/state") < 0) perror("unmount /state");
    reboot(RB_POWER_OFF);
    return 1;
}
