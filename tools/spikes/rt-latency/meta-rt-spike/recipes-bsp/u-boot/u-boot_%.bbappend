# Story 1.1 spike: boot from the SD card (meta-rockchip's rockchip.wks names the root partition rootfsA) with a writable root.
# Set here because velora-bootargs.inc (distro) assigns the A/B slot root unconditionally and removes the "rw" kernel argument.
UBOOT_EXTLINUX_ROOT = "root=PARTLABEL=rootfsA rw"
