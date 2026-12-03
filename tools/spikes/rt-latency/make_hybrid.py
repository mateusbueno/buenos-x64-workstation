#!/usr/bin/env python3
"""Story 1.1 spike: make a hybrid SD image that the Orange Pi 5 Plus SPI loader can boot.

Copies the audited spike .wic and replaces its 4 MiB `loader2` region (TF-A BL31 + U-Boot) with the one from the
Orange Pi vendor image. The vendor binaries are read from your own download and are never committed.

usage: make_hybrid.py VENDOR.img SPIKE.wic OUTPUT.wic
"""
import hashlib
import os
import shutil
import sys

OFFSET = 16384 * 512  # sector 0x4000, where the SPI SPL looks for the FIT
LENGTH = 4 * 1024 * 1024
# loader2 region of Orangepi5plus_1.2.2_debian_bookworm_desktop_xfce_linux6.1.99.img, the image that booted this board
VENDOR_SHA256 = "32dab9927dfcaa1239a39f8e19f82015b41bde8d30c01c928696b1feadf66ed0"
FIT_MAGIC = b"\xd0\x0d\xfe\xed"


def region(path):
    with open(path, "rb") as f:
        f.seek(OFFSET)
        data = f.read(LENGTH)
    if len(data) != LENGTH or not data.startswith(FIT_MAGIC):
        sys.exit(f"error: {path} has no FIT at sector 0x4000")
    return data


def main(argv):
    if len(argv) != 4:
        sys.exit(__doc__)
    vendor, wic, out = argv[1:]
    loader = region(vendor)
    if hashlib.sha256(loader).hexdigest() != VENDOR_SHA256:
        sys.exit(f"error: {vendor} is not the pinned vendor image (loader2 hash differs)")
    region(wic)
    if os.path.exists(out) and (os.path.samefile(out, wic) or os.path.samefile(out, vendor)):
        sys.exit("error: OUTPUT must not be one of the inputs")
    partial = out + ".partial"
    shutil.copyfile(wic, partial)
    with open(partial, "r+b") as f:
        f.seek(OFFSET)
        f.write(loader)
    if os.path.getsize(partial) != os.path.getsize(wic) or region(partial) != loader:
        sys.exit("error: the written image failed verification")
    os.replace(partial, out)
    print(f"hybrid image: {out}")


if __name__ == "__main__":
    main(sys.argv)
