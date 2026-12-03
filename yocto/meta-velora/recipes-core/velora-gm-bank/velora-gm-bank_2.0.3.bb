SUMMARY = "Factory General MIDI library (GeneralUser GS 2.0.3, resampled to 44.1/48 kHz, imported by the librarian)"
DESCRIPTION = "Installs the bundle built by tools/gm/build_gm_bundle.py as library 00000000-0000-0000-0000-000000000002 \
(the engine's kGmLibraryId) under /usr/share/velora/factory-lib, and copies it to /data/lib on first boot (tmpfiles C: only when absent), \
because the root filesystem is read-only and the librarian owns /data/lib. The sample bank is never in git: build it on the build host first and point \
VELORA_GM_BUNDLE_DIR at the data root it wrote (the directory that holds lib/). License: GeneralUser GS License v2.0 (see THIRD_PARTY_NOTICES.md section 10)."
# Not an OSI licence; the notice ships in /usr/share/licenses/velora/THIRD_PARTY_NOTICES.md (velora-system-config).
LICENSE = "CLOSED"

GM_LIBRARY_ID = "00000000-0000-0000-0000-000000000002"

inherit allarch

# Needs the environment variable to reach bitbake (BB_ENV_PASSTHROUGH_ADDITIONS += "VELORA_GM_BUNDLE_DIR"), or set it in local.conf / the kas file.
VELORA_GM_BUNDLE_DIR ??= ""
S = "${UNPACKDIR}"

do_install() {
    if [ -z "${VELORA_GM_BUNDLE_DIR}" ] || [ ! -L "${VELORA_GM_BUNDLE_DIR}/lib/${GM_LIBRARY_ID}/current" ]; then
        bbfatal "VELORA_GM_BUNDLE_DIR must name the data root written by tools/gm/build_gm_bundle.py (lib/${GM_LIBRARY_ID}/current missing)"
    fi
    install -d ${D}${datadir}/velora/factory-lib
    cp -a ${VELORA_GM_BUNDLE_DIR}/lib/${GM_LIBRARY_ID} ${D}${datadir}/velora/factory-lib/
    # first boot: /data is a journaled partition mounted before systemd-tmpfiles-setup; C copies only when the target does not exist yet
    install -d ${D}${sysconfdir}/tmpfiles.d
    echo "C /data/lib/${GM_LIBRARY_ID} 0755 velora-librarian velora-librarian - ${datadir}/velora/factory-lib/${GM_LIBRARY_ID}" \
        > ${D}${sysconfdir}/tmpfiles.d/20-velora-gm-bank.conf
}

FILES:${PN} = "${datadir}/velora/factory-lib ${sysconfdir}/tmpfiles.d/20-velora-gm-bank.conf"
RDEPENDS:${PN} += "velora-system-config velora-service-users"
# a bundle is already compressed/encoded data
INHIBIT_PACKAGE_STRIP = "1"
INHIBIT_PACKAGE_DEBUG_SPLIT = "1"
