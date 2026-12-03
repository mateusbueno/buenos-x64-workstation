#!/usr/bin/env python3
"""Story 1.1 spike: judge one results directory written by rt-run.

analyze.py <results-dir> [--histograms hist.csv] [--report filled-report.md]

Verdict and exit code: PASS 0, FAIL 1 (latency over the limit), INVALID 2 (the run does not count; every reason is listed).
An INVALID run is never PASS and never a basis for GO or NO-GO. Needs only the Python standard library.
"""
import argparse
import gzip
import json
import math
import re
import sys
import zlib
from pathlib import Path

# Story 1.1 thresholds (epics.md)
MIN_SECONDS = 12 * 3600
LIMIT_US = 100
FIO_MIN_BYTES_S = 400e6
INTERVAL_US = 1333
CPUS = (5, 6, 7)
TRACE_US = 50
# the share of the samples expected in MIN_SECONDS that each tool must have collected on each core
MIN_SAMPLE_SHARE = 0.99
DSP_MIN_BUSY_PCT = 65.0
# accepted exit status of each load once rt-run has stopped it with SIGINT (fio 3.42 exits 128 then; its JSON carries real errors)
LOADS = {"dsp-load": ("0",), "fio": ("0", "128"), "stress-ng": ("0",)}


class Core:
    """Wakeup latency of one core from one tool."""

    def __init__(self):
        self.hist = {}
        self.overflow = 0
        self.max = None

    @property
    def samples(self):
        return sum(self.hist.values()) + self.overflow

    def add(self, bucket, count):
        if count:
            self.hist[bucket] = self.hist.get(bucket, 0) + count

    def see_max(self, value):
        if value is not None and (self.max is None or value > self.max):
            self.max = value

    def percentile(self, p):
        """Smallest bucket (us) holding at least p of the samples; None when it lies beyond the histogram."""
        if not self.samples:
            return None
        need = math.ceil(p * self.samples - 1e-6)
        seen = 0
        for bucket in sorted(self.hist):
            seen += self.hist[bucket]
            if seen >= need:
                return bucket
        return None


def parse_cyclictest(text):
    """Histogram output of `cyclictest -h`; thread n runs on CPUS[n]."""
    cores = [Core() for _ in CPUS]
    summary = {}
    for line in text.splitlines():
        row = re.match(r"^(\d+)((?:\s+\d+)+)\s*$", line)
        if row:
            counts = [int(v) for v in row.group(2).split()]
            if len(counts) != len(CPUS):
                raise ValueError(f"histogram row has {len(counts)} threads, expected {len(CPUS)}")
            for core, count in zip(cores, counts):
                core.add(int(row.group(1)), count)
            continue
        head = re.match(r"^# (Max Latencies|Histogram Overflows):((?:\s+\d+)+)", line)
        if head:
            summary[head.group(1)] = [int(v) for v in head.group(2).split()]
    for name in ("Max Latencies", "Histogram Overflows"):
        if len(summary.get(name, ())) != len(CPUS):
            raise ValueError(f"no '# {name}' line for {len(CPUS)} threads (truncated output?)")
    for core, high, over in zip(cores, summary["Max Latencies"], summary["Histogram Overflows"]):
        core.overflow = over
        core.see_max(high)
    return dict(zip(CPUS, cores))


def parse_timerlat(text):
    """Thread-latency columns of `rtla timerlat hist` (kernel threads): {cpu: Core}."""
    columns = None
    cores = {}
    for line in text.splitlines():
        fields = line.split()
        if not fields:
            continue
        if fields[0] == "Index":
            columns = fields[1:]
            for name in columns:
                m = re.match(r"^Thr-(\d+)$", name)
                if m:
                    cores[int(m.group(1))] = Core()
            continue
        if columns is None:
            continue
        if fields[0] == "ALL:":
            break
        key = fields[0]
        if not (key.isdigit() or key in ("over:", "max:")):
            continue
        values = fields[1:]
        if len(values) != len(columns):
            raise ValueError(f"row '{key}' has {len(values)} values for {len(columns)} columns")
        for name, value in zip(columns, values):
            m = re.match(r"^Thr-(\d+)$", name)
            if not m or value == "-":
                continue
            core = cores[int(m.group(1))]
            if key.isdigit():
                core.add(int(key), int(value))
            elif key == "over:":
                core.overflow += int(value)
            else:
                core.see_max(int(value))
    # rtla leaves out the columns of a CPU without samples (possible in a segment stopped at once): the sample count catches a lack
    if columns is None:
        raise ValueError("no timerlat histogram table")
    return cores


TRACE_LINE = re.compile(r"\[(\d+)\].*\bcontext\s+(?:irq|thread|user-ret)\s+timer_latency\s+(-?\d+)\s+ns")


def parse_trace(lines):
    """Highest timer latency (us, rounded up) per CPU among the timerlat samples of a saved trace."""
    worst = {}
    for line in lines:
        m = TRACE_LINE.search(line)
        if m:
            cpu, us = int(m.group(1)), -(-int(m.group(2)) // 1000)
            worst[cpu] = max(worst.get(cpu, 0), us)
    return worst


def key_values(line):
    return dict(f.split("=", 1) for f in line.split() if "=" in f)


class Run:
    def __init__(self, directory):
        self.dir = Path(directory)
        self.invalid = []
        self.failed = []
        self.warnings = []
        self.meta = {}
        self.cyclictest = {}
        self.timerlat = {}
        self.fio_bytes_s = None
        self.dsp = {}
        self.traces = []  # (file name, {cpu: us})

    def read(self, name):
        try:
            return (self.dir / name).read_text(errors="replace")
        except OSError:
            self.invalid.append(f"missing file: {name}")
            return None

    def guard(self, name, parser):
        text = self.read(name)
        if text is None:
            return
        try:
            parser(text)
        except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
            self.invalid.append(f"cannot read {name}: {type(e).__name__}: {e}")

    # --- individual files --------------------------------------------------------------------------
    def check_meta(self, text):
        self.meta = dict(l.split("=", 1) for l in text.splitlines() if "=" in l)
        m = self.meta
        for key in ("realtime", "realtime_end"):
            if m.get(key) != "1":
                self.invalid.append(f"kernel is not PREEMPT_RT ({key}={m.get(key, 'not recorded')})")
        for key in ("isolated", "nohz_full"):
            if m.get(key) != "5-7":
                self.invalid.append(f"cores 5-7 not isolated ({key}={m.get(key, 'not recorded')})")
        if "rcu_nocbs=5-7" not in m.get("cmdline", "").split():
            self.invalid.append("rcu_nocbs=5-7 is not on the recorded kernel command line")
        for key in ("governors", "governors_end"):
            if m.get(key) != "performance":
                self.invalid.append(f"governor is not performance on every core ({key}={m.get(key, 'not recorded')})")
        if m.get("died"):
            self.invalid.append(f"rt-run recorded a process that died during the run: {m['died']}")
        if m.get("aborted") != "0":
            self.invalid.append("the run was interrupted or did not finish (aborted=%s)" % m.get("aborted", "not recorded"))
        if m.get("cyclictest_rc") != "0":
            self.invalid.append(f"cyclictest did not end cleanly (cyclictest_rc={m.get('cyclictest_rc', 'not recorded')})")
        seconds = int(m.get("cyclictest_seconds", "0"))
        if seconds < MIN_SECONDS:
            self.invalid.append(f"measurement lasted {seconds} s, less than 12 h ({MIN_SECONDS} s)")
        sample = m.get("nvme_sample_nonzero", "")
        if sample and sample.split("/")[0] != sample.split("/")[-1]:
            self.warnings.append(f"only {sample} sampled NVMe blocks held data: reads of unwritten flash are not representative")

    def check_cyclictest(self, text):
        self.cyclictest = parse_cyclictest(text)

    def check_timerlat(self, text):
        segments, finished = [], False
        for line in text.splitlines():
            if line.startswith("error="):
                self.invalid.append("rtla timerlat died: " + line[len("error="):])
            elif line.startswith("segment="):
                segments.append(key_values(line))
            elif line.startswith("finished=1"):
                finished = True
        if not finished:
            self.invalid.append("rtla timerlat did not run to the end of the measurement")
        if not segments:
            self.invalid.append("rtla timerlat recorded no segment")
        total = {cpu: Core() for cpu in CPUS}
        for seg in segments:
            name = f"timerlat/{seg['segment']}.txt"

            def add(body, name=name):
                cores = parse_timerlat(body)
                for cpu in CPUS:
                    part = cores.get(cpu, Core())
                    for bucket, count in part.hist.items():
                        total[cpu].add(bucket, count)
                    total[cpu].overflow += part.overflow
                    total[cpu].see_max(part.max)
                if "events missed" in body:
                    self.warnings.append(f"{name}: rtla missed events, its histogram is incomplete")

            self.guard(name, add)
            if seg.get("stopped_on_threshold") == "1":
                self.add_trace(f"timerlat/{seg['segment']}.trace.txt.gz", total)
        self.timerlat = total

    def add_trace(self, name, total):
        try:
            with gzip.open(self.dir / name, "rt", errors="replace") as f:
                worst = parse_trace(f)
        except FileNotFoundError:
            self.invalid.append(f"missing file: {name}")
            return
        except (OSError, EOFError, zlib.error) as e:
            self.invalid.append(f"cannot read {name}: {e}")
            return
        if not any(cpu in worst for cpu in CPUS):
            self.invalid.append(f"{name} holds no timerlat sample of cores 5-7: the outlier that stopped rtla is unknown")
            return
        self.traces.append((name, {c: worst[c] for c in CPUS if c in worst}))
        # the sample that stopped the tracer may be missing from the histogram rtla printed; the trace has it
        for cpu in CPUS:
            total[cpu].see_max(worst.get(cpu))

    def check_fio(self, text):
        start = re.search(r"^\{", text, re.M)
        if not start:
            raise ValueError("no JSON document")
        doc = json.JSONDecoder().raw_decode(text[start.start():])[0]
        job = doc["jobs"][0]
        read = job["read"]
        self.fio_bytes_s = float(read["bw_bytes"])
        if job.get("error", 0) != 0:
            self.invalid.append(f"fio reported error {job['error']}")
        if job.get("write", {}).get("io_bytes", 0):
            self.invalid.append("fio wrote data: the load must be read-only")
        if read["runtime"] < MIN_SECONDS * 1000:
            self.invalid.append(f"fio ran {read['runtime'] // 1000} s, less than 12 h")
        if self.fio_bytes_s < FIO_MIN_BYTES_S:
            self.invalid.append(f"fio read {self.fio_bytes_s / 1e6:.1f} MB/s, less than 400 MB/s")

    def check_dsp(self, text):
        lines = text.splitlines()
        if not lines or key_values(lines[0]).get("state") != "done":
            self.invalid.append("dsp-load process died: its statistics do not end in state=done")
        for line in lines[1:]:
            v = key_values(line)
            self.dsp[int(v["cpu"])] = v
        for cpu in CPUS:
            v = self.dsp.get(cpu)
            if v is None:
                self.invalid.append(f"dsp-load has no statistics for core {cpu}")
                continue
            if float(v["busy_pct"]) < DSP_MIN_BUSY_PCT:
                self.invalid.append(f"dsp-load kept core {cpu} only {v['busy_pct']} % busy (target 70 %)")
            if float(v["elapsed_s"]) < MIN_SECONDS:
                self.invalid.append(f"dsp-load ran {v['elapsed_s']} s on core {cpu}, less than 12 h")
            if int(v["overruns"]):
                self.warnings.append(f"dsp-load missed {v['overruns']} periods on core {cpu}")

    def check_loads(self, text):
        seen = {v["name"]: v for v in map(key_values, text.splitlines()) if "name" in v}
        for name, accepted in LOADS.items():
            v = seen.get(name)
            if v is None:
                self.invalid.append(f"no end state recorded for load process {name}")
            elif v.get("died") != "0":
                self.invalid.append(f"load process {name} died during the run")
            elif v.get("exit") not in accepted:
                self.invalid.append(f"load process {name} ended with exit status {v.get('exit')}")

    def check_stress(self, text):
        if "unsuccessful run" in text:
            self.invalid.append("stress-ng reports an unsuccessful run (a stressor failed)")
        elif not re.search(r"\bsuccessful run completed\b", text):
            self.invalid.append("stress-ng.log has no 'successful run completed' line (empty or truncated)")

    # --- judgement ---------------------------------------------------------------------------------
    def check_latency(self, tool, cores):
        need = int(MIN_SECONDS * 1e6 / INTERVAL_US * MIN_SAMPLE_SHARE)
        for cpu, core in cores.items():
            if core.samples < need:
                self.invalid.append(f"{tool} core {cpu}: {core.samples} samples, fewer than the {need} of a 12 h run")
            if core.overflow:
                self.invalid.append(f"{tool} core {cpu}: histogram overflow ({core.overflow} samples beyond it)")
            if core.max is None:
                self.invalid.append(f"{tool} core {cpu}: no maximum latency")
            elif core.max > LIMIT_US:
                self.failed.append(f"{tool} core {cpu}: max {core.max} us > {LIMIT_US} us")

    def evaluate(self):
        if not self.dir.is_dir():
            self.invalid.append(f"missing file: results directory {self.dir}")
            return self
        self.guard("meta.env", self.check_meta)
        self.guard("cyclictest.txt", self.check_cyclictest)
        self.guard("timerlat/segments.txt", self.check_timerlat)
        self.guard("fio.json", self.check_fio)
        self.guard("dsp-load.txt", self.check_dsp)
        self.guard("loads.txt", self.check_loads)
        self.guard("stress-ng.log", self.check_stress)
        self.check_latency("cyclictest", self.cyclictest)
        self.check_latency("timerlat", self.timerlat)
        return self

    @property
    def verdict(self):
        return "INVALID" if self.invalid else "FAIL" if self.failed else "PASS"

    @property
    def exit_code(self):
        return {"PASS": 0, "FAIL": 1, "INVALID": 2}[self.verdict]


def show(value):
    return "n/a" if value is None else str(value)


def p9999(core):
    value = core.percentile(0.9999)
    return "beyond histogram" if value is None and core.samples else show(value)


def tools(run):
    return (("cyclictest", run.cyclictest), ("timerlat", run.timerlat))


def latency_rows(run):
    for tool, cores in tools(run):
        for cpu, core in cores.items():
            result = "no data" if core.max is None else "over" if core.max > LIMIT_US else "within"
            yield cpu, tool, core.samples, show(core.max), p9999(core), result


def histogram_rows(run):
    columns = [(f"{tool}-cpu{cpu}", core) for tool, cores in tools(run) for cpu, core in cores.items()]
    buckets = sorted({b for _, core in columns for b in core.hist})
    yield ["us"] + [name for name, _ in columns]
    for b in buckets:
        yield [str(b)] + [str(core.hist.get(b, 0)) for _, core in columns]
    yield ["overflow"] + [str(core.overflow) for _, core in columns]


def render(run):
    out = [f"results: {run.dir}"]
    if run.cyclictest or run.timerlat:
        out += ["", f"{'core':<5}{'tool':<12}{'samples':>12}{'max us':>9}{'p99.99 us':>18}  limit {LIMIT_US} us"]
        for cpu, tool, samples, high, pct, result in latency_rows(run):
            out.append(f"{cpu:<5}{tool:<12}{samples:>12}{high:>9}{pct:>18}  {result}")
        rows = list(histogram_rows(run))
        widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
        out += ["", "histogram (samples per latency bucket, us):"]
        out += ["  ".join(v.rjust(w) for v, w in zip(r, widths)) for r in rows]
    if run.fio_bytes_s is not None:
        out += ["", f"fio read bandwidth: {run.fio_bytes_s / 1e6:.1f} MB/s"]
    if run.traces:
        out += ["", f"outlier traces above {TRACE_US} us (identify each source by hand):"]
        out += [f"  {name}: " + ", ".join(f"core {c} {us} us" for c, us in w.items()) for name, w in run.traces]
    for title, items in (("warnings", run.warnings), ("invalid because", run.invalid), ("latency over the limit", run.failed)):
        if items:
            out += ["", title + ":"] + [f"  - {i}" for i in items]
    out += ["", f"VERDICT: {run.verdict}"]
    if run.failed:
        cores = sorted({int(re.search(r"core (\d+)", f).group(1)) for f in run.failed})
        out[-1] += " (cores over the limit: %s)" % ", ".join(map(str, cores))
    return "\n".join(out)


DECISION = {
    "PASS": "GO: RK3588 stays (measured run passed)",
    "FAIL": "NO-GO: open the CM5 / Intel N-series fallback (NFR38). Not final until the mitigations tried are listed below",
    "INVALID": "NO DECISION: the run is invalid",
}


def report(run):
    """Measured part of REPORT.md as Markdown. Sources of outliers and mitigations stay for a person to fill."""
    m = run.meta
    out = ["# Story 1.1 report: PREEMPT_RT latency on RK3588", "", f"**Analyzer verdict: {run.verdict}.**", "",
           f"**Decision:** {DECISION[run.verdict]}", "", "## System under test", "", "| Field | Value |", "|---|---|"]
    for label, key in (("Started (UTC)", "started_utc"), ("Board", "board"), ("Kernel", "kernel"),
                       ("PREEMPT_RT (/proc/version)", "realtime"), ("Command line", "cmdline"), ("NVMe", "nvme_model"),
                       ("NVMe sampled blocks holding data", "nvme_sample_nonzero"), ("U-Boot (from device tree)", "uboot_version"),
                       ("Boot firmware (from serial log)", None), ("Cooling", None)):
        out.append(f"| {label} | {m.get(key, '') if key else ''} |")
    out += ["", "## Load profile", "", "| Field | Value |", "|---|---|",
            f"| Duration (s) | {m.get('cyclictest_seconds', '')} |",
            f"| fio (64 KiB random read, O_DIRECT) | {'' if run.fio_bytes_s is None else f'{run.fio_bytes_s / 1e6:.1f} MB/s'} |",
            "| DSP load | " + "; ".join(f"core {c}: {v.get('busy_pct')} %, {v.get('overruns')} overruns" for c, v in sorted(run.dsp.items())) + " |",
            "| stress-ng | cores 0-4: CPU, VM, sync I/O, hdd on tmpfs |",
            "", f"## Wakeup latency per isolated core (limit: max <= {LIMIT_US} us)", "",
            "| Core | Tool | Samples | Max (us) | p99.99 (us) | Result |", "|---|---|---|---|---|---|"]
    out += [f"| {' | '.join(map(str, row))} |" for row in latency_rows(run)]
    out += ["", "## Histograms", "", "```"] + [",".join(r) for r in histogram_rows(run)] + ["```", ""]
    out += [f"## Outliers above {TRACE_US} us (rtla traces)", "",
            "| Trace file | Core | Latency (us) | Identified source (driver, IRQ, firmware) | Evidence |", "|---|---|---|---|---|"]
    out += [f"| {name} | {c} | {us} | | |" for name, w in run.traces for c, us in w.items() if us > TRACE_US]
    out += ["", "## Mitigations tried (required for a NO-GO)", "", "| Mitigation | Applied how | Result |", "|---|---|---|",
            "| IRQ affinity | | |", "| Disabling specific drivers | | |", "| DVFS off | | |"]
    for title, items in (("Reasons the run is invalid", run.invalid), ("Latency over the limit", run.failed), ("Warnings", run.warnings)):
        if items:
            out += ["", f"## {title}", ""] + [f"- {i}" for i in items]
    return "\n".join(out) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("results", type=Path)
    ap.add_argument("--histograms", type=Path, help="write the per-core histograms as CSV")
    ap.add_argument("--report", type=Path, help="write the measured part of the report as Markdown (a new file; never overwrites)")
    a = ap.parse_args(argv)
    run = Run(a.results).evaluate()
    print(render(run))
    try:
        if a.histograms:
            a.histograms.write_text("".join(",".join(r) + "\n" for r in histogram_rows(run)))
        if a.report:
            with open(a.report, "x") as f:
                f.write(report(run))
    except OSError as e:
        print(f"error: cannot write output: {e}", file=sys.stderr)
        return 2
    return run.exit_code


if __name__ == "__main__":
    sys.exit(main())
