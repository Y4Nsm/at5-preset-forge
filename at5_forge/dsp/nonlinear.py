"""Nonlinear guitar DSP metrics: Schroeder EDC, THD/Even-Odd, IMD, CR_eff, and flatness."""

from __future__ import annotations

import numpy as np


def compute_wiener_flatness(samples: np.ndarray, sr: int, *, f_min: float = 200.0, f_max: float = 8000.0) -> float:
    """Compute Wiener spectral flatness (geometric / arithmetic mean power) in [f_min, f_max]."""
    x = np.asarray(samples, dtype=np.float64)
    if len(x) < 32:
        return 0.0
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), 1.0 / sr)
    band = spec[(freqs >= f_min) & (freqs <= min(f_max, 0.49 * sr))]
    pos = band[band > 0.0]
    if len(pos) < 8:
        return 0.0
    return float(np.exp(np.mean(np.log(pos))) / np.mean(pos))


def compute_schroeder_t15_ms(
    band_sig: np.ndarray,
    sr: int,
    *,
    noise_floor_dbfs: float = -70.0,
) -> tuple[float, float]:
    """Compute Schroeder reverse EDC T15 decay time (ms) and linear regression R^2."""
    x = np.asarray(band_sig, dtype=np.float64)
    if len(x) < 16:
        return 0.0, 0.0
    energy = x ** 2
    total = float(np.sum(energy))
    if total <= 1e-24:
        return 0.0, 0.0

    # Noise-floor guard: truncate before signal energy drops into quiescent floor
    rms_win = max(1, int(0.01 * sr))
    env = np.convolve(energy, np.ones(rms_win) / rms_win, mode="same")
    floor_lin = (10.0 ** ((noise_floor_dbfs + 10.0) / 10.0))
    pk_idx = int(np.argmax(env))
    valid_after = np.where(env[pk_idx:] >= floor_lin)[0]
    end_idx = pk_idx + int(valid_after[-1]) + 1 if len(valid_after) > 0 else len(energy)
    end_idx = max(end_idx, min(len(energy), pk_idx + int(0.03 * sr)))

    seg_e = energy[pk_idx:end_idx]
    edc = np.cumsum(seg_e[::-1])[::-1]
    edc_db = 10.0 * np.log10(np.maximum(edc / max(float(edc[0]), 1e-24), 1e-12))

    idx_hi = np.where(edc_db <= -3.0)[0]
    idx_lo = np.where(edc_db <= -18.0)[0]
    if len(idx_hi) == 0 or len(idx_lo) == 0:
        return round(len(seg_e) * 1000.0 / sr, 3), 0.5
    i0 = int(idx_hi[0])
    i1 = int(idx_lo[0])
    if i1 - i0 < 8:
        return round((i1 - i0) * 1000.0 / sr, 3), 0.5

    t_ms = np.arange(i0, i1 + 1, dtype=np.float64) * 1000.0 / sr
    y_db = edc_db[i0 : i1 + 1]
    slope, intercept = np.polyfit(t_ms, y_db, 1)
    y_hat = slope * t_ms + intercept
    ss_res = float(np.sum((y_db - y_hat) ** 2))
    ss_tot = float(np.sum((y_db - np.mean(y_db)) ** 2))
    r2 = 1.0 - (ss_res / ss_tot) if ss_tot > 1e-12 else 0.0
    t15_ms = (-15.0 / slope) if slope < -1e-6 else (len(seg_e) * 1000.0 / sr)
    return round(float(t15_ms), 3), round(float(max(0.0, min(1.0, r2))), 4)


def compute_thd_and_even_odd(
    samples: np.ndarray,
    sr: int,
    *,
    fund_hz: float = 440.0,
    farina_freqs: np.ndarray | None = None,
    farina_mag: np.ndarray | None = None,
) -> dict[str, float]:
    """Compute THD (%) and Even/Odd harmonic ratio (dB), optionally de-cabbed by Farina |H_lin(f)|."""
    y = np.asarray(samples, dtype=np.float64)
    if len(y) > sr // 4:
        y = y[len(y) // 4 :]
    y = y - np.mean(y)
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    freqs = np.fft.rfftfreq(len(y), 1.0 / sr)

    def harm_pow(target_hz: float) -> float:
        if target_hz >= 0.48 * sr:
            return 0.0
        m = (freqs >= target_hz - 15.0) & (freqs <= target_hz + 15.0)
        raw_p = float(np.sum(spec[m] ** 2))
        if farina_freqs is not None and farina_mag is not None:
            h_lin = float(np.interp(target_hz, farina_freqs, farina_mag))
            raw_p = raw_p / (max(h_lin, 0.05) ** 2)
        return raw_p

    p1 = harm_pow(fund_hz)
    harmonics = {k: harm_pow(fund_hz * k) for k in range(2, 11)}
    thd_pct = 100.0 * float(np.sqrt(sum(harmonics.values()) / max(p1, 1e-24)))
    even_p = harmonics[2] + harmonics[4]
    odd_p = harmonics[3] + harmonics[5]
    even_odd_db = 10.0 * np.log10(max(even_p, 1e-24) / max(odd_p, 1e-24))
    return {
        "thd_pct": round(thd_pct, 4),
        "even_odd_db": round(float(even_odd_db), 2),
    }


def compute_imd(
    samples: np.ndarray,
    sr: int,
    *,
    f1_hz: float = 440.0,
    f2_hz: float = 550.0,
) -> float:
    """Compute dual-tone IMD (%) from intermodulation products (f2-f1, f1+f2, 2f1-f2, 2f2-f1)."""
    y = np.asarray(samples, dtype=np.float64)
    if len(y) > sr // 4:
        y = y[len(y) // 4 :]
    y = y - np.mean(y)
    spec = np.abs(np.fft.rfft(y * np.hanning(len(y))))
    freqs = np.fft.rfftfreq(len(y), 1.0 / sr)

    def tone_pow(hz: float) -> float:
        m = (freqs >= hz - 12.0) & (freqs <= hz + 12.0)
        return float(np.sum(spec[m] ** 2))

    p_fund = tone_pow(f1_hz) + tone_pow(f2_hz)
    products = [f2_hz - f1_hz, f1_hz + f2_hz, abs(2.0 * f1_hz - f2_hz), 2.0 * f2_hz - f1_hz]
    p_imd = sum(tone_pow(f) for f in products if 20.0 < f < 0.48 * sr)
    return round(float(100.0 * np.sqrt(p_imd / max(p_fund, 1e-24))), 4)


def compute_cr_eff(
    in_soft: np.ndarray,
    in_hard: np.ndarray,
    out_soft: np.ndarray,
    out_hard: np.ndarray,
) -> float:
    """Compute effective nonlinear dynamic compression ratio delta_RMS_in / delta_RMS_out."""
    def rms_db(arr: np.ndarray) -> float:
        return float(20.0 * np.log10(max(float(np.sqrt(np.mean(np.asarray(arr, dtype=np.float64) ** 2))), 1e-12)))

    delta_in = rms_db(in_hard) - rms_db(in_soft)
    delta_out = rms_db(out_hard) - rms_db(out_soft)
    if delta_out <= 0.1:
        return round(max(1.0, delta_in / 0.1), 3)
    return round(float(delta_in / delta_out), 3)
