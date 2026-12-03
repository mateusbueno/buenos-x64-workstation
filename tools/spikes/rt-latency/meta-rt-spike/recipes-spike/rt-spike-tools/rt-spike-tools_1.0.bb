SUMMARY = "Story 1.1 latency spike: load generator, preflight, run and manual NVMe prefill scripts"
LICENSE = "MIT"
LIC_FILES_CHKSUM = "file://${COREBASE}/meta/COPYING.MIT;md5=3da9cfbcb788c80a0384361b4de20420"

SRC_URI = " \
    file://dsp-load.c \
    file://rt-preflight \
    file://rt-run \
    file://prefill-nvme \
    file://10-spike-autologin.conf \
    file://10-spike-wired.network \
"
S = "${UNPACKDIR}"

# autologin drop-in names the machine's debug console
SPIKE_CONSOLE = "ttyS2"

do_compile() {
    ${CC} ${CFLAGS} -Wall -Wextra -Werror -pthread ${UNPACKDIR}/dsp-load.c -o ${B}/dsp-load ${LDFLAGS}
}

do_install() {
    install -d ${D}${bindir} ${D}${sbindir}
    install -m 0755 ${B}/dsp-load ${D}${bindir}/dsp-load
    install -m 0755 ${UNPACKDIR}/rt-preflight ${D}${bindir}/rt-preflight
    install -m 0755 ${UNPACKDIR}/rt-run ${D}${bindir}/rt-run
    install -m 0755 ${UNPACKDIR}/prefill-nvme ${D}${sbindir}/prefill-nvme
    install -d ${D}${sysconfdir}/systemd/system/serial-getty@${SPIKE_CONSOLE}.service.d
    sed 's|@AGETTY@|${base_sbindir}/agetty|' ${UNPACKDIR}/10-spike-autologin.conf \
        > ${D}${sysconfdir}/systemd/system/serial-getty@${SPIKE_CONSOLE}.service.d/10-spike-autologin.conf
    install -d ${D}${sysconfdir}/systemd/network
    install -m 0644 ${UNPACKDIR}/10-spike-wired.network ${D}${sysconfdir}/systemd/network/10-spike-wired.network
}

FILES:${PN} += "${sysconfdir}"
RDEPENDS:${PN} = " \
    rt-tests \
    rtla \
    fio \
    stress-ng \
    util-linux-agetty \
    util-linux-blkid \
    util-linux-findmnt \
    util-linux-lsblk \
    util-linux-taskset \
"
