#!/usr/bin/env python3
"""Fetch the factory General-MIDI SoundFont, verify it and make it importable.

Downloads the file pinned in gm_bank.json (https only, sha256 and size checked before
anything is used), converts it with resample_sf2.py and writes the result into --out.
A cached download (--cache, default ~/.cache/velora-corpus/gm) is reused when its hash
matches. Nothing is ever written inside the repository tree by default.

  fetch_gm_bank.py --out DIR            # DIR/GeneralUser-GS.48.sf2
Needs numpy and scipy (see resample_sf2.py).
"""
import argparse
import hashlib
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import resample_sf2  # noqa: E402


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    ap.add_argument("--cache", default=os.path.expanduser("~/.cache/velora-corpus/gm"))
    a = ap.parse_args()
    with open(os.path.join(HERE, "gm_bank.json"), encoding="utf-8") as fh:
        pin = json.load(fh)
    if not pin["source_url"].startswith("https://"):
        raise SystemExit("gm_bank.json: source_url must be https")
    os.makedirs(a.cache, exist_ok=True)
    os.makedirs(a.out, exist_ok=True)
    cached = os.path.join(a.cache, "GeneralUser-GS-%s.sf2" % pin["version"])
    data = None
    if os.path.exists(cached):
        with open(cached, "rb") as fh:
            data = fh.read()
        if sha256(data) != pin["sha256"]:
            data = None
    if data is None:
        with urllib.request.urlopen(pin["source_url"], timeout=120) as r:
            data = r.read()
        if len(data) != pin["size"] or sha256(data) != pin["sha256"]:
            raise SystemExit("downloaded file does not match the pinned size/sha256; refusing to use it")
        with open(cached, "wb") as fh:
            fh.write(data)
    out = os.path.join(a.out, pin["converted_name"])
    with open(out, "wb") as fh:
        fh.write(resample_sf2.convert(data, report=True))
    print(out)


if __name__ == "__main__":
    main()
