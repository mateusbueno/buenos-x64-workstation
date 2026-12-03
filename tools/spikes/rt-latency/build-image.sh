#!/usr/bin/env bash
# Story 1.1 spike: build the SD image for the Orange Pi 5 Plus in Docker (kas + bitbake) and audit it. Writes nothing to any board.
# Output: build-rt-spike-output/ (.wic, .wic.bmap, final kernel .config, extlinux.conf, package manifest).
# Environment: RT_SPIKE_SSH_PUBKEY (default ~/.ssh/id_ed25519.pub), RT_SPIKE_BUILD_VOLUME, RT_SPIKE_THREADS (default 6).
# A first build takes 1.5-3 h and needs roughly 40 GB in the Docker volume.
set -euo pipefail

SPIKE_REL=tools/spikes/rt-latency
REPO_ROOT="$(cd "$(dirname "$0")/../../.." && pwd -P)"
IMAGE_NAME="velora-yocto-builder"
VOLUME_NAME="${RT_SPIKE_BUILD_VOLUME:-velora-rt-spike-build}"
OUT_DIR="$REPO_ROOT/build-rt-spike-output"
SSH_KEY="${RT_SPIKE_SSH_PUBKEY:-$HOME/.ssh/id_ed25519.pub}"
THREADS="${RT_SPIKE_THREADS:-6}"

# nothing from an earlier build may survive a failing one under a flashable name
rm -f "$OUT_DIR"/rt-spike-image-orangepi-5-plus.* "$OUT_DIR/kernel.config" "$OUT_DIR/extlinux.conf"

if [ ! -s "$SSH_KEY" ]; then
    echo "error: SSH public key $SSH_KEY not found (set RT_SPIKE_SSH_PUBKEY)" >&2
    exit 1
fi
if grep -q "PRIVATE KEY" "$SSH_KEY" || ! head -n1 "$SSH_KEY" | grep -Eq '^(ssh-|ecdsa-|sk-)'; then
    echo "error: $SSH_KEY is not an SSH public key" >&2
    exit 1
fi
# docker -v takes a relative path for a volume name
SSH_KEY="$(cd "$(dirname "$SSH_KEY")" && pwd -P)/$(basename "$SSH_KEY")"
case "$THREADS" in '' | *[!0-9]*) echo "error: RT_SPIKE_THREADS must be a number" >&2; exit 1 ;; esac

mkdir -p "$OUT_DIR"
echo "=== RT latency spike image: orangepi-5-plus ==="
echo "Volume: $VOLUME_NAME   Output: $OUT_DIR"

docker build -q -t "$IMAGE_NAME" "$REPO_ROOT/yocto/docker" >/dev/null
docker volume create "$VOLUME_NAME" >/dev/null
docker run --rm -u root -v "$VOLUME_NAME":/work "$IMAGE_NAME" chown builder:builder /work

docker run --rm \
    --name velora-rt-spike-build-run \
    -v "$VOLUME_NAME":/work \
    -v "$REPO_ROOT/yocto":/src/yocto:ro \
    -v "$REPO_ROOT/$SPIKE_REL":/src/spike:ro \
    -v "$REPO_ROOT/THIRD_PARTY_NOTICES.md":/src/THIRD_PARTY_NOTICES.md:ro \
    -v "$SSH_KEY":/certs/id_ed25519.pub:ro \
    -v "$OUT_DIR":/out \
    -e THREADS="$THREADS" \
    "$IMAGE_NAME" bash -c '
set -euo pipefail
PROJ=/work/proj
SPIKE=$PROJ/tools/spikes/rt-latency
mkdir -p "$PROJ/yocto" "$SPIKE" "$PROJ/.yocto-work/build"
rsync -a --delete --exclude .yocto-work /src/yocto/ "$PROJ/yocto/"
rsync -a --delete --exclude __pycache__ /src/spike/ "$SPIKE/"
# the product layer is parsed too, and one of its recipes lists this file (as yocto/build-image-docker.sh does)
mkdir -p "$PROJ/yocto/meta-velora/recipes-core/velora-system-config/files"
cp /src/THIRD_PARTY_NOTICES.md "$PROJ/THIRD_PARTY_NOTICES.md"
cp /src/THIRD_PARTY_NOTICES.md "$PROJ/yocto/meta-velora/recipes-core/velora-system-config/files/THIRD_PARTY_NOTICES.md"
cd "$PROJ"
export KAS_WORK_DIR="$PROJ" KAS_BUILD_DIR="$PROJ/.yocto-work/build"

cat > "$SPIKE/kas/build-local.yml" <<KAS
header:
  version: 14
  includes:
    - rt-latency-opi5plus.yml
local_conf_header:
  rt-spike-build: |
    RT_SPIKE_AUTHORIZED_KEYS_FILE = "/certs/id_ed25519.pub"
    BB_NUMBER_THREADS = "$THREADS"
    PARALLEL_MAKE = "-j $THREADS"
KAS

kas build tools/spikes/rt-latency/kas/build-local.yml

DEPLOY="$KAS_BUILD_DIR/tmp/deploy/images/orangepi-5-plus"
OUT=/out/rt-spike-image-orangepi-5-plus
cp -L "$DEPLOY/rt-spike-image-orangepi-5-plus.rootfs.wic" "$OUT.unaudited"
cp -L "$DEPLOY/rt-spike-kernel.config" /out/kernel.config

echo "==> Auditing the final kernel configuration and boot arguments"
python3 -I "$SPIKE/audit_image.py" --fragment "$SPIKE/rt-latency.cfg" --bootargs "$SPIKE/bootargs.inc" \
    --config /out/kernel.config --wic "$OUT.unaudited" --extlinux-out /out/extlinux.conf

# only an audited image gets the name the README says to flash
cp -L "$DEPLOY/rt-spike-image-orangepi-5-plus.rootfs.wic.bmap" "$OUT.wic.bmap"
cp -L "$DEPLOY/rt-spike-image-orangepi-5-plus.rootfs.manifest" "$OUT.manifest"
mv "$OUT.unaudited" "$OUT.wic"
'

echo "=== Build and audit finished ==="
ls -lh "$OUT_DIR"
