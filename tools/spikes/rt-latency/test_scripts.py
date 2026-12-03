#!/usr/bin/env python3
"""Tests of the spike's target scripts (preflight refusals, prefill refusals) and of the image audit. No board needed.

The scripts run under the host /bin/sh with stub tools in PATH and a fake /sys and /proc. Run through test_analyze.py or directly.
"""
import contextlib
import gzip
import io
import os
import pty
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest import mock

import analyze
import audit_image

HERE = Path(__file__).resolve().parent
FILES = HERE / "meta-rt-spike/recipes-spike/rt-spike-tools/files"
SERIAL = "SN-TEST-0001"


def write(path, text, mode=0o644):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


class PrefillTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.bin, self.sys, self.proc = self.tmp / "bin", self.tmp / "sys", self.tmp / "proc"
        self.marker = self.tmp / "fio-was-called"
        write(self.sys / "class/block/nvme0n1/device/serial", f"{SERIAL}   \n")
        write(self.sys / "class/block/nvme0n1/device/model", "Test Disk\n")
        write(self.proc / "mounts", "/dev/mmcblk1p9 / ext4 rw 0 0\n")
        write(self.proc / "swaps", "Filename Type Size Used Priority\n")
        self.stub("lsblk", 'case "$*" in *TYPE*) echo disk ;; *SIZE*) echo 931.5G ;; *) echo nvme0n1 ;; esac')
        self.stub("findmnt", "exit 1")
        self.stub("blkid", "exit 2")
        self.stub("fio", f'echo "$*" > "{self.marker}"')

    def stub(self, name, body):
        write(self.bin / name, f"#!/bin/sh\n{body}\n", 0o755)

    def run_prefill(self, typed=SERIAL, dev="/dev/nvme0n1", tty=True):
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", PREFILL_SYSFS=str(self.sys), PREFILL_PROC=str(self.proc),
                   PREFILL_LOCK=str(self.tmp / "rt-spike.lock"))
        cmd = ["/bin/sh", str(FILES / "prefill-nvme"), dev]
        if not tty:
            return subprocess.run(cmd, env=env, input=typed + "\n", capture_output=True, text=True, timeout=30)
        master, slave = pty.openpty()
        try:
            os.write(master, (typed + "\n").encode())
            return subprocess.run(cmd, env=env, stdin=slave, capture_output=True, text=True, timeout=30)
        finally:
            os.close(master)
            os.close(slave)

    def assert_refused(self, result, reason):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(reason, result.stderr)
        self.assertFalse(self.marker.exists(), "fio ran although the prefill had to be refused")

    def test_confirmed_blank_disk_is_written(self):
        result = self.run_prefill()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("--filename=/dev/nvme0n1", self.marker.read_text())
        self.assertIn("--rw=write", self.marker.read_text())

    def test_wrong_serial(self):
        self.assert_refused(self.run_prefill(typed="SN-TEST-0002"), "does not match")

    def test_empty_confirmation(self):
        self.assert_refused(self.run_prefill(typed=""), "does not match")

    def test_confirmation_must_come_from_a_terminal(self):
        self.assert_refused(self.run_prefill(tty=False), "terminal")

    def test_partitions(self):
        self.stub("lsblk", 'case "$*" in *TYPE*) echo disk ;; *) printf "nvme0n1\\nnvme0n1p1\\n" ;; esac')
        self.assert_refused(self.run_prefill(), "has partitions")

    def test_partitions_seen_only_in_sysfs(self):
        (self.sys / "class/block/nvme0n1/nvme0n1p1").mkdir(parents=True)
        self.assert_refused(self.run_prefill(), "has partitions")

    def test_filesystem(self):
        self.stub("blkid", 'echo "TYPE=ext4"; exit 0')
        self.assert_refused(self.run_prefill(), "filesystem or partition table")

    def test_probe_failure_is_not_blank(self):
        self.stub("blkid", "exit 8")
        self.assert_refused(self.run_prefill(), "cannot be probed")

    def test_mounted(self):
        self.stub("findmnt", "echo /mnt/data")
        self.assert_refused(self.run_prefill(), "is mounted on /mnt/data")

    def test_mounted_in_proc(self):
        write(self.proc / "mounts", "/dev/nvme0n1 /mnt ext4 rw 0 0\n")
        self.assert_refused(self.run_prefill(), "is mounted")

    def test_in_use_as_swap(self):
        write(self.proc / "swaps", "Filename Type Size Used Priority\n/dev/nvme0n1 partition 1024 0 -2\n")
        self.assert_refused(self.run_prefill(), "in use as swap")

    def test_while_a_run_holds_the_lock(self):
        (self.tmp / "rt-spike.lock").mkdir()
        self.assert_refused(self.run_prefill(), "rt-run is active")

    def test_holder(self):
        (self.sys / "class/block/nvme0n1/holders/dm-0").mkdir(parents=True)
        self.assert_refused(self.run_prefill(), "in use by dm-0")

    def test_lsblk_failure(self):
        self.stub("lsblk", "exit 1")
        self.assert_refused(self.run_prefill(), "cannot inspect")

    def test_missing_serial(self):
        (self.sys / "class/block/nvme0n1/device/serial").unlink()
        self.assert_refused(self.run_prefill(typed=""), "serial number")

    def test_not_a_whole_nvme_device(self):
        for dev in ("/dev/nvme0n1p1", "/dev/sda", "/dev/mmcblk0", "/dev/nvme0n1/../sda", "nvme0n1"):
            with self.subTest(dev=dev):
                self.assert_refused(self.run_prefill(dev=dev), "NVMe")

    def test_run_script_never_prefills(self):
        for line in (FILES / "rt-run").read_text().splitlines():
            code = line.strip()
            if "prefill-nvme" in code:
                self.assertTrue(code.startswith(("#", "echo ")), f"rt-run mentions prefill-nvme outside a message: {code}")
        self.assertIn("--readonly", (FILES / "rt-run").read_text())


class PreflightTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, self.bin = self.tmp / "root", self.tmp / "bin"
        self.nvme = self.tmp / "nvme0n1"
        self.nvme.write_text("")
        self.set("proc/version", "Linux version 6.18.0 (builder) #1 SMP PREEMPT_RT Thu Jan 1 00:00:00 UTC 2026\n")
        self.set("sys/devices/system/cpu/isolated", "5-7\n")
        self.set("sys/devices/system/cpu/nohz_full", "5-7\n")
        self.set("proc/cmdline", "root=PARTLABEL=rootfsA rw isolcpus=managed_irq,domain,5-7 nohz_full=5-7 rcu_nocbs=5-7\n")
        self.set("sys/kernel/tracing/available_tracers", "timerlat osnoise nop\n")
        for cpu in range(8):
            self.set(f"sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_governor", "performance\n")
        self.set("proc/cpuinfo", "".join(
            f"processor\t: {c}\nCPU implementer\t: 0x41\nCPU part\t: {'0xd05' if c < 4 else '0xd0b'}\n\n" for c in range(8)))
        for tool in ("cyclictest", "rtla", "fio", "stress-ng", "dsp-load", "taskset"):
            write(self.bin / tool, "#!/bin/sh\n", 0o755)

    def set(self, rel, text):
        write(self.root / rel, text)

    def run_preflight(self, **extra):
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", PREFLIGHT_ROOT=str(self.root), PREFLIGHT_ANY_NODE="1",
                   NVME_DEV=str(self.nvme))
        env.update(extra)
        return subprocess.run(["/bin/sh", str(FILES / "rt-preflight")], env=env, capture_output=True, text=True, timeout=30)

    def assert_refused(self, check, **extra):
        result = self.run_preflight(**extra)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn(f"preflight FAILED [{check}]", result.stderr)

    def test_all_checks_pass(self):
        result = self.run_preflight()
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_not_rt(self):
        self.set("proc/version", "Linux version 6.18.0 (builder) #1 SMP PREEMPT_DYNAMIC Thu Jan 1 00:00:00 UTC 2026\n")
        self.assert_refused("realtime")

    def test_version_file_missing(self):
        (self.root / "proc/version").unlink()
        self.assert_refused("realtime")

    def test_cores_not_isolated(self):
        self.set("sys/devices/system/cpu/isolated", "\n")
        self.assert_refused("isolated")

    def test_no_nohz_full(self):
        self.set("sys/devices/system/cpu/nohz_full", "6-7\n")
        self.assert_refused("nohz_full")

    def test_no_rcu_nocbs(self):
        self.set("proc/cmdline", "root=/dev/mmcblk1p9 rw\n")
        self.assert_refused("rcu_nocbs")

    def test_governor(self):
        self.set("sys/devices/system/cpu/cpu2/cpufreq/scaling_governor", "schedutil\n")
        self.assert_refused("governor")

    def test_isolated_core_without_cpufreq(self):
        (self.root / "sys/devices/system/cpu/cpu6/cpufreq/scaling_governor").unlink()
        self.assert_refused("governor")

    def test_wrong_core_type(self):
        self.assert_refused("core-type", RT_CPUS="1")

    def test_no_nvme(self):
        self.nvme.unlink()
        self.assert_refused("nvme")

    def test_no_timerlat(self):
        self.set("sys/kernel/tracing/available_tracers", "nop\n")
        self.assert_refused("timerlat")


# --- rt-run with stand-ins for every load and measurement tool -----------------------------------------
SPEEDUP = 10  # the stub clock and the stub sleep run this much faster than real time

STUB_HEAD = f"""#!{sys.executable}
import os, signal, sys, time
state = os.environ["STUB_STATE"]
mode = os.environ.get("STUB_MODE", "")
args = sys.argv[1:]
def opt(name, default=""):
    return next((a.split("=", 1)[1] for a in args if a.startswith(name + "=")), default)
def record(name):
    with open(f"{{state}}/{{name}}.argv", "a") as f:
        f.write(" ".join(args) + "\\n")
class Stop(Exception):
    pass
def on_int(*_):
    raise Stop
signal.signal(signal.SIGINT, on_int)
def run_for(seconds):
    try:
        time.sleep(seconds / {SPEEDUP})
    except Stop:
        pass
    signal.signal(signal.SIGINT, signal.SIG_IGN)
"""

STUBS = {
    "dsp-load": r"""record("dsp-load")
run_for(10000)
with open(args[args.index("-s") + 1], "w") as f:
    f.write("state=done period_ns=1333333 busy_target_pct=70\n")
    for cpu in (5, 6, 7):
        f.write(f"cpu={cpu} periods=45000 overruns=0 busy_pct=69.40 elapsed_s=60.0\n")
""",
    "fio": r"""record("fio")
run_for(20 if mode == "fio-dies" else 10000)
if mode == "fio-dies":
    sys.exit(1)
with open(opt("--output"), "w") as f:
    f.write('{"jobs": [{"error": 0, "read": {"bw_bytes": 524288000, "runtime": 70000}, "write": {"io_bytes": 0}}]}\n')
sys.exit(128)
""",
    "stress-ng": r"""record("stress-ng")
run_for(10000)
print("stress-ng: info:  [1] successful run completed in 7.00 secs", flush=True)
""",
    "cyclictest": r"""record("cyclictest")
run_for(20 if mode == "cyclictest-exits" else int(opt("--duration")))
print("# Histogram")
print("000002 045000\t045000\t045000")
print("# Max Latencies: 00002 00002 00002")
print("# Histogram Overflows: 00000 00000 00000")
""",
    "rtla": r"""record("rtla")
with open(f"{state}/rtla.pid", "w") as f:
    f.write(str(os.getpid()))
dma = os.environ["RTRUN_ROOT"] + "/dev/cpu_dma_latency"
try:
    held = os.fstat(9).st_ino == os.stat(dma).st_ino and open(dma, "rb").read() == bytes(4)
except OSError:
    held = False
with open(f"{state}/dma-held", "a") as f:
    f.write(f"{held}\n")
if mode == "rtla-fails":
    sys.exit(1)
if mode == "timerlat-loop-killed":
    time.sleep(1)
    os.kill(os.getppid(), signal.SIGKILL)  # the loop vanishes without writing anything
    sys.exit(0)
def table():
    print("Index   IRQ-005   Thr-005   IRQ-006   Thr-006   IRQ-007   Thr-007")
    print("3" + " 0 45000" * 3)
    print("over:" + " 0 0" * 3)
    print("max:" + " 1 3" * 3)
if not os.path.exists(f"{state}/hit"):
    open(f"{state}/hit", "w").close()
    run_for(10)
    with open(opt("--trace"), "w") as f:
        f.write(" timerlat/6-1 [006] .....  1.0: #1 context thread timer_latency 61000 ns\n")
    table()
    sys.exit(2)
run_for(int(opt("--duration").rstrip("s")))
table()
""",
}


class RunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.root, self.bin, self.state = self.tmp / "root", self.tmp / "bin", self.tmp / "state"
        self.results = self.tmp / "results"
        self.state.mkdir()
        (self.root / "run").mkdir(parents=True)
        write(self.root / "dev/cpu_dma_latency", "")
        nvme = self.tmp / "nvme0n1"
        nvme.write_bytes(b"A" * (2 << 20))
        files = {
            "proc/version": "Linux version 6.18.0 (builder) #1 SMP PREEMPT_RT Thu Jan 1 00:00:00 UTC 2026", "sys/devices/system/cpu/isolated": "5-7", "sys/devices/system/cpu/nohz_full": "5-7",
            "proc/cmdline": "rw isolcpus=managed_irq,domain,5-7 nohz_full=5-7 rcu_nocbs=5-7", "proc/interrupts": "",
            "proc/uptime": "1000.00 0", "sys/class/block/nvme0n1/size": "4096", "sys/class/block/nvme0n1/stat": "1 0 2",
        }
        for cpu in range(8):
            files[f"sys/devices/system/cpu/cpu{cpu}/cpufreq/scaling_governor"] = "performance"
        for rel, text in files.items():
            write(self.root / rel, text + "\n")
        for name, body in STUBS.items():
            write(self.bin / name, STUB_HEAD + body, 0o755)
        write(self.bin / "rt-preflight", '#!/bin/sh\nexit "${STUB_PREFLIGHT:-0}"\n', 0o755)
        write(self.bin / "taskset", '#!/bin/sh\nshift 2\nexec "$@"\n', 0o755)
        write(self.bin / "killall", '#!/bin/sh\nkill -INT "$(cat "$STUB_STATE/rtla.pid")" 2>/dev/null\n', 0o755)
        write(self.bin / "sleep", f'#!/bin/sh\nexec /bin/sleep "$(awk "BEGIN {{ print $1 / {SPEEDUP} }}")"\n', 0o755)
        write(self.bin / "dmesg", "#!/bin/sh\n", 0o755)
        write(self.bin / "prefill-nvme", '#!/bin/sh\n: > "$STUB_STATE/prefill-called"\n', 0o755)
        self.nvme = nvme

    def rt_run(self, mode="", duration=60, **extra):
        env = dict(os.environ, PATH=f"{self.bin}:/usr/bin:/bin", LC_ALL="C", RTRUN_ROOT=str(self.root),
                   RESULTS_ROOT=str(self.results), NVME_DEV=str(self.nvme), DURATION=str(duration), WARMUP="1",
                   STUB_STATE=str(self.state), STUB_MODE=mode, **extra)
        done = threading.Event()

        def clock():
            start = time.monotonic()
            while not done.wait(0.02):
                new = self.root / "proc/uptime.new"
                new.write_text(f"{1000 + (time.monotonic() - start) * SPEEDUP:.2f} 0\n")
                new.replace(self.root / "proc/uptime")

        ticker = threading.Thread(target=clock)
        ticker.start()
        try:
            return subprocess.run(["/bin/sh", str(FILES / "rt-run")], env=env, capture_output=True, text=True, timeout=45)
        finally:
            done.set()
            ticker.join()

    def result_dir(self):
        found = list(self.results.iterdir())
        self.assertEqual(len(found), 1)
        return found[0]

    def argv(self, name):
        return (self.state / f"{name}.argv").read_text().splitlines()

    def assert_never_prefilled(self):
        self.assertFalse((self.state / "prefill-called").exists())

    def assert_recorded_death(self, result, name):
        self.assertNotEqual(result.returncode, 0, result.stderr)
        run = analyze.Run(self.result_dir()).evaluate()
        self.assertEqual(run.verdict, "INVALID")
        self.assertIn(name, run.meta.get("died", ""), result.stderr)
        self.assertFalse((self.root / "run/rt-spike.lock").exists())
        self.assert_never_prefilled()

    def test_preflight_failure_starts_nothing(self):
        result = self.rt_run(STUB_PREFLIGHT="1")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertFalse(self.results.exists())

    def test_no_dma_latency_device_starts_nothing(self):
        (self.root / "dev/cpu_dma_latency").unlink()
        result = self.rt_run()
        self.assertEqual(result.returncode, 1)
        self.assertIn("cpu_dma_latency", result.stderr)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_short_run(self):
        result = self.rt_run()
        self.assertEqual(result.returncode, 0, result.stderr)
        out = self.result_dir()
        # rtla hit the threshold once: trace kept compressed, tracer restarted
        with gzip.open(out / "timerlat/seg-0001.trace.txt.gz", "rt") as f:
            self.assertIn("timer_latency 61000", f.read())
        segments = (out / "timerlat/segments.txt").read_text()
        self.assertIn("segment=seg-0001 rc=2", segments)
        self.assertIn("segment=seg-0002 rc=0", segments)
        self.assertIn("finished=1 traces=1", segments)
        self.assertEqual(len(self.argv("rtla")), 2)
        # every rtla segment runs under rt-run's own request to keep deep idle states off
        self.assertEqual((self.state / "dma-held").read_text().split(), ["True", "True"])
        fio = self.argv("fio")[0].split()
        self.assertIn("--readonly", fio)
        self.assertEqual([a for a in fio if a.startswith("--rw=")], ["--rw=randread"])
        self.assert_never_prefilled()
        run = analyze.Run(out).evaluate()
        self.assertTrue(run.invalid)
        for reason in run.invalid:
            self.assertRegex(reason, r"less than 12 h|samples, fewer than")
        self.assertEqual(run.failed, [])

    def test_rtla_exits_early(self):
        result = self.rt_run("rtla-fails", duration=600)
        self.assert_recorded_death(result, "rtla-timerlat")
        self.assertIn("error=", (self.result_dir() / "timerlat/segments.txt").read_text())

    def test_timerlat_loop_dies_silently(self):
        self.assert_recorded_death(self.rt_run("timerlat-loop-killed", duration=600), "rtla-timerlat")

    def test_cyclictest_exits_early(self):
        # finishing at all (well inside the 600 s duration) shows that the timerlat side was stopped too
        self.assert_recorded_death(self.rt_run("cyclictest-exits", duration=600), "cyclictest")

    def test_load_dies(self):
        result = self.rt_run("fio-dies", duration=600)
        self.assert_recorded_death(result, "fio")
        self.assertIn("name=fio died=1", (self.result_dir() / "loads.txt").read_text())


class AuditTest(unittest.TestCase):
    FRAGMENT = "# comment\nCONFIG_PREEMPT_RT=y\n# CONFIG_DEBUG_PREEMPT is not set\n"
    ARGS = ["isolcpus=managed_irq,domain,5-7", "nohz_full=5-7"]
    EXTLINUX = ("default x\nLABEL x\n\tKERNEL /boot/Image\n\tFDT /boot/rk3588-orangepi-5-plus.dtb\n"
                "\tAPPEND root=PARTLABEL=rootfsA rw rootwait noresume isolcpus=managed_irq,domain,5-7 nohz_full=5-7\n")

    def test_committed_inputs_parse(self):
        args = audit_image.parse_bootargs((HERE / "bootargs.inc").read_text())
        for want in ("isolcpus=managed_irq,domain,5-7", "nohz_full=5-7", "rcu_nocbs=5-7"):
            self.assertIn(want, args)
        fragment = (HERE / "rt-latency.cfg").read_text()
        self.assertEqual(audit_image.check_config(fragment, fragment), [])

    def test_config(self):
        self.assertEqual(audit_image.check_config(self.FRAGMENT, "CONFIG_PREEMPT_RT=y\n"), [])
        self.assertTrue(audit_image.check_config(self.FRAGMENT, "# CONFIG_PREEMPT_RT is not set\n"))
        self.assertTrue(audit_image.check_config(self.FRAGMENT, "CONFIG_PREEMPT_RT=y\nCONFIG_DEBUG_PREEMPT=y\n"))
        self.assertTrue(audit_image.check_config("", "CONFIG_PREEMPT_RT=y\n"))

    def test_extlinux(self):
        self.assertEqual(audit_image.check_extlinux(self.ARGS, self.EXTLINUX), [])
        self.assertEqual(audit_image.check_boot_files(self.EXTLINUX), [])
        self.assertTrue(audit_image.check_extlinux(self.ARGS + ["rcu_nocbs=5-7"], self.EXTLINUX))
        self.assertTrue(audit_image.check_extlinux(self.ARGS, self.EXTLINUX.replace(" rw ", " ro ")))
        self.assertTrue(audit_image.check_extlinux(self.ARGS, self.EXTLINUX.replace("rootfsA", "rootfs.0")))
        self.assertTrue(audit_image.check_extlinux(self.ARGS, self.EXTLINUX.rstrip() + " nohz_full=1\n"))
        self.assertTrue(audit_image.check_extlinux(self.ARGS, "LABEL x\n"))

    def test_fit_image_or_missing_fdt_rejected(self):
        self.assertTrue(audit_image.check_boot_files(self.EXTLINUX.replace("/boot/Image", "/boot/fitImage")))
        self.assertTrue(audit_image.check_boot_files(self.EXTLINUX.replace("\tFDT /boot/rk3588-orangepi-5-plus.dtb\n", "")))

    def quiet_main(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = audit_image.main(list(argv))
        return code, out.getvalue()

    def test_main_fails_on_bad_input(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        write(tmp / "config", (HERE / "rt-latency.cfg").read_text())
        write(tmp / "extlinux", "LABEL x\n")
        write(tmp / "bad.inc", "# nothing\n")
        write(tmp / "junk.wic", "not a disk image")
        base = ["--fragment", str(HERE / "rt-latency.cfg"), "--config", str(tmp / "config")]
        good_args = ["--bootargs", str(HERE / "bootargs.inc")]
        for argv in (base + good_args + ["--extlinux", str(tmp / "extlinux")],
                     base + good_args + ["--extlinux", str(tmp / "absent")],
                     base + ["--bootargs", str(tmp / "bad.inc"), "--extlinux", str(tmp / "extlinux")],
                     base + good_args + ["--wic", str(tmp / "junk.wic")]):
            with self.subTest(argv=argv[-2:]):
                code, out = self.quiet_main(*argv)
                self.assertEqual(code, 1, out)
                self.assertIn("image audit FAILED", out)

    def synthetic_gpt(self, name="rootfsA", first_lba=32768):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        header = bytearray(512)
        header[:8] = b"EFI PART"
        struct.pack_into("<Q", header, 72, 2)
        struct.pack_into("<II", header, 80, 4, 128)
        entry = bytearray(128)
        entry[:16] = uuid.uuid4().bytes_le
        struct.pack_into("<Q", entry, 32, first_lba)
        entry[56:56 + 2 * len(name)] = name.encode("utf-16-le")
        wic = tmp / "disk.wic"
        wic.write_bytes(bytes(512) + bytes(header) + bytes(128) + bytes(entry) + bytes(256))
        return wic

    def test_gpt_partition_offset(self):
        wic = self.synthetic_gpt()
        self.assertEqual(audit_image.gpt_partition_offset(wic, "rootfsA"), 32768 * 512)
        with self.assertRaises(ValueError):
            audit_image.gpt_partition_offset(wic, "rootfsB")

    def contents(self, features="has_journal extent", missing=(), dangling=False):
        wic = self.synthetic_gpt()
        link = 'Inode: 12 Type: symlink\nFast link dest: "Image-6.18"\n'
        stub = f"""#!{sys.executable}
import sys
request = sys.argv[2]
if request == "stats -h":
    print("Filesystem features:      {features}")
else:
    path = request.split()[1]
    if path in {list(missing)!r} or (path == "/boot/Image-6.18" and {dangling}):
        print(path + ": File not found by ext2_lookup", file=sys.stderr)
    elif path == "/boot/Image":
        print({link!r})
    else:
        print("Inode: 13 Type: regular")
"""
        write(wic.parent / "bin/debugfs", stub, 0o755)
        with mock.patch.dict(os.environ, PATH=f"{wic.parent / 'bin'}:{os.environ['PATH']}"):
            return audit_image.check_image_contents(wic)

    def test_image_contents(self):
        self.assertEqual(self.contents(), [])
        self.assertIn("is not in the root partition", " ".join(self.contents(missing=[audit_image.FDT_PATH])))
        self.assertIn("links to /boot/Image-6.18", " ".join(self.contents(dangling=True)))
        self.assertIn("metadata_csum", " ".join(self.contents(features="has_journal metadata_csum")))

    def test_ext4_features(self):
        self.assertEqual(audit_image.check_ext4_features("Filesystem features:      has_journal extent\n"), [])
        self.assertTrue(audit_image.check_ext4_features("Filesystem features:      has_journal metadata_csum\n"))
        self.assertTrue(audit_image.check_ext4_features(""))


if __name__ == "__main__":
    unittest.main()
