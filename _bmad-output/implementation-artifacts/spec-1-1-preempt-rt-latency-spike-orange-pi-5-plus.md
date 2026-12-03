---
title: 'Story 1.1 preparation: PREEMPT_RT latency spike kit for the Orange Pi 5 Plus'
type: 'feature'
created: '2026-12-03'
status: 'done'
baseline_commit: '379ecde0d9ee50e203c9998836e887d5c9382fc6'
route: 'dispatch'
review_loop_iteration: 0
context: ['{project-root}/_bmad-output/implementation-artifacts/epic-1-context.md']
---

<frozen-after-approval reason="human-owned intent — do not modify unless human renegotiates">

## Intent

**Problem:** Story 1.1 (RK3588 go/no-go on worst-case latency) has nothing to run: the kernel fragment and boot arguments are placeholders, no image targets the board on hand (Orange Pi 5 Plus, 16 GB, 1 TB NVMe), and there are no load, measurement or report tools.

**Approach:** Prepare everything that does not need the board: a self-contained spike kit under `tools/spikes/rt-latency/` that builds an SD-bootable mainline 6.18 PREEMPT_RT image for `orangepi-5-plus` in Docker on the Mac, runs the load and measurement for at least 12 h, and turns the results into a GO/NO-GO report.

**Decisions:**
- Spike image login: both root autologin on the debug serial console and SSH with the user's public key (`~/.ssh/id_ed25519.pub`, passed at build time, never committed). Spike image only.
- NVMe load: read-only `fio` on the raw device by default; plus an opt-in prefill step that the user runs by hand before the test. Prefill destroys data: it never runs automatically, refuses a device with partitions, a filesystem or a mount, and requires the device serial number typed back.

## Boundaries & Constraints

**Always:** Mainline `linux-yocto` 6.18, `CONFIG_PREEMPT_RT`, no out-of-tree RT patches, no vendor kernel. Isolated cores 5-7 (Cortex-A76), `isolcpus`, `nohz_full`, `rcu_nocbs`, `performance` governor. Load and thresholds exactly as in Story 1.1 of `epics.md`. The fragment and boot arguments live in `tools/spikes/rt-latency/` in a form a later image can reuse unchanged. Existing product images, kas files and `ci/` checks keep their behaviour.

**Never:** Run anything on the board, flash a card, or write to the board's SPI flash. Claim GO/NO-GO or any latency number. Replace the product placeholders (`preempt-rt.cfg`, `velora-bootargs.inc`) before a measured run. Make the product layer or build depend on `tools/spikes/`. Ship the spike image as a product image (it is exempt from the licence policy because `fio`/`rt-tests` pull GPL-3.0 `bash`).

## I/O & Edge-Case Matrix

| Scenario | Input / State | Expected Output / Behavior | Error Handling |
|----------|--------------|---------------------------|----------------|
| Passing run | ≥12 h, max ≤100 µs on cores 5-7, fio ≥400 MB/s | Analyzer prints per-core max, p99.99, histogram; verdict PASS | N/A |
| Latency over | any isolated core max >100 µs | verdict FAIL naming the cores | non-zero exit |
| Invalid run | <12 h, fio <400 MB/s, load process died, histogram overflow, missing file, `realtime` ≠ 1 | verdict INVALID with every reason | non-zero exit, never PASS |
| Prefill refused | device has partitions, filesystem or mount, or typed serial differs | nothing is written | non-zero exit with the reason |
| Not RT | preflight on a non-RT kernel, cores not isolated, governor not `performance`, no NVMe | run refuses to start | message names the failed check |

</frozen-after-approval>

## Code Map

- `yocto/kas/velora-dev.yml` -- pinned layers, `machine: rock-5b`, `target: velora-image-dev`; include it from a spike kas file and override machine/target; do not edit.
- `meta-rockchip` (pinned 9d02575) -- already has `conf/machine/orangepi-5-plus.conf` (dtb `rockchip/rk3588-orangepi-5-plus.dtb`, U-Boot `orangepi-5-plus-rk3588_defconfig`), closed rkbin DDR/TF-A.
- `yocto/meta-velora/recipes-kernel/linux/linux-yocto_%.bbappend` -- adds `preempt-rt.cfg` (placeholder), `velora-dev.cfg`, `velora-rauc.cfg`; the spike layer appends its fragment after these.
- `yocto/meta-velora/conf/distro/include/velora-bootargs.inc` -- `VELORA_BOOTARGS_RT ?=` is overridable; `VELORA_BOOTARGS_BASE` is `noresume ro`, `UBOOT_EXTLINUX_ROOT = "root=PARTLABEL=rootfs.0"` (hard assignment, `rw` removed): the spike image needs a writable root that boots from SD.
- `yocto/meta-velora/conf/distro/velora.conf` -- `SERIAL_CONSOLES = "1500000;ttyS2"`, kernel pin `6.18%`.
- `yocto/meta-velora/files/wic/velora-nvme.wks` -- product A/B layout with `/data` on `nvme0n1`; do not use for the spike (use the meta-rockchip SD layout).
- `yocto/meta-velora/recipes-core/images/velora-image-base.inc` -- read-only root, RAUC keys, licence block; the spike image does not require it.
- `yocto/build-image-docker.sh`, `yocto/docker/Dockerfile` -- pattern to reuse: builder image, named volume, rsync into `/work`. The previous image and volume no longer exist locally (full rebuild, 1.5-3 h; Docker VM has 10 CPUs, 7.7 GiB; 66 GB free on disk).
- Recipes available in pinned layers: `rt-tests`, `stress-ng` (oe-core); `fio`, `rtla` (meta-oe).

## Tasks & Acceptance

**Execution:**
- [x] `tools/spikes/rt-latency/rt-latency.cfg`, `bootargs.inc` -- kernel fragment (PREEMPT_RT, NO_HZ_FULL, RCU_NOCB, performance governor, timerlat/osnoise tracers, NVMe built in) and boot arguments
- [x] `tools/spikes/rt-latency/kas/rt-latency-opi5plus.yml`, `meta-rt-spike/` -- machine `orangepi-5-plus`, spike image with writable root, tools, kernel append
- [x] `tools/spikes/rt-latency/meta-rt-spike/recipes-spike/` -- `dsp-load` (C, SCHED_FIFO below cyclictest, ~70% of each 1.333 ms period on cores 5-7), preflight and run scripts (cyclictest, rtla timerlat with trace capture above 50 µs, fio 64 KiB O_DIRECT random read, stress-ng, results kept on the SD card), plus the manual `prefill-nvme` script
- [x] `tools/spikes/rt-latency/analyze.py`, `test_analyze.py` -- verdict per the I/O matrix, with fixtures
- [x] `tools/spikes/rt-latency/build-image.sh` -- Docker build producing `.wic` and `.wic.bmap`, config audit of the final kernel `.config` and extlinux arguments
- [x] `tools/spikes/rt-latency/README.md`, `REPORT.md`, `tools/spikes/README.md` -- procedure (flash, serial, run, collect, SPI-flash caveat) and report template marked NOT RUN

**Acceptance Criteria:**
- Given the Mac with Docker, when `build-image.sh` runs, then it produces an SD image for `orangepi-5-plus` whose final kernel `.config` has every option of the fragment and whose extlinux arguments contain the spike boot arguments.
- Given the repository, when `yocto/ci/static_checks.py` runs, then it passes as before.
- Given no board run, when `REPORT.md` is read, then every measurement field is empty and the status is NOT RUN.

## Implementation Notes

- Board fact received during implementation (read-only check): the 16 MB SPI flash holds the Orange Pi vendor U-Boot `2017.09-orangepi` (`boot_targets=mmc0 mmc1 nvme mtd2 mtd1 mtd0 usb0 pxe dhcp`). The image therefore boots a plain `Image` with an explicit `FDT` line (no FIT) from an ext4 without `64bit`/`metadata_csum`/`metadata_csum_seed`/`orphan_file` (`meta-rt-spike/files/wic/rt-spike-sd.wks`); the audit checks both. Whether that U-Boot boots the card is unverified (README, section 3). Wired interface on the vendor system `enP3p49s0`; NVMe SanDisk SSD Plus 1TB without a partition table.
- Verified without the board: image build and audit; `test_analyze.py` (includes `test_scripts.py`); `static_checks.py`; short runs of `rt-run` from the built rootfs in a privileged container on a non-RT kernel with a stub preflight (and a stub `rtla`, as that kernel has no timerlat tracer), analyzed as INVALID.
- Not verified: anything on the board; real `rtla` output (parser written from the pinned 6.18 source).

## Spec Change Log

## Review Triage Log

| Finding | Verdict / route | Evidence |
|---|---|---|
| B1 corrupt gzip trace raises zlib.error | medium / patch | add_trace and guard do not catch zlib.error; traceback exits 1, read as FAIL |
| B2 cyclictest or timerlat dies, run not stopped | medium / patch | main loop ends when cyclictest exits with `died` empty, then waits for the timerlat loop |
| B3 empty stress-ng.log passes | low / patch | check_stress only searches for "unsuccessful run"; direct correction |
| B4 overflow yields INVALID, not FAIL | false | frozen matrix lists histogram overflow as INVALID; cores over the limit are still printed |
| B5 monitor.csv not analyzed, README says all files | low / patch (README wording only) | parsing it is more than a direct correction; the wording is corrected |
| B6 report() fields differ from template | low / rejected | missing fields are filled by hand; fix adds new data collection |
| B7 irqaffinity/threadirqs not checked at run time | low / rejected | build audit checks them; fix adds guards for an unobserved state |
| B8 overruns and unfilled NVMe only warn | low / rejected | story thresholds do not include overruns; read-only default is a recorded human decision and warns |
| B9 stale or unaudited .wic left under flashable name | medium / patch | outputs removed only after kas build; copied before audit |
| B10a relative SSH key path | low / patch | docker -v treats a bare name as a volume; direct correction |
| B10b RT_SPIKE_THREADS=0 | low / rejected | unlikely input, fails in bitbake |
| B11 rt-run and dsp-load untested | medium / patch | same root cause as G2, G3 |
| B12 results directory timestamp collision | low / rejected | needs two runs in the same second with an unset clock |
| B13 prefill ignores the run lock | medium / patch | prefill-nvme never looks at /run/rt-spike.lock |
| B14 cpufreq/PMIC/thermal symbols not pinned | low / rejected | present in the final kernel.config through defaults |
| B15 analyzer exit 2 overloaded, histogram overwrite | low / rejected | message names the cause |
| B16 garbled README warning | low / patch | README section 3; direct correction |
| E1 cyclictest early crash | medium / patch | same as B2 |
| E2 timerlat subshell killed silently | medium / patch | same as B2 |
| E3 stop race before rtla starts | low / rejected | window of one command; fix adds a loop |
| E4 load ignores SIGINT | low / rejected | no load shown to ignore it; smoke run ended cleanly |
| E5 DURATION=0 or leading zero | low / rejected | manual unlikely input |
| E6 NVME_DEV symlink | low / rejected | default path is used by the procedure |
| E7 prefill during run | medium / patch | same as B13 |
| E8 truncated timerlat segment | low / rejected | needs rtla to truncate output yet exit 0 |
| E9 empty stress-ng.log | low / patch | same as B3 |
| E10 stale image after failed build | medium / patch | same as B9 |
| E11 relative key path | low / patch | same as B10a |
| E12 slow symlink passes audit | low / rejected | image link targets are short names |
| G1 tests not registered in ctest | medium / rejected (out of scope) | frozen Never: the product build must not depend on tools/spikes |
| G2 rt-run never executed by a test | medium / patch | pre-verified: mutations survived |
| G3 dsp-load stats format untested | medium / patch | pre-verified |
| G4 parsers never fed real rtla/cyclictest output | medium / defer | needs the board |
| G5 INVALID rules untested | medium / patch | pre-verified: eleven mutations survived |
| G6 FAIL/INVALID decision line untested | medium / patch | pre-verified |
| G7 audit main and wic checks untested | medium / patch | pre-verified |
| G8 swap refusal untested | low / patch | pre-verified |
| G9 read-only guarantee checked only in source text | medium / patch | same fix as G2 |
| G-other unfilled NVMe only warns | low / rejected | same as B8 |

## Design Notes

A separate spike layer keeps the throwaway rule of `tools/spikes` and avoids RAUC keys and the read-only root. Booting from SD leaves the NVMe free as the load target. Whether a bootloader in SPI flash takes precedence over the SD loader is unverified; the serial log at first boot will show it.

## Verification

**Commands:**
- `python3 tools/spikes/rt-latency/test_analyze.py` -- expected: all pass
- `cc -Wall -Werror` of `dsp-load.c` inside the builder container -- expected: clean
- `python3 yocto/ci/static_checks.py` -- expected: pass
- `bash tools/spikes/rt-latency/build-image.sh` -- expected: image and config audit succeed
