"""Target gate evaluator and JSON / Markdown / headless PNG diagnostic reporters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from pydantic import BaseModel, ConfigDict, Field

from at5_forge.dsp.metrics import _power_spectrum_avg
from at5_forge.ir.targets import TargetsSpec


class GateCheckResult(BaseModel):
    """Single DSP pass/fail/warning assertion evaluated against TargetsSpec."""

    model_config = ConfigDict(extra="forbid")

    name: str
    passed: bool
    hard: bool = True
    measured: float | bool
    limit: str
    detail: str = ""


class DSPReport(BaseModel):
    """Structured DSP evaluation report written to test-report.json / .md."""

    model_config = ConfigDict(extra="forbid")

    preset_name: str
    preset_class: str
    pickup_class: str
    passed: bool
    hard_failures: int
    warnings: int
    metrics: dict[str, Any] = Field(default_factory=dict)
    checks: list[GateCheckResult] = Field(default_factory=list)


def evaluate_targets(
    preset_name: str,
    metrics: dict[str, Any],
    targets: TargetsSpec,
) -> DSPReport:
    """Evaluate computed DSP metrics against TargetsSpec (hard gates + soft warnings)."""
    checks: list[GateCheckResult] = []

    bands: dict[str, float] = metrics.get("bands_db", {})
    for band_name in (
        "sub_rumble",
        "thump_fundamental",
        "low_mid_mud",
        "body_honk",
        "mid_bark",
        "presence_bite",
        "fizz_zone",
        "ultrasonic_air",
    ):
        if band_name in bands:
            val = float(bands[band_name])
            br = getattr(targets.spectral, band_name)
            is_hard = band_name == "ultrasonic_air"
            band_ok = (val <= br.max_db) if band_name == "ultrasonic_air" else (br.min_db <= val <= br.max_db)
            limit_str = f"<= {br.max_db} dB" if band_name == "ultrasonic_air" else f"[{br.min_db}, {br.max_db}] dB"
            checks.append(
                GateCheckResult(
                    name=f"band.{band_name}",
                    passed=band_ok,
                    hard=is_hard,
                    measured=val,
                    limit=limit_str,
                )
            )

    def _add(name: str, passed_v: bool, hard: bool, measured: float | bool, limit: str, detail: str = "") -> None:
        checks.append(GateCheckResult(name=name, passed=passed_v, hard=hard, measured=measured, limit=limit, detail=detail))

    if "dc_offset_dbfs" in metrics:
        dc = float(metrics["dc_offset_dbfs"])
        _add("dc_offset_dbfs", dc < -45.0, True, dc, "< -45.0 dBFS")

    if "fizz_to_bite_db" in metrics:
        ftb = float(metrics["fizz_to_bite_db"])
        _add("fizz_to_bite_db", ftb <= targets.dry_core.fizz_to_bite_max_db, True, ftb, f"<= {targets.dry_core.fizz_to_bite_max_db} dB")

    if "whistle_prominence_db" in metrics:
        wp = float(metrics["whistle_prominence_db"])
        wfreq = metrics.get("whistle_freq_hz")
        _add("whistle_prominence_db", wp <= targets.dry_core.whistle_prominence_max_db, False, wp, f"<= {targets.dry_core.whistle_prominence_max_db} dB", f"@ {wfreq} Hz" if wfreq is not None else "")

    if "silence_floor_dbfs" in metrics:
        sil = float(metrics["silence_floor_dbfs"])
        _add("silence_floor_dbfs", sil <= targets.dry_core.silence_floor_max_dbfs, False, sil, f"<= {targets.dry_core.silence_floor_max_dbfs} dBFS")

    if "lead_max_20ms_drop_db" in metrics:
        lead_drop = float(metrics["lead_max_20ms_drop_db"])
        _add("lead_max_20ms_drop_db", lead_drop <= 12.0, True, lead_drop, "<= 12.0 dB")

    if "flub_ratio" in metrics:
        fr = float(metrics["flub_ratio"])
        _add("flub_ratio", fr <= targets.dry_core.flub_ratio_max, True, fr, f"<= {targets.dry_core.flub_ratio_max}")

    if "gate_cliff_detected" in metrics:
        gc = bool(metrics["gate_cliff_detected"])
        _add("gate_cliff", not gc, True, gc, "False")

    if "schroeder_r2" in metrics:
        r2 = float(metrics["schroeder_r2"])
        _add("schroeder_r2", r2 >= targets.dry_core.schroeder_r2_min, True, r2, f">= {targets.dry_core.schroeder_r2_min}")

    if "cr_eff" in metrics:
        cr = float(metrics["cr_eff"])
        _add("cr_eff", targets.dry_core.cr_eff_min <= cr <= targets.dry_core.cr_eff_max, False, cr, f"[{targets.dry_core.cr_eff_min}, {targets.dry_core.cr_eff_max}]")

    if "true_peak_dbtp" in metrics:
        tp = float(metrics["true_peak_dbtp"])
        _add("true_peak_dbtp", tp <= targets.wet_rig.true_peak_max_dbtp, True, tp, f"<= {targets.wet_rig.true_peak_max_dbtp} dBTP")

    if "mono_correlation" in metrics:
        mc = float(metrics["mono_correlation"])
        _add("mono_correlation", mc >= targets.wet_rig.mono_correlation_min, True, mc, f">= {targets.wet_rig.mono_correlation_min}")

    wet_bands = metrics.get("wet_long_window_bands_db")
    if isinstance(wet_bands, dict) and wet_bands:
        worst_dev = 0.0
        for bname, bval in wet_bands.items():
            if bname == "ultrasonic_air":
                continue
            br = getattr(targets.spectral, bname, None)
            if br is not None:
                worst_dev = max(worst_dev, br.min_db - float(bval), float(bval) - br.max_db)
        checks.append(GateCheckResult(name="wet_long_window_bands", passed=worst_dev <= 2.0, hard=False, measured=round(worst_dev, 2), limit="<= 2.0 dB outside"))

    hard_failures = sum(1 for c in checks if not c.passed and c.hard)
    warnings = sum(1 for c in checks if not c.passed and not c.hard)
    passed = hard_failures == 0 and warnings <= targets.max_warnings
    return DSPReport(
        preset_name=preset_name,
        preset_class=targets.preset_class,
        pickup_class=targets.pickup_class,
        passed=passed,
        hard_failures=hard_failures,
        warnings=warnings,
        metrics=metrics,
        checks=checks,
    )


def write_json_report(report: DSPReport, path: Path) -> Path:
    """Write DSPReport as formatted JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")
    return path


def write_markdown_report(report: DSPReport, path: Path) -> Path:
    """Write human-readable Markdown summary of DSPReport."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        f"# DSP Diagnostic Report — {report.preset_name}",
        "",
        f"- **Status:** {'PASS' if report.passed else 'FAIL'}",
        f"- **Class / Pickup:** `{report.preset_class}` / `{report.pickup_class}`",
        f"- **Hard Failures:** `{report.hard_failures}` | **Warnings:** `{report.warnings}`",
        "",
        "| Check | Hard | Measured | Limit | Status |",
        "| :--- | :---: | :---: | :--- | :---: |",
    ]
    for chk in report.checks:
        meas = f"`{chk.measured}` ({chk.detail})" if chk.detail else f"`{chk.measured}`"
        lines.append(
            f"| `{chk.name}` | {'yes' if chk.hard else 'no'} | {meas} | `{chk.limit}` | {'PASS' if chk.passed else 'FAIL'} |"
        )

    m = report.metrics
    telem: list[str] = []
    for key, label in (
        ("thd_pct", "THD (%)"),
        ("even_odd_db", "Even/Odd (dB)"),
        ("imd_pct", "IMD (%)"),
        ("drr_db", "DRR (dB)"),
        ("mono_correlation", "Mono Correlation"),
        ("true_peak_dbtp", "True Peak (dBTP)"),
    ):
        if key in m:
            telem.append(f"- **{label}:** `{m[key]}`")
    if telem:
        lines.extend(["", "## Nonlinear & Stereo Telemetry", "", *telem])

    extra_views: list[str] = []
    for key, label in (
        ("clean_chord_bands_db", "Clean Complex Chord Bands (dB)"),
        ("wet_long_window_bands_db", "Wet Long-Window >=2.5s Bands (dB)"),
    ):
        if isinstance(m.get(key), dict):
            summary = ", ".join(f"{bk}={bv}" for bk, bv in m[key].items())
            extra_views.append(f"- **{label}:** `{summary}`")
    if extra_views:
        lines.extend(["", "## Additional Spectral Views", "", *extra_views])

    ref_cmp = m.get("reference_comparison")
    if isinstance(ref_cmp, dict):
        lines.extend(
            [
                "",
                "## Reference Stem Comparison (Advisory Only)",
                "",
                f"- **1/2-Oct LSD (dB):** `{ref_cmp.get('lsd_half_oct_db')}`",
                f"- **Double-Tracked Ref:** `{ref_cmp.get('double_tracked_detected')}` (`rho_LR={ref_cmp.get('rho_lr_ref')}`)",
            ]
        )
        deltas = ref_cmp.get("band_deltas_db")
        if isinstance(deltas, dict) and deltas:
            d_str = ", ".join(f"{bk}={bv:+.2f}" for bk, bv in deltas.items())
            lines.append(f"- **Band Deltas (Preset - Ref, dB):** `{d_str}`")
        for alert in ref_cmp.get("alerts") or []:
            lines.append(f"- **Alert:** {alert}")

    wf = m.get("wet_features")
    if isinstance(wf, dict) and wf:
        bc = wf.get("band_coherence", {})
        lfo = wf.get("lfo", {})
        rev = wf.get("reverb_tail", {})
        lines.extend(
            [
                "",
                "## Wet-FX Features",
                "",
                f"- **Band Coherence:** `{', '.join(f'{k}={v}' for k, v in bc.items())}`",
                f"- **LFO Modulation:** `detected={lfo.get('lfo_detected')}, rate_hz={lfo.get('lfo_rate_hz')}, depth_db={lfo.get('lfo_depth_db')}`",
                f"- **Reverb Tail:** `rt60_s={rev.get('rt60_s')}, tail_color_tilt_db={rev.get('tail_color_tilt_db')}`",
            ]
        )

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def write_diagnostic_plots(
    report: DSPReport,
    audio_samples: np.ndarray,
    sr: int,
    path: Path,
) -> Path:
    """Render headless 2x2 diagnostic plot PNG via FigureCanvasAgg (zero GUI calls)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fig = Figure(figsize=(10, 7), dpi=120)
    FigureCanvasAgg(fig)

    x = np.asarray(audio_samples, dtype=np.float64)
    mono = np.mean(x, axis=0) if x.ndim == 2 else x

    ax1 = fig.add_subplot(2, 2, 1)
    bands = report.metrics.get("bands_db", {})
    if bands:
        names = [k.replace("_", "\n") for k in bands]
        vals = [float(v) for v in bands.values()]
        ax1.bar(range(len(names)), vals, color="#2b6cb0")
        ax1.set_xticks(range(len(names)))
        ax1.set_xticklabels(names, fontsize=7)
    ax1.set_title("8-Band Parseval Energy (dB rel total)")
    ax1.set_ylabel("dB")

    ax2 = fig.add_subplot(2, 2, 2)
    t_s = np.arange(len(mono), dtype=np.float64) / sr
    step = max(1, len(mono) // 2000)
    ax2.plot(t_s[::step], mono[::step], linewidth=0.7, color="#2d3748")
    ax2.set_title(f"Rendered Waveform ({report.preset_name})")
    ax2.set_xlabel("Time (s)")

    ax3 = fig.add_subplot(2, 2, 3)
    pwr = _power_spectrum_avg(x)
    spec = 10.0 * np.log10(np.maximum(pwr, 1e-24))
    freqs = np.fft.rfftfreq(x.shape[-1], 1.0 / sr)
    mask = freqs >= 20.0
    ax3.semilogx(freqs[mask], spec[mask], linewidth=0.7, color="#c53030")
    ax3.set_title("L/R Power Spectrum")
    ax3.set_xlabel("Hz")
    ax3.set_ylabel("dB")

    ax4 = fig.add_subplot(2, 2, 4)
    ax4.axis("off")
    summary_lines = [
        f"Status: {'PASS' if report.passed else 'FAIL'}",
        f"Hard failures: {report.hard_failures} | Warnings: {report.warnings}",
        f"Fizz-to-Bite: {report.metrics.get('fizz_to_bite_db', 'n/a')} dB",
        f"Flub Ratio: {report.metrics.get('flub_ratio', 'n/a')}",
        f"Schroeder R2: {report.metrics.get('schroeder_r2', 'n/a')}",
        f"True Peak: {report.metrics.get('true_peak_dbtp', 'n/a')} dBTP",
    ]
    ax4.text(0.05, 0.85, "\n".join(summary_lines), va="top", family="monospace", fontsize=9)

    fig.tight_layout()
    fig.savefig(str(path), format="png")
    return path
