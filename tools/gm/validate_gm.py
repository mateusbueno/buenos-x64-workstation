#!/usr/bin/env python3
"""Compare the engine against FluidSynth on a converted General-MIDI bank.

For each bank:program, plays C3, C4 and C5 (velocity 100, 1.5 s each, notes 2 s apart)
through FluidSynth on the ORIGINAL SF2 and through `velora-offline-render --engine sample`
on the librarian bundle made from the CONVERTED SF2, then prints, per note, the pitch
difference in cents (FFT peak) and the level difference in dB (RMS of 0.1-1.0 s).
A converted bank is acceptable when the pitch difference stays within a few cents on
pitched presets (percussion has no pitch, its row only shows the level difference).

  validate_gm.py --orig GeneralUser-GS.sf2 --bundle BUNDLE.vlb \
      --render build/tools/offline-render/velora-offline-render [--presets 0:0 0:24 128:0]
"""
import argparse
import math
import os
import struct
import subprocess
import sys
import tempfile
import wave

import numpy as np

PPQ = 480  # at 120 bpm: 960 ticks per second
NOTES = (48, 60, 72)
RATE = 48000


def vlq(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def make_midi(bank, program):
    ev = [(0, bytes([0xB0, 0, (bank >> 7) & 127])), (0, bytes([0xB0, 32, bank & 127])),
          (0, bytes([0xC0, program & 127])), (0, bytes([0xB0, 7, 127]))]
    for i, n in enumerate(NOTES):
        t = 960 + i * 1920
        ev.append((t, bytes([0x90, n, 100])))
        ev.append((t + 1440, bytes([0x80, n, 0])))
    data = bytearray(b"\x00\xff\x51\x03\x07\xa1\x20")
    last = 0
    for t, e in sorted(ev, key=lambda x: x[0]):
        data += vlq(t - last) + e
        last = t
    data += b"\x00\xff\x2f\x00"
    return b"MThd" + struct.pack(">IHHH", 6, 0, 1, PPQ) + b"MTrk" + struct.pack(">I", len(data)) + bytes(data)


def read_wav(path):
    with wave.open(path, "rb") as w:
        n, ch, sw = w.getnframes(), w.getnchannels(), w.getsampwidth()
        raw = w.readframes(n)
    if sw == 2:
        x = np.frombuffer(raw, "<i2").astype(np.float64) / 32768
    else:
        raise SystemExit("unsupported WAV width %d in %s" % (sw, path))
    return x.reshape(-1, ch).mean(axis=1)


def read_wav_any(path):
    with open(path, "rb") as fh:
        d = fh.read()
    fmt = struct.unpack_from("<HHIIHH", d, 20)
    if fmt[0] == 3 and fmt[5] == 32:  # IEEE float
        pos = 12
        while pos < len(d):
            tag, size = d[pos:pos + 4], struct.unpack_from("<I", d, pos + 4)[0]
            if tag == b"data":
                x = np.frombuffer(d[pos + 8:pos + 8 + size], "<f4").astype(np.float64)
                return x.reshape(-1, fmt[1]).mean(axis=1)
            pos += 8 + size + (size & 1)
    return read_wav(path)


def analyse(x, note):
    t0 = int((0.5 + 1.0 * (NOTES.index(note)) + 0.5) * 0)  # unused, kept simple below
    start = int((1.0 + NOTES.index(note) * 2.0) * RATE)
    seg = x[start + int(0.1 * RATE):start + int(1.0 * RATE)]
    if len(seg) < RATE // 2:
        return None, -120.0
    rms = math.sqrt(float(np.mean(seg ** 2)) + 1e-30)
    w = seg * np.hanning(len(seg))
    spec = np.abs(np.fft.rfft(w, 1 << 19))
    k = int(np.argmax(spec))
    if 0 < k < len(spec) - 1:
        a, b, c = np.log(spec[k - 1] + 1e-30), np.log(spec[k] + 1e-30), np.log(spec[k + 1] + 1e-30)
        k = k + 0.5 * (a - c) / (a - 2 * b + c)
    return k * RATE / (1 << 19), 20 * math.log10(rms)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orig", required=True)
    ap.add_argument("--bundle", required=True)
    ap.add_argument("--render", required=True)
    ap.add_argument("--presets", nargs="*", default=["0:0", "0:4", "0:16", "0:19", "0:24", "0:40", "0:48", "0:56", "0:73", "0:80", "128:0"])
    ap.add_argument("--max-cents", type=float, default=15.0)
    a = ap.parse_args()
    bad = 0
    with tempfile.TemporaryDirectory() as tmp:
        for p in a.presets:
            bank, prog = (int(v) for v in p.split(":"))
            mid = os.path.join(tmp, "p.mid")
            with open(mid, "wb") as fh:
                fh.write(make_midi(bank, prog))
            ref, eng = os.path.join(tmp, "ref.wav"), os.path.join(tmp, "eng.wav")
            subprocess.run(["fluidsynth", "-ni", "-r", str(RATE), "-o", "synth.midi-bank-select=mma", "-F", ref, a.orig, mid],
                           check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            subprocess.run([a.render, "--midi", mid, "--out", eng, "--engine", "sample", "--bundle", a.bundle,
                            "--instrument", p, "--tail-seconds", "1"], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            xr, xe = read_wav_any(ref), read_wav_any(eng)
            row = []
            for n in NOTES:
                fr, lr = analyse(xr, n)
                fe, le = analyse(xe, n)
                if fr is None or fe is None:
                    row.append("n%d: missing" % n)
                    bad += 1
                    continue
                cents = 1200 * math.log2(fe / fr) if fr > 20 and fe > 20 else float("nan")
                flag = "" if (bank == 128 or abs(cents) <= a.max_cents) else " !!"
                bad += 1 if flag else 0
                row.append("n%d: %+6.1fc %+5.1fdB%s" % (n, cents, le - lr, flag))
            print("%-6s %s" % (p, " | ".join(row)))
    print("FAIL: %d note(s) out of tolerance" % bad if bad else "OK")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
