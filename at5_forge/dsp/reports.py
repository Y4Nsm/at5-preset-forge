"""Target gate evaluator and JSON / Markdown / headless PNG diagnostic reporters."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from pydantic import BaseModel, ConfigDict, Field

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

    if "dc_offset_dbfs" in metrics:
        dc = float(metrics["dc_offset_dbfs"])
        checks.append(GateCheckResult(name="dc_offset_dbfs", passed=dc < -45.0, hard=True, measured=dc, limit="< -45.0 dBFS"))

    if "fizz_to_bite_db" in metrics:
        ftb = float(metrics["fizz_to_bite_db"])
        checks.append(
            GateCheckResult(
                name="fizz_to_bite_db",
                passed=ftb <= targets.dry_core.fizz_to_bite_max_db,
                hard=True,
                measured=ftb,
                limit=f"<= {targets.dry_core.fizz_to_bite_max_db} dB",
            )
        )

    if "whistle_prominence_db" in metrics:
        wp = float(metrics["whistle_prominence_db"])
        checks.append(
            GateCheckResult(
                name="whistle_prominence_db",
                passed=wp <= targets.dry_core.whistle_prominence_max_db,
                hard=False,
                measured=wp,
                limit=f"<= {targets.dry_core.whistle_prominence_max_db} dB",
            )
        )

    if "flub_ratio" in metrics:
        fr = float(metrics["flub_ratio"])
        checks.append(
            GateCheckResult(
                name="flub_ratio",
                passed=fr <= targets.dry_core.flub_ratio_max,
                hard=True,
                measured=fr,
                limit=f"<= {targets.dry_core.flub_ratio_max}",
            )
        )

    if "gate_cliff_detected" in metrics:
        gc = bool(metrics["gate_cliff_detected"])
        checks.append(GateCheckResult(name="gate_cliff", passed=not gc, hard=True, measured=gc, limit="False"))

    if "schroeder_r2" in metrics:
        r2 = float(metrics["schroeder_r2"])
        checks.append(
            GateCheckResult(
                name="schroeder_r2",
                passed=r2 >= targets.dry_core.schroeder_r2_min,
                hard=True,
                measured=r2,
                limit=f">= {targets.dry_core.schroeder_r2_min}",
            )
        )

    if "cr_eff" in metrics:
        cr = float(metrics["cr_eff"])
        checks.append(
            GateCheckResult(
                name="cr_eff",
                passed=(targets.dry_core.cr_eff_min <= cr <= targets.dry_core.cr_eff_max),
                hard=False,
                measured=cr,
                limit=f"[{targets.dry_core.cr_eff_min}, {targets.dry_core.cr_eff_max}]",
            )
        )

    if "true_peak_dbtp" in metrics:
        tp = float(metrics["true_peak_dbtp"])
        checks.append(
            GateCheckResult(
                name="true_peak_dbtp",
                passed=tp <= targets.wet_rig.true_peak_max_dbtp,
                hard=True,
                measured=tp,
                limit=f"<= {targets.wet_rig.true_peak_max_dbtp} dBTP",
            )
        )

    if "mono_correlation" in metrics:
        mc = float(metrics["mono_correlation"])
        checks.append(
            GateCheckResult(
                name="mono_correlation",
                passed=mc >= targets.wet_rig.mono_correlation_min,
                hard=True,
                measured=mc,
                limit=f">= {targets.wet_rig.mono_correlation_min}",
            )
        )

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
        lines.append(
            f"| `{chk.name}` | {'yes' if chk.hard else 'no'} | `{chk.measured}` | `{chk.limit}` | {'PASS' if chk.passed else 'FAIL'} |"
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
    spec = 20.0 * np.log10(np.maximum(np.abs(np.fft.rfft(mono * np.hanning(len(mono)))), 1e-12))
    freqs = np.fft.rfftfreq(len(mono), 1.0 / sr)
    mask = freqs >= 20.0
    ax3.semilogx(freqs[mask], spec[mask], linewidth=0.7, color="#c53030")
    ax3.set_title("Magnitude Spectrum")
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
