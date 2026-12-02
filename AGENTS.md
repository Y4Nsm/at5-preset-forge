# AGENTS.md — Operational Contract for AI Coding & Tone Agents

## Hard Rules
0. **User Interview & Session Audit Trail (Mandatory Before Tone Design):**
   - Before researching gear, locking `02-spec-targets.yaml`, or authoring `03-at5-blueprint.yaml`, run a concise user interview to clarify any underspecified musical, rig, or workflow intent instead of silently assuming it.
   - Explicitly distinguish **Dry DI Input Stems** (input signal exciting the amp, e.g., user guitar DI or TONE3000 DI suite) from **Wet Reference Song Stems** (isolated reference tone profiled via `at5_profile_reference` / `--ref`), and invite the user to supply either or both when chasing a specific song tone.
   - Maintain `00-session-log.md` in the preset workspace throughout the session (opening request, interview Q&A, progressive discovery/tool trace, rig design trade-offs, calibration evidence, and final artifacts/deviations) so an external reviewer can audit the complete workflow.
1. **Zero Hallucination:** Never guess AmpliTube 5 model GUIDs or XML parameter names (watch historical typos like `PealReduction` or model suffixes like `_JCM800AT4`). Always query progressively:
   - `at5-forge inventory summary --json` (or `at5_inventory_query` `mode="summary"`)
   - `at5-forge inventory search --category <cat> --query "<regex>" --json`
   - `at5-forge inventory inspect <slug> --json`
2. **Anti-Goodhart Engineering:**
   - Never lower/weaken hard DSP limits in `02-spec-targets.yaml` (`ultrasonic_air <= -32 dB`, `schroeder_r2 >= 0.85`, `gate_cliff_max_drop_db_15ms <= 25`, `true_peak_max_dbtp <= -1.0`, `mono_correlation_min >= -0.15`) to pass failing renders.
   - Never mask mud or ringing by choking the Noise Gate (checked by `gate_cliff` + `lead_max_20ms_drop_db <= 12.0 dB`).
   - Treat `profile-ref` output strictly as `advisory_only: true`.
3. **Clean-Room & IP Boundaries:**
   - Never inspect, decrypt, or modify IK encrypted assets or license/authorization files.
   - Never embed personal filesystem paths, real IK model GUIDs (other than `EMPTY_SLOT_GUID = 773b8ea7-b54a-4a3c-99df-ffbbf6d29271`), `.at5p`, `.wav`, `.flac`, `Presets.db`, or `inventory.json` in committed code or tests.
4. **VST3 Subprocess Isolation:**
   - Never load `AmpliTube 5.vst3` directly inside the main CLI/pytest/MCP process. Always use `DaemonServer` / `DaemonClient` (`WorkerJob` + `os._exit(0)` + Win32 settle pump).
5. **Two-Pass Calibration Protocol (`Dry-Core` -> `Wet-Rig`):**
   - Stage 1A (gain/OD with gate off, single dry mic) -> Stage 1B (dual-boundary gate bisection) -> Stage 1C (coupled tone-stack Ridge Jacobian) -> Stage 2 (coarse-fine VIR `>= 0.06` step, `angle in {0, 1}`, cepstral anti-comb check, budgeted post-EQ) -> Stage 3 (re-enable `is_wet_fx`, DRR, LFO `>= 2.5 s`, mono correlation, dBTP trim, optional bounded Wet-FX opt).
   - Never deliver `calibrate=False` as the final run after modifying any Dry-Core component (`amp`, `cab`, `mic`, `speakers`, or `stomp_pre` with `is_wet_fx=false`), and explicitly check `loss_final` against prior runs so regressions are never hidden behind warning counts.
   - Render a stereo preview WAV (`at5_render_preview`) for human A/B listening and run post-install verification (`--verify-boot` / `at5_verify_install`) on installed presets. Restart `at5-forge-mcp` whenever `at5_forge/` source files change mid-session.
6. **Code Quality:** Keep every module under `at5_forge/` `<= 350 LOC`, `ruff check at5_forge tests` clean, and `mypy at5_forge` clean.
