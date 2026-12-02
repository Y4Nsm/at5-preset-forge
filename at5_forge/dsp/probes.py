"""Zero-byte procedural DSP test probes and synthetic 8-segment DI test signal."""

from __future__ import annotations

import numpy as np


def generate_silence_canary(duration_s: float = 10.0, sr: int = 44100) -> np.ndarray:
    """Return mono silence buffer for Custom Shop demo-hiss detection."""
    return np.zeros(int(round(duration_s * sr)), dtype=np.float32)


def generate_sine_probe(
    freq_hz: float = 440.0,
    duration_s: float = 1.0,
    sr: int = 44100,
    peak_dbfs: float = -18.0,
) -> np.ndarray:
    """Return tapered mono sine probe calibrated to exact peak_dbfs."""
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float64) / sr
    amp = 10.0 ** (peak_dbfs / 20.0)
    sig = amp * np.sin(2.0 * np.pi * freq_hz * t)
    fade = min(int(0.005 * sr), n // 4)
    if fade > 0:
        sig[:fade] *= np.linspace(0.0, 1.0, fade)
        sig[-fade:] *= np.linspace(1.0, 0.0, fade)
    return sig.astype(np.float32)


def generate_imd_probe(
    f1_hz: float = 440.0,
    f2_hz: float = 550.0,
    duration_s: float = 1.0,
    sr: int = 44100,
    peak_dbfs: float = -12.0,
) -> np.ndarray:
    """Return equal-amplitude dual-tone IMD probe (440 + 550 Hz)."""
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float64) / sr
    raw = 0.5 * (np.sin(2.0 * np.pi * f1_hz * t) + np.sin(2.0 * np.pi * f2_hz * t))
    amp = 10.0 ** (peak_dbfs / 20.0)
    sig = raw / max(float(np.max(np.abs(raw))), 1e-12) * amp
    fade = min(int(0.005 * sr), n // 4)
    if fade > 0:
        sig[:fade] *= np.linspace(0.0, 1.0, fade)
        sig[-fade:] *= np.linspace(1.0, 0.0, fade)
    return sig.astype(np.float32)


def generate_farina_sweep(
    f0_hz: float = 20.0,
    f1_hz: float = 20000.0,
    duration_s: float = 3.0,
    sr: int = 44100,
    peak_dbfs: float = -42.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Generate exponential Farina log sweep and matched inverse filter for linear IR extraction."""
    f1_eff = min(f1_hz, 0.45 * sr)
    n = int(round(duration_s * sr))
    t = np.arange(n, dtype=np.float64) / sr
    k = duration_s / np.log(f1_eff / f0_hz)
    phase = 2.0 * np.pi * f0_hz * k * (np.exp(t / k) - 1.0)
    amp = 10.0 ** (peak_dbfs / 20.0)
    sweep = amp * np.sin(phase)

    fade = min(int(0.01 * sr), n // 8)
    if fade > 0:
        sweep[:fade] *= np.linspace(0.0, 1.0, fade)
        sweep[-fade:] *= np.linspace(1.0, 0.0, fade)

    # Farina inverse filter: time-reversed sweep with -6 dB/octave exponential amplitude compensation
    inv_gain = np.exp(-t / k)
    inv = (sweep[::-1] * inv_gain) / max(amp, 1e-12)
    # Normalize inverse so unit linear pass yields ~0 dB magnitude
    norm_factor = np.sum(np.abs(np.fft.rfft(sweep / amp)) * np.abs(np.fft.rfft(inv))) / (n * 0.5)
    inv = inv / max(float(np.sqrt(norm_factor)), 1e-12)
    return sweep.astype(np.float32), inv.astype(np.float32)


def extract_farina_ir_and_mag(
    recorded: np.ndarray,
    inverse_filter: np.ndarray,
    sr: int,
    *,
    ir_len_s: float = 0.25,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Deconvolve recorded Farina sweep into linear IR and |H_lin(f)| magnitude curve."""
    y = np.asarray(recorded, dtype=np.float64)
    inv = np.asarray(inverse_filter, dtype=np.float64)
    n_fft = 1 << int(np.ceil(np.log2(len(y) + len(inv) - 1)))
    conv = np.fft.irfft(np.fft.rfft(y, n=n_fft) * np.fft.rfft(inv, n=n_fft), n=n_fft)
    pk = int(np.argmax(np.abs(conv)))
    pre = min(64, pk)
    ir_len = int(round(ir_len_s * sr))
    ir = conv[pk - pre : pk - pre + ir_len]
    freqs = np.fft.rfftfreq(len(ir), 1.0 / sr)
    mag = np.abs(np.fft.rfft(ir))
    # Normalize relative to 1 kHz passband reference
    ref_mask = (freqs >= 800.0) & (freqs <= 1200.0)
    ref_lvl = float(np.median(mag[ref_mask])) if np.any(ref_mask) else float(np.max(mag))
    mag_norm = mag / max(ref_lvl, 1e-12)
    return ir.astype(np.float32), freqs.astype(np.float64), mag_norm.astype(np.float64)


def _plucked_chord(freqs: list[float], dur_s: float, sr: int, decay_tau_s: float) -> np.ndarray:
    n = int(round(dur_s * sr))
    t = np.arange(n, dtype=np.float64) / sr
    sig = np.zeros(n, dtype=np.float64)
    for f0 in freqs:
        for h in range(1, 22):
            fh = f0 * h
            if fh >= 0.45 * sr:
                break
            wt = 1.0 / (h ** 1.05)
            tau_h = decay_tau_s / (1.0 + 0.012 * h)
            sig += wt * np.sin(2.0 * np.pi * fh * t) * np.exp(-t / tau_h)
    # Continuous string/pick harmonic shimmer so FFT bins between harmonics reflect physical guitar decay
    rng = np.random.default_rng(int(round(freqs[0] * 100)))
    pink = np.cumsum(rng.standard_normal(n))
    pink = pink - np.mean(pink)
    pink = pink / max(float(np.max(np.abs(pink))), 1e-12)
    sig += 0.03 * pink * np.exp(-t / max(0.05, decay_tau_s))
    pick_len = min(n, int(0.014 * sr))
    if pick_len > 8:
        noise = rng.standard_normal(pick_len) * np.exp(-np.arange(pick_len) / max(1.0, 0.004 * sr))
        sig[:pick_len] += 0.30 * noise
    attack = min(int(0.003 * sr), n)
    if attack > 0:
        sig[:attack] *= np.linspace(0.0, 1.0, attack)
    peak = float(np.max(np.abs(sig)))
    return (sig / peak) if peak > 1e-12 else sig


def generate_synthetic_di_suite(
    sr: int = 48000,
    tuning_root_hz: float = 82.41,
) -> tuple[np.ndarray, dict[str, tuple[float, float]]]:
    """Generate deterministic 18 s 7-segment synthetic DI suite for CI offline testing."""
    total_s = 18.0
    out = np.zeros(int(round(total_s * sr)), dtype=np.float32)
    segments = {
        "silence_pre": (0.0, 1.5),
        "chug_isolated": (1.5, 5.0),
        "chug_gallop": (5.0, 7.5),
        "power_chord_sustain": (7.5, 9.5),
        "open_complex_chord": (9.5, 12.0),
        "lead_sustain_decay": (12.0, 15.5),
        "dynamic_touch": (15.5, 18.0),
    }

    # Chug isolated: 4 damped hits spaced by 800 ms
    for idx in range(4):
        t0 = 1.6 + idx * 0.8
        hit = _plucked_chord([tuning_root_hz, tuning_root_hz * 1.498], 0.35, sr, decay_tau_s=0.075) * 0.45
        i0 = int(round(t0 * sr))
        out[i0 : i0 + len(hit)] += hit.astype(np.float32)

    # Chug gallop: rapid 16th pulses
    for idx in range(12):
        t0 = 5.1 + idx * 0.18
        hit = _plucked_chord([tuning_root_hz, tuning_root_hz * 1.498], 0.14, sr, decay_tau_s=0.05) * 0.40
        i0 = int(round(t0 * sr))
        out[i0 : i0 + len(hit)] += hit.astype(np.float32)

    # Power chord sustain (7.5 - 9.5 s)
    pc = _plucked_chord([tuning_root_hz, tuning_root_hz * 1.498, tuning_root_hz * 2.0], 1.9, sr, decay_tau_s=1.8) * 0.42
    i_pc = int(round(7.55 * sr))
    out[i_pc : i_pc + len(pc)] = pc.astype(np.float32)

    # Open complex chord Em9 (9.5 - 12.0 s)
    em9 = _plucked_chord([82.41, 123.47, 164.81, 196.0, 246.94, 369.99], 2.3, sr, decay_tau_s=1.6) * 0.35
    i_em = int(round(9.55 * sr))
    out[i_em : i_em + len(em9)] = em9.astype(np.float32)

    # Lead sustain decay (12.0 - 15.5 s) with smooth 0.15 s half-cosine tail fade-out
    lead = _plucked_chord([tuning_root_hz * 4.0], 3.3, sr, decay_tau_s=0.9) * 0.40
    fade_n = min(len(lead), int(0.15 * sr))
    if fade_n > 1:
        lead[-fade_n:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_n)))
    i_ld = int(round(12.1 * sr))
    out[i_ld : i_ld + len(lead)] = lead.astype(np.float32)

    # Dynamic touch: soft (-12 dB relative) then hard (0 dB relative)
    soft = _plucked_chord([tuning_root_hz * 2.0, tuning_root_hz * 3.0], 1.0, sr, decay_tau_s=0.6) * 0.12
    hard = _plucked_chord([tuning_root_hz * 2.0, tuning_root_hz * 3.0], 1.0, sr, decay_tau_s=0.6) * 0.48
    i_sf = int(round(15.6 * sr))
    i_hd = int(round(16.8 * sr))
    out[i_sf : i_sf + len(soft)] = soft.astype(np.float32)
    out[i_hd : i_hd + len(hard)] = hard.astype(np.float32)
    return out, segments
