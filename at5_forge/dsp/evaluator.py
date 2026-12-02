"""End-to-end preset DSP evaluator running renders via isolated DaemonClient."""

from __future__ import annotations

from typing import Any

import numpy as np

from at5_forge.compiler.compile_at5p import compile_blueprint_to_xml
from at5_forge.dsp.di_loader import align_rendered_audio
from at5_forge.dsp.metrics import (
    apply_hpf_10hz,
    compute_8_band_parseval,
    compute_chug_tightness,
    compute_dc_offset_dbfs,
    compute_fizz_and_whistle,
    compute_mono_correlation,
    compute_true_peak_dbtp,
)
from at5_forge.dsp.nonlinear import compute_cr_eff, compute_imd, compute_thd_and_even_odd
from at5_forge.dsp.probes import (
    extract_farina_ir_and_mag,
    generate_farina_sweep,
    generate_imd_probe,
    generate_sine_probe,
)
from at5_forge.dsp.profile_ref import ReferenceProfile, compute_masked_ref_lsd
from at5_forge.dsp.reports import DSPReport, evaluate_targets
from at5_forge.inventory.models import InventoryDocument
from at5_forge.ir.blueprint import PresetBlueprint
from at5_forge.ir.targets import TargetsSpec
from at5_forge.vst3.daemon import DaemonClient


def bypass_wet_slots(blueprint: PresetBlueprint) -> PresetBlueprint:
    """Return a copy of blueprint with all is_wet_fx slots bypassed."""
    data = blueprint.model_dump()
    rig = data["rig"]
    for cname in ("stomp_pre", "stomp_pre_2", "loop_fx", "rack_post", "rack_master"):
        for slot in rig.get(cname, []):
            if slot.get("is_wet_fx"):
                slot["bypass"] = True
    return PresetBlueprint.model_validate(data)


def extract_segment(audio: np.ndarray, sr: int, seg: tuple[float, float]) -> np.ndarray:
    """Slice [start_s, end_s] cleanly from 1D (N,) or 2D (ch, N) array."""
    n = audio.shape[-1]
    i0 = max(0, min(n, int(round(seg[0] * sr))))
    i1 = max(i0, min(n, int(round(seg[1] * sr))))
    return audio[..., i0:i1]


def _rms_env_db(x: np.ndarray, win: int, step: int) -> np.ndarray:
    n = x.shape[-1]
    return np.array(
        [
            20.0 * np.log10(max(float(np.sqrt(np.mean(x[..., i : i + win] ** 2))), 1e-12))
            for i in range(0, n - win, step)
        ]
    )


def compute_lead_gate_cut_db(
    lead_seg: np.ndarray,
    sr: int,
    *,
    ref_di: np.ndarray | None = None,
) -> float:
    """Measure maximum 20 ms RMS drop across active sustain (post-45 ms attack, bounded by dry DI)."""
    x = apply_hpf_10hz(lead_seg, sr)
    n = x.shape[-1]
    win = max(1, int(0.010 * sr))
    step = max(1, int(0.004 * sr))
    if n <= win + 4:
        return 0.0
    env = _rms_env_db(x, win, step)
    pk_idx = int(np.argmax(env))
    pk_db = float(env[pk_idx])
    active_rel = np.where(env[pk_idx:] >= pk_db - 30.0)[0]
    if len(active_rel) < 2:
        return 0.0
    end_idx = pk_idx + int(active_rel[-1]) + 1
    start_idx = min(end_idx, pk_idx + int(round(0.045 * sr / step)))
    if ref_di is not None and ref_di.shape[-1] > win + 4:
        di_env = _rms_env_db(apply_hpf_10hz(ref_di, sr), win, step)
        di_active = np.where(di_env >= float(np.max(di_env)) - 35.0)[0]
        if len(di_active) > 0:
            di_cap = max(start_idx, int(di_active[-1]) - int(round(0.030 * sr / step)))
            end_idx = min(end_idx, di_cap)
    jump = max(1, int(round(0.020 * sr / step)))
    max_drop = 0.0
    for k in range(start_idx, max(start_idx, end_idx - jump)):
        drop = float(env[k] - env[k + jump])
        if drop > max_drop:
            max_drop = drop
    return round(max_drop, 2)


def compute_drr_db(
    dry_audio: np.ndarray,
    wet_audio: np.ndarray,
    sr: int,
    segments: dict[str, tuple[float, float]],
) -> float:
    """Estimate Direct-to-Reverberant Ratio (dB) comparing direct [0, 60 ms] vs late [80, 350 ms] tail."""
    seg = segments.get("chug_isolated")
    if seg is None:
        return 12.0
    w_seg = extract_segment(apply_hpf_10hz(wet_audio, sr), sr, seg)
    d_seg = extract_segment(apply_hpf_10hz(dry_audio, sr), sr, seg)
    n = min(w_seg.shape[-1], d_seg.shape[-1])
    if n < int(0.40 * sr):
        return 12.0
    w_seg = w_seg[..., :n]
    d_seg = d_seg[..., :n]
    w_pow = np.mean(w_seg ** 2, axis=0) if w_seg.ndim == 2 else (w_seg ** 2)
    d_pow = np.mean(d_seg ** 2, axis=0) if d_seg.ndim == 2 else (d_seg ** 2)

    win = max(1, int(0.010 * sr))
    env = np.sqrt(np.convolve(d_pow, np.ones(win) / win, mode="same"))
    pk_env = float(np.max(env))
    if pk_env <= 1e-6:
        return 12.0

    thresh = 0.25 * pk_env
    min_sep = int(0.45 * sr)
    hits: list[int] = []
    i = 0
    while i < len(env):
        if env[i] >= thresh:
            local = env[i : min(len(env), i + int(0.12 * sr))]
            pk = i + int(np.argmax(local))
            hits.append(pk)
            i = pk + min_sep
        else:
            i += 1
    if not hits:
        hits = [int(np.argmax(env))]

    e_direct = 0.0
    e_excess_late = 0.0
    for h in hits:
        d0, d1 = max(0, h - int(0.005 * sr)), min(n, h + int(0.060 * sr))
        t0, t1 = min(n, h + int(0.080 * sr)), min(n, h + int(0.350 * sr))
        e_dir_w = float(np.sum(w_pow[d0:d1]))
        e_dir_d = max(float(np.sum(d_pow[d0:d1])), 1e-24)
        scale = e_dir_w / e_dir_d
        e_late_w = float(np.sum(w_pow[t0:t1]))
        e_late_d = float(np.sum(d_pow[t0:t1])) * scale
        e_direct += e_dir_w
        e_excess_late += max(0.0, e_late_w - e_late_d)
    if e_excess_late <= 1e-12:
        return 40.0
    drr = 10.0 * np.log10(max(e_direct, 1e-24) / e_excess_late)
    return round(float(max(0.0, min(40.0, drr))), 2)


def _active_half_window(arr: np.ndarray, sr: int) -> np.ndarray:
    n = arr.shape[-1]
    if n < 16:
        return arr
    env = np.sqrt(np.mean(arr ** 2, axis=0)) if arr.ndim == 2 else np.abs(arr)
    pk = int(np.argmax(env))
    return arr[..., pk : min(n, pk + int(0.45 * sr))]


def evaluate_preset_via_daemon(
    blueprint: PresetBlueprint,
    targets: TargetsSpec,
    inventory: InventoryDocument,
    client: DaemonClient,
    *,
    di_audio: np.ndarray,
    di_sr: int,
    di_segments: dict[str, tuple[float, float]],
    include_tech_probes: bool = True,
    dry_bypass_wet: bool = False,
    allow_unlicensed: bool = False,
    ref_profile: ReferenceProfile | None = None,
    guide_by_ref: bool = False,
) -> tuple[DSPReport, np.ndarray]:
    """Compile blueprint, render DI suite (+ optional tech probes), align, and evaluate TargetsSpec."""
    bp_eff = bypass_wet_slots(blueprint) if dry_bypass_wet else blueprint
    xml_text = compile_blueprint_to_xml(bp_eff, inventory, allow_unlicensed=allow_unlicensed)
    rendered, meta = client.render_array(
        xml_text,
        di_audio,
        di_sr,
        preset_name=bp_eff.meta.name,
    )
    reported_lat = int(meta.get("reported_latency_samples", 7))
    aligned, _ = align_rendered_audio(
        di_audio,
        rendered,
        di_sr,
        reported_latency_samples=reported_lat,
    )

    pc_seg = extract_segment(aligned, di_sr, di_segments["power_chord_sustain"]) if "power_chord_sustain" in di_segments else aligned
    di_pc_seg = extract_segment(di_audio, di_sr, di_segments["power_chord_sustain"]) if "power_chord_sustain" in di_segments else di_audio
    bands_db = compute_8_band_parseval(pc_seg, di_sr, tuning_root_hz=targets.tuning_root_hz)
    fizz_info = compute_fizz_and_whistle(pc_seg, di_sr, ref_di=di_pc_seg)

    metrics: dict[str, Any] = {
        "dc_offset_dbfs": compute_dc_offset_dbfs(pc_seg),
        "bands_db": bands_db,
        **fizz_info,
        "true_peak_dbtp": compute_true_peak_dbtp(aligned, di_sr),
        "mono_correlation": compute_mono_correlation(aligned),
    }
    if "open_complex_chord" in di_segments:
        open_seg = extract_segment(aligned, di_sr, di_segments["open_complex_chord"])
        metrics["clean_chord_bands_db"] = compute_8_band_parseval(
            open_seg, di_sr, tuning_root_hz=targets.tuning_root_hz
        )
    if ref_profile is not None and guide_by_ref:
        ref_slice = (
            extract_segment(aligned, di_sr, di_segments["open_complex_chord"])
            if (targets.preset_class == "clean" and "open_complex_chord" in di_segments)
            else pc_seg
        )
        metrics["ref_masked_lsd_db"] = compute_masked_ref_lsd(ref_slice, di_sr, ref_profile)

    if "silence_pre" in di_segments:
        sil_seg = extract_segment(aligned, di_sr, di_segments["silence_pre"])
        sil_tail = sil_seg[..., sil_seg.shape[-1] // 2 :]
        metrics["silence_floor_dbfs"] = round(
            float(20.0 * np.log10(max(float(np.sqrt(np.mean(sil_tail ** 2))), 1e-12))),
            2,
        )

    if "chug_isolated" in di_segments:
        chug_seg = extract_segment(aligned, di_sr, di_segments["chug_isolated"])
        metrics.update(
            compute_chug_tightness(
                chug_seg,
                di_sr,
                tuning_root_hz=targets.tuning_root_hz,
                noise_floor_dbfs=min(-55.0, float(metrics.get("silence_floor_dbfs", -80.0))),
                gate_cliff_max_drop_db_15ms=targets.dry_core.gate_cliff_max_drop_db_15ms,
                schroeder_r2_min=targets.dry_core.schroeder_r2_min,
            )
        )

    if "lead_sustain_decay" in di_segments:
        lead_seg = extract_segment(aligned, di_sr, di_segments["lead_sustain_decay"])
        di_lead = extract_segment(di_audio, di_sr, di_segments["lead_sustain_decay"])
        metrics["lead_max_20ms_drop_db"] = compute_lead_gate_cut_db(lead_seg, di_sr, ref_di=di_lead)

    if "dynamic_touch" in di_segments:
        dyn_wet = extract_segment(aligned, di_sr, di_segments["dynamic_touch"])
        dyn_dry = extract_segment(di_audio, di_sr, di_segments["dynamic_touch"])
        mid_d = dyn_dry.shape[-1] // 2
        mid_w = dyn_wet.shape[-1] // 2
        metrics["cr_eff"] = compute_cr_eff(
            _active_half_window(dyn_dry[..., :mid_d], di_sr),
            _active_half_window(dyn_dry[..., mid_d:], di_sr),
            _active_half_window(dyn_wet[..., :mid_w], di_sr),
            _active_half_window(dyn_wet[..., mid_w:], di_sr),
        )

    if include_tech_probes:
        probe_bp = bypass_wet_slots(blueprint)
        if probe_bp.rig.cab.room is not None:
            probe_bp.rig.cab.room.mute = True
        probe_xml = compile_blueprint_to_xml(probe_bp, inventory, allow_unlicensed=allow_unlicensed)
        probe_name = f"{bp_eff.meta.name}__dry_probes"
        sweep, inv_filt = generate_farina_sweep(duration_s=1.5, sr=di_sr, peak_dbfs=-42.0)
        sweep_out, _ = client.render_array(probe_xml, sweep, di_sr, preset_name=probe_name)
        sweep_mono = np.mean(sweep_out, axis=0) if sweep_out.ndim == 2 else sweep_out
        _, farina_f, farina_mag = extract_farina_ir_and_mag(sweep_mono, inv_filt, di_sr)

        sine = generate_sine_probe(440.0, 0.6, di_sr, peak_dbfs=-12.0)
        sine_out, _ = client.render_array(probe_xml, sine, di_sr, preset_name=probe_name)
        sine_mono = np.mean(sine_out, axis=0) if sine_out.ndim == 2 else sine_out
        thd_info = compute_thd_and_even_odd(sine_mono, di_sr, farina_freqs=farina_f, farina_mag=farina_mag)

        imd_in = generate_imd_probe(440.0, 550.0, 0.6, di_sr, peak_dbfs=-12.0)
        imd_out, _ = client.render_array(probe_xml, imd_in, di_sr, preset_name=probe_name)
        imd_mono = np.mean(imd_out, axis=0) if imd_out.ndim == 2 else imd_out
        metrics.update(thd_info)
        metrics["imd_pct"] = compute_imd(imd_mono, di_sr)

    report = evaluate_targets(bp_eff.meta.name, metrics, targets)
    return report, aligned
