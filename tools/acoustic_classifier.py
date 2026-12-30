#!/usr/bin/env python3
"""
NoiseEventLogger — Modular Acoustic Classification Core (SSoT v3.7)

Decouples acoustic signal classification, indoor/outdoor regime detection,
quiet-baseline selection (with 15th-percentile insect anchoring), episode
clustering, confounder rejection, and Placement QA (Own Pump + Fountain/Wind +
AC Masking) from plotting/reporting so a future ML model (e.g., scikit-learn /
ONNX / TFLite) can plug in cleanly via `AcousticClassifier`.

Classifier v3.7 SSoT (Mode C Mild/Low + AC-Masking-Aware + Day Low-Fire +
Context-Gated Fountain-Aware + Own-Pump + Rain-Aware + Night Quiet Mode A)
maintains 100% bit-exact parity with the Web Cloud Viewer (`web/index.html`).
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

# Dual-Mode Gas Burner Detector v3.2 Constants (SSoT aligned across Python / Web JS / ESP32 config.h)
# Insect-immune 4 kHz prominence: prom_4k = l90_4k - 0.5 * (l90_2k5 + l90_10k)
# (excludes 12.5k / 16k / 20k so nighttime insect spillover never degrades 4 kHz score)
# 10 kHz cleaning/water background guard: l90_10k <= -80.0 dBFS (@ +33 dB)
BURNER_MAX_10K_DBFS = -80.0         # Reject elevated 10 kHz water/domestic cleaning floor

MODE_A_MIN_4K_DBFS = -81.8          # Mode A (Simmer/Mid Twin-Peak): l90_4k >= -81.8 dBFS (@ +33 dB)
MODE_A_MIN_D4_25_DB = 2.5           # Mode A: l90_4k - l90_2k5 >= 2.5 dB
MODE_A_MIN_PROM_4K_DB = 2.0         # Mode A: prom_4k >= 2.0 dB
MODE_A_MIN_D2_25_DB = 1.0           # Mode A: l90_2k - l90_2k5 >= 1.0 dB (no crest_4k cap in Mode A)

MODE_B_MIN_4K_DBFS = -76.5          # Mode B1 (High-fire Narrow Peak): l90_4k >= -76.5 dBFS (@ +33 dB)
MODE_B_MIN_D4_25_DB = 5.0           # Mode B1: l90_4k - l90_2k5 >= 5.0 dB
MODE_B_MIN_PROM_4K_DB = 5.0         # Mode B1: prom_4k >= 5.0 dB
MODE_B_MIN_ROLL_4K_5K_DB = 1.8      # Mode B1: l90_4k - l90_5k >= 1.8 dB (rejects 3.15k-5k dawn birds)
MODE_B_MIN_DIFF_4K_3K15_DB = 1.5    # Mode B1: l90_4k - l90_3k15 >= 1.5 dB
MODE_B_MAX_CREST_4K_DB = 5.5        # Mode B1: crest_4k <= 5.5 dB
MODE_B_MAX_CREST_5K_DB = 5.0        # Mode B1: crest_5k <= 5.0 dB

# Mode B2 (Broadband Daytime 2k+4k) & B3 (Sustained High-Fire Roar) — causal 5-min trailing median
# Immune to daytime 2.5 kHz fill-in / domestic appliance overlap; requires quiet 63 Hz (<= -64 dBFS)
MODE_B_MEDIAN_WIN = 5               # Causal trailing median window (min_periods=3)
MODE_B_MEDIAN_MIN_PERIODS = 3
MODE_B_MAX_63_DBFS = -64.0          # Reject diesel truck / heavy motor idle at 63 Hz

MODE_B_BROAD_MIN_4K_DBFS = -81.6    # Mode B2 (Broadband Daytime): s4k >= -81.6 dBFS
MODE_B_BROAD_MIN_2K_DBFS = -83.3    # Mode B2: s2k >= -83.3 dBFS
MODE_B_BROAD_MIN_4K_10K_DB = 3.0    # Mode B2: s4k - s10k >= 3.0 dB
MODE_B_BROAD_MIN_2K_10K_DB = 1.5    # Mode B2: s2k - s10k >= 1.5 dB
MODE_B_BROAD_MIN_4K_1K6_DB = 1.2    # Mode B2: s4k - s1k6 >= 1.2 dB (rejects flat traffic)
MODE_B_BROAD_MIN_4K_2K_DB = 0.8     # Mode B2: s4k - s2k >= 0.8 dB
MODE_B_BROAD_MAX_CREST_4K_DB = 6.0  # Mode B2: median crest_4k <= 6.0 dB

MODE_B_ROAR_MIN_4K_DBFS = -77.5     # Mode B3 (Sustained Daytime Roar): s4k >= -77.5 dBFS
MODE_B_ROAR_MIN_2K_DBFS = -83.1     # Mode B3: s2k >= -83.1 dBFS
MODE_B_ROAR_MIN_4K_10K_DB = 5.5     # Mode B3: s4k - s10k >= 5.5 dB
MODE_B_ROAR_MIN_4K_6K3_DB = 1.8     # Mode B3: s4k - s6k3 >= 1.8 dB
MODE_B_ROAR_MAX_CREST_4K_DB = 5.5   # Mode B3: median crest_4k <= 5.5 dB

PERSIST_MIN_HITS = 3                # Confirm Mode A / B1 when hits >= 3 minutes
PERSIST_BROAD_MIN_HITS = 6          # Confirm Mode B2 (Broadband Daytime) when hits >= 6 minutes
PERSIST_ROAR_MIN_HITS = 7           # Confirm Mode B3 (Sustained Roar) when hits >= 7 minutes
PERSIST_MAX_GAP_MINS = 2            # Allow up to 2-min gap from passing vehicles (never bridges hard_reject)

# Classifier v3.7 SSoT Constants (Mode C Mild/Low + AC-Masking-Aware + Day Low-Fire + Context-Gated Fountain-Aware + Own-Pump + Rain-Aware + Night Quiet Mode A; 100% parity with web/index.html)
V35_EPS = 1e-6                      # Float-safe epsilon for v3.5/v3.6/v3.7 threshold comparisons
V33_QUIET_WIN_ROWS = 30             # Lowest rolling 30-row median of (l90_1k + l90_4k + l90_10k) / 3
V33_INSECT_QUANTILE = 0.15          # Quantile anchor for 8k, 16k, 20k insect-prone bands

# 1. Rain / Heavy Spray (checked BEFORE Own Pump)
V33_RAIN_MIN_RH_PCT = 92.0
V33_RAIN_MIN_DL10K_DB = 5.0
V33_RAIN_MAX_R4_10_RH_DB = 2.0
V33_RAIN_MIN_10K_DBFS = -73.0
V33_RAIN_MAX_R4_10_HF_DB = 2.5
V33_RAIN_MIN_D4K_DB = 2.8

# 2. Own Water Pump (Core + 5-row neighbor bridge + persistFilter(3, 2))
V33_PUMP_MIN_DL1K_DB = 4.5
V33_PUMP_MIN_DL2K_DB = 5.5
V33_PUMP_MIN_DL4K_DB = 5.5
V33_PUMP_MIN_DL10K_DB = 5.0
V33_PUMP_MIN_4K_DBFS = -80.5
V33_PUMP_MAX_4K_DBFS = -73.0
V33_PUMP_MAX_R4_10_DB = 1.8
V33_PUMP_MIN_6K3_OVER_4K_DB = 0.3
V33_PUMP_MAX_D4K_DB = 2.6
V33_PUMP_MAX_D10K_DB = 3.0
V33_PUMP_BRIDGE_MIN_NEIGHBORS = 3
V33_PUMP_BRIDGE_MIN_DL10K_DB = 4.5
V33_PUMP_BRIDGE_MAX_R4_10_DB = 2.0
V33_PUMP_BRIDGE_MIN_DL4K_DB = 5.0
V33_PUMP_MIN_RUN = 3
V33_PUMP_MAX_GAP = 2

# 3. Burner Mode A (Resonant 2k+4k, Fountain-Invariant, persistFilter(4, 3))
V33_MODE_A_MIN_R2_25_DB = 0.9
V33_MODE_A_MIN_R4_25_DB = 2.2
V33_MODE_A_MIN_R4_5_DB = 0.8
V33_MODE_A_MIN_R4_10_DB = 0.7
V33_MODE_A_MIN_4K_DBFS = -81.5
V33_MODE_A_MAX_D2K_DB = 4.5
V33_MODE_A_MAX_D4K_DB = 6.5
V33_MODE_A_DEV_MIN_R2_25_DB = 0.4
V33_MODE_A_DEV_MIN_R4_25_DB = 2.0
V33_MODE_A_MIN_RUN = 4
V33_MODE_A_MAX_GAP = 3

# 3b. Burner Mode A — Night Quiet Branch (v3.4 SSoT: 21:00-05:59 quiet ambient M-shape)
V34_MODE_A_NQ_START_HR = 21
V34_MODE_A_NQ_END_HR = 6
V34_MODE_A_NQ_MAX_5K_DBFS = -84.0
V34_MODE_A_NQ_MAX_10K_DBFS = -84.0
V34_MODE_A_NQ_MIN_4K_DBFS = -84.5
V34_MODE_A_NQ_MIN_DL4K_DB = 2.5
V34_MODE_A_NQ_MIN_R2_25_DB = 0.9
V34_MODE_A_NQ_MIN_R4_25_DB = 1.0
V34_MODE_A_NQ_MIN_R4_5_DB = 1.2
V34_MODE_A_NQ_MIN_R4_10_DB = 1.5
V34_MODE_A_NQ_MAX_D2K_DB = 4.5
V34_MODE_A_NQ_MAX_D4K_DB = 5.5

# 3c. Burner Mode A — Daytime Low-Fire Branch (v3.5 SSoT: clean ambient dl_10k < 2.0 - EPS)
V35_DAY_LF_MIN_4K_DBFS = -82.0
V35_DAY_LF_MIN_DL4K_DB = 5.0
V35_DAY_LF_STRICT_MIN_R2_25_DB = 1.0
V35_DAY_LF_STRICT_MIN_R4_25_DB = 1.2
V35_DAY_LF_STRICT_MIN_R4_5_DB = 1.5
V35_DAY_LF_STRICT_MIN_R4_10_DB = 3.0
V35_DAY_LF_STRICT_MAX_D2K_DB = 4.5
V35_DAY_LF_STRICT_MAX_D4K_DB = 6.0
V35_DAY_LF_WEAK2K_MIN_R2_25_DB = 0.5
V35_DAY_LF_WEAK2K_MIN_R4_25_DB = 1.2
V35_DAY_LF_WEAK2K_MIN_R4_5_DB = 1.8
V35_DAY_LF_WEAK2K_MIN_R4_10_DB = 3.5
V35_DAY_LF_WEAK2K_MAX_D2K_DB = 5.0
V35_DAY_LF_WEAK2K_MAX_D4K_DB = 6.5

# 3d. Burner Mode A — Context-Gated Fountain-Aware Low-Fire Branch (v3.5 SSoT Variant F2: +/- 20 min)
V35_FNT_LF_MAX_DL10K_DB = 5.0
V35_FNT_LF_MIN_DL4K_DB = 5.5
V35_FNT_LF_MIN_R4_63_DB = -0.2
V35_FNT_LF_MIN_R4_5_DB = 1.4
V35_FNT_LF_MIN_R4_25_DB = 1.0
V35_FNT_LF_MIN_R2_25_DB = 0.2
V35_FNT_LF_MIN_R4_10_DB = 2.5
V35_FNT_LF_MAX_D4K_DB = 6.5
V35_FNT_LF_CTX_MINS = 20.0

# 3e. Burner Mode A — AC-Masking-Aware Recovery Branch (v3.6 SSoT: resilient to 63 Hz - 1.6 kHz AC energy)
V36_AC_MIN_LF_MEAN_DB = 4.0         # (dl_63 + dl_125 + dl_250 + dl_500 + dl_1k) / 5.0 >= 4.0 dB
V36_AC_MIN_DL1K_DB = 5.0            # dl_1k >= 5.0 dB
V36_AC_MAX_DL6K3_DB = 3.0           # dl_6k3 <= 3.0 dB (AC rolls off monotonically above 1 kHz)
V36_AC_MIN_DL4K_DB = 4.0            # dl_4k >= 4.0 dB
V36_AC_MIN_P4K_NARROW_DB = 1.2      # dl_4k - 0.5 * (dl_3k15 + dl_5k) >= 1.2 dB
V36_AC_MIN_P4K_6K3_DB = 2.5         # dl_4k - dl_6k3 >= 2.5 dB
V36_AC_MIN_DROP_2K_2K5_DB = 1.0     # dl_2k - dl_2k5 >= 1.0 dB (does not rely on dl_1k6)

# 3f. Burner Mode C — Mild / Low Continuous Simmer (v3.7 SSoT; separate from Mode A+B nuisance total)
V37_MODE_C_MIN_DL4K_DB = 2.5        # delta_l90_4k >= 2.5 dB
V37_MODE_C_MIN_DL4K_10K_DB = 1.8    # (delta_l90_4k - delta_l90_10k) >= 1.8 dB
V37_MODE_C_MIN_PROM_4K_DB = 0.6     # prom_4k (hf_prom_db) >= 0.6 dB
V37_MODE_C_MAX_DL10K_DB = 2.5       # delta_l90_10k <= 2.5 dB (never filter on 8 kHz to stay cricket-immune)
V37_MODE_C_MAX_D4K_DB = 4.0         # (leq_4k - l90_4k) <= 4.0 dB (rejects impacts / birds)
V37_MODE_C_MIN_RUN = 3              # >= 3 consecutive minutes (may chain seamlessly with Mode A / Mode B)

# 4. Burner Mode B (High-Fire / Broad 3.15k-5k, Fountain-Aware + Dawn Guard, persistFilter(3, 2))
MODE_B_MIN_RUN = 3
V33_MODE_B_MAX_GAP = 2
V33_MODE_B_MIN_4K_DBFS = -78.8
V33_MODE_B_MIN_R4_10_DB = 4.0
V33_MODE_B_MIN_R4_25_DB = 3.2
V33_MODE_B_MIN_R4_63_DB = 0.5
V33_MODE_B_ALT_R4_10_DB = 5.5
V33_MODE_B_DAWN_START_HR = 6
V33_MODE_B_DAWN_END_HR = 8
V33_MODE_B_DAWN_MAX_CREST_DB = 4.2

# 5-6. Fountain & Nocturnal Insect thresholds
V33_FOUNTAIN_MIN_DL10K_DB = 2.0
V33_INSECT_MIN_DL16_20_DB = 10.0
V33_INSECT_MIN_DL8K_DB = 4.0
V33_INSECT_MIN_8K_4K_DB = 3.0

# Recurring Domestic Cleaning Window (Saturday 08:30-13:00 local) — report tag only (prevents ML overfitting)
DOMESTIC_CLEANING_WEEKDAY = 5       # Monday=0 .. Saturday=5
DOMESTIC_CLEANING_START_HM = "08:30"
DOMESTIC_CLEANING_END_HM = "13:00"

# Physical Hard Negative Rejectors (calibrated to 0 FP across 2026-12-10..19)
HN_RAIN_MIN_RH_PCT = 96.0           # Heavy rain: rh_pct >= 96%
HN_RAIN_MIN_1K_DBFS = -77.0         # Heavy rain broadband: l90_1k > -77 AND l90_12k5 > -74
HN_RAIN_MIN_12K5_DBFS = -74.0
HN_SPRAY_MIN_10K_DBFS = -72.0       # High-pressure spray: 10k > -72, 12.5k > -70, 16k > -62
HN_SPRAY_MIN_12K5_DBFS = -70.0
HN_SPRAY_MIN_16K_DBFS = -62.0
HN_CICADA_DIFF_DB = 1.5             # Cicada/close bird: l90_3k15 > l90_4k + 1.5 AND l90_3k15 > -70
HN_CICADA_MIN_3K15_DBFS = -70.0
HN_HEAVY_AC_63_DBFS = -65.0         # Heavy AC condenser: l90_63 > -65 AND l90_250 > -74
HN_HEAVY_AC_250_DBFS = -74.0
HN_HEAVY_AC_1K_DBFS = -78.0
HN_DIESEL_63_DBFS = -62.0           # Garbage truck diesel: l90_63 > -62, l90_250 < -76, crest_4k > 6.5
HN_DIESEL_250_MAX_DBFS = -76.0
HN_DIESEL_MIN_CREST_4K_DB = 6.5

# Legacy Hallway Inverter A/C & Water Taxonomy constants (kept for backward compatibility / rejected cluster labeling)
AC_PWM_2K_DIP_DB = 1.75
AC_NARROW_4K_ROLL_DB = 1.95
AC_NARROW_5K_SHOULDER_MAX_DB = 1.0
AC_HEAVY_LOAD_63HZ_DBFS = -66.0
AC_HEAVY_LOAD_MIN_MINS = 5
BURNER_MAX_CREST_4K_DB = 7.5
BURNER_MAX_CREST_2K_DB = 8.5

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
        rh_pct: Optional[np.ndarray] = None,
        quiet_vec: Optional[np.ndarray] = None,
        device_hf_alert: Optional[np.ndarray] = None,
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


def detect_domestic_cleaning_window(ts_dt: Optional[pd.Series], n_rows: int = 0) -> np.ndarray:
    """Return boolean mask flagging Saturday 08:30-13:00 recurring DOMESTIC_CLEANING_WINDOW."""
    if ts_dt is None or len(ts_dt) == 0:
        return np.zeros(n_rows, dtype=bool)
    hm = ts_dt.dt.strftime("%H:%M")
    is_sat = ts_dt.dt.weekday == DOMESTIC_CLEANING_WEEKDAY
    in_win = (hm >= DOMESTIC_CLEANING_START_HM) & (hm <= DOMESTIC_CLEANING_END_HM)
    return (is_sat & in_win).to_numpy(dtype=bool)


def _causal_rolling_median(vec: np.ndarray, win: int = MODE_B_MEDIAN_WIN, min_p: int = MODE_B_MEDIAN_MIN_PERIODS) -> np.ndarray:
    """Exact causal trailing median matching JS and ESP32 ring-buffer implementations."""
    return pd.Series(vec, dtype=float).rolling(win, min_periods=min_p).median().to_numpy(dtype=float)


def _centered_rolling_median(vec: np.ndarray, win: int = 5) -> np.ndarray:
    """Centered 5-row rolling median matching JS centeredMed5() (min_periods=1)."""
    return (
        pd.Series(vec, dtype=float)
        .rolling(win, center=True, min_periods=1)
        .median()
        .fillna(0.0)
        .to_numpy(dtype=float)
    )


def persist_filter(flags: np.ndarray, min_run: int, max_gap: int) -> np.ndarray:
    """Keep only clusters with >= min_run True rows when bridging gaps <= max_gap rows."""
    n_rows = len(flags)
    out = np.zeros(n_rows, dtype=bool)
    idxs = np.where(flags)[0]
    if len(idxs) == 0:
        return out
    groups: List[List[int]] = [[int(idxs[0])]]
    for idx in idxs[1:]:
        idx_i = int(idx)
        if (idx_i - groups[-1][-1] - 1) <= max_gap:
            groups[-1].append(idx_i)
        else:
            groups.append([idx_i])
    for g in groups:
        if len(g) >= min_run:
            out[g] = True
    return out


def compute_v33_quiet_baseline(l90_mat: np.ndarray) -> Tuple[np.ndarray, int, int]:
    """Classifier v3.3 SSoT Quiet Baseline & 15th-Percentile Insect Anchoring.

    Selects the daily 30-row window with the lowest rolling median of
    (l90_1k + l90_4k + l90_10k) / 3, then anchors insect-prone bands
    (8 kHz, 16 kHz, 20 kHz) to min(quietWindowMedian, quantile15(allRows)).
    Returns (quiet_vec, start_idx, end_idx).
    """
    n_rows, n_bands = l90_mat.shape
    if n_rows == 0:
        return np.zeros(n_bands, dtype=float), 0, 0
    win = min(V33_QUIET_WIN_ROWS, n_rows)
    q_scores = (l90_mat[:, 12] + l90_mat[:, 18] + l90_mat[:, 22]) / 3.0
    roll_med = pd.Series(q_scores, dtype=float).rolling(win, min_periods=win).median()
    end_idx = int(roll_med.idxmin()) if roll_med.notna().any() else (win - 1)
    start_idx = max(0, end_idx - win + 1)
    quiet = np.median(l90_mat[start_idx : end_idx + 1], axis=0).astype(float)
    insect_bands = (21, 24, 25) if n_bands >= 26 else (21,)
    for b in insect_bands:
        q15 = float(np.quantile(l90_mat[:, b], V33_INSECT_QUANTILE))
        if q15 < quiet[b]:
            quiet[b] = q15
    return quiet, start_idx, end_idx


def _apply_gap_persistence(
    raw_mask: np.ndarray,
    hard_env_reject: np.ndarray,
    ts_dt: Optional[pd.Series],
    min_hits: int,
    max_gap_mins: int = PERSIST_MAX_GAP_MINS,
) -> np.ndarray:
    """Confirm runs with >= min_hits bridging gaps <= max_gap_mins (never bridging hard_env_reject)."""
    n_rows = len(raw_mask)
    out = np.zeros(n_rows, dtype=bool)
    hit_idxs = np.where(raw_mask)[0]
    if len(hit_idxs) == 0:
        return out
    groups: List[List[int]] = [[int(hit_idxs[0])]]
    for idx in hit_idxs[1:]:
        prev_i = groups[-1][-1]
        dt_min = (
            (ts_dt.iloc[idx] - ts_dt.iloc[prev_i]).total_seconds() / 60.0
            if ts_dt is not None
            else float(idx - prev_i)
        )
        has_hard_between = bool(hard_env_reject[prev_i + 1 : idx].any()) if idx > prev_i + 1 else False
        if (dt_min <= float(max_gap_mins) + 1.1) and (not has_hard_between):
            groups[-1].append(int(idx))
        else:
            groups.append([int(idx)])
    for g in groups:
        if len(g) >= min_hits:
            for i_g in g:
                out[i_g] = True
    return out


def _within_minutes_of_anchors(
    ts_dt: Optional[pd.Series],
    anchor_mask: np.ndarray,
    window_mins: float = V35_FNT_LF_CTX_MINS,
) -> np.ndarray:
    """Return True for every row within +/- window_mins of any True anchor (matches JS tMs check)."""
    n_rows = len(anchor_mask)
    if n_rows == 0 or not np.any(anchor_mask):
        return np.zeros(n_rows, dtype=bool)
    if ts_dt is not None and len(ts_dt) == n_rows:
        ts_ms = (ts_dt.astype("int64").to_numpy() // 1_000_000).astype(np.int64)
        anchor_ms = ts_ms[anchor_mask]
        win_ms = int(round(window_mins * 60_000.0))
        idx = np.searchsorted(anchor_ms, ts_ms)
        out = np.zeros(n_rows, dtype=bool)
        has_right = idx < len(anchor_ms)
        if np.any(has_right):
            out[has_right] |= (anchor_ms[idx[has_right]] - ts_ms[has_right]) <= win_ms
        has_left = idx > 0
        if np.any(has_left):
            out[has_left] |= (ts_ms[has_left] - anchor_ms[idx[has_left] - 1]) <= win_ms
        return out
    anchor_idx = np.where(anchor_mask)[0]
    row_idx = np.arange(n_rows)
    idx = np.searchsorted(anchor_idx, row_idx)
    out = np.zeros(n_rows, dtype=bool)
    win_rows = int(round(window_mins))
    has_right = idx < len(anchor_idx)
    if np.any(has_right):
        out[has_right] |= (anchor_idx[idx[has_right]] - row_idx[has_right]) <= win_rows
    has_left = idx > 0
    if np.any(has_left):
        out[has_left] |= (row_idx[has_left] - anchor_idx[idx[has_left] - 1]) <= win_rows
    return out


class RuleBasedTwinPeakClassifier(AcousticClassifier):
    """Classifier v3.7 SSoT (Mode C Mild/Low + AC-Masking-Aware + Day Low-Fire + Context-Gated Fountain-Aware + Own-Pump + Rain-Aware + Night Quiet).

    Maintains 100% bit-exact parity with the Web Cloud Viewer (`web/index.html`):
      - Quiet Baseline: lowest rolling 30-row median of (l90_1k + l90_4k + l90_10k)/3
        + 15th-percentile anchoring on insect bands (8k, 16k, 20k).
      - Priority order: Rain/Spray -> Own Water Pump -> Precomputed AC/Trk -> Burner Mode A
        (v3.4 + Night Quiet 21:00-05:59 + v3.5 Clean Daytime Low-Fire + v3.5 Context-Gated
        Fountain-Aware Low-Fire +/-20m + v3.6 AC-Masking-Aware Recovery) -> Burner Mode B
        (with Dawn Guard 06:00-08:00) -> Fountain/Wind -> Cicada -> v3.7 Mode C (Mild/Low,
        strictly non-interfering with Mode A/B/v3.6 outputs, allows overlap with 8k/16-20k Insect)
        -> Non-exclusive Nocturnal Insect & AC/Trk.
    """

    name: str = "dual_mode_burner_v37"

    def predict_minutes(
        self,
        l90_mat: np.ndarray,
        leq_mat: np.ndarray,
        floor_mat: np.ndarray,
        suffixes: List[str],
        ts_dt: Optional[pd.Series] = None,
        band_offsets: Optional[np.ndarray] = None,
        rh_pct: Optional[np.ndarray] = None,
        quiet_vec: Optional[np.ndarray] = None,
        device_hf_alert: Optional[np.ndarray] = None,
    ) -> pd.DataFrame:
        n_rows, n_bands = l90_mat.shape
        raw_l90_mat = l90_mat - band_offsets[None, :] if band_offsets is not None else l90_mat
        ex = raw_l90_mat - floor_mat

        # Normalize absolute dBFS thresholds against the +33 dB / 0 cal reference floor
        base_ref = ANECHOIC_FLOOR_DBFS_26_G33[:n_bands]
        shift_vec = floor_mat[:, 18] - base_ref[18]
        l90_ref = raw_l90_mat - shift_vec[:, None]

        # 1. Quiet Baseline & Insect Anchoring (v3.3 SSoT)
        if quiet_vec is not None and len(quiet_vec) >= n_bands:
            quiet = np.asarray(quiet_vec[:n_bands], dtype=float)
        else:
            quiet, _, _ = compute_v33_quiet_baseline(l90_mat)

        # 2. Per-Minute Features (Delta L90 vs Quiet Baseline)
        dl_63 = l90_mat[:, 0] - quiet[0]
        dl_125 = l90_mat[:, 3] - quiet[3]
        dl_250 = l90_mat[:, 6] - quiet[6]
        dl_500 = l90_mat[:, 9] - quiet[9]
        dl_1k = l90_mat[:, 12] - quiet[12]
        dl_2k = l90_mat[:, 15] - quiet[15]
        dl_2k5 = l90_mat[:, 16] - quiet[16]
        dl_3k15 = l90_mat[:, 17] - quiet[17]
        dl_4k = l90_mat[:, 18] - quiet[18]
        dl_5k = l90_mat[:, 19] - quiet[19]
        dl_6k3 = l90_mat[:, 20] - quiet[20]
        dl_8k = l90_mat[:, 21] - quiet[21]
        dl_10k = l90_mat[:, 22] - quiet[22]
        dl_16k = (l90_mat[:, 24] - quiet[24]) if n_bands >= 26 else np.zeros(n_rows, dtype=float)
        dl_20k = (l90_mat[:, 25] - quiet[25]) if n_bands >= 26 else np.zeros(n_rows, dtype=float)

        d2k = leq_mat[:, 15] - l90_mat[:, 15]
        d4k = leq_mat[:, 18] - l90_mat[:, 18]
        d5k = leq_mat[:, 19] - l90_mat[:, 19]
        d10k = leq_mat[:, 22] - l90_mat[:, 22]
        d4k_med5 = _centered_rolling_median(d4k, win=5)
        d5k_med5 = _centered_rolling_median(d5k, win=5)

        r4_10 = l90_mat[:, 18] - l90_mat[:, 22]
        r4_63 = l90_mat[:, 18] - l90_mat[:, 20]
        r4_5 = l90_mat[:, 18] - l90_mat[:, 19]
        r4_25 = l90_mat[:, 18] - l90_mat[:, 16]
        r2_25 = l90_mat[:, 15] - l90_mat[:, 16]

        prom_4k = l90_mat[:, 18] - 0.5 * (l90_mat[:, 16] + l90_mat[:, 22])
        core_peak_l90 = np.maximum(l90_mat[:, 18], l90_mat[:, 19])
        core_peak_ex = np.maximum(ex[:, 18], ex[:, 19])
        hf_ref_l90 = 0.5 * (l90_mat[:, 16] + l90_mat[:, 22])

        rh_arr = (
            np.asarray(rh_pct, dtype=float)
            if rh_pct is not None and len(rh_pct) == n_rows
            else np.full(n_rows, np.nan, dtype=float)
        )
        rh_ok = np.isfinite(rh_arr)
        rh_under_92 = (~rh_ok) | (rh_arr < V33_RAIN_MIN_RH_PCT)

        dev_alert = (
            np.asarray(device_hf_alert, dtype=bool)
            if device_hf_alert is not None and len(device_hf_alert) == n_rows
            else np.zeros(n_rows, dtype=bool)
        )

        # 3.1 Rain / Heavy Spray (checked BEFORE Own Pump)
        is_rain = (
            (rh_ok & (rh_arr >= V33_RAIN_MIN_RH_PCT) & (dl_10k >= V33_RAIN_MIN_DL10K_DB) & (r4_10 <= V33_RAIN_MAX_R4_10_RH_DB))
            | ((l90_ref[:, 22] >= V33_RAIN_MIN_10K_DBFS) & (r4_10 <= V33_RAIN_MAX_R4_10_HF_DB))
            | ((dl_10k >= V33_RAIN_MIN_DL10K_DB) & (r4_10 <= V33_RAIN_MAX_R4_10_HF_DB) & (d4k > V33_RAIN_MIN_D4K_DB))
        )

        # 3.2 Own Water Pump (Core + 5-row neighbor bridge + persistFilter(3, 2))
        pump_core = (
            (~is_rain)
            & rh_under_92
            & (dl_1k >= V33_PUMP_MIN_DL1K_DB)
            & (dl_2k >= V33_PUMP_MIN_DL2K_DB)
            & (dl_4k >= V33_PUMP_MIN_DL4K_DB)
            & (dl_10k >= V33_PUMP_MIN_DL10K_DB)
            & (l90_ref[:, 18] >= V33_PUMP_MIN_4K_DBFS)
            & (l90_ref[:, 18] <= V33_PUMP_MAX_4K_DBFS)
            & (r4_10 <= V33_PUMP_MAX_R4_10_DB)
            & ((-r4_63) >= V33_PUMP_MIN_6K3_OVER_4K_DB)
            & (d4k <= V33_PUMP_MAX_D4K_DB)
            & (d10k <= V33_PUMP_MAX_D10K_DB)
        )
        pump_neigh_cnt = (
            pd.Series(pump_core.astype(int))
            .rolling(5, center=True, min_periods=1)
            .sum()
            .to_numpy(dtype=int)
        )
        pump_bridge = pump_core | (
            rh_under_92
            & (pump_neigh_cnt >= V33_PUMP_BRIDGE_MIN_NEIGHBORS)
            & (dl_10k >= V33_PUMP_BRIDGE_MIN_DL10K_DB)
            & (r4_10 <= V33_PUMP_BRIDGE_MAX_R4_10_DB)
            & (dl_4k >= V33_PUMP_BRIDGE_MIN_DL4K_DB)
        )
        is_pump = persist_filter(pump_bridge, V33_PUMP_MIN_RUN, V33_PUMP_MAX_GAP)
        is_rain = is_rain & (~is_pump)

        # Precompute Heavy A/C & Diesel Truck flags (no circular dependency with Mode A/B)
        heavy_ac = (~is_pump) & (~is_rain) & (l90_ref[:, 0] > HN_HEAVY_AC_63_DBFS) & (l90_ref[:, 6] > HN_HEAVY_AC_250_DBFS)
        diesel_truck = (
            (~is_pump)
            & (~is_rain)
            & (l90_ref[:, 0] > HN_DIESEL_63_DBFS)
            & (l90_ref[:, 6] < HN_DIESEL_250_MAX_DBFS)
            & (d4k > HN_DIESEL_MIN_CREST_4K_DB)
        )
        is_ac_trk = heavy_ac | diesel_truck

        if ts_dt is not None and len(ts_dt) == n_rows:
            hours = ts_dt.dt.hour.to_numpy(dtype=int)
            is_dawn = (hours >= V33_MODE_B_DAWN_START_HR) & (hours < V33_MODE_B_DAWN_END_HR)
            is_night_quiet_hr = (hours >= V34_MODE_A_NQ_START_HR) | (hours < V34_MODE_A_NQ_END_HR)
        else:
            is_dawn = np.zeros(n_rows, dtype=bool)
            is_night_quiet_hr = np.zeros(n_rows, dtype=bool)

        # 3.3 Burner Mode A (v3.4 Resonant + Night Quiet + v3.5 Daytime Low-Fire + Context-Gated Fountain-Aware F2)
        mode_a_night_quiet = (
            is_night_quiet_hr
            & (~is_pump)
            & (~is_rain)
            & (~(dl_10k >= V33_FOUNTAIN_MIN_DL10K_DB))
            & (~is_ac_trk)
            & (l90_ref[:, 19] <= V34_MODE_A_NQ_MAX_5K_DBFS)
            & (l90_ref[:, 22] <= V34_MODE_A_NQ_MAX_10K_DBFS)
            & (l90_ref[:, 18] >= V34_MODE_A_NQ_MIN_4K_DBFS)
            & (dl_4k >= V34_MODE_A_NQ_MIN_DL4K_DB)
            & (r2_25 >= V34_MODE_A_NQ_MIN_R2_25_DB)
            & (r4_25 >= V34_MODE_A_NQ_MIN_R4_25_DB)
            & (r4_5 >= V34_MODE_A_NQ_MIN_R4_5_DB)
            & (r4_10 >= V34_MODE_A_NQ_MIN_R4_10_DB)
            & (d2k <= V34_MODE_A_NQ_MAX_D2K_DB)
            & (d4k <= V34_MODE_A_NQ_MAX_D4K_DB)
        )
        mode_a_v34_raw = (
            (~is_pump)
            & (~is_rain)
            & (
                (
                    (r2_25 >= V33_MODE_A_MIN_R2_25_DB)
                    & (r4_25 >= V33_MODE_A_MIN_R4_25_DB)
                    & (r4_5 >= V33_MODE_A_MIN_R4_5_DB)
                    & (r4_10 >= V33_MODE_A_MIN_R4_10_DB)
                    & (l90_ref[:, 18] >= V33_MODE_A_MIN_4K_DBFS)
                    & (d2k <= V33_MODE_A_MAX_D2K_DB)
                    & (d4k <= V33_MODE_A_MAX_D4K_DB)
                )
                | (
                    dev_alert
                    & (r2_25 >= V33_MODE_A_DEV_MIN_R2_25_DB)
                    & (r4_25 >= V33_MODE_A_DEV_MIN_R4_25_DB)
                    & (r4_5 >= V33_MODE_A_MIN_R4_5_DB)
                    & (d2k <= V33_MODE_A_MAX_D2K_DB)
                )
                | mode_a_night_quiet
            )
        )

        # v3.5 Clean Daytime Low-Fire (clean ambient ONLY: dl_10k < 2.0 - EPS, l90_4k >= -82.0 - EPS)
        v35_base_ok = (~is_pump) & (~is_rain) & (~is_ac_trk)
        v35_clean_amb = (
            v35_base_ok
            & (dl_10k < V33_FOUNTAIN_MIN_DL10K_DB - V35_EPS)
            & (l90_ref[:, 18] >= V35_DAY_LF_MIN_4K_DBFS - V35_EPS)
        )
        mode_a_day_lowfire = v35_clean_amb & (
            (
                (dl_4k >= V35_DAY_LF_MIN_DL4K_DB - V35_EPS)
                & (r2_25 >= V35_DAY_LF_STRICT_MIN_R2_25_DB - V35_EPS)
                & (r4_25 >= V35_DAY_LF_STRICT_MIN_R4_25_DB - V35_EPS)
                & (r4_5 >= V35_DAY_LF_STRICT_MIN_R4_5_DB - V35_EPS)
                & (r4_10 >= V35_DAY_LF_STRICT_MIN_R4_10_DB - V35_EPS)
                & (d2k <= V35_DAY_LF_STRICT_MAX_D2K_DB + V35_EPS)
                & (d4k <= V35_DAY_LF_STRICT_MAX_D4K_DB + V35_EPS)
            )
            | (
                (dl_4k >= V35_DAY_LF_MIN_DL4K_DB - V35_EPS)
                & (r2_25 >= V35_DAY_LF_WEAK2K_MIN_R2_25_DB - V35_EPS)
                & (r4_25 >= V35_DAY_LF_WEAK2K_MIN_R4_25_DB - V35_EPS)
                & (r4_5 >= V35_DAY_LF_WEAK2K_MIN_R4_5_DB - V35_EPS)
                & (r4_10 >= V35_DAY_LF_WEAK2K_MIN_R4_10_DB - V35_EPS)
                & (d2k <= V35_DAY_LF_WEAK2K_MAX_D2K_DB + V35_EPS)
                & (d4k <= V35_DAY_LF_WEAK2K_MAX_D4K_DB + V35_EPS)
            )
        )

        # v3.5 Moderate Fountain-Aware Low-Fire (Variant F2: context-gated +/- 20 min from clean Mode A/B)
        mode_a_fnt_lowfire_raw = (
            v35_base_ok
            & (dl_10k >= V33_FOUNTAIN_MIN_DL10K_DB - V35_EPS)
            & (dl_10k < V35_FNT_LF_MAX_DL10K_DB - V35_EPS)
            & (dl_4k >= V35_FNT_LF_MIN_DL4K_DB - V35_EPS)
            & (r4_63 >= V35_FNT_LF_MIN_R4_63_DB - V35_EPS)
            & (r4_5 >= V35_FNT_LF_MIN_R4_5_DB - V35_EPS)
            & (r4_25 >= V35_FNT_LF_MIN_R4_25_DB - V35_EPS)
            & (r2_25 >= V35_FNT_LF_MIN_R2_25_DB - V35_EPS)
            & (r4_10 >= V35_FNT_LF_MIN_R4_10_DB - V35_EPS)
            & (d4k <= V35_FNT_LF_MAX_D4K_DB + V35_EPS)
        )

        # 3.4 Mode B helper (High-Fire / Broad 3.15k-5k, Fountain-Aware + Dawn Guard)
        steady_dawn = (
            (d4k <= V33_MODE_B_DAWN_MAX_CREST_DB)
            & (d5k <= V33_MODE_B_DAWN_MAX_CREST_DB)
            & (d4k_med5 <= V33_MODE_B_DAWN_MAX_CREST_DB)
        )
        steady_other = (
            (d4k <= 5.5) & (d5k <= 5.5) & (d4k_med5 <= 5.2) & (d5k_med5 <= 5.2)
        ) | (
            (r4_10 >= 6.5) & (r4_63 >= 2.0) & (d4k <= 6.5) & (d5k <= 6.5) & (d4k_med5 <= 5.8)
        )
        steady_ok = np.where(is_dawn, steady_dawn, steady_other)
        mode_b_base_raw = (
            (~is_pump)
            & (~is_rain)
            & (l90_ref[:, 18] >= V33_MODE_B_MIN_4K_DBFS)
            & (r4_10 >= V33_MODE_B_MIN_R4_10_DB)
            & (r4_25 >= V33_MODE_B_MIN_R4_25_DB)
            & ((r4_63 >= V33_MODE_B_MIN_R4_63_DB) | (r4_10 >= V33_MODE_B_ALT_R4_10_DB))
            & steady_ok
        )

        # v3.6 AC-Masking-Aware Mode A Recovery (resilient to 63 Hz - 1.6 kHz AC masking; does not rely on dl_1k6)
        ac_lf_mean = (dl_63 + dl_125 + dl_250 + dl_500 + dl_1k) / 5.0
        is_ac_masked = is_ac_trk | (
            (ac_lf_mean >= V36_AC_MIN_LF_MEAN_DB - V35_EPS)
            & (dl_1k >= V36_AC_MIN_DL1K_DB - V35_EPS)
            & (dl_6k3 <= V36_AC_MAX_DL6K3_DB + V35_EPS)
        )
        p4k_narrow = dl_4k - 0.5 * (dl_3k15 + dl_5k)
        p4k_vs_6k3 = dl_4k - dl_6k3
        drop_2k_2k5 = dl_2k - dl_2k5
        mode_a_ac_recov_raw = (
            (~is_pump)
            & (~is_rain)
            & is_ac_masked
            & (dl_4k >= V36_AC_MIN_DL4K_DB - V35_EPS)
            & (p4k_narrow >= V36_AC_MIN_P4K_NARROW_DB - V35_EPS)
            & (p4k_vs_6k3 >= V36_AC_MIN_P4K_6K3_DB - V35_EPS)
            & (drop_2k_2k5 >= V36_AC_MIN_DROP_2K_2K5_DB - V35_EPS)
        )

        # Pass 1 (untouched from v3.5): clean Mode A (v3.4 + day_lowfire) & Mode B -> +/- 20 min non-fountain anchors
        mode_a_clean_raw = mode_a_v34_raw | mode_a_day_lowfire
        is_mode_a_pre = persist_filter(mode_a_clean_raw, V33_MODE_A_MIN_RUN, V33_MODE_A_MAX_GAP)
        is_mode_b_pre = persist_filter(mode_b_base_raw & (~is_mode_a_pre), MODE_B_MIN_RUN, V33_MODE_B_MAX_GAP)
        clean_anchors = (is_mode_a_pre | is_mode_b_pre) & (dl_10k < V33_FOUNTAIN_MIN_DL10K_DB - V35_EPS)
        in_ctx_20m = _within_minutes_of_anchors(ts_dt, clean_anchors, V35_FNT_LF_CTX_MINS)
        mode_a_fnt_gated = mode_a_fnt_lowfire_raw & in_ctx_20m

        # Final pass: OR gated fountain-aware & AC-masking-aware branches into mode_a_raw -> final persist_filter(4, 3) & Mode B
        mode_a_raw = mode_a_clean_raw | mode_a_fnt_gated | mode_a_ac_recov_raw
        is_mode_a = persist_filter(mode_a_raw, V33_MODE_A_MIN_RUN, V33_MODE_A_MAX_GAP)
        mode_b_raw = mode_b_base_raw & (~is_mode_a)
        is_mode_b = persist_filter(mode_b_raw, MODE_B_MIN_RUN, V33_MODE_B_MAX_GAP)

        # 3.5-3.7 Fountain/Wind, Nocturnal Insect (non-exclusive), Cicada & Non-Exclusive AC/Trk
        alerts = is_mode_a | is_mode_b
        fnt_band_active = dl_10k >= (V33_FOUNTAIN_MIN_DL10K_DB - V35_EPS)
        is_fountain = fnt_band_active & (~is_pump) & (~is_rain) & (~alerts)
        is_insect = (~is_rain) & (
            (dl_16k >= V33_INSECT_MIN_DL16_20_DB)
            | (dl_20k >= V33_INSECT_MIN_DL16_20_DB)
            | ((dl_8k >= V33_INSECT_MIN_DL8K_DB) & ((l90_mat[:, 21] - l90_mat[:, 18]) >= V33_INSECT_MIN_8K_4K_DB))
        )
        cicada_3k15 = (~is_pump) & (~is_rain) & (l90_mat[:, 17] > l90_mat[:, 18] + HN_CICADA_DIFF_DB) & (
            l90_ref[:, 17] > HN_CICADA_MIN_3K15_DBFS
        )
        fnt_recov = alerts & fnt_band_active
        ac_recov = is_mode_a & is_ac_masked
        mask_recov = fnt_recov | ac_recov

        # 3.8 Burner Mode C — Mild / Low Continuous Simmer (v3.7 SSoT)
        # Strictly evaluated on residual minutes NOT in Mode A/B/Pump/Rain/Fountain/AC/Cicada
        # (permits overlap with 8 kHz / 16-20 kHz Insect; never alters v3.6 outputs or hf_alert total).
        mode_c_excl = alerts | is_pump | is_rain | is_fountain | is_ac_trk | cicada_3k15
        mode_c_raw = (
            (~mode_c_excl)
            & (dl_4k >= V37_MODE_C_MIN_DL4K_DB - V35_EPS)
            & ((dl_4k - dl_10k) >= V37_MODE_C_MIN_DL4K_10K_DB - V35_EPS)
            & (prom_4k >= V37_MODE_C_MIN_PROM_4K_DB - V35_EPS)
            & (dl_10k <= V37_MODE_C_MAX_DL10K_DB + V35_EPS)
            & (d4k <= V37_MODE_C_MAX_D4K_DB + V35_EPS)
        )
        is_mode_c = mode_c_raw & persist_filter(alerts | mode_c_raw, V37_MODE_C_MIN_RUN, 0)

        detect_modes: List[str] = [
            "simmer_mid" if is_mode_a[i] else ("high_fire" if is_mode_b[i] else "none")
            for i in range(n_rows)
        ]
        dom_clean_win = detect_domestic_cleaning_window(ts_dt, n_rows=n_rows)

        peak_bands: List[str] = []
        prom_vals = np.zeros(n_rows, dtype=float)
        emerg_vals = np.zeros(n_rows, dtype=float)
        crest_vals = np.zeros(n_rows, dtype=float)
        peak_l90_vals = np.zeros(n_rows, dtype=float)
        reject_reasons: List[str] = []

        for i in range(n_rows):
            dom_b = TARGET_BAND_INDICES[int(np.argmax(ex[i, TARGET_BAND_INDICES]))]
            peak_bands.append(suffixes[dom_b])
            prom_vals[i] = float(prom_4k[i])
            emerg_vals[i] = float(core_peak_ex[i])
            crest_vals[i] = float(d4k[i])
            peak_l90_vals[i] = float(core_peak_l90[i])

            rparts: List[str] = []
            if is_rain[i]:
                rparts.append("rain_spray")
            if is_pump[i]:
                rparts.append("own_pump")
            if is_fountain[i]:
                rparts.append("fountain")
            if cicada_3k15[i]:
                rparts.append("cicada_3k15")
            if heavy_ac[i]:
                rparts.append("heavy_ac")
            if diesel_truck[i]:
                rparts.append("diesel_truck")
            if is_insect[i]:
                rparts.append("nocturnal_insect")
            reject_reasons.append("+".join(rparts) if rparts else "none")

        return pd.DataFrame(
            {
                "hf_alert": alerts,
                "detect_mode": detect_modes,
                "is_mode_a": is_mode_a,
                "is_mode_b": is_mode_b,
                "is_mode_c": is_mode_c,
                "fnt_recov": fnt_recov,
                "ac_recov": ac_recov,
                "mask_recov": mask_recov,
                "is_ac_masked": is_ac_masked,
                "is_pump": is_pump,
                "is_rain": is_rain,
                "is_fountain": is_fountain,
                "is_insect": is_insect,
                "dl_10k": dl_10k,
                "raw_burner_clean": mode_a_raw,
                "raw_burner_wm": mode_b_raw,
                "raw_burner_hit": mode_a_raw | mode_b_raw,
                "domestic_cleaning_window": dom_clean_win,
                "hallway_inverter_ac": heavy_ac & (~alerts),
                "hard_neg_heavy_rain": is_rain,
                "hard_neg_water_spray": is_fountain,
                "hard_neg_own_pump": is_pump,
                "hard_neg_cicada_3k15": cicada_3k15,
                "hard_neg_heavy_ac": heavy_ac,
                "hard_neg_diesel_truck": diesel_truck,
                "ac_reject_reason": np.array(reject_reasons, dtype=object),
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
    rh_pct: Optional[np.ndarray] = None,
    quiet_vec: Optional[np.ndarray] = None,
    device_hf_alert: Optional[np.ndarray] = None,
) -> pd.DataFrame:
    """Run the configured AcousticClassifier (defaults to RuleBasedTwinPeakClassifier v3.7 SSoT)."""
    clf = classifier if classifier is not None else RuleBasedTwinPeakClassifier()
    return clf.predict_minutes(
        l90_mat=l90_mat,
        leq_mat=leq_mat,
        floor_mat=floor_mat,
        suffixes=suffixes,
        ts_dt=ts_dt,
        band_offsets=band_offsets,
        rh_pct=rh_pct,
        quiet_vec=quiet_vec,
        device_hf_alert=device_hf_alert,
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
            morning_rh_move = (d_rh >= 12.0) and (ts.iloc[int(r_idx)].hour < 14)
            if d_bb >= 4.0 or d_100 >= 6.0 or morning_rh_move:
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

    # Classifier v3.7 SSoT Quiet Baseline & 15th-Percentile Insect Anchoring:
    # Lowest rolling 30-row median of (l90_1k + l90_4k + l90_10k) / 3 (immune to 16-20 kHz insects),
    # with insect bands (8k, 16k, 20k) anchored to min(quietWindowMedian, quantile15(allRows)).
    quiet_vec, start_idx, end_idx = compute_v33_quiet_baseline(sub_l90)
    sl = slice(start_idx, end_idx + 1)
    label = f"{sub_ts.iloc[start_idx].strftime('%H:%M')}–{sub_ts.iloc[end_idx].strftime('%H:%M')} ({suffix_lbl})"
    return quiet_vec, float(np.median(sub_la90[sl])), label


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
        modes = sub["detect_mode"].tolist() if "detect_mode" in sub.columns else ["simmer_mid"] * len(idxs)
        n_clean = sum(1 for m in modes if m in ("simmer_mid", "clean"))
        n_wm = sum(1 for m in modes if m in ("high_fire", "water_masked"))
        has_v3 = any(m in ("simmer_mid", "high_fire") for m in modes)
        if n_clean > 0 and n_wm > 0:
            ep_mode = "mixed"
        elif n_wm > 0:
            ep_mode = "high_fire" if has_v3 else "water_masked"
        else:
            ep_mode = "simmer_mid" if has_v3 else "clean"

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

    extract(hallway_ac_mask, "Heavy A/C Condenser (63 & 250 Hz Load)", slice(15, 20), min_len=3)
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
