# at5-preset-forge

[![CI](https://github.com/Y4Nsm/at5-preset-forge/actions/workflows/ci.yml/badge.svg)](.github/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)

*Read this in Portuguese: [README.pt-BR.md](README.pt-BR.md)*

**Deterministic YAML-to-`.at5p` preset compiler, VST3 state codec, and guitar DSP tone-engineering testbench for AmpliTube 5.**

Built for guitarists, producers, and mix engineers: author readable signal chains in YAML, audit presets with real guitar DSP metrics, or let your AI assistant automate calibration via CLI or MCP (`at5-forge-mcp`) — **with 100% real AmpliTube 5 DSP rendering and zero AI-generated audio**.

---

## Key Capabilities

- **Human-Readable Blueprints (`03-at5-blueprint.yaml`):** Edit rigs in clean YAML using canonical gear slugs (no manual XML editing or 36-char GUID lookups).
- **Deterministic `Version="2"` Compiler & 6-Layer VST3 Codec:** Round-trips `VC2!` / `<IComponent>` / JUCE custom LSB-first Base64 / `VstW` / `CcnK` / `FBCh` / JUCE binary `ValueTree` (including dynamic 1–4-byte `writeCompressedInt` `> 65,535 B` and UTF-8 strings) / `JUCEPrivateData`, plus atomic `.at5p` & SQLite `Presets.db` installation.
- **Isolated VST3 Render Daemon (`at5-forge daemon`):** Isolates `AmpliTube 5.vst3` in a Windows Job-Object / POSIX process-group worker exiting cleanly via `os._exit(0)`, with Win32 message-loop convergence settling (`>= 1.5 s`), SHA-256 preset skip caching, and Custom Shop demo-hiss detection.
- **Physics-First Guitar DSP Engine (`at5_forge.dsp`):**
  - 99th-percentile pickup-class anchoring (`single_coil_vintage` `-12 dBFS`, `humbucker_paf` `-8 dBFS`, `humbucker_high_output` `-5 dBFS`, `active_emg` `-3.5 dBFS`).
  - 10 Hz DC guard + reported-latency & `±15 ms` envelope alignment.
  - 8 contiguous Parseval frequency bands (`20 Hz` to Nyquist), Fizz-to-Bite (`5.5-11 kHz` vs `2-5 kHz`), narrowband whistle prominence (`2.2-9 kHz`), ultrasonic alias/bypassed-cab guard (`<-32 dB`), tuning-locked 2nd-order Bessel Schroeder T15 chug tightness (`Flub Ratio`), anti-Goodhart Gate-Cliff detector, Farina de-cabbed THD/Even-Odd, IMD, `CR_eff`, `dBTP`, mono correlation, cepstral comb delta, and double-track-aware `profile-ref` (`rho_LR < 0.35`).
- **Two-Pass Automated Calibrator (`Dry-Core` -> `Wet-Rig`):** Stage 1A (gain/OD with gate off), Stage 1B (dual-boundary 5-step gate bisection), Stage 1C (Ridge Jacobian tone-stack), Stage 2 (coarse-fine VIR grid + dual-mic cepstral guard + budgeted post-EQ), and Stage 3 (wet FX re-enable, DRR, LFO `>= 2.5 s` integration, dBTP headroom trim) with `.forge-history/best.yaml` rollback.
- **Native MCP Server (`at5-forge-mcp`):** Exposes 6 progressive tools over JSON-RPC 2.0 stdio.

---

## Installation

```bash
# Core CLI + offline DSP & mock calibrator
pip install at5-preset-forge

# With live VST3 rendering via Pedalboard
pip install "at5-preset-forge[render]"
```

From source:

```bash
git clone https://github.com/Y4Nsm/at5-preset-forge.git
cd at5-preset-forge
python -m pip install -e ".[dev,render]"
```

---

## Quickstart (CS Free Workflow)

Three 100% **AmpliTube 5 CS Free** flagship workspaces are included in [presets/](presets/):
- [`presets/cs-free-brit-crunch/`](presets/cs-free-brit-crunch/)
- [`presets/cs-free-edge-clean/`](presets/cs-free-edge-clean/)
- [`presets/cs-free-tight-high-gain/`](presets/cs-free-tight-high-gain/)

Typical workflow:

```bash
# 1. Discover local AmpliTube 5 gear and build local inventory.json
#    (add --probe-auth to test authorization via /canary, and --fetch-di to download MIT guitar DI stems sourced from TONE3000)
at5-forge init --probe-auth --fetch-di

# 2. Explore gear progressively (context-safe CLI)
at5-forge inventory summary --json
at5-forge inventory search --category amp --query "brit|800" --limit 10 --json
at5-forge inventory inspect brit-8000 --json

# 3. Scaffold a new preset workspace
at5-forge new-preset my-tones/brit-lead --name "Brit Lead"

# 4. Validate YAML against your local inventory (suggests typos cleanly)
at5-forge validate my-tones/brit-lead/03-at5-blueprint.yaml --json

# 5. Evaluate and calibrate against AmpliTube 5.vst3 (or --mock offline)
at5-forge auto-test presets/cs-free-brit-crunch --calibrate --write-blueprint --json

# 6. Install atomically to Presets/ + Presets.db (close AmpliTube 5 app first if DB is locked)
at5-forge install presets/cs-free-brit-crunch/03-at5-blueprint.yaml
```

Optional reference matching against an isolated stem (`advisory_only: true`):

```bash
at5-forge profile-ref ref_stem.wav --out ref_profile.json
at5-forge auto-test presets/cs-free-brit-crunch --ref ref_stem.wav --calibrate
```

---

## MCP Integration (`at5-forge-mcp`)

Add `at5-forge-mcp` to your MCP client configuration (Claude Desktop / Claude Code / compatible stdio MCP host):

```json
{
  "mcpServers": {
    "at5-preset-forge": {
      "command": "at5-forge-mcp"
    }
  }
}
```

Exposed tools:
1. `at5_inventory_query` (`summary` / `search` / `inspect`)
2. `at5_new_preset`
3. `at5_validate`
4. `at5_compile_or_install`
5. `at5_profile_reference`
6. `at5_auto_test`

---

## Clean-Room & Legal Notice

`at5-preset-forge` is an independent open-source interoperability project licensed under the [MIT License](LICENSE). It is not affiliated with, endorsed by, or sponsored by IK Multimedia. All product names and trademarks belong to their respective owners.

This project operates strictly on user-facing `.at5p` XML, VST3 plugin state bytes via a standard VST3 host, read-only public metadata indices, and SQLite preset indexing (`Presets.db`). It **never** touches encrypted sound/IR archives or authorization/license files, and **never** distributes proprietary `.at5p`/`.at4p` presets, third-party audio stems, or static binary GUID tables.
