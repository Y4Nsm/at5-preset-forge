"""Guitar DSP analysis engine, procedural probes, DI loader, and reports."""

from __future__ import annotations

from at5_forge.dsp.di_loader import (
    DIManifest,
    DISegment,
    DIValidationError,
    LoadedDI,
    align_rendered_audio,
    anchor_di_by_pickup,
    load_di_manifest,
    validate_user_di,
)
from at5_forge.dsp.metrics import (
    apply_hpf_10hz,
    compute_8_band_parseval,
    compute_cepstrum_comb_delta,
    compute_chug_tightness,
    compute_dc_offset_dbfs,
    compute_fizz_and_whistle,
    compute_mono_correlation,
    compute_true_peak_dbtp,
)
from at5_forge.dsp.nonlinear import (
    compute_cr_eff,
    compute_imd,
    compute_schroeder_t15_ms,
    compute_thd_and_even_odd,
    compute_wiener_flatness,
)
from at5_forge.dsp.probes import (
    extract_farina_ir_and_mag,
    generate_farina_sweep,
    generate_imd_probe,
    generate_silence_canary,
    generate_sine_probe,
    generate_synthetic_di_suite,
)
from at5_forge.dsp.reports import (
    DSPReport,
    GateCheckResult,
    evaluate_targets,
    write_diagnostic_plots,
    write_json_report,
    write_markdown_report,
)

__all__ = [
    "DIManifest",
    "DISegment",
    "DIValidationError",
    "DSPReport",
    "GateCheckResult",
    "LoadedDI",
    "align_rendered_audio",
    "anchor_di_by_pickup",
    "apply_hpf_10hz",
    "compute_8_band_parseval",
    "compute_cepstrum_comb_delta",
    "compute_chug_tightness",
    "compute_cr_eff",
    "compute_dc_offset_dbfs",
    "compute_fizz_and_whistle",
    "compute_imd",
    "compute_mono_correlation",
    "compute_schroeder_t15_ms",
    "compute_thd_and_even_odd",
    "compute_true_peak_dbtp",
    "compute_wiener_flatness",
    "evaluate_targets",
    "extract_farina_ir_and_mag",
    "generate_farina_sweep",
    "generate_imd_probe",
    "generate_silence_canary",
    "generate_sine_probe",
    "generate_synthetic_di_suite",
    "load_di_manifest",
    "validate_user_di",
    "write_diagnostic_plots",
    "write_json_report",
    "write_markdown_report",
]
