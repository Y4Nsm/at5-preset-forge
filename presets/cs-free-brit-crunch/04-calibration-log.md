# Calibration Log — CS Free Brit Crunch

- Seed flagship workspace using 100% CS Free slugs. Run `at5-forge auto-test presets/cs-free-brit-crunch --calibrate` to generate live DSP diagnostics and `.forge-history/best.yaml`.

### Run 2026-12-01T00:34:00Z — FAIL
- **Calibrated:** `True` | **Hard Failures:** `0` | **Warnings:** `4`
- **Loss:** `2468.3724` -> `980.6049`
- **Best Snapshot:** `best.yaml`
- **Live VST3 Measured Metrics (`AmpliTube 5.vst3`, procedural 48 kHz DI):** `fizz_to_bite_db = -23.736 dB`, `flub_ratio = 1.035`, `schroeder_r2 = 0.9841`, `true_peak_dbtp = -7.307 dBTP`, `mono_correlation = 0.9961` (`hard_failures = 0`; soft band warnings reflect procedural synthetic DI envelope vs. real recorded guitar DI).
