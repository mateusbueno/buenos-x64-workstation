#!/usr/bin/env python3
"""Story 1.1 spike: audit a built image against the committed kernel fragment and boot arguments.

audit_image.py --fragment rt-latency.cfg --bootargs bootargs.inc --config <final .config> --wic <image.wic>
(or --extlinux <extlinux.conf> instead of --wic). Needs debugfs (e2fsprogs) to read the wic root partition.
"""
import argparse
import re
import struct
import subprocess
import sys
import uuid
from pathlib import Path

ROOT_PARTITION = "rootfsA"
KERNEL_PATH = "/boot/Image"
FDT_PATH = "/boot/rk3588-orangepi-5-plus.dtb"
# ext4 features the vendor U-Boot 2017.09 in SPI flash is not relied on to understand
FORBIDDEN_EXT4 = ("64bit", "metadata_csum", "metadata_csum_seed", "orphan_file")


def parse_config(text):
    """Return {CONFIG_X: value}; options that are not set are absent."""
    values = {}
    for line in text.splitlines():
        m = re.match(r"^(CONFIG_\w+)=(.*)$", line.strip())
        if m:
            values[m.group(1)] = m.group(2)
    return values


def check_config(fragment_text, config_text):
    final = parse_config(config_text)
    errors = []
    wanted = 0
    for line in fragment_text.splitlines():
        line = line.strip()
        off = re.match(r"^# (CONFIG_\w+) is not set$", line)
        on = re.match(r"^(CONFIG_\w+)=(.*)$", line)
        if on:
            wanted += 1
            got = final.get(on.group(1))
            if got != on.group(2):
                errors.append(f"{on.group(1)}: fragment wants {on.group(2)}, final .config has {got or 'not set'}")
        elif off:
            wanted += 1
            if final.get(off.group(1), "n") != "n":
                errors.append(f"{off.group(1)}: fragment wants it off, final .config has {final[off.group(1)]}")
    if not wanted:
        errors.append("the fragment names no option")
    return errors


def parse_bootargs(inc_text):
    m = re.search(r'^VELORA_BOOTARGS_RT\s*=\s*"([^"]*)"', inc_text, re.M)
    if not m or not m.group(1).split():
        raise ValueError("bootargs.inc: no VELORA_BOOTARGS_RT assignment found")
    return m.group(1).split()


def check_extlinux(wanted, extlinux_text):
    lines = [l.split()[1:] for l in extlinux_text.splitlines() if l.split()[:1] == ["APPEND"]]
    if not lines:
        return ["extlinux.conf has no APPEND line"]
    errors = []
    for args in lines:
        for token in wanted:
            if token not in args:
                errors.append(f"extlinux APPEND lacks '{token}'")
        # a repeated key would silently override the spike value
        for token in wanted:
            key = token.split("=")[0]
            others = [a for a in args if a.split("=")[0] == key and a not in wanted]
            if others:
                errors.append(f"extlinux APPEND also has {others} for '{key}'")
        if f"root=PARTLABEL={ROOT_PARTITION}" not in args:
            errors.append(f"extlinux APPEND does not boot root=PARTLABEL={ROOT_PARTITION}")
        if "rw" not in args or "ro" in args:
            errors.append("extlinux APPEND does not mount the root writable (needs rw, no ro)")
    return errors


def check_boot_files(extlinux_text):
    """The loader that reads the card is probably the vendor U-Boot in SPI flash: plain Image plus explicit FDT, no FIT."""
    errors = []
    for key, want in (("KERNEL", KERNEL_PATH), ("FDT", FDT_PATH)):
        got = [l.split()[1:] for l in extlinux_text.splitlines() if l.split()[:1] == [key]]
        if not got or any(g != [want] for g in got):
            errors.append(f"extlinux.conf: {key} must be {want}, found {got or 'none'}")
    return errors


def check_ext4_features(dumpe2fs_text):
    m = re.search(r"^Filesystem features:\s*(.*)$", dumpe2fs_text, re.M)
    if not m:
        return ["cannot read the ext4 feature list of the root partition"]
    bad = [f for f in FORBIDDEN_EXT4 if f in m.group(1).split()]
    return [f"root partition has ext4 features an old U-Boot may not read: {' '.join(bad)}"] if bad else []


def gpt_partition_offset(wic, name):
    """Byte offset of the GPT partition called `name` in a raw disk image (512-byte sectors)."""
    with open(wic, "rb") as f:
        f.seek(512)
        header = f.read(92)
        if header[:8] != b"EFI PART":
            raise ValueError(f"{wic}: no GPT header")
        entries_lba = struct.unpack_from("<Q", header, 72)[0]
        count, size = struct.unpack_from("<II", header, 80)
        f.seek(entries_lba * 512)
        for _ in range(count):
            entry = f.read(size)
            if uuid.UUID(bytes_le=entry[:16]).int and entry[56:128].decode("utf-16-le").rstrip("\0") == name:
                return struct.unpack_from("<Q", entry, 32)[0] * 512
    raise ValueError(f"{wic}: no partition named {name}")


def run_debugfs(wic, request):
    offset = gpt_partition_offset(wic, ROOT_PARTITION)
    return subprocess.run(["debugfs", "-R", request, f"{wic}?offset={offset}"], capture_output=True, text=True)


def read_from_wic(wic, path):
    p = run_debugfs(wic, f"cat {path}")
    if p.returncode != 0 or not p.stdout:
        raise ValueError(f"cannot read {path} from {wic}: {p.stderr.strip()}")
    return p.stdout


def check_image_contents(wic):
    errors = check_ext4_features(run_debugfs(wic, "stats -h").stdout)
    for path in (KERNEL_PATH, FDT_PATH):
        # stat follows nothing by itself: a symlink reports its target, which must exist too
        out = run_debugfs(wic, f"stat {path}").stdout
        if "Inode:" not in out:
            errors.append(f"{path} is not in the root partition")
            continue
        link = re.search(r'Fast link dest: "([^"]+)"', out)
        if link:
            target = link.group(1)
            target = target if target.startswith("/") else f"{path.rsplit('/', 1)[0]}/{target}"
            if "Inode:" not in run_debugfs(wic, f"stat {target}").stdout:
                errors.append(f"{path} links to {target}, which is not in the root partition")
    return errors


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fragment", required=True, type=Path)
    ap.add_argument("--bootargs", required=True, type=Path)
    ap.add_argument("--config", required=True, type=Path)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--wic", type=Path)
    src.add_argument("--extlinux", type=Path)
    ap.add_argument("--extlinux-out", type=Path, help="save the extlinux.conf read from the image")
    a = ap.parse_args(argv)
    try:
        extlinux = a.extlinux.read_text() if a.extlinux else read_from_wic(a.wic, "/boot/extlinux/extlinux.conf")
        if a.extlinux_out:
            a.extlinux_out.write_text(extlinux)
        errors = check_config(a.fragment.read_text(), a.config.read_text())
        errors += check_extlinux(parse_bootargs(a.bootargs.read_text()), extlinux)
        errors += check_boot_files(extlinux)
        if a.wic:
            errors += check_image_contents(a.wic)
    except (OSError, ValueError) as e:
        errors = [str(e)]
    if errors:
        print("image audit FAILED:")
        for e in errors:
            print("  -", e)
        return 1
    print("image audit: ok (every fragment option is in the final .config; extlinux boots the spike arguments)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
