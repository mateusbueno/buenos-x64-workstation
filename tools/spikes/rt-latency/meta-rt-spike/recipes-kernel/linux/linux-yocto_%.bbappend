# Story 1.1 spike: append ../../../rt-latency.cfg after the product fragments (layer priority 20) and keep the final .config.
FILESEXTRAPATHS:prepend := "${THISDIR}/../../..:"
SRC_URI:append = " file://rt-latency.cfg"

# build-image.sh audits the final configuration; deploy it so it survives rm_work.
do_deploy:append() {
    install -m 0644 ${B}/.config ${DEPLOYDIR}/rt-spike-kernel.config
}
