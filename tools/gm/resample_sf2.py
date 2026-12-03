#!/usr/bin/env python3
"""Resample every sample of a SoundFont 2 file that the librarian cannot import.

The librarian's SF2 importer never resamples and accepts only 44.1/48/88.2/96 kHz
samples; one sample outside that set makes it skip the whole file. General-MIDI banks
(GeneralUser GS, FluidR3) carry hundreds of 11/22/32/... kHz samples. This tool is the
offline step that makes such a bank importable, without touching the engine:

  - every sample whose rate is not accepted is resampled to the nearest of 44.1/48 kHz
    (samples already at an accepted rate are copied bit for bit);
  - the sample header (start, end, loop points, rate) is rewritten; every other chunk
    (INFO, presets, instruments, zones, generators, modulators) is copied verbatim;
  - the length rounding is compensated in the sample's pitch correction (cents), so a
    short single-cycle waveform does not detune.

Needs numpy and scipy:  python3 resample_sf2.py IN.sf2 OUT.sf2 [--report]
Limit: loop points are scaled, not re-aligned, so a loop may click slightly more than in
the original; generators that offset sample addresses (0-4, 12, 45, 50) are reported
when non-zero and not rescaled (the importer ignores them with a warning anyway).
"""
import argparse
import math
import struct
import sys

import numpy as np
from scipy import signal

OK_RATES = (44100, 48000, 88200, 96000)
SHDR = struct.Struct("<20sIIIIIBbHH")  # name, start, end, sloop, eloop, rate, key, corr, link, type
ADDR_GENS = (0, 1, 2, 3, 4, 12, 45, 50)
GUARD = 46  # zero samples the SF2 spec requires after each sample
ROM_TYPES = (0x8001, 0x8002, 0x8004, 0x8008)


def walk(buf, off, end):
    while off + 8 <= end:
        tag = buf[off:off + 4]
        size = struct.unpack_from("<I", buf, off + 4)[0]
        yield tag, off + 8, size
        off += 8 + size + (size & 1)


def target_rate(rate):
    return min((44100, 48000), key=lambda r: abs(r - rate))


def resample(data, rate, dst):
    """Return (resampled int16 array, ideal length as float)."""
    n = len(data)
    ideal = n * dst / rate
    n_out = max(1, int(round(ideal)))
    x = data.astype(np.float64)
    g = math.gcd(dst, rate)
    up, down = dst // g, rate // g
    if up <= 2000 and down <= 2000 and n_out == -(-n * up // down):
        y = signal.resample_poly(x, up, down)
    else:
        y = signal.resample(x, n_out)
    y = y[:n_out]
    if len(y) < n_out:
        y = np.pad(y, (0, n_out - len(y)))
    return np.clip(np.rint(y), -32768, 32767).astype(np.int16), ideal


def convert(src_bytes, report=False):
    d = src_bytes
    if d[:4] != b"RIFF" or d[8:12] != b"sfbk":
        raise SystemExit("not a SoundFont 2 (RIFF sfbk) file")
    lists = {}
    for tag, off, size in walk(d, 12, len(d)):
        if tag == b"LIST":
            lists[d[off:off + 4]] = (off + 4, size - 4)
    smpl_off = smpl_len = None
    for tag, off, size in walk(d, *(lists[b"sdta"][0], lists[b"sdta"][0] + lists[b"sdta"][1])):
        if tag == b"sm24":
            raise SystemExit("sm24 (24-bit) banks are not supported by this tool")
        if tag == b"smpl":
            smpl_off, smpl_len = off, size
    pdta_start = lists[b"pdta"][0]
    pdta_end = pdta_start + lists[b"pdta"][1]
    shdr_off = shdr_len = None
    igen = None
    for tag, off, size in walk(d, pdta_start, pdta_end):
        if tag == b"shdr":
            shdr_off, shdr_len = off, size
        if tag == b"igen":
            igen = (off, size)
    count = shdr_len // SHDR.size
    heads = [SHDR.unpack_from(d, shdr_off + i * SHDR.size) for i in range(count)]
    pcm = np.frombuffer(d, dtype="<i2", count=smpl_len // 2, offset=smpl_off)

    out_pcm, out_heads = [], []
    pos = 0
    changed = 0
    for h in heads[:-1]:
        name, start, end, sl, el, rate, key, corr, link, typ = h
        if typ in ROM_TYPES or end <= start or end > len(pcm):
            raise SystemExit(f"sample {name!r}: ROM or invalid range, cannot convert")
        data = pcm[start:end]
        if rate in OK_RATES:
            new, scale, new_rate, new_corr = data, 1.0, rate, corr
        else:
            dst = target_rate(rate)
            new, ideal = resample(data, rate, dst)
            scale = len(new) / len(data)
            cents = 1200.0 * math.log2(len(new) / ideal)
            new_corr = max(-128, min(127, corr + int(round(cents))))
            new_rate = dst
            changed += 1
        n_out = len(new)
        nsl = pos + min(n_out, max(0, int(round((sl - start) * scale))))
        nel = pos + min(n_out, max(0, int(round((el - start) * scale))))
        out_heads.append((name, pos, pos + n_out, nsl, nel, new_rate, key, new_corr, link, typ))
        out_pcm.append(new)
        out_pcm.append(np.zeros(GUARD, dtype=np.int16))
        pos += n_out + GUARD
    out_heads.append(heads[-1])  # EOS record, copied as is
    smpl_new = np.concatenate(out_pcm).astype("<i2").tobytes()
    shdr_new = b"".join(SHDR.pack(*h) for h in out_heads)

    if report and igen:
        bad = 0
        for i in range(igen[1] // 4):
            oper, amount = struct.unpack_from("<Hh", d, igen[0] + i * 4)
            if oper in ADDR_GENS and amount:
                bad += 1
        print(f"samples: {count - 1}, resampled: {changed}, "
              f"non-zero sample-address generators: {bad}", file=sys.stderr)

    def chunk(tag, payload):
        return tag + struct.pack("<I", len(payload)) + payload + (b"\0" if len(payload) & 1 else b"")

    parts = [b"sfbk"]
    for tag, off, size in walk(d, 12, len(d)):
        if tag != b"LIST":
            parts.append(d[off - 8:off + size + (size & 1)])
            continue
        kind = d[off:off + 4]
        if kind == b"sdta":
            parts.append(chunk(b"LIST", b"sdta" + chunk(b"smpl", smpl_new)))
        elif kind == b"pdta":
            body = b"pdta"
            for t2, o2, s2 in walk(d, off + 4, off + size):
                body += chunk(b"shdr", shdr_new) if t2 == b"shdr" else d[o2 - 8:o2 + s2 + (s2 & 1)]
            parts.append(chunk(b"LIST", body))
        else:
            parts.append(d[off - 8:off + size + (size & 1)])
    payload = b"".join(parts)
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src")
    ap.add_argument("dst")
    ap.add_argument("--report", action="store_true")
    a = ap.parse_args()
    with open(a.src, "rb") as fh:
        out = convert(fh.read(), a.report)
    with open(a.dst, "wb") as fh:
        fh.write(out)


if __name__ == "__main__":
    main()
