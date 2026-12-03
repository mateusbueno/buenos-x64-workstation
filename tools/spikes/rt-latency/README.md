# Story 1.1 spike: PREEMPT_RT worst-case latency on the Orange Pi 5 Plus (RK3588)

Throwaway kit (`tools/spikes`). It prepares the go/no-go measurement of Story 1.1. **No measurement has been taken**; see `REPORT.md`.

Board on hand: Orange Pi 5 Plus, 16 GB, 1 TB NVMe (SanDisk SSD Plus, no partition table seen by `lsblk` on the vendor system). The story text says "ROCK 5B+ class"; this is an RK3588 board with a mainline device tree and a `meta-rockchip` machine (`orangepi-5-plus`).

## What is here

| Path | Role |
|---|---|
| `rt-latency.cfg` | kernel fragment (reusable unchanged) |
| `bootargs.inc` | `VELORA_BOOTARGS_RT`, isolated cores 5-7 (reusable unchanged) |
| `kas/rt-latency-opi5plus.yml`, `meta-rt-spike/` | spike image: includes the product kas file for the pins, adds the spike layer |
| `meta-rt-spike/recipes-spike/rt-spike-tools/files/` | `dsp-load.c`, `rt-preflight`, `rt-run`, `prefill-nvme` |
| `build-image.sh`, `audit_image.py` | Docker build and audit of the final `.config`, extlinux arguments and root partition |
| `analyze.py` | verdict (PASS / FAIL / INVALID) from a results directory |
| `test_analyze.py`, `test_scripts.py`, `fixtures/` | tests of the analyzer, preflight, prefill refusals and image audit; the fixtures are synthetic, not measurements |
| `REPORT.md` | report template, status NOT RUN |

The spike image is **not a product image**: root autologin on the debug serial console, SSH with your public key, writable root, and no licence policy (`fio` and `rt-tests` pull in GPL-3.0 `bash`). Do not ship it.

## 1. Build (Mac, Docker)

```
bash tools/spikes/rt-latency/build-image.sh        # first build 1.5-3 h, about 40 GB in the volume velora-rt-spike-build
```

Uses `~/.ssh/id_ed25519.pub` (override with `RT_SPIKE_SSH_PUBKEY`). The key is passed at build time and is never committed. Output in `build-rt-spike-output/` (git-ignored): `.wic`, `.wic.bmap`, `kernel.config`, `extlinux.conf`, package manifest. The script fails if the audit fails.

Tests that need no board: `python3 tools/spikes/rt-latency/test_analyze.py`.

## 2. Flash an SD card

Use a card of 8 GB or more, preferably a good endurance card: results are written to it during the run. On the Mac:

```
diskutil list                              # identify the SD card; check size and name twice
diskutil unmountDisk /dev/diskN
sudo dd if=build-rt-spike-output/rt-spike-image-orangepi-5-plus.wic of=/dev/rdiskN bs=4m
sync && diskutil eject /dev/diskN
```

`dd` to the wrong disk destroys it. `bmaptool copy` with the `.wic.bmap` (Linux) or Raspberry Pi Imager / balenaEtcher also work.

## 3. First boot and the SPI-flash caveat

Connect the debug UART (3.3 V adapter, GND/TX/RX on the 3-pin debug header) **before** powering on, and log it to a file:

```
screen -L /dev/tty.usbserial-XXXX 1500000
```

**It is not certain that the board uses this card's own loader; it probably does not.** A read-only check of the board showed that its 16 MB SPI flash holds the Orange Pi vendor bootloader (U-Boot SPL / U-Boot `2017.09-orangepi`, built 30 Aug 2024, `boot_targets=mmc0 mmc1 nvme mtd2 mtd1 mtd0 usb0 pxe dhcp`). The RK3588 boot ROM normally tries SPI before SD. **Nothing in this kit writes the SPI flash, and you should not either** (no `saveenv`, no `sf` commands, no vendor "write bootloader" tool).

What the image does so that the vendor U-Boot can boot it from the card:

- GPT root partition `rootfsA` with the legacy-bootable attribute, holding `/boot/extlinux/extlinux.conf`;
- a plain `/boot/Image` and an explicit `FDT /boot/rk3588-orangepi-5-plus.dtb` line (mainline device tree), not a FIT image;
- ext4 without `64bit`, `metadata_csum`, `metadata_csum_seed` and `orphan_file`.

The card still carries the mainline loader built by `meta-rockchip`, which is used only if the boot ROM or the SPI loader chooses it.

**Observed on 2026-12-03 booting the vendor card (serial log):** the SPL that runs is the SPI one (`U-Boot SPL 2017.09-orangepi`, 30 Aug 2024, DDR init v1.16). It prints `Trying to boot from MMC1` and loads a FIT at sector `0x4000` of the SD card: TF-A BL31 (fwver v1.56) and the card's own U-Boot proper (built 31 Aug 2026). This image puts its `u-boot.itb` at that same sector (`loader2`), so the likely chain is SPI SPL, then this card's mainline U-Boot and BL31.

**Observed on 2026-12-03 booting this spike image: boot loop, Linux never starts.** The SPI SPL loads the card's FIT, every hash check passes, it prints `Jumping to U-Boot(0x00800000) via ARM Trusted Firmware(0x00040000)`, and the board resets back to DDR init. No BL31 or U-Boot banner appears (49 jumps in one serial log). The cause is not confirmed; the suspect is the handoff from the vendor SPI SPL to the card's mainline FIT. The image does not boot on this board as built.

**Hybrid image (the way to boot it without touching the SPI flash).** `make_hybrid.py` copies the audited `.wic` and replaces only the 4 MiB `loader2` region with the one from the vendor image that is known to boot this board (pinned by SHA-256). Extract the `.img` from `Orangepi5plus_1.2.2_debian_bookworm_desktop_xfce_linux6.1.99.7z`, then:

```
python3 -I tools/spikes/rt-latency/make_hybrid.py VENDOR.img build-rt-spike-output/rt-spike-image-orangepi-5-plus.wic build-rt-spike-output/rt-spike-image-orangepi-5-plus.hybrid.wic
```

Flash the `.hybrid.wic` as in section 2 (with `dd`; the `.wic.bmap` does not describe it). The boot chain is then entirely vendor firmware up to U-Boot `2017.09-orangepi`, which reads this image's extlinux file; kernel and root filesystem are unchanged. **The vendor TF-A BL31 stays resident under Linux and can affect worst-case latency, so `REPORT.md` must say the run used it.** The vendor binaries are proprietary: do not commit or share the hybrid image. Rebuilding with `build-image.sh` deletes it.

**Observed on 2026-12-03 booting the hybrid image: it boots.** Serial log: DDR init v1.16, SPL `2017.09-orangepi`, TF-A BL31 v2.3 fwver v1.56 (built 27 Mar 2026), U-Boot `2017.09-orangepi` finds `/boot/extlinux/extlinux.conf` on `mmc 0:9`, Linux `6.18.52-yocto-standard` `SMP PREEMPT_RT` reaches multi-user with root autologin; NVMe and both RTL8125 ports are detected. The kernel command line matches `extlinux.conf`. The kernel lists `threadirqs` as unknown (PREEMPT_RT already threads interrupts). The image flashed that day put the SSH key under `/home/root` while root's home is `/root` (recipe since fixed): on such a card, run `mkdir -p /root/.ssh && cp /home/root/.ssh/authorized_keys /root/.ssh/ && chmod 700 /root/.ssh && chmod 600 /root/.ssh/authorized_keys` on the serial console (the image has no `install` command).

**Unverified until the first boot, check each in the serial log:**

1. Which loader runs: `U-Boot 2017.09-orangepi` (SPI) or a mainline `U-Boot 2026.x` (card). Record it, with the DDR init and BL31 version lines, in `REPORT.md`.
2. Which `mmcN` is the SD card, and that nothing earlier in `boot_targets` boots first (an eMMC module with a bootable system would; remove it or boot the card by hand).
3. That the vendor U-Boot reads the extlinux file at all (its boot command may try vendor methods or scripts first), reads this ext4, and loads `Image` and the DTB without overlap.
4. That it passes the extlinux `APPEND` line and the mainline DTB through unchanged: compare `cat /proc/cmdline` with `build-rt-spike-output/extlinux.conf`.
5. That mainline 6.18 works on the vendor boot firmware (TF-A BL31 provides PSCI and the SCMI clocks used by cpufreq; the NVMe, Ethernet and governor depend on it).

If it does not boot the card by itself, interrupt autoboot on the serial console and try, for this boot only: `run bootcmd_mmc1` (or `bootcmd_mmc0`); `printenv boot_targets bootcmd boot_prefixes` shows what it would do. Keep the log. If the vendor U-Boot cannot boot the image at all, stop and report; changing the SPI flash is a separate decision.

Boot firmware is part of the result: a latency measured on the vendor BL31 is a measurement of that firmware too.

## 4. Check the system

You are logged in as root on the serial console. For SSH: wired Ethernet uses DHCP (the vendor system names the port `enP3p49s0`; the mainline name may differ). `ip addr` shows the address; `ssh root@<address>`.

```
cat /proc/version               # contains PREEMPT_RT (mainline has no /sys/kernel/realtime)
cat /proc/cmdline
rt-preflight                    # every line ok, otherwise rt-run refuses to start
```

Cooling: fit the heatsink and fan you intend to use, and note it in the report. Throttling is visible in `monitor.csv`.

## 5. Optional: prefill the NVMe (destroys its content)

The run only reads the raw NVMe. Blocks that were never written are answered with zeros without touching flash, which makes the read load unrealistically light; `rt-run` samples the device and records how many sampled blocks hold data. To prefill, by hand:

```
lsblk /dev/nvme0n1              # confirm it is the disk you can lose
prefill-nvme /dev/nvme0n1        # asks you to type the serial number
```

It refuses a device with partitions, any filesystem or partition-table signature, or a mount. If the disk holds old data you want gone, removing signatures (`wipefs`) is your decision and your command. `rt-run` never calls it.

## 6. Run (at least 12 h)

```
systemd-run --unit=rt-run rt-run     # default 12.5 h; survives logout
journalctl -fu rt-run
```

Do not use the board during the run (serial or SSH commands add load and interrupts). What runs:

| Part | Setting |
|---|---|
| `dsp-load` | SCHED_FIFO 70 on cores 5, 6, 7; 1.333333 ms period, 70 % busy |
| `cyclictest` | SCHED_FIFO 98, one thread per core 5-7, interval 1333 us, histogram to 2000 us |
| `rtla timerlat hist` | kernel threads SCHED_FIFO 95 on cores 5-7, period 1333 us; stops at 50 us to save a trace, then restarts (first 50 outliers; after that it runs without a threshold) |
| `fio` | `--readonly`, raw NVMe, 64 KiB random read, O_DIRECT, queue depth 8, rate limited to 500 MiB/s (`FIO_RATE=0` removes the limit), cores 0-4 |
| `stress-ng` | cores 0-4: 5 CPU, 2 VM (2 GiB), 2 sync-I/O, 1 hdd on tmpfs |

Notes that affect interpretation: `rt-run` (and `cyclictest`) hold `/dev/cpu_dma_latency` at 0 until both measurement tools have finished, so deep CPU idle states are off while measuring (the engine would have to do the same); the two measurement tools run at the same time and each sees a little of the other; `rtla` has short gaps when it restarts after a trace.

If a load or measurement process dies, the run stops early and is INVALID. A short trial (`DURATION=300 rt-run`) checks the plumbing and is also INVALID by design. The lock `/run/rt-spike.lock` is in RAM, so a reboot after a crash or power loss clears it.

## 7. Collect and judge

```
scp -r root@<address>:/var/lib/rt-spike/results/<run> .
python3 tools/spikes/rt-latency/analyze.py <run>              # exit 0 PASS, 1 FAIL, 2 INVALID
python3 tools/spikes/rt-latency/analyze.py <run> --histograms hist.csv --report measured.md   # to copy into REPORT.md
```

Without a network, power off cleanly and read the SD card on a Linux machine.

PASS needs every condition: at least 12 h; maximum wakeup latency at most 100 us on every core 5-7 (cyclictest and rtla timerlat thread latency, including outliers in saved traces); fio at least 400 MB/s; no process died; no histogram overflow; every required file present; `/proc/version` reporting PREEMPT_RT. The required files are `meta.env`, `cyclictest.txt`, `timerlat/segments.txt`, each `timerlat/seg-*.txt` it lists (and the `.trace.txt.gz` of a segment that stopped on the threshold), `fio.json`, `dsp-load.txt`, `loads.txt` and `stress-ng.log`. The analyzer does not check `monitor.csv`, `dmesg-*.txt`, `interrupts-*.txt` or `kernel-config.gz`: look at temperature and frequency in `monitor.csv` by hand. Fill `REPORT.md` from the output, the serial log and the traces (`timerlat/*.trace.txt.gz` plus the auto-analysis in `timerlat/seg-*.txt`).

Only after a measured run may the product placeholders (`preempt-rt.cfg`, `velora-bootargs.inc`) be replaced by `rt-latency.cfg` and `bootargs.inc`.
