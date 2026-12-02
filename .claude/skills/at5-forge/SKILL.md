---
name: at5-forge
description: Build, validate, audit, calibrate, and install deterministic AmpliTube 5 presets (Version="2" .at5p) from YAML blueprints using CLI commands or MCP tools.
---

# AmpliTube 5 Preset Forge Skill

Use this workflow whenever designing or tuning an AmpliTube 5 guitar preset:

## 0. User Interview & Session Audit Log (Before Designing)
Clarify any underspecified musical, rig, or workflow requirements directly with the user before selecting gear or locking DSP targets (explicitly distinguishing **Dry DI Input** from a **Wet Reference Song Stem**), and maintain `00-session-log.md` inside the preset workspace across the whole session (opening prompt, interview Q&A, tool trace, trade-offs, calibration evidence, and deviations).

## 1. Progressive Inventory Lookup & Canary Auth (Never Guess Slugs or Param Names)
```bash
at5-forge inventory summary --json
at5-forge inventory search --category amp --query "<amp>" --licensed-only --limit 15 --json
at5-forge inventory inspect <amp-slug> --json
```
Or via MCP tools `at5_inventory_query` and `at5_probe_auth` (for targeted live VST3 canary + parameter reflection). Copy exact `slug` strings and parameter `key` names (preserving IK casing and typos).

## 2. Optional Stem Reference Profiling
If the user supplies an isolated guitar stem:
```bash
at5-forge profile-ref <stem.wav> --tuning-hz 82.41 --json
```
Remember `advisory_only: true`. Double-tracked stems (`rho_LR < 0.35`) and stereo chorus stems compute L/R-averaged power spectra plus Wet-FX features (`band_coherence`, `lfo`, `reverb_tail`). Pass `--ref <stem.wav>` (and optionally `--guide-by-ref` for bleed-masked 150 Hz–6 kHz LSD guidance) to `auto-test`.

## 3. Author Blueprint & Targets Workspace
```bash
at5-forge new-preset ./workspaces/<preset-slug> --name "<Preset Name>" --preset-class clean --pickup-class humbucker_paf
```
Edit `02-spec-targets.yaml` (pickup class, tuning root, musical Parseval targets — Anti-Goodhart hard limits are enforced in schema) and `03-at5-blueprint.yaml` (set `rig.*`, explicit `cab.speakers`, mark wet FX slots with `is_wet_fx: true`, and bind calibration knobs including optional `amp_geq_params`, `wet_mod_slot_index`, and `wet_reverb_slot_index` under `knob_bindings`).

Validate before rendering:
```bash
at5-forge validate ./workspaces/<preset-slug>/03-at5-blueprint.yaml --json
```

## 4. Calibrate & Audit (Dry-Core -> Wet-Rig)
For fast offline smoke tests, pass `--mock`; for real DSP rendering against installed AmpliTube 5.vst3, omit `--mock` (or keep a daemon running via `at5-forge daemon start --json` / `at5_daemon_control`). In MCP, pass `async_job: true` to `at5_auto_test` and poll `at5_job_status` to avoid 3-minute client timeouts:
```bash
at5-forge auto-test ./workspaces/<preset-slug> --calibrate --write-blueprint --json
```
Never deliver `calibrate=False` after changing Dry-Core gear, verify `loss_final` did not regress, inspect `test-report.md`, `test-report.json`, `diagnostic-plots.png`, and render a stereo WAV via `at5_render_preview` for human A/B listening.

## 5. Compile, Install & Verify
```bash
at5-forge install ./workspaces/<preset-slug>/03-at5-blueprint.yaml --verify-boot --json
```
Or via MCP `at5_compile_or_install(install=true, verify_boot=true)` + `at5_verify_install`. Warn the user if `Presets.db` is locked because standalone AmpliTube 5 is currently open (the `.at5p` file is still written atomically). Restart `at5-forge-mcp` if `at5_forge/` source files were modified mid-session.
