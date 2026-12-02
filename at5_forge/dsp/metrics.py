"""Core guitar DSP metrics: DC guard, 8-band Parseval, Fizz-to-Bite, Bessel chug tightness, dBTP, cepstrum."""

from __future__ import annotations

import numpy as np
from scipy import signal

from at5_forge.dsp.nonlinear import compute_schroeder_t15_ms


def compute_dc_offset_dbfs(samples: np.ndarray) -> float:
    """Return absolute DC mean offset in dBFS."""
    x = np.asarray(samples, dtype=np.float64)
    dc = abs(float(np.mean(x)))
    return round(float(20.0 * np.log10(max(dc, 1e-12))), 2)


def apply_hpf_10hz(samples: np.ndarray, sr: int) -> np.ndarray:
    """Remove DC / sub-sonic tube asymmetry (< 10 Hz) with 2nd-order Butterworth HPF."""
    x = np.asarray(samples, dtype=np.float64)
    sos = signal.butter(2, 10.0 / (0.5 * sr), btype="highpass", output="sos")
    return np.asarray(signal.sosfilt(sos, x, axis=-1), dtype=np.float64)


def _power_spectrum_avg(x: np.ndarray) -> np.ndarray:
    """Return channel-averaged |rfft|^2 so stereo wet signals avoid coherent mono comb cancellation."""
    win = np.hanning(x.shape[-1])
    if x.ndim == 2:
        specs = np.abs(np.fft.rfft(x * win, axis=-1)) ** 2
        return np.asarray(np.mean(specs, axis=0), dtype=np.float64)
    return np.asarray(np.abs(np.fft.rfft(x * win)) ** 2, dtype=np.float64)


def compute_8_band_parseval(
    samples: np.ndarray,
    sr: int,
    *,
    tuning_root_hz: float = 82.41,
) -> dict[str, float]:
    """Compute relative energy (dB vs total) across 8 contiguous Parseval bands (20 Hz..Nyquist)."""
    x = apply_hpf_10hz(samples, sr)
    spec = _power_spectrum_avg(x)
    freqs = np.fft.rfftfreq(x.shape[-1], 1.0 / sr)

    sub_hi = 45.0 if tuning_root_hz < 65.0 else 70.0
    nyq = 0.5 * sr
    bands: list[tuple[str, float, float]] = [
        ("sub_rumble", 20.0, sub_hi),
        ("thump_fundamental", sub_hi, 160.0),
        ("low_mid_mud", 160.0, 350.0),
        ("body_honk", 350.0, 800.0),
        ("mid_bark", 800.0, 2000.0),
        ("presence_bite", 2000.0, 5200.0),
        ("fizz_zone", 5200.0, 11000.0),
        ("ultrasonic_air", 11000.0, min(20000.0, nyq)),
    ]
    total_e = float(np.sum(spec[(freqs >= 20.0) & (freqs <= min(20000.0, nyq))]))
    total_e = max(total_e, 1e-24)

    out: dict[str, float] = {}
    for name, lo, hi in bands:
        mask = (freqs >= lo) & (freqs < hi) if name != "ultrasonic_air" else (freqs >= lo) & (freqs <= hi)
        band_e = float(np.sum(spec[mask]))
        out[name] = round(float(10.0 * np.log10(max(band_e, 1e-24) / total_e)), 3)
    return out


def compute_fizz_and_whistle(
    samples: np.ndarray,
    sr: int,
    *,
    ref_di: np.ndarray | None = None,
) -> dict[str, float]:
    """Compute Fizz-to-Bite ratio (dB), 2.2-9 kHz narrowband whistle prominence, and ultrasonic floor."""
    x = apply_hpf_10hz(samples, sr)
    spec = _power_spectrum_avg(x)
    freqs = np.fft.rfftfreq(x.shape[-1], 1.0 / sr)

    e_bite = float(np.sum(spec[(freqs >= 2000.0) & (freqs <= 5000.0)]))
    e_fizz = float(np.sum(spec[(freqs >= 5500.0) & (freqs <= 11000.0)]))
    fizz_to_bite_db = 10.0 * np.log10(max(e_fizz, 1e-24) / max(e_bite, 1e-24))

    total_e = max(float(np.sum(spec[freqs >= 20.0])), 1e-24)
    e_ultra = float(np.sum(spec[(freqs >= 11000.0) & (freqs <= min(20000.0, 0.5 * sr))]))
    ultrasonic_rel_db = 10.0 * np.log10(max(e_ultra, 1e-24) / total_e)

    # Welch-smoothed PSD with 1/3-octave median baseline (and optional DI transfer excess)
    nperseg = min(x.shape[-1], 1024)
    if x.ndim == 2:
        w_freqs, w_psds = signal.welch(x, fs=sr, nperseg=nperseg, noverlap=nperseg // 2, axis=-1)
        w_psd = np.mean(w_psds, axis=0)
    else:
        w_freqs, w_psd = signal.welch(x, fs=sr, nperseg=nperseg, noverlap=nperseg // 2)
    db_spec = 10.0 * np.log10(np.maximum(w_psd, 1e-24))
    whistle_mask = (w_freqs >= 2200.0) & (w_freqs <= min(9000.0, 0.45 * sr))
    if ref_di is not None and ref_di.shape[-1] >= nperseg and np.any(whistle_mask):
        di_hpf = apply_hpf_10hz(ref_di, sr)
        _, di_psds = signal.welch(di_hpf, fs=sr, nperseg=nperseg, noverlap=nperseg // 2, axis=-1)
        di_psd = np.mean(di_psds, axis=0) if di_hpf.ndim == 2 else di_psds
        di_db = 10.0 * np.log10(np.maximum(di_psd, 1e-24))
        di_floor = float(np.max(di_db[whistle_mask])) - 35.0
        db_spec = db_spec - np.maximum(di_db, di_floor)
    max_prom_db = 0.0
    max_prom_freq_hz = 0.0
    if np.any(whistle_mask):
        for idx in np.where(whistle_mask)[0]:
            fc = w_freqs[idx]
            lo = fc / (2.0 ** (1.0 / 6.0))
            hi = fc * (2.0 ** (1.0 / 6.0))
            m = (w_freqs >= lo) & (w_freqs <= hi)
            baseline = float(np.median(db_spec[m]))
            prom = float(db_spec[idx] - baseline)
            if prom > max_prom_db:
                max_prom_db = prom
                max_prom_freq_hz = float(fc)

    return {
        "fizz_to_bite_db": round(float(fizz_to_bite_db), 3),
        "whistle_prominence_db": round(float(max_prom_db), 3),
        "whistle_freq_hz": round(max_prom_freq_hz, 1),
        "ultrasonic_rel_db": round(float(ultrasonic_rel_db), 3),
    }


def _detect_isolated_hit_windows(mono: np.ndarray, sr: int) -> list[tuple[int, int]]:
    win = max(1, int(0.01 * sr))
    env = np.sqrt(np.convolve(mono ** 2, np.ones(win) / win, mode="same"))
    peak = float(np.max(env))
    if peak <= 1e-6:
        return []
    thresh = 0.15 * peak
    min_sep = int(0.35 * sr)
    hits: list[int] = []
    i = 0
    while i < len(env):
        if env[i] >= thresh:
            local_end = min(len(env), i + int(0.15 * sr))
            pk = i + int(np.argmax(env[i:local_end]))
            hits.append(pk)
            i = pk + min_sep
        else:
            i += 1
    return [(max(0, h - int(0.01 * sr)), min(len(mono), h + int(0.40 * sr))) for h in hits]


def compute_chug_tightness(
    samples: np.ndarray,
    sr: int,
    *,
    tuning_root_hz: float = 82.41,
    noise_floor_dbfs: float = -70.0,
    gate_cliff_max_drop_db_15ms: float = 25.0,
    schroeder_r2_min: float = 0.85,
) -> dict[str, float | bool]:
    """Compute tuning-locked Bessel Schroeder T15, Flub Ratio, Attack/Bloom, and Gate-Cliff flag."""
    x = apply_hpf_10hz(samples, sr)
    # Power-preserving stereo envelope avoids comb cancellation under stereo chorus
    env_sig = np.sqrt(np.mean(x ** 2, axis=0)) if x.ndim == 2 else x

    nyq = 0.5 * sr
    low_lo = max(25.0, 0.85 * tuning_root_hz) / nyq
    low_hi = min(0.45 * sr, 2.6 * tuning_root_hz) / nyq
    mid_lo = 800.0 / nyq
    mid_hi = min(4000.0, 0.45 * sr) / nyq

    sos_low = signal.bessel(2, [low_lo, low_hi], btype="bandpass", norm="phase", output="sos")
    sos_mid = signal.bessel(2, [mid_lo, mid_hi], btype="bandpass", norm="phase", output="sos")

    windows = _detect_isolated_hit_windows(env_sig, sr)
    if not windows:
        windows = [(0, x.shape[-1])]

    taus_low: list[float] = []
    taus_mid: list[float] = []
    r2_vals: list[float] = []
    bloom_vals: list[float] = []
    max_15ms_drop = 0.0

    for i0, i1 in windows:
        seg_raw = x[..., i0:i1]
        if seg_raw.shape[-1] < int(0.12 * sr):
            continue
        low_f = signal.sosfilt(sos_low, seg_raw, axis=-1)
        mid_f = signal.sosfilt(sos_mid, seg_raw, axis=-1)
        low_b = np.sqrt(np.mean(low_f ** 2, axis=0)) if low_f.ndim == 2 else low_f
        mid_b = np.sqrt(np.mean(mid_f ** 2, axis=0)) if mid_f.ndim == 2 else mid_f
        t_low, r2_low = compute_schroeder_t15_ms(low_b, sr, noise_floor_dbfs=noise_floor_dbfs)
        t_mid, _ = compute_schroeder_t15_ms(mid_b, sr, noise_floor_dbfs=noise_floor_dbfs)
        taus_low.append(t_low)
        taus_mid.append(max(t_mid, 1.0))
        r2_vals.append(r2_low)

        e_att = float(np.mean(np.sum(seg_raw[..., : min(seg_raw.shape[-1], int(0.045 * sr))] ** 2, axis=-1)))
        s80 = min(seg_raw.shape[-1], int(0.08 * sr))
        s250 = min(seg_raw.shape[-1], int(0.25 * sr))
        e_bloom = float(np.mean(np.sum(seg_raw[..., s80:s250] ** 2, axis=-1))) if s250 > s80 else 1e-24
        bloom_vals.append(10.0 * np.log10(max(e_att, 1e-24) / max(e_bloom, 1e-24)))

        # Gate-Cliff check: 15 ms drop across active region (> gate_cliff_max_drop_db_15ms)
        win_5ms = max(1, int(0.005 * sr))
        step = max(1, int(0.003 * sr))
        rms_curve = np.array(
            [
                20.0 * np.log10(max(float(np.sqrt(np.mean(seg_raw[..., j : j + win_5ms] ** 2))), 1e-12))
                for j in range(0, seg_raw.shape[-1] - win_5ms, step)
            ]
        )
        pk_env_db = float(np.max(rms_curve))
        jump = max(1, int(round(0.015 * sr / step)))
        for k in range(len(rms_curve) - jump):
            if rms_curve[k] >= pk_env_db - 24.0:
                drop = float(rms_curve[k] - rms_curve[k + jump])
                if drop > max_15ms_drop:
                    max_15ms_drop = drop

    tau_low_ms = float(np.median(taus_low)) if taus_low else 0.0
    tau_mid_ms = float(np.median(taus_mid)) if taus_mid else 1.0
    min_r2 = float(min(r2_vals)) if r2_vals else 0.0
    flub_ratio = tau_low_ms / max(tau_mid_ms, 1.0)
    gate_cliff = (max_15ms_drop > gate_cliff_max_drop_db_15ms) or (min_r2 < schroeder_r2_min)

    return {
        "tau_low_ms": round(tau_low_ms, 3),
        "tau_mid_ms": round(tau_mid_ms, 3),
        "flub_ratio": round(flub_ratio, 3),
        "attack_bloom_db": round(float(np.median(bloom_vals)) if bloom_vals else 0.0, 3),
        "schroeder_r2": round(min_r2, 4),
        "max_15ms_drop_db": round(max_15ms_drop, 2),
        "gate_cliff_detected": bool(gate_cliff),
    }


def compute_true_peak_dbtp(samples: np.ndarray, sr: int) -> float:
    """Compute 4x oversampled True Peak level in dBTP across top candidate peak windows."""
    _ = sr
    x = np.asarray(samples, dtype=np.float64)
    n = x.shape[-1]
    if n <= 65536:
        up = signal.resample_poly(x, 4, 1, axis=-1)
        return round(float(20.0 * np.log10(max(float(np.max(np.abs(up))), 1e-12))), 3)
    abs_env = np.max(np.abs(x), axis=0) if x.ndim == 2 else np.abs(x)
    half_win = 4096
    max_pk = 1e-12
    work = abs_env.copy()
    for _ in range(4):
        idx = int(np.argmax(work))
        if work[idx] <= 0.0:
            break
        lo, hi = max(0, idx - half_win), min(n, idx + half_win)
        up = signal.resample_poly(x[..., lo:hi], 4, 1, axis=-1)
        max_pk = max(max_pk, float(np.max(np.abs(up))))
        work[lo:hi] = 0.0
    return round(float(20.0 * np.log10(max_pk)), 3)


def compute_mono_correlation(audio_2ch: np.ndarray) -> float:
    """Compute stereo Pearson correlation L vs R in [-1.0, +1.0]."""
    x = np.asarray(audio_2ch, dtype=np.float64)
    if x.ndim != 2 or x.shape[0] < 2:
        return 1.0
    l_ch = x[0] - np.mean(x[0])
    r_ch = x[1] - np.mean(x[1])
    denom = float(np.linalg.norm(l_ch) * np.linalg.norm(r_ch))
    if denom <= 1e-24:
        return 1.0
    return round(float(np.dot(l_ch, r_ch) / denom), 4)


def compute_cepstrum_comb_delta(
    samples: np.ndarray,
    sr: int,
    *,
    baseline_peak: float = 0.0,
) -> dict[str, float]:
    """Compute real cepstrum peak in 0.15-3.0 ms quefrency and delta vs single-mic baseline."""
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim == 2:
        x = np.mean(x, axis=0)
    log_mag = np.log(np.abs(np.fft.rfft(x * np.hanning(len(x)))) + 1e-12)
    ceps = np.abs(np.fft.irfft(log_mag))
    q_ms = np.arange(len(ceps), dtype=np.float64) * 1000.0 / sr
    mask = (q_ms >= 0.15) & (q_ms <= 3.0)
    if not np.any(mask):
        return {"cepstrum_peak": 0.0, "cepstrum_quefrency_ms": 0.0, "cepstrum_delta": 0.0}
    sub_c = ceps[mask]
    sub_q = q_ms[mask]
    pk_idx = int(np.argmax(sub_c))
    pk = float(sub_c[pk_idx])
    return {
        "cepstrum_peak": round(pk, 5),
        "cepstrum_quefrency_ms": round(float(sub_q[pk_idx]), 4),
        "cepstrum_delta": round(pk - baseline_peak, 5),
    }
