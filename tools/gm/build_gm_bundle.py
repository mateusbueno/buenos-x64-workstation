#!/usr/bin/env python3
"""Builds the factory GM library: fetch (pinned SHA-256) -> resample to 44.1/48 kHz -> librarian import.

Result: <root>/lib/00000000-0000-0000-0000-000000000002/<bundle_id>/{bundle.vlb,catalog.meta} + `current`,
which engine Program Change resolves ("0:<program>", drums "128:0"). Nothing is written inside the repository.

  tools/gm/build_gm_bundle.py --root OUT_DIR [--librarian build/librarian/librarian] [--python PY]
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GM_LIBRARY_ID = "00000000-0000-0000-0000-000000000002"
FAMILY_CATEGORY = {
    "Piano": "category.piano", "Chromatic Percussion": "category.mallet_bells", "Organ": "category.organ",
    "Guitar": "category.guitar", "Bass": "category.bass", "Strings": "category.strings", "Ensemble": "category.choir_vocal",
    "Brass": "category.brass", "Reed": "category.woodwind", "Pipe": "category.woodwind", "Synth Lead": "category.synth_lead",
    "Synth Pad": "category.synth_pad", "Synth Effects": "category.fx_ambient", "Ethnic": "category.world",
    "Percussive": "category.drums_perc", "Sound Effects": "category.fx_ambient",
}


def run(cmd):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="data root (the librarian writes <root>/lib/...)")
    ap.add_argument("--librarian", default=os.path.join(HERE, "..", "..", "build", "librarian", "librarian"))
    ap.add_argument("--python", default=sys.executable, help="python with numpy+scipy (the resampler)")
    ap.add_argument("--work", default=os.path.expanduser("~/.cache/velora-corpus/gm"))
    a = ap.parse_args()
    os.makedirs(a.work, exist_ok=True)
    os.makedirs(a.root, exist_ok=True)

    # fetch (cached, SHA-256 pinned) and convert (needs numpy + scipy: --python); prints the converted file's path
    with open(os.path.join(HERE, "gm_bank.json"), encoding="utf-8") as f:
        pin = json.load(f)
    run([a.python, os.path.join(HERE, "fetch_gm_bank.py"), "--out", a.work, "--cache", a.work])
    conv = os.path.join(a.work, pin["converted_name"])

    with open(os.path.join(HERE, "gm_map.json"), encoding="utf-8") as f:
        gm = json.load(f)
    meta = os.path.join(a.work, "instrument-meta.tsv")
    with open(meta, "w", encoding="utf-8") as f:
        for p in gm["programs"]:
            f.write(f"{p['instrument_key']}\t{p['name']}\t{FAMILY_CATEGORY[p['family']]}\n")
        f.write("128:0\tStandard Drum Kit\tcategory.drums_perc\n")

    run([os.path.abspath(a.librarian), "import", conv, "--root", a.root, "--category", "category.keys",
         "--library-id", GM_LIBRARY_ID, "--library-name", "General MIDI", "--catalog-meta", "--instrument-meta", meta])


if __name__ == "__main__":
    main()
