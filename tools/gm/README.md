# tools/gm

Role: makes the factory General-MIDI bank (GeneralUser GS 2.0.3) importable by the librarian. Nothing here is linked into a product binary.

- `gm_bank.json`: the pinned source (commit, size, SHA-256, licence). The licence text is in `THIRD_PARTY_NOTICES.md`, section 10.
- `fetch_gm_bank.py --out DIR`: downloads the pinned SF2 (hash checked, https only, cached in `~/.cache/velora-corpus/gm`), converts it, writes `DIR/GeneralUser-GS.48.sf2`. The `.sf2` is never committed.
- `resample_sf2.py IN OUT`: the librarian never resamples and rejects a whole SF2 that has one sample outside 44.1/48/88.2/96 kHz (GeneralUser GS: 484 of 920 samples; FluidR3 GM: 594 of 1418). This resamples only those samples to 44.1/48 kHz and rewrites the sample headers; every other chunk is copied verbatim. Needs numpy and scipy (`python3 -m venv V && V/bin/pip install numpy scipy`).
- `gm_map.py`: the 128 GM programs (16 families) and the drum kit as `gm_map.json` (instrument keys `0:N` and `128:0`); `--check FILE.sf2` fails if the SF2 lacks any of them.
- `validate_gm.py`: renders notes of chosen presets with FluidSynth (original SF2) and with the engine (bundle of the converted SF2) and prints pitch (cents) and level (dB) differences.

## Measured (2026-10-30)

- FluidSynth, original vs converted SF2: pitch within 0.0 to 0.3 cents on the piano, EP, organ, strings and drums probes (a few cents on trumpet and
  synth lead, where the FFT peak lands on different harmonics), level within 0.25 dB.
- Engine vs FluidSynth: pitch within 0.3 cents on 10 of 11 probed presets, including the resampled Grand Piano and CP-80. Level differs by -6 to +7 dB, which
  comes from the known engine/FluidSynth departures (see `tools/oracle` and `librarian/README.md`: ignored modulation envelope, attenuation, ...), not from the conversion.
  Trumpet (0:56) low note: the FFT peak is a different harmonic in the two renders (+881 cents); listen to it before shipping.
- Importing the converted bank takes about 2 minutes on the Mac and gives a ~116 MB bundle: build it at image build time, not on first boot.

## Factory bundle and live Program Change

`build_gm_bundle.py --root DIR --python <venv with numpy+scipy>` fetches (pinned SHA-256), resamples and imports the bank as library
`00000000-0000-0000-0000-000000000002` (`kGmLibraryId`) with `catalog.meta` (per-program names and categories). The engine host
(`EditSession::tick`) turns MIDI Program Change + Bank Select (CC0/CC32) into a seamless timbre edit of part N = channel N, resolving
`<bank>:<program>` (channel 10 → `128:<program>`, then `128:0`) in the part's current library, then the GM library.
Not yet done: Yocto recipe that installs the bundle into `/data/lib` on the image.
