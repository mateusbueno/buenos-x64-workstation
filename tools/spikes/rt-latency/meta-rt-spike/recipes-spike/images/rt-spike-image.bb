SUMMARY = "Story 1.1 PREEMPT_RT latency spike image (throwaway, never a product image)"
DESCRIPTION = "SD-bootable measurement image: writable root, root autologin on the debug serial console, SSH with the builder's public key."
LICENSE = "MIT"

# Deliberately NOT requiring velora-image-base.inc and NOT applying INCOMPATIBLE_LICENSE: fio and rt-tests depend on bash (GPL-3.0).
# This image is a lab tool and is never shipped.

IMGCLASSES:remove = "populate_sdk_ext"
inherit core-image

IMAGE_FEATURES += "ssh-server-openssh"
IMAGE_LINGUAS = ""

IMAGE_INSTALL = " \
    packagegroup-core-boot \
    systemd-networkd \
    kernel-image \
    kernel-devicetree \
    kernel-modules \
    linux-firmware-rtl-nic \
    rt-spike-tools \
"
BAD_RECOMMENDATIONS += "kbd-keymaps-pine"

# meta-rockchip's SD card layout (loader area + one writable root, partition rootfsA) with an ext4 an old U-Boot can read; the NVMe
# stays untouched as load target.
WKS_FILE = "rt-spike-sd.wks"
# room on the SD card for results and outlier traces (KiB)
IMAGE_ROOTFS_EXTRA_SPACE = "2097152"

# SSH public key of the person building the image, passed at build time; never committed.
RT_SPIKE_AUTHORIZED_KEYS_FILE ?= ""
do_rootfs[file-checksums] += "${@'${RT_SPIKE_AUTHORIZED_KEYS_FILE}:True' if d.getVar('RT_SPIKE_AUTHORIZED_KEYS_FILE') else ''}"

ROOTFS_POSTPROCESS_COMMAND += "rt_spike_authorized_keys;"
rt_spike_authorized_keys() {
    keys="${RT_SPIKE_AUTHORIZED_KEYS_FILE}"
    if [ -z "$keys" ] || [ ! -s "$keys" ]; then
        bbfatal "RT_SPIKE_AUTHORIZED_KEYS_FILE='$keys' is not set, missing or empty: pass your SSH public key (build-image.sh does)"
    fi
    if grep -q "PRIVATE KEY" "$keys"; then
        bbfatal "RT_SPIKE_AUTHORIZED_KEYS_FILE='$keys' holds a PRIVATE key: pass the .pub file"
    fi
    install -d -m 0700 ${IMAGE_ROOTFS}${ROOT_HOME}/.ssh
    install -m 0600 "$keys" ${IMAGE_ROOTFS}${ROOT_HOME}/.ssh/authorized_keys
}
