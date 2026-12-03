# Story 1.1 report: PREEMPT_RT latency on RK3588

**Status: NOT RUN.** No measurement has been taken. No GO / NO-GO is claimed. Every field below is filled from a measured run only.

**Decision (GO: RK3588 stays / NO-GO: open the CM5 / Intel N-series fallback, NFR38):**

## System under test

| Field | Value |
|---|---|
| Date of run | |
| Board and revision | |
| RAM | |
| NVMe model and capacity | |
| NVMe prefilled (sampled blocks holding data) | |
| Cooling | |
| Boot loader that ran (from serial log) | |
| DDR init and TF-A BL31 versions (from serial log) | |
| Kernel version | |
| PREEMPT_RT in `/proc/version` | |
| Kernel command line | |
| Image built from git commit | |
| Results directory / archive | |

## Load profile (as measured)

| Field | Value |
|---|---|
| Duration | |
| DSP load per isolated core (busy %, overruns) | |
| fio bandwidth (64 KiB random read, O_DIRECT) | |
| stress-ng exit status | |
| Maximum temperature, minimum frequency of cores 5-7 | |
| Analyzer verdict (PASS / FAIL / INVALID) and reasons | |

## Wakeup latency per isolated core (threshold: max <= 100 us)

| Core | Tool | Samples | Max (us) | p99.99 (us) | Result |
|---|---|---|---|---|---|
| 5 | cyclictest | | | | |
| 6 | cyclictest | | | | |
| 7 | cyclictest | | | | |
| 5 | rtla timerlat (thread) | | | | |
| 6 | rtla timerlat (thread) | | | | |
| 7 | rtla timerlat (thread) | | | | |

## Histograms

(paste the analyzer's histograms, or link the CSV written with `--histograms`)

## Outliers above 50 us (rtla traces)

| Trace file | Core | Latency (us) | Identified source (driver, IRQ, firmware) | Evidence |
|---|---|---|---|---|
| | | | | |

## Mitigations tried (required for a NO-GO)

| Mitigation | Applied how | Result |
|---|---|---|
| IRQ affinity | | |
| Disabling specific drivers | | |
| DVFS off | | |
| Other | | |

## Remarks and open points

