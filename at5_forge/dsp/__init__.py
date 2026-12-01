"""Guitar DSP analysis engine, procedural probes, DI loader, and reports."""

from __future__ import annotations

from at5_forge.dsp.di_fetch import DEFAULT_DI_RELEASE_URL, DIFetchError, compute_sha256_file, fetch_di_suite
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
from at5_forge.dsp.evaluator import (
    bypass_wet_slots,
    compute_drr_db,
    compute_lead_gate_cut_db,
    evaluate_preset_via_daemon,
    extract_segment,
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
from at5_forge.dsp.profile_ref import (
    ReferenceProfile,
    compare_to_reference,
    compute_half_octave_envelope,
    profile_reference_audio,
    profile_reference_file,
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
    "DEFAULT_DI_RELEASE_URL",
    "DIFetchError",
    "DIManifest",
    "DISegment",
    "DIValidationError",
    "DSPReport",
    "GateCheckResult",
    "LoadedDI",
    "ReferenceProfile",
    "align_rendered_audio",
    "anchor_di_by_pickup",
    "apply_hpf_10hz",
    "bypass_wet_slots",
    "compare_to_reference",
    "compute_8_band_parseval",
    "compute_cepstrum_comb_delta",
    "compute_chug_tightness",
    "compute_cr_eff",
    "compute_dc_offset_dbfs",
    "compute_drr_db",
    "compute_fizz_and_whistle",
    "compute_half_octave_envelope",
    "compute_imd",
    "compute_lead_gate_cut_db",
    "compute_mono_correlation",
    "compute_schroeder_t15_ms",
    "compute_sha256_file",
    "compute_thd_and_even_odd",
    "compute_true_peak_dbtp",
    "compute_wiener_flatness",
    "evaluate_preset_via_daemon",
    "evaluate_targets",
    "extract_farina_ir_and_mag",
    "extract_segment",
    "fetch_di_suite",
    "generate_farina_sweep",
    "generate_imd_probe",
    "generate_silence_canary",
    "generate_sine_probe",
    "generate_synthetic_di_suite",
    "load_di_manifest",
    "profile_reference_audio",
    "profile_reference_file",
    "validate_user_di",
    "write_diagnostic_plots",
    "write_json_report",
    "write_markdown_report",
]
