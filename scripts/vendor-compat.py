"""Minimal source compatibility edits in the unpacked development tree."""
from pathlib import Path
import sys

root = Path(sys.argv[1])
edits = [
    ("kernel/msm-4.19/techpack/display/oplus/oplus_display_panel.c",
     b"void __exit oplus_display_panel_exit()", b"void __exit oplus_display_panel_exit(void)"),
    ("vendor/oplus/kernel/system/uboot_log/uboot_log.c",
     b"int ubootback_thread_fn()", b"int ubootback_thread_fn(void *unused)"),
    ("vendor/oplus/kernel/system/oplus_project/qcom/oplus_project.c",
     b"static void update_manifest(struct proc_dir_entry *parent)",
     b"static void __init update_manifest(struct proc_dir_entry *parent)"),
    ("vendor/oplus/kernel/system/oplus_project/qcom/oplus_project.c",
     b"static void update_telephony_manifest(struct proc_dir_entry *parent)",
     b"static void __init update_telephony_manifest(struct proc_dir_entry *parent)"),
    ("vendor/oplus/kernel/system/misc/bootloader_log.c",
     b"static int __init of_bootloader_log_platform_data(",
     b"static int of_bootloader_log_platform_data("),
    # GNU Make 4.3 evaluates $(shell ...) inside exported cmd_* macros when
    # Qualcomm audio-kernel Kbuilds use bare `export`; defer size_append to $$(...).
    ("kernel/msm-4.19/scripts/Makefile.lib",
     b"size_append = printf $(shell\t\t\t\t\t\t\\\n"
     b"dec_size=0;\t\t\t\t\t\t\t\t\\\n"
     b"for F in $1; do\t\t\t\t\t\t\t\t\\\n"
     b"\tfsize=$$($(CONFIG_SHELL) $(srctree)/scripts/file-size.sh $$F);\t\\\n"
     b"\tdec_size=$$(expr $$dec_size + $$fsize);\t\t\t\t\\\n"
     b"done;\t\t\t\t\t\t\t\t\t\\\n"
     b"printf \"%08x\\n\" $$dec_size |\t\t\t\t\t\t\\\n"
     b"\tsed 's/\\(..\\)/\\1 /g' | {\t\t\t\t\t\\\n"
     b"\t\tread ch0 ch1 ch2 ch3;\t\t\t\t\t\\\n"
     b"\t\tfor ch in $$ch3 $$ch2 $$ch1 $$ch0; do\t\t\t\\\n"
     b"\t\t\tprintf '%s%03o' '\\\\' $$((0x$$ch)); \t\t\\\n"
     b"\t\tdone;\t\t\t\t\t\t\t\\\n"
     b"\t}\t\t\t\t\t\t\t\t\\\n"
     b")",
     b"size_append = printf \"$$(dec_size=0; for F in $1; do "
     b"fsize=$$($(CONFIG_SHELL) $(srctree)/scripts/file-size.sh $$F); "
     b"dec_size=$$((dec_size + fsize)); done; printf '%08x\\n' $$dec_size | "
     b"sed 's/\\(..\\)/\\1 /g' | { read ch0 ch1 ch2 ch3; for ch in $$ch3 $$ch2 $$ch1 $$ch0; do "
     b"printf '%s%03o' '\\\\' $$((0x$$ch)); done; })\""),
]
for relative, old, new in edits:
    path = root / relative
    data = path.read_bytes()
    if data.count(new) == 1 and old not in data: continue
    if data.count(old) != 1 or new in data:
        raise SystemExit(f"Unexpected release source: {relative}")
    path.write_bytes(data.replace(old, new))
    print("Applied compiler compatibility edit:", relative)
