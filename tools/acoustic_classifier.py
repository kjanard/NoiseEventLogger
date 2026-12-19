#!/usr/bin/env python3
"""
NoiseEventLogger — Modular Acoustic Classification Core (SSoT v0.5.2)

Decouples acoustic signal classification, indoor/outdoor regime detection,
quiet-baseline selection, episode clustering, confounder rejection, and
Placement QA (Local HF Masking) from plotting/reporting so a future ML model
(e.g., scikit-learn / ONNX / TFLite) can plug in cleanly via `AcousticClassifier`.

All detector constants are mirrored verbatim from firmware `config.h` (SSoT).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

BAND_SUFFIXES_26 = [
    "63", "80", "100", "125", "160", "200", "250", "315",
    "400", "500", "630", "800", "1k", "1k25", "1k6", "2k",
    "2k5", "3k15", "4k", "5k", "6k3", "8k", "10k", "12k5",
    "16k", "20k",
]

BAND_DISPLAY_LABELS_26 = [
    "63", "80", "100", "125", "160", "200", "250", "315",
    "400", "500", "630", "800", "1k", "1.25k", "1.6k", "2k",
    "2.5k", "3.15k", "4k", "5k", "6.3k", "8k", "10k", "12.5k",
    "16k", "20k",
]

# Phase 3 historical anechoic self-noise baseline (32 kHz, +24.0 dB PGA, 24 bands)
ANECHOIC_FLOOR_DBFS_24_G24 = np.array([
    -94.2, -92.3, -92.8, -93.7, -92.3, -92.8, -93.2, -92.8,
    -93.6, -94.2, -94.2, -94.5, -95.0, -95.2, -95.5, -95.9,
    -95.8, -96.0, -96.0, -95.8, -95.6, -95.2, -94.7, -93.9,
], dtype=float)

# Phase 4 verified anechoic self-noise baseline (48 kHz, +33.0 dB PGA, 26 bands)
ANECHOIC_FLOOR_DBFS_26_G33 = np.array([
    -87.0, -83.6, -84.1, -85.0, -82.6, -84.1, -85.2, -84.0,
    -84.8, -85.6, -85.2, -85.8, -86.4, -86.6, -86.8, -87.1,
    -87.3, -87.3, -87.4, -87.3, -87.0, -86.8, -86.3, -85.5,
    -82.9, -84.3,
], dtype=float)

# Standard IEC 61672-1 A-weighting gains (dB) at nominal 1/3-octave centers
IEC_A_WEIGHT_DB_26 = np.array([
    -26.2, -22.5, -19.1, -16.1, -13.4, -10.9, -8.6, -6.6,
    -4.8,  -3.2,  -1.9,  -0.8,   0.0,   0.6,   1.0,  1.2,
     1.3,   1.2,   1.0,   0.5,  -0.1,  -1.1,  -2.5, -4.3,
    -6.6,  -9.3,
], dtype=float)

# Dual-Path Twin-Peak Gas Burner Detector Constants (SSoT aligned with config.h v0.5.2)
# Path A: Clean Gas Burner (burner_clean)
BURNER_MIN_EMERG_DB = 5.0           # max(ex_3k15, ex_4k) >= 5.0 dB
BURNER_MIN_4K_EMERG_DB = 4.5        # ex_4k >= 4.5 dB
BURNER_MIN_2K_EMERG_DB = 4.0        # ex_2k >= 4.0 dB
BURNER_MIN_DIP_4K_2K5_DB = 0.0      # l90_4k - l90_2k5 >= 0.0 dB
BURNER_MIN_ROLL_4K_5K_DB = 1.0      # l90_4k - l90_5k >= 1.0 dB
BURNER_MIN_HUMP_HF_DB = 3.0         # max(3k15, 4k) - avg(10k, 12k5) >= 3.0 dB
BURNER_MIN_HUMP_6K3_DB = 1.5        # max(3k15, 4k) - 6k3 >= 1.5 dB
BURNER_MAX_HF_SPRAY_EX_DB = 4.0     # avg(ex_10k, ex_12k5) <= 4.0 dB

# Path B: Water-Masked Gas Burner (burner_water_masked — burner + fountain overlap)
BURNER_WM_MIN_4K_EMERG_DB = 5.0     # ex_4k >= 5.0 dB
BURNER_WM_MIN_2K_EMERG_DB = 4.5     # ex_2k >= 4.5 dB
BURNER_WM_MIN_DIP_2K_2K5_DB = 1.8   # l90_2k - l90_2k5 >= 1.8 dB
BURNER_WM_MIN_DIP_4K_2K5_DB = 2.0   # l90_4k - l90_2k5 >= 2.0 dB
BURNER_WM_MIN_ROLL_4K_5K_DB = 0.8   # l90_4k - l90_5k >= 0.8 dB
BURNER_WM_MIN_HUMP_HF_DB = 0.5      # max(3k15, 4k) - avg(10k, 12k5) >= 0.5 dB
BURNER_WM_MAX_HF_REF_EX_DB = 7.0    # avg(ex_10k, ex_12k5) <= 7.0 dB

# Multi-minute L90 persistence & Local HF Masking Placement QA thresholds
BURNER_MIN_CONSEC_MINS = 3          # Consecutive candidate mins before asserting alert
BURNER_GRACE_DIP_MINS = 1           # 1-minute transient dip allowed while core_peak_ex >= 5.0
MASKING_HF_REF_EX_DB = 4.5          # Non-alert hf_ref_ex > 4.5 dB -> local HF masking
MASKING_6K3_EX_DB = 8.0             # Non-alert ex_6k3 > 8.0 dB -> local HF masking
MASKING_MIN_CONSEC_MINS = 10        # Continuous masking run threshold for QA warning
TARGET_BAND_INDICES = (15, 17, 18, 19)  # 2k, 3.15k, 4k, 5k

# Hallway Inverter A/C vs True Burner discrimination constants (offline Python rules,
# validated on 2026-12-03 True Burner vs 2026-12-04..06 Hard Negatives before firmware port)
AC_PWM_2K_DIP_DB = 1.75             # (l90_2k - l90_2k5) >= +1.8 dB (-0.05 float tol) -> Inverter PWM 2k harmonic
AC_NARROW_4K_ROLL_DB = 1.95         # (l90_4k - l90_5k) >= +2.0 dB (-0.05 float tol) -> narrow 4k steep roll-off
AC_NARROW_5K_SHOULDER_MAX_DB = 1.0  # (l90_5k - l90_2k5) <= +1.0 dB -> low 5k shoulder (vs True Burner ~+1.95 dB)
AC_HEAVY_LOAD_63HZ_DBFS = -66.0     # Sustained l90_63 > -66.0 dBFS concurrent with 4k emergence -> outdoor AC load
AC_HEAVY_LOAD_MIN_MINS = 5          # Consecutive minutes required for sustained 63 Hz AC load
BURNER_MAX_CREST_4K_DB = 7.5        # Reject high-crest (LEQ - L90) non-stationary 4k bursts (wind/birds/speech)
BURNER_MAX_CREST_2K_DB = 8.5        # Reject high-crest non-stationary 2k bursts

# 3-Class Water Source Taxonomy constants (brief_rain / hose_carport_wash / overflow_basin)
RAIN_MIN_RH_PCT = 68.0
HOSE_MIN_12K5_DBFS = -65.5
HOSE_MIN_16K_DBFS = -58.5
HOSE_MIN_STD16_DB = 1.8
OVERFLOW_MAX_STD16_DB = 1.5

EPISODE_COLUMNS = [
    "episode_id",
    "start_ts",
    "end_ts",
    "span_min",
    "active_min",
    "detect_mode",
    "dominant_band_hz",
    "max_l90",
    "mean_l90",
    "max_delta_quiet_db",
    "max_prom_db",
    "mean_crest_db",
    "delta_la90_dba",
]


@dataclass
class HfEpisode:
    episode_id: int
    start_ts: pd.Timestamp
    end_ts: pd.Timestamp
    span_min: int
    active_min: int
    detect_mode: str
    clean_min: int
    water_masked_min: int
    dominant_band: str
    max_l90: float
    mean_l90: float
    max_delta_quiet_db: float
    max_prom_db: float
    mean_crest_db: float
    delta_la90_dba: float

    @property
    def code(self) -> str:
        return f"EP-{self.episode_id:02d}"


@dataclass
class RejectedCluster:
    category: str
    start_ts: pd.Timestamp
    end_ts: pd.Timestamp
    minutes: int
    peak_band: str
    max_delta_quiet_db: float
    median_prom_db: float
    median_crest_db: float
    sub_count: int = 1


@dataclass
class OutdoorRegimeInfo:
    detected: bool
    start_idx: int
    start_ts: pd.Timestamp
    indoor_mins: int
    reason: str
    applied_filter: bool = False


@dataclass
class LocalMaskingInfo:
    total_mins: int
    continuous_mins: int
    pct_window: float
    longest_run_min: int
    longest_window: str
    warn: bool
    windows: List[Tuple[str, int]] = field(default_factory=list)


def compute_spectral_a_weighted(bands_db: np.ndarray, num_bands: int) -> np.ndarray:
    """Synthesize broadband A-weighted level from 1/3-octave bands (for Phase 3 logs)."""
    weighted = bands_db[:, :num_bands] + IEC_A_WEIGHT_DB_26[:num_bands]
    lin = np.power(10.0, weighted / 10.0)
    return 10.0 * np.log10(np.maximum(np.sum(lin, axis=1), 1e-12))


def compute_dew_point_c(temp_c: np.ndarray, rh_pct: np.ndarray) -> np.ndarray:
    """Compute Magnus dew-point temperature (°C) from ambient Temp (°C) and RH (%)."""
    valid = np.isfinite(temp_c) & np.isfinite(rh_pct) & (rh_pct >= 0.0) & (temp_c > -200.0)
    dew = np.full_like(temp_c, np.nan, dtype=float)
    if valid.any():
        t_v = temp_c[valid]
        rh_v = np.clip(rh_pct[valid], 1.0, 100.0)
        gamma = ((17.62 * t_v) / (243.12 + t_v)) + np.log(rh_v / 100.0)
        dew[valid] = (243.12 * gamma) / (17.62 - gamma)
    return dew


def extract_valid_env(df: pd.DataFrame) -> Tuple[bool, np.ndarray, np.ndarray, np.ndarray]:
    """Extract numeric Temp (°C), RH (%), and Dew Point (°C) vectors if present."""
    if "temp_c" not in df.columns or "rh_pct" not in df.columns:
        nan_vec = np.full(len(df), np.nan, dtype=float)
        return False, nan_vec, nan_vec, nan_vec
    temp_v = pd.to_numeric(df["temp_c"], errors="coerce").to_numpy(dtype=float)
    rh_v = pd.to_numeric(df["rh_pct"], errors="coerce").to_numpy(dtype=float)
    valid = np.isfinite(temp_v) & np.isfinite(rh_v) & (rh_v >= 0.0) & (temp_v > -200.0)
    if not valid.any():
        return False, temp_v, rh_v, np.full(len(df), np.nan, dtype=float)
    dew_v = compute_dew_point_c(temp_v, rh_v)
    return True, temp_v, rh_v, dew_v


def parse_band_offsets(
    spec: Optional[str],
    suffixes: List[str],
    labels: List[str],
) -> np.ndarray:
    """Parse optional '--band-offsets' (e.g. '3.15k:-1.0,4k:0.5' or '17:-1.0') into per-band dB array."""
    offsets = np.zeros(len(suffixes), dtype=float)
    if not spec:
        return offsets
    name_to_i = {s.lower(): i for i, s in enumerate(suffixes)}
    for i, lbl in enumerate(labels):
        name_to_i[lbl.lower()] = i
    for raw_item in spec.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if ":" not in item:
            raise ValueError(f"Invalid --band-offsets entry '{item}', expected <band>:<dB>")
        key, val_s = item.split(":", 1)
        key = key.strip().lower()
        val = float(val_s.strip())
        if key in name_to_i:
            idx = name_to_i[key]
        else:
            try:
                idx = int(key)
            except ValueError as exc:
                raise ValueError(f"Unknown band '{key}' in --band-offsets") from exc
            if idx < 0 or idx >= len(suffixes):
                raise ValueError(f"Band index {idx} out of range 0..{len(suffixes) - 1}")
        offsets[idx] = val
    return offsets


class AcousticClassifier(ABC):
    """Abstract interface for per-minute acoustic classifiers (rule-based or future ML)."""

    name: str = "base"

    @abstractmethod
    def predict_minutes(
        self,
        l90_mat: np.ndarray,
        leq_mat: np.ndarray,
        floor_mat: np.ndarray,
        suffixes: List[str],
        ts_dt: Optional[pd.Series] = None,
        band_offsets: Optional[np.ndarray] = None,
    ) -> pd.DataFrame:
        """Return per-minute classification DataFrame with hf_alert, detect_mode, and spectral metrics."""


def _sustained_run_mask(cond: np.ndarray, min_len: int) -> np.ndarray:
    """Return boolean mask marking all minutes belonging to contiguous True runs >= min_len."""
    out = np.zeros(len(cond), dtype=bool)
    run_start: Optional[int] = None
    for idx, val in enumerate(cond):
        if val and run_start is None:
            run_start = idx
        elif not val and run_start is not None:
            if idx - run_start >= min_len:
                out[run_start:idx] = True
            run_start = None
    if run_start is not None and (len(cond) - run_start) >= min_len:
        out[run_start:] = True
    return out


def classify_hallway_inverter_ac(
    l90_mat: np.ndarray,
    leq_mat: np.ndarray,
    ex_mat: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Identify Hallway Inverter A/C and non-stationary transient confounders vs True Burner.

    Rules calibrated from 2026-12-03 (True Burner 12:10-13:55) vs 2026-12-04..06 (Hard Negatives):
      1. 2 kHz PWM harmonic: (l90_2k - l90_2k5) >= +1.8 dB (AC: +1.9..+4.3 dB vs Burner ~+0.8 dB).
      2. Narrow 4 kHz steep drop-off with low 5 kHz shoulder:
         (l90_4k - l90_5k) >= +2.0 dB AND (l90_5k - l90_2k5) <= +1.0 dB
         (Burner is broader: 4k-5k ~+1.1 dB, 5k-2.5k ~+1.95 dB).
      3. Heavy outdoor condenser 63 Hz load: l90_63 > -66.0 dBFS sustained >= 5 min with 4 kHz emergence.
      4. High-crest non-stationary wind/bird/speech bursts: crest_4k > 7.5 dB or crest_2k > 8.5 dB.
    """
    dip_2k_2k5 = l90_mat[:, 15] - l90_mat[:, 16]
    roll_4k_5k = l90_mat[:, 18] - l90_mat[:, 19]
    shoulder_5k_2k5 = l90_mat[:, 19] - l90_mat[:, 16]
    crest_4k = leq_mat[:, 18] - l90_mat[:, 18]
    crest_2k = leq_mat[:, 15] - l90_mat[:, 15]

    ac_pwm_2k = dip_2k_2k5 >= AC_PWM_2K_DIP_DB
    ac_narrow_4k = (roll_4k_5k >= AC_NARROW_4K_ROLL_DB) & (shoulder_5k_2k5 <= AC_NARROW_5K_SHOULDER_MAX_DB)
    ac_63_load = _sustained_run_mask(l90_mat[:, 0] > AC_HEAVY_LOAD_63HZ_DBFS, AC_HEAVY_LOAD_MIN_MINS) & (
        ex_mat[:, 18] >= 4.0
    )
    non_stationary = (crest_4k > BURNER_MAX_CREST_4K_DB) | (crest_2k > BURNER_MAX_CREST_2K_DB)

    is_hallway_ac = (ac_pwm_2k | ac_narrow_4k | ac_63_load) & (ex_mat[:, 18] >= 4.0)
    ac_reject = ac_pwm_2k | ac_narrow_4k | ac_63_load | non_stationary
    hard_ac_reject = ac_pwm_2k | ac_63_load | non_stationary

    reasons: List[str] = []
    for i in range(len(l90_mat)):
        parts: List[str] = []
        if ac_pwm_2k[i]:
            parts.append("ac_pwm_2k")
        if ac_narrow_4k[i]:
            parts.append("ac_narrow_4k")
        if ac_63_load[i]:
            parts.append("ac_63hz_load")
        if non_stationary[i]:
            parts.append("non_stationary_crest")
        reasons.append("+".join(parts) if parts else "none")

    return {
        "ac_pwm_2k": ac_pwm_2k,
        "ac_narrow_4k": ac_narrow_4k,
        "ac_63_load": ac_63_load,
        "non_stationary": non_stationary,
        "is_hallway_ac": is_hallway_ac,
        "ac_reject": ac_reject,
        "hard_ac_reject": hard_ac_reject,
        "ac_reject_reason": np.array(reasons, dtype=object),
    }


def classify_water_sources(
    df: pd.DataFrame,
    l90_mat: np.ndarray,
    ex_mat: np.ndarray,
) -> Dict[str, np.ndarray]:
    """Separate water/weather sources into 3 physical classes (26-band logs):
      - brief_rain: flat broadband lift 800 Hz - 16 kHz, quiet 63 Hz, RH >= 68%
      - hose_carport_wash: low bands quiet, steep HF peaking 12.5-16 kHz > -58.5 dBFS, high variance
      - overflow_basin: low bands quiet, steady rectangular 12.5-16 kHz water shelf (low variance)
    """
    n_rows, n_bands = l90_mat.shape
    zeros = np.zeros(n_rows, dtype=bool)
    if n_bands < 26 or n_rows == 0:
        return {"brief_rain": zeros, "hose_carport_wash": zeros, "overflow_basin": zeros}

    has_env, _, rh_v, _ = extract_valid_env(df)
    if has_env:
        rh_ok = np.isfinite(rh_v) & (rh_v >= RAIN_MIN_RH_PCT)
    else:
        rh_ok = np.zeros(n_rows, dtype=bool)

    s16 = pd.Series(l90_mat[:, 24])
    std16_center = s16.rolling(9, min_periods=3, center=True).std().fillna(0.0).to_numpy(dtype=float)
    std16_left = s16.rolling(5, min_periods=3).std().fillna(np.inf).to_numpy(dtype=float)
    std16_right = s16.iloc[::-1].rolling(5, min_periods=3).std().iloc[::-1].fillna(np.inf).to_numpy(dtype=float)
    # Edge-preserving local plateau std: stays low right up to rectangular step-on / step-off transitions
    std16_plateau = np.minimum(std16_left, std16_right)
    std16_plateau = np.where(np.isfinite(std16_plateau), std16_plateau, std16_center)

    # 1. Brief rain: flat broadband lift across 800 Hz - 16 kHz, low 63 Hz, RH >= 68%
    brief_rain = (
        (ex_mat[:, 11] >= 7.0)
        & (ex_mat[:, 12] >= 7.0)
        & (ex_mat[:, 18] >= 7.0)
        & (ex_mat[:, 20] >= 7.0)
        & (ex_mat[:, 22] >= 6.0)
        & (ex_mat[:, 23] >= 6.0)
        & (ex_mat[:, 24] >= 7.0)
        & (l90_mat[:, 0] < -65.0)
        & (l90_mat[:, 12] < -69.5)
        & (np.abs(l90_mat[:, 23] - l90_mat[:, 12]) <= 5.0)
        & ((l90_mat[:, 24] - l90_mat[:, 12]) <= 9.0)
        & rh_ok
    )

    # 2. Hose carport wash: low bands quiet, steep upward HF slope peaking 12.5-16 kHz with high variance
    hose_carport_wash = (
        (~brief_rain)
        & (l90_mat[:, 0] < -66.0)
        & (l90_mat[:, 12] < -73.0)
        & (ex_mat[:, 20] >= 8.0)
        & (ex_mat[:, 22] >= 8.0)
        & (l90_mat[:, 23] > HOSE_MIN_12K5_DBFS)
        & (l90_mat[:, 24] > HOSE_MIN_16K_DBFS)
        & ((l90_mat[:, 24] - l90_mat[:, 12]) >= 16.0)
        & (std16_center > HOSE_MIN_STD16_DB)
    )

    # 3. Overflow basin: steady rectangular water shelf at 6.3-16 kHz with low plateau variance
    overflow_basin = (
        (~brief_rain)
        & (~hose_carport_wash)
        & (l90_mat[:, 0] < -65.0)
        & (l90_mat[:, 12] < -74.0)
        & (ex_mat[:, 20] >= 4.0)
        & (np.minimum(ex_mat[:, 22], ex_mat[:, 23]) >= 3.0)
        & (ex_mat[:, 24] >= 8.0)
        & (l90_mat[:, 24] <= HOSE_MIN_16K_DBFS)
        & (std16_plateau <= OVERFLOW_MAX_STD16_DB)
    )

    return {
        "brief_rain": brief_rain,
        "hose_carport_wash": hose_carport_wash,
        "overflow_basin": overflow_basin,
    }


class RuleBasedTwinPeakClassifier(AcousticClassifier):
    """Empirical Dual-Path Gas Burner Detector + Hallway Inverter A/C Discriminator (Python v0.5.3-rc)."""

    name: str = "dual_path_twin_peak_ac_guard"

    def predict_minutes(
        self,
        l90_mat: np.ndarray,
        leq_mat: np.ndarray,
        floor_mat: np.ndarray,
        suffixes: List[str],
        ts_dt: Optional[pd.Series] = None,
        band_offsets: Optional[np.ndarray] = None,
    ) -> pd.DataFrame:
        n_rows = l90_mat.shape[0]
        raw_l90_mat = l90_mat - band_offsets[None, :] if band_offsets is not None else l90_mat
        ex = raw_l90_mat - floor_mat

        core_peak_l90 = np.maximum(l90_mat[:, 17], l90_mat[:, 18])
        core_peak_ex = np.maximum(ex[:, 17], ex[:, 18])
        hf_ref_l90 = 0.5 * (l90_mat[:, 22] + l90_mat[:, 23])
        hf_ref_ex = 0.5 * (ex[:, 22] + ex[:, 23])
        hump_vs_hf = core_peak_l90 - hf_ref_l90
        hump_vs_6k3 = core_peak_l90 - l90_mat[:, 20]
        dip_4k_2k5 = l90_mat[:, 18] - l90_mat[:, 16]
        dip_2k_2k5 = l90_mat[:, 15] - l90_mat[:, 16]
        roll_4k_5k = l90_mat[:, 18] - l90_mat[:, 19]

        # Hallway Inverter A/C & non-stationary transient rejection layer
        ac_info = classify_hallway_inverter_ac(l90_mat, leq_mat, ex)
        ac_reject = ac_info["ac_reject"]
        hard_ac_reject = ac_info["hard_ac_reject"]

        # Path A: Clean Gas Burner (burner_clean), gated by ~ac_reject
        raw_clean = (
            (core_peak_ex >= BURNER_MIN_EMERG_DB)
            & (ex[:, 18] >= BURNER_MIN_4K_EMERG_DB)
            & (ex[:, 15] >= BURNER_MIN_2K_EMERG_DB)
            & (dip_4k_2k5 >= BURNER_MIN_DIP_4K_2K5_DB)
            & (roll_4k_5k >= BURNER_MIN_ROLL_4K_5K_DB)
            & (hump_vs_hf >= BURNER_MIN_HUMP_HF_DB)
            & (hump_vs_6k3 >= BURNER_MIN_HUMP_6K3_DB)
            & (hf_ref_ex <= BURNER_MAX_HF_SPRAY_EX_DB)
            & (~ac_reject)
        )

        # Path B: Water-Masked Gas Burner (burner_water_masked), gated by ~ac_reject
        raw_wm = (
            (ex[:, 18] >= BURNER_WM_MIN_4K_EMERG_DB)
            & (ex[:, 15] >= BURNER_WM_MIN_2K_EMERG_DB)
            & (dip_2k_2k5 >= BURNER_WM_MIN_DIP_2K_2K5_DB)
            & (dip_4k_2k5 >= BURNER_WM_MIN_DIP_4K_2K5_DB)
            & (roll_4k_5k >= BURNER_WM_MIN_ROLL_4K_5K_DB)
            & (hump_vs_hf >= BURNER_WM_MIN_HUMP_HF_DB)
            & (hf_ref_ex <= BURNER_WM_MAX_HF_REF_EX_DB)
            & (~ac_reject)
        )

        raw_hits = raw_clean | raw_wm

        alerts = np.zeros(n_rows, dtype=bool)
        detect_modes: List[str] = []
        peak_bands: List[str] = []
        prom_vals = np.zeros(n_rows, dtype=float)
        emerg_vals = np.zeros(n_rows, dtype=float)
        crest_vals = np.zeros(n_rows, dtype=float)
        peak_l90_vals = np.zeros(n_rows, dtype=float)

        consec_mins = 0
        grace_used = 0
        alert_active = False
        last_mode = "none"

        for i in range(n_rows):
            if ts_dt is not None and i > 0:
                dt_min = (ts_dt.iloc[i] - ts_dt.iloc[i - 1]).total_seconds() / 60.0
                if dt_min > 2.5:
                    alert_active = False
                    consec_mins = 0
                    grace_used = 0
                    last_mode = "none"

            if raw_hits[i]:
                consec_mins = min(255, consec_mins + 1)
                grace_used = 0
                last_mode = "clean" if raw_clean[i] else "water_masked"
                if consec_mins >= BURNER_MIN_CONSEC_MINS:
                    alert_active = True
            elif (
                alert_active
                and grace_used < BURNER_GRACE_DIP_MINS
                and core_peak_ex[i] >= BURNER_MIN_EMERG_DB
                and not hard_ac_reject[i]
            ):
                grace_used += 1
            else:
                alert_active = False
                consec_mins = 0
                grace_used = 0
                last_mode = "none"

            dom_b = TARGET_BAND_INDICES[int(np.argmax(ex[i, TARGET_BAND_INDICES]))]
            alerts[i] = alert_active
            detect_modes.append(last_mode if alert_active else "none")
            peak_bands.append(suffixes[dom_b])
            prom_vals[i] = float(hump_vs_hf[i])
            emerg_vals[i] = float(core_peak_ex[i])
            crest_vals[i] = float(leq_mat[i, dom_b] - l90_mat[i, dom_b])
            peak_l90_vals[i] = float(core_peak_l90[i])

        return pd.DataFrame(
            {
                "hf_alert": alerts,
                "detect_mode": detect_modes,
                "raw_burner_clean": raw_clean,
                "raw_burner_wm": raw_wm,
                "raw_burner_hit": raw_hits,
                "hallway_inverter_ac": ac_info["is_hallway_ac"] & (~alerts),
                "ac_reject_reason": ac_info["ac_reject_reason"],
                "hf_band": peak_bands,
                "hf_prom_db": prom_vals,
                "hf_emerg_db": emerg_vals,
                "hf_crest_db": crest_vals,
                "hf_peak_l90": peak_l90_vals,
                "hf_ref_l90": hf_ref_l90,
            }
        )


def detect_hf_minutes(
    l90_mat: np.ndarray,
    leq_mat: np.ndarray,
    floor_mat: np.ndarray,
    suffixes: List[str],
    ts_dt: Optional[pd.Series] = None,
    band_offsets: Optional[np.ndarray] = None,
    classifier: Optional[AcousticClassifier] = None,
) -> pd.DataFrame:
    """Run the configured AcousticClassifier (defaults to RuleBasedTwinPeakClassifier)."""
    clf = classifier if classifier is not None else RuleBasedTwinPeakClassifier()
    return clf.predict_minutes(
        l90_mat=l90_mat,
        leq_mat=leq_mat,
        floor_mat=floor_mat,
        suffixes=suffixes,
        ts_dt=ts_dt,
        band_offsets=band_offsets,
    )


def analyze_local_hf_masking(
    df: pd.DataFrame,
    l90_mat: np.ndarray,
    floor_mat: np.ndarray,
    has_valid_floor: bool = True,
    band_offsets: Optional[np.ndarray] = None,
) -> Tuple[LocalMaskingInfo, np.ndarray]:
    """Placement QA: detect sustained non-target local HF/water masking (>=10 min runs).

    Returns (LocalMaskingInfo, high_local_hf_masking_bool_array).
    """
    n_rows = len(df)
    tag_vec = np.zeros(n_rows, dtype=bool)
    if n_rows == 0 or not has_valid_floor:
        return LocalMaskingInfo(0, 0, 0.0, 0, "", False, []), tag_vec

    raw_l90_mat = l90_mat - band_offsets[None, :] if band_offsets is not None else l90_mat
    ex = raw_l90_mat - floor_mat
    min_hf_ex = np.minimum(ex[:, 22], ex[:, 23])
    non_alert = ~df["hf_alert"].to_numpy(dtype=bool)
    # Require broadband water energy across 6.3 kHz + BOTH 10 kHz & 12.5 kHz so narrowband
    # 10 kHz evening insects (12.5 kHz quiet) and 16 kHz ultrasonic spillover (6.3 kHz quiet)
    # do not trigger false Local HF/Water Masking QA warnings.
    mask = (
        non_alert
        & (ex[:, 20] >= 4.0)
        & ((min_hf_ex > 4.0) | ((ex[:, 20] > MASKING_6K3_EX_DB) & (min_hf_ex > 2.5)))
    )
    total_mins = int(mask.sum())
    if total_mins == 0:
        return LocalMaskingInfo(0, 0, 0.0, 0, "", False, []), tag_vec

    idxs = np.where(mask)[0]
    groups: List[List[int]] = [[int(idxs[0])]]
    for idx in idxs[1:]:
        if idx - groups[-1][-1] <= 2:
            groups[-1].append(int(idx))
        else:
            groups.append([int(idx)])

    ts = df["ts_dt"]
    sustained = [g for g in groups if len(g) >= MASKING_MIN_CONSEC_MINS]
    windows: List[Tuple[str, int]] = []
    for g in sustained:
        tag_vec[g] = True
        w_str = f"{ts.iloc[g[0]].strftime('%H:%M')}–{ts.iloc[g[-1]].strftime('%H:%M')}"
        windows.append((w_str, len(g)))

    continuous_mins = sum(len(g) for g in sustained)
    longest_g = max(groups, key=len)
    longest_len = len(longest_g)
    longest_win = f"{ts.iloc[longest_g[0]].strftime('%H:%M')}–{ts.iloc[longest_g[-1]].strftime('%H:%M')}"
    pct = 100.0 * float(total_mins) / float(max(1, n_rows))
    warn = continuous_mins >= MASKING_MIN_CONSEC_MINS
    info = LocalMaskingInfo(
        total_mins=total_mins,
        continuous_mins=continuous_mins,
        pct_window=pct,
        longest_run_min=longest_len,
        longest_window=longest_win,
        warn=warn,
        windows=windows,
    )
    return info, tag_vec


def detect_outdoor_session(
    df: pd.DataFrame,
    l90_mat: np.ndarray,
) -> OutdoorRegimeInfo:
    """Detect an indoor-to-outdoor relocation/reboot transition in mixed daily logs.

    Checks two physical cues separating a quiet indoor charging prefix (>=30 min)
    from a louder outdoor deployment suffix (>=60 min):
      1. Reboot (uptime_s drop < -30 s) coinciding with acoustic (+4 dB bb_l90 or
         +6 dB 100 Hz), humidity (+12 %RH), or charge->discharge vbat transition.
      2. Continuous move without reboot: >= +6.5 dB step in 100 Hz L90 AND >= +4.5 dB
         step in broadband L90 (or >= +15 %RH + >= +3.5 dB broadband L90).
    """
    n = len(df)
    ts = df["ts_dt"]
    default_info = OutdoorRegimeInfo(
        detected=False,
        start_idx=0,
        start_ts=ts.iloc[0],
        indoor_mins=0,
        reason="full file appears single-regime",
    )
    if n < 90:
        return default_info

    bb = df["bb_l90"].to_numpy(dtype=float) if "bb_l90" in df.columns else np.mean(l90_mat[:, 0:12], axis=1)
    l100 = l90_mat[:, 2]  # 100 Hz band strongly reflects outdoor traffic/ambient vs quiet room
    has_env, _, rh_v, _ = extract_valid_env(df)
    vbat = pd.to_numeric(df["vbat_mv"], errors="coerce").to_numpy(dtype=float) if "vbat_mv" in df.columns else None

    def _charge_to_discharge_note(idx: int) -> str:
        if vbat is None or idx < 30 or (n - idx) < 60:
            return ""
        b_sl = vbat[max(0, idx - 45) : idx]
        a_sl = vbat[idx : min(n, idx + 60)]
        if not (np.isfinite(b_sl).any() and np.isfinite(a_sl).any()):
            return ""
        # Charging/USB-held indoors: flat/rising near >=4080 mV, then discharging outdoors (dropping >=15 mV/hr)
        slope_b = float(b_sl[-1] - b_sl[0])
        slope_a = float(a_sl[-1] - a_sl[0])
        if np.nanmedian(b_sl) >= 4080.0 and slope_b >= -5.0 and slope_a <= -12.0:
            return "chg->dischg"
        return ""

    # Cue 1: Reboot / power-cycle transition (e.g. unplugged from indoor USB charger)
    if "uptime_s" in df.columns:
        up = pd.to_numeric(df["uptime_s"], errors="coerce").to_numpy(dtype=float)
        reboots = np.where(np.diff(up) < -30.0)[0] + 1
        for r_idx in reboots:
            if r_idx < 30 or (n - r_idx) < 60:
                continue
            b_sl = slice(max(0, r_idx - 30), r_idx)
            a_sl = slice(r_idx, min(n, r_idx + 30))
            d_bb = float(np.median(bb[a_sl]) - np.median(bb[b_sl]))
            d_100 = float(np.median(l100[a_sl]) - np.median(l100[b_sl]))
            d_rh = (
                float(np.nanmedian(rh_v[a_sl]) - np.nanmedian(rh_v[b_sl]))
                if has_env and np.isfinite(rh_v[b_sl]).any() and np.isfinite(rh_v[a_sl]).any()
                else 0.0
            )
            chg_note = _charge_to_discharge_note(int(r_idx))
            if d_bb >= 4.0 or d_100 >= 6.0 or d_rh >= 12.0:
                parts = [f"reboot@+{d_bb:.1f}dB bb", f"+{d_100:.1f}dB 100Hz"]
                if has_env and d_rh >= 8.0:
                    parts.append(f"+{d_rh:.0f}%RH")
                if chg_note:
                    parts.append(chg_note)
                return OutdoorRegimeInfo(
                    detected=True,
                    start_idx=int(r_idx),
                    start_ts=ts.iloc[int(r_idx)],
                    indoor_mins=int(r_idx),
                    reason=", ".join(parts),
                )

    # Cue 2: Continuous relocation without reboot (search early/morning portion up to 75% of file)
    win = 15
    s_l100 = pd.Series(l100).rolling(win, min_periods=win).median()
    s_bb = pd.Series(bb).rolling(win, min_periods=win).median()
    jump_100 = (s_l100.shift(-win) - s_l100).to_numpy(dtype=float)
    jump_bb = (s_bb.shift(-win) - s_bb).to_numpy(dtype=float)

    search_lo = 30
    search_hi = min(n - 60, int(n * 0.75))
    if search_hi <= search_lo:
        return default_info

    best_i = -1
    best_score = -1.0
    for i in range(search_lo, search_hi):
        if not (np.isfinite(jump_100[i]) and np.isfinite(jump_bb[i])):
            continue
        if ts.iloc[i].hour >= 14:
            continue
        d_rh = 0.0
        if has_env:
            rh_b = rh_v[max(0, i - win) : i + 1]
            rh_a = rh_v[i + 1 : min(n, i + 1 + win)]
            if np.isfinite(rh_b).any() and np.isfinite(rh_a).any():
                d_rh = float(np.nanmedian(rh_a) - np.nanmedian(rh_b))
        acoustic_hit = (jump_100[i] >= 6.5) and (jump_bb[i] >= 4.5) and (float(s_l100.iloc[i]) <= -72.0)
        env_hit = (d_rh >= 15.0) and (jump_bb[i] >= 3.5)
        if acoustic_hit or env_hit:
            score = jump_100[i] + jump_bb[i] + (0.3 * max(0.0, d_rh))
            if score > best_score:
                best_score = score
                best_i = i

    if best_i < 0:
        return default_info

    bb_before = float(np.median(bb[max(0, best_i - 20) : best_i + 1]))
    bb_after = float(np.median(bb[best_i + 1 : min(n, best_i + 25)]))
    mid_bb = 0.5 * (bb_before + bb_after)
    refined = best_i + 1
    for k in range(max(search_lo, best_i - 5), min(n - 60, best_i + win + 2)):
        if bb[k] >= mid_bb and (k + 1 < n and bb[k + 1] >= mid_bb - 1.0):
            refined = k
            break

    d_100_final = float(np.median(l100[refined : min(n, refined + 30)]) - np.median(l100[max(0, refined - 30) : refined]))
    d_bb_final = float(np.median(bb[refined : min(n, refined + 30)]) - np.median(bb[max(0, refined - 30) : refined]))
    d_bb_sustained = float(np.median(bb[refined : min(n, refined + 60)]) - np.median(bb[max(0, refined - 30) : refined]))
    # Guard against temporary outdoor spikes (e.g. grass trimmer on all-outdoor logs) that revert within 60 min
    if d_bb_sustained < 3.0:
        return default_info
    chg_note = _charge_to_discharge_note(int(refined))
    parts = [f"+{d_bb_final:.1f}dB bb", f"+{d_100_final:.1f}dB 100Hz"]
    if chg_note:
        parts.append(chg_note)
    return OutdoorRegimeInfo(
        detected=True,
        start_idx=int(refined),
        start_ts=ts.iloc[int(refined)],
        indoor_mins=int(refined),
        reason=f"regime jump ({', '.join(parts)})",
    )


def select_quiet_baseline(
    ts: pd.Series,
    l90_mat: np.ndarray,
    la90_vec: np.ndarray,
    baseline_arg: Optional[str],
    allowed_mask: Optional[np.ndarray] = None,
) -> Tuple[np.ndarray, float, str]:
    """Select quiet baseline spectrum (explicit HH:MM-HH:MM or auto 30m quietest inside allowed_mask)."""
    hm = ts.dt.strftime("%H:%M")
    if baseline_arg:
        parts = baseline_arg.split("-")
        if len(parts) != 2:
            raise ValueError(f"Invalid --baseline '{baseline_arg}', expected HH:MM-HH:MM")
        s_hm, e_hm = parts[0].strip(), parts[1].strip()
        mask = (hm >= s_hm) & (hm <= e_hm)
        if not mask.any():
            raise ValueError(f"Baseline window {baseline_arg} matched 0 rows")
        label = f"{s_hm}–{e_hm}"
        return np.median(l90_mat[mask], axis=0), float(np.median(la90_vec[mask])), label

    if allowed_mask is not None and np.any(allowed_mask):
        idx_map = np.where(allowed_mask)[0]
        sub_l90 = l90_mat[idx_map]
        sub_la90 = la90_vec[idx_map]
        sub_ts = ts.iloc[idx_map].reset_index(drop=True)
        suffix_lbl = "auto outdoor"
    else:
        sub_l90 = l90_mat
        sub_la90 = la90_vec
        sub_ts = ts.reset_index(drop=True)
        suffix_lbl = "auto"

    # Score 30-min outdoor windows prioritizing quiet target bands (2-5 kHz + 4 kHz) alongside
    # upper HF & LA90, while excluding windows with residual burner shape (4k - 2.5k > 1.5 dB),
    # narrowband 6.3 kHz insects, 16-20 kHz ultrasonic chorus, or power-off gaps.
    target_2_5k = np.mean(sub_l90[:, 15:20], axis=1)
    upper_hf = np.mean(sub_l90[:, 20:24], axis=1)
    score_1m = (0.50 * target_2_5k) + (0.25 * sub_l90[:, 18]) + (0.15 * upper_hf) + (0.10 * sub_la90)
    dip_4k_2k5 = sub_l90[:, 18] - sub_l90[:, 16]
    prom_6k3 = sub_l90[:, 20] - 0.5 * (sub_l90[:, 19] + sub_l90[:, 21])
    if sub_l90.shape[1] >= 26:
        hf_ref_l90 = 0.5 * (sub_l90[:, 22] + sub_l90[:, 23])
        ultra_prom = np.maximum(sub_l90[:, 24], sub_l90[:, 25]) - hf_ref_l90
    else:
        ultra_prom = np.zeros(len(score_1m), dtype=float)

    win = min(30, len(score_1m))
    roll_score = pd.Series(score_1m).rolling(win, min_periods=win).mean()
    roll_dip = pd.Series(dip_4k_2k5).rolling(win, min_periods=win).median()
    roll_6k3 = pd.Series(prom_6k3).rolling(win, min_periods=win).median()
    roll_ultra = pd.Series(ultra_prom).rolling(win, min_periods=win).median()
    # Reject 30-row windows that span a large power-off gap (> 45 min elapsed for 30 rows)
    ts_sec = sub_ts.astype("int64") / 1e9
    win_span_min = (ts_sec - ts_sec.shift(win - 1)) / 60.0
    no_gap = win_span_min.isna() | (win_span_min <= (win + 15.0))

    valid_strict = (
        roll_score.notna()
        & no_gap
        & (roll_dip <= 1.5)
        & (roll_6k3 <= 2.0)
        & (roll_ultra <= 10.0)
    )
    valid_mid = roll_score.notna() & no_gap & (roll_dip <= 1.5) & (roll_6k3 <= 2.5)
    valid_win = roll_score.notna() & (roll_dip <= 1.5)
    if valid_strict.any():
        end_idx = int(roll_score.where(valid_strict).idxmin())
    elif valid_mid.any():
        end_idx = int(roll_score.where(valid_mid).idxmin())
    elif valid_win.any():
        end_idx = int(roll_score.where(valid_win).idxmin())
    elif roll_score.notna().any():
        end_idx = int(roll_score.idxmin())
    else:
        end_idx = int(np.argmin(score_1m))
    start_idx = max(0, end_idx - win + 1)
    sl = slice(start_idx, end_idx + 1)
    label = f"{sub_ts.iloc[start_idx].strftime('%H:%M')}–{sub_ts.iloc[end_idx].strftime('%H:%M')} ({suffix_lbl})"
    return np.median(sub_l90[sl], axis=0), float(np.median(sub_la90[sl])), label


def cluster_hf_episodes(
    df: pd.DataFrame,
    l90_mat: np.ndarray,
    quiet_vec: np.ndarray,
    quiet_la90: float,
    suffixes: List[str],
    gap_bridge_min: int = 3,
) -> List[HfEpisode]:
    """Group detected HF alert minutes into episodes, bridging gaps <= gap_bridge_min."""
    alert_idx = np.where(df["hf_alert"].to_numpy())[0]
    if len(alert_idx) == 0:
        return []

    groups: List[List[int]] = [[int(alert_idx[0])]]
    for idx in alert_idx[1:]:
        prev_idx = groups[-1][-1]
        dt_min = (df["ts_dt"].iloc[idx] - df["ts_dt"].iloc[prev_idx]).total_seconds() / 60.0
        if dt_min <= (gap_bridge_min + 1.1):
            groups[-1].append(int(idx))
        else:
            groups.append([int(idx)])

    band_to_i = {s: i for i, s in enumerate(suffixes)}
    episodes: List[HfEpisode] = []
    for ep_num, idxs in enumerate(groups, start=1):
        i0, i1 = idxs[0], idxs[-1]
        ts0, ts1 = df["ts_dt"].iloc[i0], df["ts_dt"].iloc[i1]
        span_min = int(round((ts1 - ts0).total_seconds() / 60.0)) + 1

        sub = df.iloc[idxs]
        dom_band = str(sub["hf_band"].mode().iloc[0])
        b_idx = band_to_i[dom_band]
        modes = sub["detect_mode"].tolist() if "detect_mode" in sub.columns else ["clean"] * len(idxs)
        n_clean = sum(1 for m in modes if m == "clean")
        n_wm = sum(1 for m in modes if m == "water_masked")
        if n_clean > 0 and n_wm > 0:
            ep_mode = "mixed"
        elif n_wm > 0:
            ep_mode = "water_masked"
        else:
            ep_mode = "clean"

        dom_l90 = l90_mat[idxs, b_idx]
        dom_delta = dom_l90 - quiet_vec[b_idx]
        ep_delta_la90 = float(np.median(df["la90_eff"].iloc[idxs]) - quiet_la90)

        episodes.append(
            HfEpisode(
                episode_id=ep_num,
                start_ts=ts0,
                end_ts=ts1,
                span_min=span_min,
                active_min=len(idxs),
                detect_mode=ep_mode,
                clean_min=n_clean,
                water_masked_min=n_wm,
                dominant_band=dom_band,
                max_l90=float(np.max(sub["hf_peak_l90"])),
                mean_l90=float(np.mean(sub["hf_peak_l90"])),
                max_delta_quiet_db=float(np.max(dom_delta)),
                max_prom_db=float(np.max(sub["hf_prom_db"])),
                mean_crest_db=float(np.mean(sub["hf_crest_db"])),
                delta_la90_dba=ep_delta_la90,
            )
        )
    return episodes


def find_rejected_clusters(
    df: pd.DataFrame,
    l90_mat: np.ndarray,
    floor_mat: np.ndarray,
    quiet_vec: np.ndarray,
    suffixes: List[str],
    has_valid_floor: bool = True,
    band_offsets: Optional[np.ndarray] = None,
) -> List[RejectedCluster]:
    """Classify non-target confounder clusters rejected by the 2-5 kHz burner detector."""
    delta_mat = l90_mat - quiet_vec
    raw_l90_mat = l90_mat - band_offsets[None, :] if band_offsets is not None else l90_mat
    ex = (raw_l90_mat - floor_mat) if has_valid_floor else delta_mat
    non_alert = ~df["hf_alert"].to_numpy()
    ts = df["ts_dt"]
    n_bands = l90_mat.shape[1]

    core_peak_l90 = np.maximum(l90_mat[:, 17], l90_mat[:, 18])
    hf_ref_l90 = 0.5 * (l90_mat[:, 22] + l90_mat[:, 23])
    hf_ref_ex = 0.5 * (ex[:, 22] + ex[:, 23])

    # 1. Nighttime 8 kHz insect tones (crickets)
    prom_8k = l90_mat[:, 21] - 0.5 * (l90_mat[:, 20] + l90_mat[:, 22])
    cricket_8k_mask = non_alert & (ex[:, 21] >= 4.5) & (prom_8k >= 3.0)

    # 2. Evening 16-20 kHz ultrasonic events / Inverter PWM carrier (26-band logs only)
    # Tightened to >=18 dB emergence and >=14 dB prominence over 10-12.5 kHz so daytime
    # overflow basin / water spray (+12..13 dB @ 16 kHz) stays exclusively in the Water lane.
    if n_bands >= 26:
        ultra_ex = np.maximum(ex[:, 24], ex[:, 25])
        ultra_delta = np.maximum(delta_mat[:, 24], delta_mat[:, 25])
        ultra_l90 = np.maximum(l90_mat[:, 24], l90_mat[:, 25])
        ultra_mask = (
            non_alert
            & (ultra_ex >= 18.0)
            & (ultra_delta >= 10.0)
            & ((ultra_l90 - hf_ref_l90) >= 14.0)
        )
    else:
        ultra_mask = np.zeros(len(df), dtype=bool)

    # 3. 3-Class Water / Weather Source Taxonomy (brief_rain / hose_carport_wash / overflow_basin)
    #    plus generic fallback for remaining broadband water minutes (strictly excludes hf_alert/Path B)
    water_sub = classify_water_sources(df, l90_mat, ex)
    rain_mask = non_alert & water_sub["brief_rain"]
    hose_mask = non_alert & water_sub["hose_carport_wash"]
    overflow_mask = non_alert & water_sub["overflow_basin"]

    min_hf_ex = np.minimum(ex[:, 22], ex[:, 23])
    water_generic_mask = (
        non_alert
        & (~rain_mask)
        & (~hose_mask)
        & (~overflow_mask)
        & (min_hf_ex >= 3.0)
        & (ex[:, 20] >= 4.0)
        & ((core_peak_l90 - l90_mat[:, 20]) < 1.5)
    )

    # 4. Hallway Inverter A/C (2 kHz PWM / narrow 4 kHz / sustained 63 Hz outdoor condenser load)
    if "hallway_inverter_ac" in df.columns:
        hallway_ac_mask = non_alert & df["hallway_inverter_ac"].to_numpy(dtype=bool)
    else:
        dip_2k = l90_mat[:, 15] - l90_mat[:, 16]
        roll_45 = l90_mat[:, 18] - l90_mat[:, 19]
        sh_5k = l90_mat[:, 19] - l90_mat[:, 16]
        sust_63 = _sustained_run_mask(l90_mat[:, 0] > AC_HEAVY_LOAD_63HZ_DBFS, AC_HEAVY_LOAD_MIN_MINS)
        hallway_ac_mask = (
            non_alert
            & (ex[:, 18] >= 4.0)
            & (
                (dip_2k >= AC_PWM_2K_DIP_DB)
                | ((roll_45 >= AC_NARROW_4K_ROLL_DB) & (sh_5k <= AC_NARROW_5K_SHOULDER_MAX_DB))
                | sust_63
            )
        )

    # 5. Low-frequency traffic / A/C / pump machinery (63-250 Hz dominant — true multi-label,
    # allowed to co-occur with Water so late-night A/C shows alongside continuous overflow basin)
    lf_max_delta = np.max(delta_mat[:, 0:7], axis=1)
    lf_mask = non_alert & (lf_max_delta >= 6.5)

    clusters: List[RejectedCluster] = []

    def extract(mask: np.ndarray, category: str, band_slice: slice, min_len: int) -> None:
        idxs = np.where(mask)[0]
        if len(idxs) == 0:
            return
        groups: List[List[int]] = [[int(idxs[0])]]
        for idx in idxs[1:]:
            prev_i = groups[-1][-1]
            dt_m = (ts.iloc[idx] - ts.iloc[prev_i]).total_seconds() / 60.0
            if (idx - prev_i <= 3) and (dt_m <= 3.5):
                groups[-1].append(int(idx))
            else:
                groups.append([int(idx)])
        for g in groups:
            if len(g) < min_len:
                continue
            sub_delta = delta_mat[g, :]
            rel_band = band_slice.start + int(np.argmax(np.max(sub_delta[:, band_slice], axis=0)))
            clusters.append(
                RejectedCluster(
                    category=category,
                    start_ts=ts.iloc[g[0]],
                    end_ts=ts.iloc[g[-1]],
                    minutes=len(g),
                    peak_band=suffixes[rel_band],
                    max_delta_quiet_db=float(np.max(sub_delta[:, rel_band])),
                    median_prom_db=float(np.median(df["hf_prom_db"].iloc[g])),
                    median_crest_db=float(np.median(df["hf_crest_db"].iloc[g])),
                )
            )

    extract(hallway_ac_mask, "Hallway Inverter A/C (2k/4k PWM / 63Hz Load)", slice(15, 20), min_len=3)
    extract(cricket_8k_mask, "Nighttime 8 kHz Insect Tones (Crickets)", slice(21, 22), min_len=5)
    if n_bands >= 26:
        extract(ultra_mask, "Evening 16–20 kHz Ultrasonic Events", slice(24, 26), min_len=3)
        extract(rain_mask, "Water: Brief Rain (1k–16k Flat + RH)", slice(12, 25), min_len=2)
        extract(hose_mask, "Water: Hose Carport Wash (12.5–16k Var)", slice(22, 25), min_len=2)
        extract(overflow_mask, "Water: Overflow Basin (16k Steady)", slice(20, 25), min_len=5)
    extract(water_generic_mask, "Broadband Water Spray / Fountain / Hose", slice(20, 24), min_len=2)
    extract(lf_mask, "Low-Freq Traffic / A/C / Pump (63–250 Hz)", slice(0, 7), min_len=5)
    clusters.sort(key=lambda c: c.start_ts)
    return clusters


def merge_rejected_clusters(
    clusters: List[RejectedCluster],
    max_gap_min: int = 20,
    blocked_ts: Optional[pd.Series] = None,
) -> List[RejectedCluster]:
    """Merge nearby rejected clusters of the same category without bridging across active target alerts."""
    if not clusters:
        return []
    by_cat: Dict[str, List[RejectedCluster]] = {}
    for cl in clusters:
        by_cat.setdefault(cl.category, []).append(cl)

    has_blocked = blocked_ts is not None and len(blocked_ts) > 0
    merged_all: List[RejectedCluster] = []
    for cat, items in by_cat.items():
        items.sort(key=lambda c: c.start_ts)
        cur = items[0]
        cur_prom_w = cur.median_prom_db * cur.minutes
        cur_crest_w = cur.median_crest_db * cur.minutes
        for nxt in items[1:]:
            gap = (nxt.start_ts - cur.end_ts).total_seconds() / 60.0
            crosses_target = False
            if has_blocked and gap <= max_gap_min:
                crosses_target = bool(((blocked_ts > cur.end_ts) & (blocked_ts < nxt.start_ts)).any())
            if gap <= max_gap_min and not crosses_target:
                total_min = cur.minutes + nxt.minutes
                cur_prom_w += nxt.median_prom_db * nxt.minutes
                cur_crest_w += nxt.median_crest_db * nxt.minutes
                peak_band = nxt.peak_band if nxt.max_delta_quiet_db > cur.max_delta_quiet_db else cur.peak_band
                cur = RejectedCluster(
                    category=cat,
                    start_ts=cur.start_ts,
                    end_ts=max(cur.end_ts, nxt.end_ts),
                    minutes=total_min,
                    peak_band=peak_band,
                    max_delta_quiet_db=max(cur.max_delta_quiet_db, nxt.max_delta_quiet_db),
                    median_prom_db=cur_prom_w / total_min,
                    median_crest_db=cur_crest_w / total_min,
                    sub_count=cur.sub_count + nxt.sub_count,
                )
            else:
                merged_all.append(cur)
                cur = nxt
                cur_prom_w = cur.median_prom_db * cur.minutes
                cur_crest_w = cur.median_crest_db * cur.minutes
        merged_all.append(cur)

    merged_all.sort(key=lambda c: (c.start_ts, c.category))
    return merged_all
