# Epic 1 Context: Deep library with stage latency

<!-- Compiled from planning artifacts. Edit freely. Regenerate with compile-epic-context if planning docs change. -->

## Goal

Prove the core product claim on an RK3588 dev board with a USB MIDI keyboard: a sample library far larger than RAM plays at 256 stereo voices with ≤5 ms latency and zero dropouts over 24 h. The epic opens with the PREEMPT_RT, audio-output, MIPI DSI and secure-boot spikes (go/no-go and fallback decisions made on measured data), builds the platform-independent engine, lossless library format, streaming and voice pool, and ends with the Milestone 1 investor demo (month 6). Development is Mac-first: Mac stories run on Apple silicon before the board arrives.

## Stories

- Story 1.1: PREEMPT_RT latency spike on mainline RK3588 under load
- Story 1.2: Audio output bring-up on the dev board
- Story 1.3: Monorepo skeleton with host build and CI
- Story 1.4: Minimal Yocto dev image for the dev board
- Story 1.5: MIPI DSI 7" panel spike on mainline RK3588
- Story 1.6: Secure-boot chain selection and signed image on an unfused board
- Story 1.7: Fused dev board boots signed and derives a per-device key
- Story 1.8: Engine core block loop and engine interface
- Story 1.9: Offline renderer and null-test harness
- Story 1.10: Engine plays live on the developer's Mac (macOS host adapters)
- Story 1.11: Engine runs live on the dev board
- Story 1.12: formatlib lossless block-indexed bundle
- Story 1.13: Import the demo SFZ library subset into bundles
- Story 1.14: 1 TB library resolved from the index without scanning
- Story 1.15: Sample engine plays RAM-resident instruments and passes the sfizz null test
- Story 1.16: Instrument heads decoded into locked RAM at load
- Story 1.17: Streaming from NVMe ahead of the playhead
- Story 1.18: Parallel voice render on the three isolated cores
- Story 1.19: Voice pool arbiter with the sample floor
- Story 1.20: Timestamped event path from a USB MIDI keyboard
- Story 1.21: In-RAM diagnostics counters and latency histogram
- Story 1.22: 24-hour soak gate on the dev board
- Story 1.23: Milestone 1 investor demo proving NFR1–NFR4

## Requirements & Constraints

- Targets: key-to-audio ≤5 ms under full polyphony (64 frames at 48 kHz); ≥256 simultaneous stereo sample voices (a floor); libraries up to 1 TB indexed on NVMe; 16 GB RAM with ~4–6 GB for heads; zero xruns over 24 h at 256 voices with the SSD near full.
- Latency and xrun budgets are accepted only on the dev board. Mac timing figures are labelled "host, not representative".
- Engine is a 64-bit userspace process on mainline Linux PREEMPT_RT, no out-of-tree RT patches; 48 kHz internally on 3 isolated Cortex-A76 cores (`isolcpus`, `nohz_full`, `rcu_nocbs`, fixed governor).
- RT threads never allocate, lock, block, do disk I/O or page-fault; no swap, no core dumps. During performance the disk only reads.
- Audio is lossless: decoded output is bit-identical to source; never resample or requantize on import; float is stored uncompressed.
- Sample playback is null-tested against sfizz with a dB residual tolerance, automated in CI. GPL software only as unshipped test oracle; permissive code (sfizz BSD-2 parser, libFLAC) allowed.
- No GPL-3/LGPL-3 in the image; flac/metaflac CLIs and libsndfile excluded; license manifest per build.
- Main audio leaves over I2S to the codec; USB audio is a demo-only fallback, never the product main output.
- Secure boot: dev signing root separate from factory-test and production roots; per-device key from OP-TEE; keys never on disk or in the repository. Fusing is irreversible: sacrificial board only.
- Fallbacks: CM5 / Intel N-series if RT or display validation fails; internal HDMI panel if DSI on mainline fails.
- Release gates in CI: host unit tests, null tests, RealtimeSanitizer, Yocto build with license manifest, 24 h dev-board soak with zero xruns.

## Technical Decisions

- Greenfield, no starter template. Stack: Linux 6.18 LTS, Yocto 6.0 "Wrynose" (systemd; dev image variant in this epic), C++20 with CMake, libFLAC 1.5.0, sfizz 1.2.3 parser vendored into formatlib, Protocol Buffers.
- Services `engine`, `ui`, `librarian`, `sysd`. `engine` solely owns the audio device and USB MIDI; streaming stays inside it. `librarian` is sandboxed, low priority, off audio cores, and the only writer of `/data/lib`.
- Hexagonal core: `engine/core` depends only on `engine/ports` and the C++ standard library and builds on macOS and Linux; OS adapters live in `engine/host/`; the offline renderer drives the same core.
- Threads: one non-RT control thread is the sole writer of structural state; audio RT threads own performance state; edge threads (input, streaming I/O) are the only ones touching devices or disk. RT traffic uses only lock-free SPSC queues, atomic swaps and a last-value table; memory is mlocked and pre-faulted; the only syscall is the ALSA period wait.
- Block phases: serial (merge events, event processors, voice alloc/steal) → parallel shared generators → parallel voice render into per-worker scratch → barrier → sum/FX/sends/master. Voices write only their own state and worker scratch.
- One static engine interface; engines compiled in, no plugins. Each declares per-voice cost units and steal metadata.
- Voice pool arbiter is the sole allocator and stealer: reserves FX budget, then organ/rotary, then engine floors, shares the rest; protects lowest held and sustained notes; takes newer, quieter voices first; fading voices still count.
- Events are MIDI 2.0 UMP only. Device time is `CLOCK_MONOTONIC_RAW` ns; only the RT plane maps it to frames (DLL on the ALSA hardware pointer); events apply at their exact in-block offset after a fixed scheduling delay; the offline renderer uses the same mapping.
- Identity, minted only by formatlib: stable `library_id` (vendor-assigned, or UUIDv5 of a source fingerprint), `bundle_id` (manifest hash), `instrument_key` (normalized `.sfz` relative path). Engine resolves only through `/data/lib/<library_id>/current → <bundle_id>/`, never scans, has no runtime dependency on `librarian`; unresolved references play silent, never substituted.
- Bundles are immutable and versioned (readers accept N and N−1, unknown fields preserved): stage → bit-exact decode verify → fsync → rename → flip `current` → catalog row; startup reconcile removes orphans; engine leases referenced bundles.
- A generation (snapshot plus resident heads) is swapped in only when all heads are resident and freed only after no live voice references it.
- Streaming: each head covers the qualified SSD's measured p99.99 read latency plus margin; head budget from the tier profile; `O_DIRECT` reads, with decode and block-hash checks on I/O edge threads.
- Observability: xrun, steal and stream-underrun counters and latency histograms kept in RAM and exported on request; RT log records are queued and drained by the control thread. Cross-process messages use versioned `ws.v1` protobuf over Unix sockets, growing only by addition.

## Cross-Story Dependencies

- 1.1 gates the RK3588 choice; its kernel config, boot args, load profile and pass threshold (max wakeup latency ≤100 µs) are reused by 1.4 and 1.5.
- 1.2 (output path) and 1.4 (image) underpin 1.5, 1.11 and later board work; 1.6 → 1.7 form the secure-boot chain.
- 1.3 (skeleton, CI, RTSan) comes after the 1.1/1.2 spikes, whose files it keeps, and underpins 1.8–1.10. 1.8 (core) underpins 1.9–1.11, 1.15, 1.18, 1.19.
- 1.12 (formatlib) → 1.13 (importer) → 1.14–1.17; 1.16 and 1.17 lead to 256 streaming voices with 1.18 and 1.19.
- 1.20 (event path) and 1.21 (counters) feed 1.22 (soak); 1.23 aggregates the spike, latency and soak reports.
- External: 1.13 depends on demo libraries (Story 11.12, delivered); its full closure also needs Epic 13 (SFZ coverage), the founder's three remaining Pianobook packs and licence confirmation of the Sonatina and Pianobook packs. The sfizz parser license check and SSD qualification are tracked inputs.
- Later epics extend this work: Epic 3 (keybed, panel, DIN events), Epic 5 (full SFZ/SF2 import and UX), Epic 9 (diagnostics export in Velora Studio).
