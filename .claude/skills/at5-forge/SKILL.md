---
name: at5-forge
description: Build, validate, audit, calibrate, and install deterministic AmpliTube 5 presets (Version="2" .at5p) from YAML blueprints using CLI commands or MCP tools.
---

# AmpliTube 5 Preset Forge Skill

Use this workflow whenever designing or tuning an AmpliTube 5 guitar preset:

## 0. User Interview & Session Audit Log (Before Designing)
Clarify any underspecified musical, rig, or workflow requirements directly with the user before selecting gear or locking DSP targets, and maintain `00-session-log.md` inside the preset workspace across the whole session (opening prompt, interview Q&A, tool trace, trade-offs, calibration evidence, and deviations).

## 1. Progressive Inventory Lookup (Never Guess Slugs or Param Names)
```bash
at5-forge inventory summary --json
at5-forge inventory search --category amp --query "<amp>" --licensed-only --limit 15 --json
at5-forge inventory inspect <amp-slug> --json
```
Or via MCP tool `at5_inventory_query`. Copy exact `slug` strings and parameter `key` names (preserving IK casing and typos).

## 2. Optional Stem Reference Profiling
If the user supplies an isolated guitar stem:
```bash
at5-forge profile-ref <stem.wav> --tuning-hz 82.41 --json
```
Remember `advisory_only: true`. Double-tracked stems (`rho_LR < 0.35`) automatically average independent L/R power spectra.

## 3. Author Blueprint & Targets Workspace
```bash
at5-forge new-preset ./workspaces/<preset-slug> --name "<Preset Name>"
```
Edit `02-spec-targets.yaml` (pickup class, tuning root, musical Parseval targets — do not relax hard safety gates) and `03-at5-blueprint.yaml` (set `rig.*`, mark wet FX slots with `is_wet_fx: true`, and bind calibration knobs under `knob_bindings`).

Validate before rendering:
```bash
at5-forge validate ./workspaces/<preset-slug>/03-at5-blueprint.yaml --json
```

## 4. Calibrate & Audit (Dry-Core -> Wet-Rig)
For fast offline smoke tests, pass `--mock`; for real DSP rendering against installed AmpliTube 5.vst3, omit `--mock` (or keep a daemon running via `at5-forge daemon start --json`):
```bash
at5-forge auto-test ./workspaces/<preset-slug> --calibrate --write-blueprint --json
```
Inspect `test-report.md`, `test-report.json`, `diagnostic-plots.png`, and `.forge-history/best.yaml`.

## 5. Compile or Install
```bash
at5-forge install ./workspaces/<preset-slug>/03-at5-blueprint.yaml --json
```
Warn the user if `Presets.db` is locked because standalone AmpliTube 5 is currently open (the `.at5p` file is still written atomically).
