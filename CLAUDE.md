# CLAUDE.md

Operational guidelines for Claude Code working in `at5-preset-forge`:

Follow all contracts defined in [AGENTS.md](AGENTS.md). Key workflow reminders:

- **User Interview & Session Log First:** Before authoring any preset YAML or targets, interview the user concisely to clarify underspecified musical or workflow intent, and record every step (Q&A, tool trace, design trade-offs, DSP evidence, caveats) chronologically in `00-session-log.md`.
- **Progressive Discovery:** Run `at5-forge inventory summary --json` -> `inventory search` -> `inventory inspect <slug> --json` (or use `at5_inventory_query` via `at5-forge-mcp`) before authoring any blueprint YAML.
- **Explicit Knob Bindings:** Populate `knob_bindings` in `03-at5-blueprint.yaml` with exact inspected parameter keys so Stage 1A/1B/1C/2 can calibrate safely.
- **Validation Before Rendering:** Always run `at5-forge validate <blueprint.yaml> --json` before calling `auto-test` or `compile`.
- **Two-Pass Calibration & Rollback:** Run `at5-forge auto-test <workspace> --calibrate --write-blueprint` (optionally with `--ref <stem.wav> --guide-by-ref` or MCP `async_job=true` + `at5_job_status`) so `.forge-history/best.yaml` guards every stage against regression; never ship an uncalibrated Dry-Core edit (`calibrate=False`).
- **Safe Install & Preview:** Use `at5-forge install <blueprint.yaml> --verify-boot` (or `at5_compile_or_install` + `at5_verify_install`) and render a WAV via `at5_render_preview` for human A/B listening. Restart `at5-forge-mcp` if `at5_forge/` code was edited during the session.
- **Empirical Phase 0 Invariants:**
  - `Mic0Angle` is strictly binary `{0, 1}`; VIR spatial steps use `>= 0.06`.
  - Use `Studio.DI_Level = -201.0` with `di_mute: true` for silent DI bleed.
  - Run `pytest -m "not vst3"` in CI/offline edits; run `pytest -m vst3` explicitly when verifying real VST3 changes.
