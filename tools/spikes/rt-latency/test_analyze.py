#!/usr/bin/env python3
"""Tests of analyze.py against fixtures/pass-run (a SYNTHETIC results directory, not a measurement), following the I/O matrix.

Also runs the tests of the target scripts and the image audit (test_scripts.py). Standard library only; no board needed.
"""
import contextlib
import gzip
import io
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import analyze
from test_scripts import AuditTest, PreflightTest, PrefillTest, RunTest  # noqa: F401  (collected by unittest.main)

FIXTURE = Path(__file__).resolve().parent / "fixtures/pass-run"
SEG = "timerlat/seg-0001"
SEG2 = "timerlat/seg-0002"


class AnalyzeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.dir = self.tmp / "run"
        shutil.copytree(FIXTURE, self.dir)

    def edit(self, name, old, new, count=1):
        path = self.dir / name
        text = path.read_text()
        self.assertIn(old, text, f"fixture {name} lacks {old!r}")
        path.write_text(text.replace(old, new, count))

    def add_trace(self, latency_ns, cpu=6):
        """Turn the first timerlat segment into one that stopped on the threshold, with its trace."""
        self.edit("timerlat/segments.txt", "segment=seg-0001 rc=0 seconds=21000 stopped_on_threshold=0",
                  "segment=seg-0001 rc=2 seconds=21000 stopped_on_threshold=1")
        with gzip.open(self.dir / f"{SEG}.trace.txt.gz", "wt") as f:
            f.write("# tracer: nop\n"
                    f"     timerlat/{cpu}-321     [00{cpu}] d.h1.   100.000001: #7 context    irq timer_latency      4000 ns\n"
                    f"     timerlat/{cpu}-321     [00{cpu}] .....   100.000090: #7 context thread timer_latency {latency_ns:9d} ns\n")

    def run_main(self, *extra):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = analyze.main([str(self.dir), *extra])
        return code, out.getvalue()

    def assert_invalid(self, *reasons):
        code, out = self.run_main()
        self.assertEqual(code, 2, out)
        self.assertIn("VERDICT: INVALID", out)
        self.assertNotIn("VERDICT: PASS", out)
        for reason in reasons:
            self.assertIn(reason, out)

    def assert_failed(self, *reasons):
        code, out = self.run_main()
        self.assertEqual(code, 1, out)
        self.assertIn("VERDICT: FAIL", out)
        for reason in reasons:
            self.assertIn(reason, out)

    # --- passing run -------------------------------------------------------------------------------
    def test_pass(self):
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("VERDICT: PASS", out)
        self.assertIn("p99.99", out)
        self.assertIn("histogram (samples per latency bucket, us):", out)
        run = analyze.Run(self.dir).evaluate()
        self.assertEqual([run.cyclictest[c].max for c in (5, 6, 7)], [41, 38, 57])
        self.assertEqual([run.timerlat[c].max for c in (5, 6, 7)], [33, 30, 44])
        self.assertEqual(run.cyclictest[5].percentile(0.9999), 12)
        self.assertEqual(run.timerlat[7].percentile(0.9999), 14)

    def test_exactly_100_us_passes(self):
        self.edit("cyclictest.txt", "# Max Latencies: 00041", "# Max Latencies: 00100")
        self.assertEqual(self.run_main()[0], 0)

    def test_outputs(self):
        csv, md = self.tmp / "h.csv", self.tmp / "r.md"
        code, _ = self.run_main("--histograms", str(csv), "--report", str(md))
        self.assertEqual(code, 0)
        self.assertTrue(csv.read_text().startswith("us,cyclictest-cpu5"))
        self.assertIn("**Decision:** GO", md.read_text())
        self.assertIn("| 7 | cyclictest |", md.read_text())

    def test_report_is_never_overwritten(self):
        md = self.tmp / "r.md"
        md.write_text("keep")
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(self.run_main("--report", str(md))[0], 2)
        self.assertEqual(md.read_text(), "keep")

    def report_of_run(self):
        md = self.tmp / "r.md"
        code, _ = self.run_main("--report", str(md))
        return code, md.read_text()

    def test_report_of_a_failed_run(self):
        self.add_trace(123_400)
        code, text = self.report_of_run()
        self.assertEqual(code, 1)
        self.assertIn("**Decision:** NO-GO", text)
        self.assertIn(f"| {SEG}.trace.txt.gz | 6 | 124 | | |", text)

    def test_report_of_an_invalid_run(self):
        self.edit("meta.env", "cyclictest_seconds=45000", "cyclictest_seconds=100")
        code, text = self.report_of_run()
        self.assertEqual(code, 2)
        self.assertIn("**Decision:** NO DECISION", text)
        self.assertIn("## Reasons the run is invalid", text)
        self.assertIn("less than 12 h", text)

    # --- latency over ------------------------------------------------------------------------------
    def test_cyclictest_over(self):
        self.edit("cyclictest.txt", "# Max Latencies: 00041 00038 00057", "# Max Latencies: 00101 00038 00230")
        self.assert_failed("cyclictest core 5: max 101 us", "cores over the limit: 5, 7")

    def test_timerlat_over(self):
        self.edit(f"{SEG2}.txt", "max:  %9d %9d " % (8, 33), "max:  %9d %9d " % (8, 150))
        self.assert_failed("timerlat core 5: max 150 us")

    def test_outlier_only_in_trace(self):
        self.add_trace(123_400)
        self.assert_failed("timerlat core 6: max 124 us", "outlier traces")

    def test_trace_between_50_and_100_passes_and_is_listed(self):
        self.add_trace(61_000)
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("seg-0001.trace.txt.gz: core 6 61 us", out)

    # --- invalid runs ------------------------------------------------------------------------------
    def test_short_run(self):
        self.edit("meta.env", "cyclictest_seconds=45000", "cyclictest_seconds=43199")
        self.assert_invalid("less than 12 h")

    def test_too_few_samples(self):
        self.edit("cyclictest.txt", "000002 33000000", "000002 3000000")
        self.assert_invalid("cyclictest core 5", "samples, fewer than")

    def test_slow_fio(self):
        self.edit("fio.json", '"bw_bytes" : 524288000', '"bw_bytes" : 399999999')
        self.assert_invalid("less than 400 MB/s")

    def test_fio_error_and_writes(self):
        self.edit("fio.json", '"error" : 0', '"error" : 5')
        self.edit("fio.json", '"io_bytes" : 0', '"io_bytes" : 4096')
        self.assert_invalid("fio reported error 5", "must be read-only")

    def test_load_died(self):
        self.edit("loads.txt", "name=fio died=0", "name=fio died=1")
        self.assert_invalid("load process fio died")

    def test_load_bad_exit_status(self):
        self.edit("loads.txt", "name=stress-ng died=0 exit=0", "name=stress-ng died=0 exit=2")
        self.assert_invalid("load process stress-ng ended with exit status 2")

    def test_missed_rtla_events_are_reported(self):
        with open(self.dir / f"{SEG2}.txt", "a") as f:
            f.write("12 (0.00%) events missed, results might not be accurate\n")
        code, out = self.run_main()
        self.assertEqual(code, 0, out)
        self.assertIn("rtla missed events", out)

    def test_dsp_statistics_not_final(self):
        self.edit("dsp-load.txt", "state=done", "state=running")
        self.assert_invalid("dsp-load process died")

    def test_dsp_load_too_light(self):
        self.edit("dsp-load.txt", "busy_pct=69.41", "busy_pct=20.00")
        self.assert_invalid("only 20.00 % busy")

    def test_stress_ng_failed(self):
        self.edit("stress-ng.log", "successful run completed", "unsuccessful run completed")
        self.assert_invalid("unsuccessful run")

    def test_timerlat_died(self):
        self.edit("timerlat/segments.txt", "finished=1 traces=0", "error=rtla ended after 3 of 100 s without a trace")
        self.assert_invalid("rtla timerlat died", "did not run to the end")

    def test_cyclictest_overflow(self):
        self.edit("cyclictest.txt", "# Histogram Overflows: 00000", "# Histogram Overflows: 00002")
        self.assert_invalid("cyclictest core 5: histogram overflow")

    def test_timerlat_overflow(self):
        self.edit(f"{SEG2}.txt", "over: %9d %9d " % (0, 0), "over: %9d %9d " % (0, 1))
        self.assert_invalid("timerlat core 5: histogram overflow")

    def test_not_rt(self):
        self.edit("meta.env", "realtime=1\n", "realtime=0\n")
        self.assert_invalid("/sys/kernel/realtime is not 1")

    def test_not_isolated_or_wrong_governor(self):
        self.edit("meta.env", "isolated=5-7", "isolated=")
        self.edit("meta.env", "governors_end=performance", "governors_end=performance schedutil")
        self.assert_invalid("not isolated", "governor is not performance")

    def test_interrupted(self):
        self.edit("meta.env", "aborted=0", "aborted=1")
        self.assert_invalid("interrupted")

    def test_corrupt_trace_body(self):
        self.add_trace(61_000)
        path = self.dir / f"{SEG}.trace.txt.gz"
        good = path.read_bytes()
        path.write_bytes(good[:10] + b"\xff" * 32)  # valid gzip header, garbage deflate stream
        self.assert_invalid(f"cannot read {SEG}.trace.txt.gz")

    def test_trace_without_isolated_cores(self):
        self.add_trace(61_000, cpu=2)
        self.assert_invalid("holds no timerlat sample of cores 5-7")

    def test_stress_ng_log_empty_or_truncated(self):
        for text in ("", "stress-ng: info:  [100] dispatching hogs: 5 cpu\n"):
            with self.subTest(text=text):
                (self.dir / "stress-ng.log").write_text(text)
                self.assert_invalid("no 'successful run completed' line")

    def test_fio_ran_too_short(self):
        self.edit("fio.json", '"runtime" : 46000000', '"runtime" : 43199000')
        self.assert_invalid("fio ran 43199 s, less than 12 h")

    def test_dsp_ran_too_short(self):
        self.edit("dsp-load.txt", "elapsed_s=46000.0", "elapsed_s=43000.0")
        self.assert_invalid("dsp-load ran 43000.0 s on core 5, less than 12 h")

    def test_dsp_core_row_missing(self):
        self.edit("dsp-load.txt", "cpu=6 periods=34500000 overruns=0 busy_pct=69.41 elapsed_s=46000.0\n", "")
        self.assert_invalid("dsp-load has no statistics for core 6")

    def test_meta_conditions(self):
        original = (self.dir / "meta.env").read_text()
        for old, new, reason in (
                ("cyclictest_rc=0", "cyclictest_rc=1", "cyclictest did not end cleanly"),
                ("realtime_end=1", "realtime_end=0", "realtime_end=0"),
                ("nohz_full=5-7\n", "nohz_full=6-7\n", "nohz_full=6-7"),
                (" rcu_nocbs=5-7", "", "rcu_nocbs=5-7 is not on the recorded kernel command line"),
                ("\ngovernors=performance", "\ngovernors=schedutil", "(governors=schedutil)"),
                ("died=\n", "died=cyclictest\n", "a process that died during the run: cyclictest")):
            with self.subTest(new=new, reason=reason):
                (self.dir / "meta.env").write_text(original)
                self.edit("meta.env", old, new)
                self.assert_invalid(reason)

    def test_load_row_missing(self):
        self.edit("loads.txt", "name=fio died=0 exit=128\n", "")
        self.assert_invalid("no end state recorded for load process fio")

    def test_no_timerlat_segment(self):
        (self.dir / "timerlat/segments.txt").write_text("finished=1 traces=0\n")
        self.assert_invalid("rtla timerlat recorded no segment")

    def test_each_missing_file(self):
        names = ["meta.env", "cyclictest.txt", "fio.json", "dsp-load.txt", "loads.txt", "stress-ng.log",
                 "timerlat/segments.txt", f"{SEG}.txt"]
        for name in names:
            with self.subTest(name=name):
                saved = (self.dir / name).read_bytes()
                (self.dir / name).unlink()
                self.assert_invalid(f"missing file: {name}")
                (self.dir / name).write_bytes(saved)

    def test_missing_trace(self):
        self.edit("timerlat/segments.txt", "seconds=21000 stopped_on_threshold=0", "seconds=21000 stopped_on_threshold=1")
        self.assert_invalid(f"missing file: {SEG}.trace.txt.gz")

    def test_truncated_and_garbage_files(self):
        (self.dir / "cyclictest.txt").write_text("# Histogram\n000001 000001 000001 000001\n")
        (self.dir / "fio.json").write_text("fio: terminating\n")
        (self.dir / f"{SEG}.txt").write_text("")
        self.assert_invalid("cannot read cyclictest.txt", "cannot read fio.json", f"cannot read {SEG}.txt")

    def test_missing_directory(self):
        shutil.rmtree(self.dir)
        self.assert_invalid("missing file")

    def test_every_reason_is_listed_and_invalid_beats_fail(self):
        self.edit("meta.env", "cyclictest_seconds=45000", "cyclictest_seconds=100")
        self.edit("fio.json", '"bw_bytes" : 524288000', '"bw_bytes" : 1000')
        self.edit("loads.txt", "name=dsp-load died=0", "name=dsp-load died=1")
        self.edit("cyclictest.txt", "# Max Latencies: 00041", "# Max Latencies: 00900")
        self.assert_invalid("less than 12 h", "less than 400 MB/s", "load process dsp-load died", "cyclictest core 5: max 900 us")


@unittest.skipUnless(sys.platform.startswith("linux") and shutil.which("cc"), "dsp-load builds and runs on Linux only")
class DspLoadTest(unittest.TestCase):
    """The statistics the real dsp-load writes are what check_dsp reads. Needs SCHED_FIFO rights and cores 5-7."""

    def test_stats_are_parsed(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp)
        source = FIXTURE.parents[1] / "meta-rt-spike/recipes-spike/rt-spike-tools/files/dsp-load.c"
        subprocess.run(["cc", "-O2", "-Wall", "-Werror", "-pthread", str(source), "-o", str(tmp / "dsp-load")], check=True)
        done = subprocess.run([str(tmp / "dsp-load"), "-d", "2", "-i", "1", "-s", str(tmp / "dsp-load.txt")],
                              capture_output=True, text=True, timeout=60)
        if "cannot start SCHED_FIFO" in done.stderr or "mlockall" in done.stderr:
            self.skipTest(done.stderr.strip())
        self.assertEqual(done.returncode, 0, done.stderr)
        run = analyze.Run(tmp)
        run.guard("dsp-load.txt", run.check_dsp)
        self.assertEqual(sorted(run.dsp), [5, 6, 7])
        for row in run.dsp.values():
            self.assertGreater(float(row["busy_pct"]), 0)
            self.assertGreaterEqual(float(row["elapsed_s"]), 1.5)
        # 2 s is short, and a loaded build host may miss the busy target; nothing else may be wrong
        for reason in run.invalid:
            self.assertRegex(reason, r"less than 12 h|% busy")


if __name__ == "__main__":
    unittest.main()
