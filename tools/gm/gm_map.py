#!/usr/bin/env python3
"""General MIDI map (GM level 1) and its check against a SoundFont.

`gm_map.json` is generated from the tables below; the tool can:
  gm_map.py --write              rewrite gm_map.json
  gm_map.py --check FILE.sf2     fail unless the SF2 holds bank 0 programs 0..127 and the
                                 drum kit 128:0 (the instrument keys the librarian uses)
Each program carries the GM family (16 groups of 8) so a UI can show the standard groups.
"""
import argparse
import json
import os
import struct
import sys

FAMILIES = [
    "Piano", "Chromatic Percussion", "Organ", "Guitar", "Bass", "Strings", "Ensemble", "Brass",
    "Reed", "Pipe", "Synth Lead", "Synth Pad", "Synth Effects", "Ethnic", "Percussive", "Sound Effects",
]
NAMES = """Acoustic Grand Piano|Bright Acoustic Piano|Electric Grand Piano|Honky-tonk Piano|Electric Piano 1|Electric Piano 2|Harpsichord|Clavinet
Celesta|Glockenspiel|Music Box|Vibraphone|Marimba|Xylophone|Tubular Bells|Dulcimer
Drawbar Organ|Percussive Organ|Rock Organ|Church Organ|Reed Organ|Accordion|Harmonica|Tango Accordion
Acoustic Guitar (nylon)|Acoustic Guitar (steel)|Electric Guitar (jazz)|Electric Guitar (clean)|Electric Guitar (muted)|Overdriven Guitar|Distortion Guitar|Guitar Harmonics
Acoustic Bass|Electric Bass (finger)|Electric Bass (pick)|Fretless Bass|Slap Bass 1|Slap Bass 2|Synth Bass 1|Synth Bass 2
Violin|Viola|Cello|Contrabass|Tremolo Strings|Pizzicato Strings|Orchestral Harp|Timpani
String Ensemble 1|String Ensemble 2|Synth Strings 1|Synth Strings 2|Choir Aahs|Voice Oohs|Synth Voice|Orchestra Hit
Trumpet|Trombone|Tuba|Muted Trumpet|French Horn|Brass Section|Synth Brass 1|Synth Brass 2
Soprano Sax|Alto Sax|Tenor Sax|Baritone Sax|Oboe|English Horn|Bassoon|Clarinet
Piccolo|Flute|Recorder|Pan Flute|Blown Bottle|Shakuhachi|Whistle|Ocarina
Lead 1 (square)|Lead 2 (sawtooth)|Lead 3 (calliope)|Lead 4 (chiff)|Lead 5 (charang)|Lead 6 (voice)|Lead 7 (fifths)|Lead 8 (bass + lead)
Pad 1 (new age)|Pad 2 (warm)|Pad 3 (polysynth)|Pad 4 (choir)|Pad 5 (bowed)|Pad 6 (metallic)|Pad 7 (halo)|Pad 8 (sweep)
FX 1 (rain)|FX 2 (soundtrack)|FX 3 (crystal)|FX 4 (atmosphere)|FX 5 (brightness)|FX 6 (goblins)|FX 7 (echoes)|FX 8 (sci-fi)
Sitar|Banjo|Shamisen|Koto|Kalimba|Bag pipe|Fiddle|Shanai
Tinkle Bell|Agogo|Steel Drums|Woodblock|Taiko Drum|Melodic Tom|Synth Drum|Reverse Cymbal
Guitar Fret Noise|Breath Noise|Seashore|Bird Tweet|Telephone Ring|Helicopter|Applause|Gunshot""".split("\n")

HERE = os.path.dirname(os.path.abspath(__file__))
MAP_PATH = os.path.join(HERE, "gm_map.json")


def build():
    programs = []
    for fam, row in enumerate(NAMES):
        for i, name in enumerate(row.split("|")):
            p = fam * 8 + i
            programs.append({"program": p, "name": name, "family": FAMILIES[fam], "instrument_key": "0:%d" % p})
    assert len(programs) == 128
    return {
        "schema": 1,
        "comment": "General MIDI level 1. instrument_key is the librarian's SF2 key (bank:program). Percussion is MIDI channel 10 (index 9), kit instrument_key 128:0.",
        "families": FAMILIES,
        "programs": programs,
        "percussion": {"channel": 10, "instrument_key": "128:0", "name": "Standard Kit"},
    }


def sf2_presets(path):
    with open(path, "rb") as fh:
        d = fh.read()
    pos = 12
    while pos < len(d):
        tag, size = d[pos:pos + 4], struct.unpack_from("<I", d, pos + 4)[0]
        if tag == b"LIST" and d[pos + 8:pos + 12] == b"pdta":
            q = pos + 12
            while q < pos + 8 + size:
                t2, s2 = d[q:q + 4], struct.unpack_from("<I", d, q + 4)[0]
                if t2 == b"phdr":
                    out = set()
                    for i in range(s2 // 38 - 1):
                        prog, bank = struct.unpack_from("<HH", d, q + 8 + i * 38 + 20)
                        out.add((bank, prog))
                    return out
                q += 8 + s2 + (s2 & 1)
        pos += 8 + size + (size & 1)
    raise SystemExit("no phdr chunk")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check")
    a = ap.parse_args()
    m = build()
    if a.write:
        with open(MAP_PATH, "w", encoding="utf-8") as fh:
            json.dump(m, fh, indent=2)
            fh.write("\n")
    if os.path.exists(MAP_PATH):
        with open(MAP_PATH, encoding="utf-8") as fh:
            if json.load(fh) != m:
                raise SystemExit("gm_map.json is out of date; run gm_map.py --write")
    if a.check:
        have = sf2_presets(a.check)
        missing = [p["instrument_key"] for p in m["programs"] if (0, p["program"]) not in have]
        if (128, 0) not in have:
            missing.append("128:0")
        if missing:
            raise SystemExit("SF2 lacks GM presets: " + ", ".join(missing))
        print("OK: all 128 GM programs and the drum kit are present")


if __name__ == "__main__":
    main()
