# at5-preset-forge

Deterministic YAML-to-`.at5p` preset compiler, VST3 state codec, and DSP tone-engineering testbench for **AmpliTube 5** — built for guitarists and audio engineers (usable manually or via automated workflows; zero AI-generated audio).

## Project Status

- **Phase 0 (Empirical Verification — Gates 0.1–0.7):** Complete and documented in [docs/PHASE0-FINDINGS.md](docs/PHASE0-FINDINGS.md).
- **Milestone 0 (Scaffold, CI, Hygiene & 6-Layer Codec):** Active foundation (`at5_forge.codec`, `at5_forge.constants`, `at5_forge.paths`, `at5_forge.cli`).

## Implemented Capabilities (Milestone 0)

- **6-Layer VST3 `raw_state` Codec (`at5_forge.codec`):**
  - Layer 1–2: `VC2!` outer wrapper (`u32 LE` length + `<VST3PluginState><IComponent>` + `\x00` trailer).
  - Layer 3: JUCE `MemoryBlock::toBase64Encoding` / `fromBase64Encoding` (`<byte_len>.<lsb_first_payload>`, non-standard `.A-Za-z0-9+` alphabet, zero-padding validation).
  - Layer 4: `VstW` / `CcnK` / `FBCh` header with coupled `u32 BE` length recomputation.
  - Layer 5: JUCE binary `ValueTree` with dynamic 1–4-byte `writeCompressedInt` (handles payloads `> 65,535` bytes), UTF-8 `varMarker_String`, and lossless preservation of opaque binary properties.
  - Layer 6: `JUCEPrivateData` trailer with host `Bypass` state inspection and mutation.
- **XML I/O (`at5_forge.codec.xml_io`):** Schema variant detection (`at4_legacy`, `at5_v1`, `at5_v2`), `<Preset>` <-> `<Program>` conversion with `PresetPath=""` sanitization, 32-hex speaker GUID normalization, deterministic 27-tag ordering, and atomic file writes.

## Clean-Room & Legal Notice

`at5-preset-forge` is an independent open-source interoperability tool licensed under the [MIT License](LICENSE). It is not affiliated with, endorsed by, or sponsored by IK Multimedia. All trademarks belong to their respective owners.

This repository **never** touches encrypted `.cry` assets, `AmpliTube 5.app.pak`, or IK licensing/Custom Shop authorization files, and **never** distributes proprietary `.at5p`/`.at4p` presets, audio files, or static binary GUID tables.
