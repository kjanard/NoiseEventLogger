#!/usr/bin/env python3
"""
NoiseEventLogger — Daily Evidence Analyzer & Spectrogram Report Generator

Supports both Phase 3 (24-band 63 Hz–12.5 kHz @ 32 kHz) and Phase 4
(26-band 63 Hz–20 kHz @ 48 kHz) CSV logs from NoiseEventLogger.

Detects continuous high-frequency narrowband/jet nuisance episodes (e.g.
high-pressure gas burner / เตาฟู่), distinguishes them from broadband water
splashes and low-frequency compressors, quantifies broadband dBA masking vs
1/3-octave L90 emergence, and outputs:
  - <date>_evidence_spectrogram.png
  - <date>_evidence_report.md
  - <date>_hf_episodes.csv
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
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

# Gas Burner Hump Detector Constants (aligned with config.h v0.4.1)
BURNER_MIN_EMERG_DB = 5.0         # max(ex_3k15, ex_4k) >= 5.0 dB
BURNER_MIN_4K_EMERG_DB = 4.5      # ex_4k >= 4.5 dB
BURNER_MIN_HUMP_HF_DB = 3.0       # max(3k15, 4k) - avg(10k, 12k5) >= 3.0 dB
BURNER_MIN_HUMP_6K3_DB = 1.5      # max(3k15, 4k) - 6k3 >= 1.5 dB
BURNER_MAX_HF_SPRAY_EX_DB = 4.0   # avg(ex_10k, ex_12k5) <= 4.0 dB
BURNER_MIN_CONSEC_MINS = 3        # Consecutive candidate mins before asserting alert
BURNER_GRACE_DIP_MINS = 1         # 1-minute transient dip allowed while core_peak_ex >= 5.0
TARGET_BAND_INDICES = (15, 17, 18, 19)  # 2k, 3.15k, 4k, 5k
EPISODE_COLUMNS = [
    "episode_id",
    "start_ts",
    "end_ts",
    "span_min",
    "active_min",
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
    dominant_band: str
    max_l90: float
    mean_l90: float
    max_delta_quiet_db: float
    max_prom_db: float
    mean_crest_db: float
    delta_la90_dba: float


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


def detect_hf_minutes(
    l90_mat: np.ndarray,
    leq_mat: np.ndarray,
    floor_mat: np.ndarray,
    suffixes: List[str],
    ts_dt: Optional[pd.Series] = None,
    band_offsets: Optional[np.ndarray] = None,
) -> pd.DataFrame:
    """Apply the v0.4.1 2-5 kHz gas burner hump detector + L90 persistence across every row."""
    n_rows = l90_mat.shape[0]
    raw_l90_mat = l90_mat - band_offsets[None, :] if band_offsets is not None else l90_mat
    ex = raw_l90_mat - floor_mat

    core_peak_l90 = np.maximum(l90_mat[:, 17], l90_mat[:, 18])
    core_peak_ex = np.maximum(ex[:, 17], ex[:, 18])
    hf_ref_l90 = 0.5 * (l90_mat[:, 22] + l90_mat[:, 23])
    hf_ref_ex = 0.5 * (ex[:, 22] + ex[:, 23])
    hump_vs_hf = core_peak_l90 - hf_ref_l90
    hump_vs_6k3 = core_peak_l90 - l90_mat[:, 20]

    raw_hits = (
        (core_peak_ex >= BURNER_MIN_EMERG_DB)
        & (ex[:, 18] >= BURNER_MIN_4K_EMERG_DB)
        & (hump_vs_hf >= BURNER_MIN_HUMP_HF_DB)
        & (hump_vs_6k3 >= BURNER_MIN_HUMP_6K3_DB)
        & (hf_ref_ex <= BURNER_MAX_HF_SPRAY_EX_DB)
    )

    alerts = np.zeros(n_rows, dtype=bool)
    peak_bands: List[str] = []
    prom_vals = np.zeros(n_rows, dtype=float)
    emerg_vals = np.zeros(n_rows, dtype=float)
    crest_vals = np.zeros(n_rows, dtype=float)
    peak_l90_vals = np.zeros(n_rows, dtype=float)

    consec_mins = 0
    grace_used = 0
    alert_active = False

    for i in range(n_rows):
        if ts_dt is not None and i > 0:
            dt_min = (ts_dt.iloc[i] - ts_dt.iloc[i - 1]).total_seconds() / 60.0
            if dt_min > 2.5:
                alert_active = False
                consec_mins = 0
                grace_used = 0

        if raw_hits[i]:
            consec_mins = min(255, consec_mins + 1)
            grace_used = 0
            if consec_mins >= BURNER_MIN_CONSEC_MINS:
                alert_active = True
        elif (
            alert_active
            and grace_used < BURNER_GRACE_DIP_MINS
            and core_peak_ex[i] >= BURNER_MIN_EMERG_DB
        ):
            grace_used += 1
        else:
            alert_active = False
            consec_mins = 0
            grace_used = 0

        dom_b = TARGET_BAND_INDICES[int(np.argmax(ex[i, TARGET_BAND_INDICES]))]
        alerts[i] = alert_active
        peak_bands.append(suffixes[dom_b])
        prom_vals[i] = float(hump_vs_hf[i])
        emerg_vals[i] = float(core_peak_ex[i])
        crest_vals[i] = float(leq_mat[i, dom_b] - l90_mat[i, dom_b])
        peak_l90_vals[i] = float(core_peak_l90[i])

    return pd.DataFrame(
        {
            "hf_alert": alerts,
            "raw_burner_hit": raw_hits,
            "hf_band": peak_bands,
            "hf_prom_db": prom_vals,
            "hf_emerg_db": emerg_vals,
            "hf_crest_db": crest_vals,
            "hf_peak_l90": peak_l90_vals,
            "hf_ref_l90": hf_ref_l90,
        }
    )


def select_quiet_baseline(
    ts: pd.Series,
    l90_mat: np.ndarray,
    la90_vec: np.ndarray,
    baseline_arg: Optional[str],
) -> Tuple[np.ndarray, float, str]:
    """Select quiet baseline spectrum (either explicit HH:MM-HH:MM or auto 30m quietest)."""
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

    # Auto-select quietest 30-minute rolling window based on 2k..12.5k mean L90 (exclude 16k-20k insects)
    hf_energy = np.mean(l90_mat[:, 15:24], axis=1)
    win = min(30, len(hf_energy))
    roll = pd.Series(hf_energy).rolling(win, min_periods=win).mean()
    end_idx = int(roll.idxmin()) if roll.notna().any() else int(np.argmin(hf_energy))
    start_idx = max(0, end_idx - win + 1)
    sl = slice(start_idx, end_idx + 1)
    label = f"{ts.iloc[start_idx].strftime('%H:%M')}–{ts.iloc[end_idx].strftime('%H:%M')} (auto)"
    return np.median(l90_mat[sl], axis=0), float(np.median(la90_vec[sl])), label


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

        # Evaluate dominant band level relative to quiet baseline across active minutes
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

    # 2. Evening 16-20 kHz ultrasonic events (26-band logs only)
    # Require strong emergence over both the 48 kHz anechoic floor and quiet baseline,
    # plus >=10 dB prominence over 10-12.5 kHz so daytime outdoor ambient & water spray
    # are not mislabeled as narrowband ultrasonic events.
    if n_bands >= 26:
        ultra_ex = np.maximum(ex[:, 24], ex[:, 25])
        ultra_delta = np.maximum(delta_mat[:, 24], delta_mat[:, 25])
        ultra_l90 = np.maximum(l90_mat[:, 24], l90_mat[:, 25])
        ultra_mask = (
            non_alert
            & (ultra_ex >= 12.0)
            & (ultra_delta >= 8.0)
            & ((ultra_l90 - hf_ref_l90) >= 10.0)
        )
    else:
        ultra_mask = np.zeros(len(df), dtype=bool)

    # 3. Broadband water spray / solar fountain / hose wash (elevated 10-12.5k / 6.3k)
    water_mask = (
        non_alert
        & (hf_ref_ex >= 3.2)
        & (ex[:, 20] >= 4.0)
        & ((core_peak_l90 - l90_mat[:, 20]) < 1.5)
    )

    # 4. Low-frequency compressor / water pump machinery (63-250 Hz dominant)
    lf_max_delta = np.max(delta_mat[:, 0:7], axis=1)
    lf_mask = non_alert & (~water_mask) & (lf_max_delta >= 6.5) & (hf_ref_ex < 3.2)

    clusters: List[RejectedCluster] = []

    def extract(mask: np.ndarray, category: str, band_slice: slice, min_len: int) -> None:
        idxs = np.where(mask)[0]
        if len(idxs) == 0:
            return
        groups: List[List[int]] = [[int(idxs[0])]]
        for idx in idxs[1:]:
            if idx - groups[-1][-1] <= 3:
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

    extract(cricket_8k_mask, "Nighttime 8 kHz Insect Tones (Crickets)", slice(21, 22), min_len=5)
    if n_bands >= 26:
        extract(ultra_mask, "Evening 16–20 kHz Ultrasonic Events", slice(24, 26), min_len=3)
    extract(water_mask, "Broadband Water Spray / Fountain / Hose", slice(20, 24), min_len=2)
    extract(lf_mask, "Low-Freq Compressor / Machinery (63–250 Hz)", slice(0, 7), min_len=5)
    clusters.sort(key=lambda c: c.start_ts)
    return clusters


def plot_evidence_spectrogram(
    df: pd.DataFrame,
    l90_mat: np.ndarray,
    quiet_vec: np.ndarray,
    quiet_label: str,
    episodes: List[HfEpisode],
    rejected: List[RejectedCluster],
    labels: List[str],
    out_png: Path,
    unit_lbl: str,
) -> None:
    """Render 3-panel (or 4-panel with SHTC3 Temp/RH) spectrogram & burner hump timeline."""
    ts_num = mdates.date2num(df["ts_dt"])
    delta_mat = l90_mat - quiet_vec
    n_bands = l90_mat.shape[1]
    has_env, temp_v, rh_v, dew_v = extract_valid_env(df)

    if has_env:
        fig, axes = plt.subplots(
            4,
            1,
            figsize=(14, 12.2),
            sharex=True,
            gridspec_kw={"height_ratios": [1.3, 1.3, 1.05, 0.58]},
            constrained_layout=True,
        )
    else:
        fig, axes = plt.subplots(
            3,
            1,
            figsize=(14, 10.5),
            sharex=True,
            gridspec_kw={"height_ratios": [1.3, 1.3, 1.05]},
            constrained_layout=True,
        )

    # Color limits adaptive to dBFS vs calibrated dBSPL
    l90_vmin = float(np.percentile(l90_mat, 2))
    l90_vmax = float(np.percentile(l90_mat, 99.5))
    if l90_vmax <= l90_vmin:
        l90_vmax = l90_vmin + 1.0

    if len(ts_num) == 1:
        x_mesh = np.array([ts_num[0] - (0.5 / 1440.0), ts_num[0] + (0.5 / 1440.0)], dtype=float)
        y_mesh = np.arange(n_bands + 1, dtype=float) - 0.5
        mesh_shading = "flat"
    else:
        x_mesh = ts_num
        y_mesh = np.arange(n_bands)
        mesh_shading = "nearest"

    date_str = df["ts_dt"].iloc[0].strftime("%Y-%m-%d")
    t_range = f"{df['ts_dt'].iloc[0].strftime('%H:%M')} to {df['ts_dt'].iloc[-1].strftime('%H:%M')}"

    # Panel 1: 1/3-Octave L90 Spectrogram
    ax0 = axes[0]
    im0 = ax0.pcolormesh(
        x_mesh,
        y_mesh,
        l90_mat.T,
        shading=mesh_shading,
        cmap="magma",
        vmin=l90_vmin,
        vmax=l90_vmax,
    )
    ax0.set_yticks(np.arange(n_bands))
    ax0.set_yticklabels(labels, fontsize=7.5)
    ax0.set_ylabel("1/3-Octave (Hz)")
    ax0.set_title(f"{date_str} Acoustic L90 Spectrogram ({unit_lbl}) — {t_range}", fontweight="bold")
    cb0 = fig.colorbar(im0, ax=ax0, pad=0.01)
    cb0.set_label(f"L90 ({unit_lbl})")

    # Panel 2: Delta L90 vs Quiet Baseline
    ax1 = axes[1]
    im1 = ax1.pcolormesh(
        x_mesh,
        y_mesh,
        delta_mat.T,
        shading=mesh_shading,
        cmap="RdBu_r",
        vmin=-6.0,
        vmax=12.0,
    )
    ax1.set_yticks(np.arange(n_bands))
    ax1.set_yticklabels(labels, fontsize=7.5)
    ax1.set_ylabel("1/3-Octave (Hz)")
    ax1.set_title(f"Delta L90 vs Quiet Baseline ({quiet_label}) — Positive = Louder (dB)", fontweight="bold")
    cb1 = fig.colorbar(im1, ax=ax1, pad=0.01)
    cb1.set_label("Delta L90 (dB)")

    for ep in episodes:
        t0, t1 = mdates.date2num(ep.start_ts), mdates.date2num(ep.end_ts)
        for ax in (ax0, ax1):
            ax.axvline(t0, color="cyan", linestyle="--", linewidth=1.1, alpha=0.85)
            ax.axvline(t1, color="cyan", linestyle="--", linewidth=1.1, alpha=0.85)

    # Panel 3: Target 2-5 kHz Burner Bands vs 10-12.5k Reference & Broadband LA90
    ax2 = axes[2]
    ax2.plot(df["ts_dt"], l90_mat[:, 18], color="#d62728", linewidth=1.5, label=f"4 kHz L90 ({unit_lbl})")
    ax2.plot(df["ts_dt"], l90_mat[:, 17], color="#ff7f0e", linewidth=1.1, alpha=0.85, label=f"3.15 kHz L90 ({unit_lbl})")
    ax2.plot(df["ts_dt"], df["hf_ref_l90"], color="#7f7f7f", linestyle="--", linewidth=1.0, alpha=0.85, label=f"10–12.5 kHz Avg L90 ({unit_lbl})")
    ax2.plot(df["ts_dt"], df["la90_eff"], color="#1f77b4", linewidth=1.2, alpha=0.9, label=f"Broadband LA90 ({'dBA' if unit_lbl=='dBSPL' else 'est. dBA'})")
    ax2.set_ylabel(f"Level ({unit_lbl})")
    ax2.grid(True, alpha=0.25)

    ax2_r = ax2.twinx()
    ax2_r.plot(df["ts_dt"], df["hf_prom_db"], color="#2ca02c", linewidth=1.0, alpha=0.75, label="Burner Hump vs 10–12.5k (dB)")
    ax2_r.axhline(BURNER_MIN_HUMP_HF_DB, color="#2ca02c", linestyle=":", linewidth=1.0, alpha=0.8)
    ax2_r.set_ylabel("Burner Hump (dB)", color="#2ca02c")

    for ep in episodes:
        ax2.axvspan(ep.start_ts, ep.end_ts, color="red", alpha=0.14, label="Detected Gas Burner Episode" if ep.episode_id == 1 else None)

    # Annotate top of Panel 3 with rejected confounder brackets (water/crickets/ultrasonic/LF)
    cat_styles = {
        "Nighttime 8 kHz Insect Tones (Crickets)": ("#8c564b", "8k"),
        "Evening 16–20 kHz Ultrasonic Events": ("#e377c2", "16-20k"),
        "Broadband Water Spray / Fountain / Hose": ("#17becf", "Water"),
        "Low-Freq Compressor / Machinery (63–250 Hz)": ("#bcbd22", "LF"),
    }
    seen_cats = set()
    for cl in rejected:
        col, short_lbl = cat_styles.get(cl.category, ("#999999", "Rej"))
        lbl = f"Rejected: {short_lbl}" if short_lbl not in seen_cats else None
        seen_cats.add(short_lbl)
        ax2.axvspan(cl.start_ts, cl.end_ts + pd.Timedelta(seconds=60), ymin=0.90, ymax=1.0, color=col, alpha=0.35, label=lbl)

    if "marker" in df.columns and (df["marker"] == 1).any():
        m_idx = np.where(df["marker"].to_numpy() == 1)[0]
        groups: List[List[int]] = [[int(m_idx[0])]]
        for idx in m_idx[1:]:
            if idx - groups[-1][-1] == 1:
                groups[-1].append(int(idx))
            else:
                groups.append([int(idx)])
        for k, g in enumerate(groups):
            t0 = df["ts_dt"].iloc[g[0]]
            t1 = df["ts_dt"].iloc[g[-1]] + pd.Timedelta(seconds=60)
            ax2.axvspan(t0, t1, color="#8e44ad", alpha=0.14, label="Manual KEY Marker (marker=1)" if k == 0 else None)

    h1, l1 = ax2.get_legend_handles_labels()
    h2, l2 = ax2_r.get_legend_handles_labels()
    ax2.legend(h1 + h2, l1 + l2, loc="upper left", fontsize=7.5, ncol=3)
    ax2.set_title("Target 2–5 kHz Burner Hump (3.15k/4k vs 10–12.5k) & Rejected Confounders", fontweight="bold")
    tz_info = df["ts_dt"].dt.tz
    tz_lbl = str(tz_info) if tz_info is not None else "Local"

    if has_env:
        ax3 = axes[3]
        ax3.plot(df["ts_dt"], temp_v, color="#d95f02", linewidth=1.4, label="Ambient Temp (°C)")
        ax3.plot(df["ts_dt"], dew_v, color="#7570b3", linestyle="--", linewidth=1.1, label="Dew Point (°C)")
        ax3.set_ylabel("Temp / Dew (°C)")
        ax3.grid(True, alpha=0.25)

        ax3_r = ax3.twinx()
        ax3_r.plot(df["ts_dt"], rh_v, color="#1b9e77", linewidth=1.3, alpha=0.9, label="Relative Humidity (%)")
        ax3_r.axhline(85.0, color="#1b9e77", linestyle=":", linewidth=1.0, alpha=0.85, label="High RH Warn (85%)")
        ax3_r.set_ylim(0, 105)
        ax3_r.set_ylabel("RH (%)", color="#1b9e77")

        high_rh = np.isfinite(rh_v) & (rh_v >= 85.0)
        if high_rh.any():
            hi_idx = np.where(high_rh)[0]
            hi_groups: List[List[int]] = [[int(hi_idx[0])]]
            for idx in hi_idx[1:]:
                if idx - hi_groups[-1][-1] == 1:
                    hi_groups[-1].append(int(idx))
                else:
                    hi_groups.append([int(idx)])
            for k, g in enumerate(hi_groups):
                ax3.axvspan(
                    df["ts_dt"].iloc[g[0]],
                    df["ts_dt"].iloc[g[-1]] + pd.Timedelta(seconds=60),
                    color="#17becf",
                    alpha=0.14,
                    label="Condensation / High-RH Risk (>=85%)" if k == 0 else None,
                )

        eh1, el1 = ax3.get_legend_handles_labels()
        eh2, el2 = ax3_r.get_legend_handles_labels()
        ax3.legend(eh1 + eh2, el1 + el2, loc="upper left", fontsize=7.5, ncol=3)
        ax3.set_title("Ambient Temperature, Relative Humidity & Dew-Point Margin (SHTC3)", fontweight="bold")
        ax_bottom = ax3
    else:
        ax_bottom = ax2

    ax_bottom.set_xlabel(f"Local Time ({tz_lbl})")
    ax_bottom.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=tz_info))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=180)
    plt.close(fig)


def write_markdown_report(
    df_full: pd.DataFrame,
    df_win: pd.DataFrame,
    episodes: List[HfEpisode],
    rejected: List[RejectedCluster],
    quiet_label: str,
    quiet_la90: float,
    out_md: Path,
    png_name: str,
    ep_csv_name: str,
    unit_lbl: str,
    schema_label: str,
) -> None:
    """Write bilingual Thai/English noise nuisance evidence report."""
    date_str = df_win["ts_dt"].iloc[0].strftime("%Y-%m-%d")
    full_t0 = df_full["ts_dt"].iloc[0].strftime("%H:%M:%S")
    full_t1 = df_full["ts_dt"].iloc[-1].strftime("%H:%M:%S")
    win_t0 = df_win["ts_dt"].iloc[0].strftime("%H:%M:%S")
    win_t1 = df_win["ts_dt"].iloc[-1].strftime("%H:%M:%S")

    total_active_min = sum(ep.active_min for ep in episodes)
    total_span_min = sum(ep.span_min for ep in episodes)
    max_vbat = int(df_full["vbat_mv"].max())
    min_vbat = int(df_full["vbat_mv"].min())
    total_clips = int(df_full["clips"].sum())

    lines: List[str] = []
    lines.append(f"# รายงานหลักฐานเสียงรบกวนความถี่สูงประจำวัน (Daily Noise Nuisance Evidence Report — {date_str})")
    lines.append("")
    lines.append("## 1. ภาพรวมการบันทึกข้อมูล (Recording Summary)")
    lines.append(f"- **Schema:** `{schema_label}` (`{unit_lbl}`)")
    lines.append(f"- **ข้อมูลทั้งหมดในไฟล์ (Full CSV):** `{full_t0}` – `{full_t1}` (`{len(df_full)}` นาที)")
    lines.append(f"- **ช่วงเวลาที่วิเคราะห์ (Analyzed Window):** `{win_t0}` – `{win_t1}` (`{len(df_win)}` นาที)")
    lines.append(f"- **ฐานเสียงเงียบอ้างอิง (Quiet Baseline):** `{quiet_label}` (`LA90 = {quiet_la90:.1f}`)")
    lines.append(f"- **ความสมบูรณ์ของข้อมูล:** Clipping รวม `{total_clips}` ครั้ง, แรงดันแบตเตอรี่ `{max_vbat} → {min_vbat} mV`")

    has_env, temp_v, rh_v, dew_v = extract_valid_env(df_win)
    if has_env:
        valid = np.isfinite(temp_v) & np.isfinite(rh_v) & np.isfinite(dew_v)
        if valid.any():
            t_v = temp_v[valid]
            r_v = rh_v[valid]
            d_v = dew_v[valid]
            margin_v = t_v - d_v
            cond_risk_mins = int(((r_v >= 85.0) | (margin_v <= 2.0)).sum())
            iec_ok = (np.min(t_v) >= -10.0) and (np.max(t_v) <= 50.0) and (np.min(r_v) >= 25.0) and (np.max(r_v) <= 90.0)
            lines.append(
                f"- **สภาพแวดล้อม (`SHTC3`):** อุณหภูมิ `{np.min(t_v):.1f} / {np.mean(t_v):.1f} / {np.max(t_v):.1f} °C` (min/mean/max), "
                f"ความชื้น `{np.min(r_v):.1f} / {np.mean(r_v):.1f} / {np.max(r_v):.1f} %RH`, "
                f"ระยะห่างจุดน้ำค้างต่ำสุด `min(T - T_dew) = {np.min(margin_v):.1f} °C`"
            )
            lines.append(
                f"- **การเฝ้าระวังความชื้น/IEC 61672:** ช่วงเสี่ยงน้ำค้าง (`RH >= 85%` หรือ `T - T_dew <= 2 °C`): `{cond_risk_mins}` นาที | "
                f"กรอบอ้างอิง IEC 61672 (`-10..50 °C`, `25..90 %RH`): `{'IN RANGE' if iec_ok else 'OUT OF RANGE'}`"
            )
    lines.append("")
    lines.append("## 2. เหตุการณ์เสียงเตาฟู่แรงดันสูงต่อเนื่องที่ตรวจพบ (Detected 2–5 kHz Gas Burner Episodes)")
    lines.append(
        f"> เกณฑ์ตรวจจับ (`v0.4.1`): ย่าน `3.15k/4k` มี `L90` สูงกว่า self-noise `>= +{BURNER_MIN_EMERG_DB:.1f} dB` (`4k >= +{BURNER_MIN_4K_EMERG_DB:.1f} dB`), "
        f"ทรงสเปกตรัมสูงกว่าย่าน `10k–12.5k` (`max(3.15k,4k) - avg(10k,12.5k) >= +{BURNER_MIN_HUMP_HF_DB:.1f} dB`) "
        f"และสูงกว่า `6.3k >= +{BURNER_MIN_HUMP_6K3_DB:.1f} dB`, `ex_10k_12k5 <= {BURNER_MAX_HF_SPRAY_EX_DB:.1f} dB`, "
        f"ต่อเนื่อง `>= {BURNER_MIN_CONSEC_MINS}` นาที (ตัดย่าน `8k` จิ้งหรีด, `16k–20k` อัลตราโซนิก และไม่ใช้เกณฑ์ `Leq-L90` ในช่วงรถวิ่งกลางวัน)"
    )
    lines.append("")
    lines.append(f"- **จำนวนเหตุการณ์ที่พบ:** `{len(episodes)}` ช่วงเวลา | **รวมเวลาที่เสียงดังต่อเนื่อง (Active):** `{total_active_min}` นาที (กรอบเวลารวม `{total_span_min}` นาที)")
    lines.append("")

    if episodes:
        lines.append("| # | เริ่ม (Start) | สิ้นสุด (End) | กรอบเวลา (Span) | นาทีที่พบ (Active) | ย่านเด่น (Band) | Max L90 | Max ΔL vs Quiet | Max Prominence | Mean (Leq-L90) | ΔLA90 (dBA) |")
        lines.append("| :-: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        for ep in episodes:
            lines.append(
                f"| {ep.episode_id} | `{ep.start_ts.strftime('%H:%M:%S')}` | `{ep.end_ts.strftime('%H:%M:%S')}` | "
                f"{ep.span_min} min | {ep.active_min} min | `{ep.dominant_band} Hz` | "
                f"`{ep.max_l90:.1f}` | `+{ep.max_delta_quiet_db:.1f} dB` | `+{ep.max_prom_db:.1f} dB` | "
                f"`{ep.mean_crest_db:.2f} dB` | `{ep.delta_la90_dba:+.2f}` |"
            )
    else:
        lines.append("*ไม่พบเหตุการณ์เสียงรบกวนความถี่สูงเฉพาะย่านที่เข้าเกณฑ์ในช่วงเวลานี้*")

    if "marker" in df_win.columns and (df_win["marker"] == 1).any():
        m_idx = np.where(df_win["marker"].to_numpy() == 1)[0]
        m_groups: List[List[int]] = [[int(m_idx[0])]]
        for idx in m_idx[1:]:
            if idx - m_groups[-1][-1] == 1:
                m_groups[-1].append(int(idx))
            else:
                m_groups.append([int(idx)])
        lines.append("")
        lines.append(f"### 2.1 ช่วงเวลาที่กดปุ่ม `KEY` ทำเครื่องหมายด้วยตนเอง (Manual `marker=1`: {len(m_idx)} นาที)")
        for num, g in enumerate(m_groups, start=1):
            t0 = df_win["ts_dt"].iloc[g[0]].strftime("%H:%M:%S")
            t1 = df_win["ts_dt"].iloc[g[-1]].strftime("%H:%M:%S")
            lines.append(f"- Marker #{num}: `{t0}` – `{t1}` ({len(g)} นาที)")

    lines.append("")
    lines.append("## 3. การคัดแยกเสียงแวดล้อมอื่นที่ระบบปฏิเสธอัตโนมัติ (Rejected Non-Target Sources)")
    lines.append(
        "เพื่อแสดงความจำเพาะ (Specificity) ว่าตัวตรวจจับไม่นับรวมเสียงน้ำหรือเครื่องปรับอากาศภายในบ้านเป็นเสียงเตาฟู่:"
    )
    lines.append("")
    if rejected:
        lines.append("| ประเภทเสียงแวดล้อม (Category) | ช่วงเวลา (Window) | จำนวนนาที | ย่านเด่น (Band) | Max ΔL vs Quiet | Median Prominence | Median Crest |")
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
        for cl in rejected:
            lines.append(
                f"| {cl.category} | `{cl.start_ts.strftime('%H:%M')}`–`{cl.end_ts.strftime('%H:%M')}` | "
                f"{cl.minutes} min | `{cl.peak_band} Hz` | `+{cl.max_delta_quiet_db:.1f} dB` | "
                f"`{cl.median_prom_db:+.1f} dB` | `{cl.median_crest_db:.1f} dB` |"
            )
    else:
        lines.append("*ไม่พบคลัสเตอร์เสียงน้ำ/คอมเพรสเซอร์ที่โดดเด่นในช่วงเวลานี้*")

    lines.append("")
    lines.append("## 4. ข้อสังเกตสำคัญด้านการวัด (Key Acoustic Finding)")
    lines.append(
        "- เสียงเตาฟู่แรงดันสูงมีพลังงานเด่นชัดเจนในย่าน **`2 kHz – 5 kHz`** (ยอดแหลมที่ **`3.15 kHz` และ `4 kHz`** สูงกว่าพื้นเสียง `+5 ถึง +9.8 dB` และตกฮวบเหนือ `5 kHz` สูงกว่าค่าเฉลี่ย `10–12.5 kHz` `+3 ถึง +7.7 dB`) "
        "ขณะที่ค่า **Broadband `dBA` (`LA90`) เปลี่ยนเพียงเล็กน้อย** เพราะถูกเสียงพื้นหลังเมืองย่าน `63–1250 Hz` กลบ "
        "ดังนั้นหลักฐาน **IEC 61260 1/3-Octave `L90`** และ Spectrogram จึงจำเป็นอย่างยิ่งควบคู่กับค่า `dBA`"
    )
    lines.append("")
    lines.append(f"- กราฟหลักฐาน: `{png_name}`")
    lines.append(f"- ตารางสรุปเหตุการณ์ (CSV): `{ep_csv_name}`")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze NoiseEventLogger daily CSV and generate evidence report.")
    parser.add_argument("csv_path", type=Path, help="Path to YYYY-MM-DD.csv log file")
    parser.add_argument("--out-dir", type=Path, default=None, help="Output directory (default: reports/<date>)")
    parser.add_argument("--start", type=str, default=None, help="Optional filter start time HH:MM (e.g. 08:10)")
    parser.add_argument("--end", type=str, default=None, help="Optional filter end time HH:MM")
    parser.add_argument("--baseline", type=str, default=None, help="Optional quiet baseline HH:MM-HH:MM")
    parser.add_argument("--gap-bridge", type=int, default=3, help="Max gap (minutes) bridged within one episode")
    parser.add_argument(
        "--cal-offset",
        type=float,
        default=None,
        help="Calibration offset (dB, e.g. 120.5) for dBSPL CSVs lacking a cal_db column",
    )
    parser.add_argument(
        "--band-offsets",
        type=str,
        default=None,
        help="Optional per-band CAL BAND trims to subtract from floor emergence (e.g. '3.15k:-1.0,4k:0.5')",
    )
    parser.add_argument(
        "--use-device-alert",
        action="store_true",
        help="Use on-device hf_alert/hf_band_hz/hf_prom_db columns from CSV instead of recomputing",
    )
    parser.add_argument(
        "--evening-check",
        type=str,
        default=None,
        help="Optional HH:MM cutoff to report evening/nighttime alert count (e.g. 19:00)",
    )
    args = parser.parse_args()

    df = pd.read_csv(args.csv_path)
    if df.empty:
        raise SystemExit(f"Empty CSV: {args.csv_path}")

    df["ts_dt"] = pd.to_datetime(df["ts"], errors="coerce")
    df = df.dropna(subset=["ts_dt"]).sort_values("ts_dt").reset_index(drop=True)
    if df.empty:
        raise SystemExit(f"No rows with valid timestamps in CSV: {args.csv_path}")

    # Detect Phase 3 (24-band), Phase 4 (26-band), or Phase 5 (26-band + cal_db + SHTC3) CSV schema
    has_p4_bands = "l90_16k" in df.columns and "l90_20k" in df.columns
    has_p5_env = "temp_c" in df.columns and "rh_pct" in df.columns
    n_bands = 26 if has_p4_bands else 24
    suffixes = BAND_SUFFIXES_26[:n_bands]
    disp_labels = BAND_DISPLAY_LABELS_26[:n_bands]
    gain_vec = df["gain_db"].astype(float).to_numpy() if "gain_db" in df.columns else np.full(len(df), 24.0, dtype=float)
    if has_p4_bands:
        floor_mat = ANECHOIC_FLOOR_DBFS_26_G33[None, :] + (gain_vec - 33.0)[:, None]
    else:
        floor_mat = ANECHOIC_FLOOR_DBFS_24_G24[None, :] + (gain_vec - 24.0)[:, None]
    unit_lbl = str(df["unit"].iloc[0]) if "unit" in df.columns else "dBFS"
    if has_p4_bands and (has_p5_env or "cal_db" in df.columns):
        schema_label = f"Phase 5 (26-band 63 Hz–20 kHz + cal_db + SHTC3, gain={gain_vec[0]:.1f} dB)"
    elif has_p4_bands:
        schema_label = f"Phase 4 (26-band 63 Hz–20 kHz, gain={gain_vec[0]:.1f} dB)"
    else:
        schema_label = "Phase 3 (24-band 63 Hz–12.5 kHz)"

    if "cal_db" in df.columns:
        cal_vec = pd.to_numeric(df["cal_db"], errors="coerce").fillna(0.0).to_numpy(dtype=float)
        floor_mat = floor_mat + cal_vec[:, None]
        has_valid_floor = True
    elif args.cal_offset is not None:
        floor_mat = floor_mat + float(args.cal_offset)
        has_valid_floor = True
    elif unit_lbl.strip().lower() in ("dbspl", "dba"):
        has_valid_floor = False
    else:
        has_valid_floor = True

    band_offsets = parse_band_offsets(args.band_offsets, suffixes, disp_labels)

    l90_cols = [f"l90_{s}" for s in suffixes]
    leq_cols = [f"leq_{s}" for s in suffixes]

    full_l90 = df[l90_cols].to_numpy(dtype=float)
    full_leq = df[leq_cols].to_numpy(dtype=float)

    if "la90" in df.columns and "laeq" in df.columns:
        df["la90_eff"] = df["la90"].astype(float)
        df["laeq_eff"] = df["laeq"].astype(float)
    else:
        df["la90_eff"] = compute_spectral_a_weighted(full_l90, n_bands)
        df["laeq_eff"] = compute_spectral_a_weighted(full_leq, n_bands)

    # Run HF detector across ALL rows (or fall back to device hf_alert for un-offset dBSPL CSVs)
    if args.use_device_alert or not has_valid_floor:
        if "hf_alert" not in df.columns:
            raise SystemExit(
                f"CSV unit is '{unit_lbl}' without a 'cal_db' column or 'hf_alert' column. "
                "Pass --cal-offset <dB> to compare against the anechoic self-noise floor."
            )
        if not has_valid_floor:
            print(
                f"[WARN] CSV unit is '{unit_lbl}' without 'cal_db' or '--cal-offset'; "
                "using on-device hf_alert columns and quiet baseline for confounder classification."
            )
        label_to_suffix = dict(zip(BAND_DISPLAY_LABELS_26, BAND_SUFFIXES_26))
        band_to_i = {s: i for i, s in enumerate(suffixes)}
        raw_bands = (
            df["hf_band_hz"].astype(str).tolist()
            if "hf_band_hz" in df.columns
            else ["4k"] * len(df)
        )
        peak_bands = [label_to_suffix.get(b.strip(), b.strip()) for b in raw_bands]
        peak_bands = [b if b in band_to_i else "4k" for b in peak_bands]

        core_peak_l90 = np.maximum(full_l90[:, 17], full_l90[:, 18])
        hf_ref_l90 = 0.5 * (full_l90[:, 22] + full_l90[:, 23])
        df["hf_alert"] = (
            pd.to_numeric(df["hf_alert"], errors="coerce").fillna(0).astype(int).astype(bool)
        )
        df["hf_band"] = peak_bands
        df["hf_peak_l90"] = core_peak_l90
        df["hf_ref_l90"] = hf_ref_l90
        df["hf_prom_db"] = (
            pd.to_numeric(df["hf_prom_db"], errors="coerce").fillna(
                pd.Series(core_peak_l90 - hf_ref_l90, index=df.index)
            )
            if "hf_prom_db" in df.columns
            else (core_peak_l90 - hf_ref_l90)
        )
        df["hf_crest_db"] = [
            float(full_leq[i, band_to_i[b]] - full_l90[i, band_to_i[b]])
            for i, b in enumerate(peak_bands)
        ]
    else:
        det_full = detect_hf_minutes(
            full_l90, full_leq, floor_mat, suffixes, ts_dt=df["ts_dt"], band_offsets=band_offsets
        )
        for col in det_full.columns:
            df[col] = det_full[col]

    # Apply optional --start / --end window
    df_win = df.copy()
    hm = df_win["ts_dt"].dt.strftime("%H:%M")
    mask = np.ones(len(df_win), dtype=bool)
    if args.start:
        mask &= (hm >= args.start).to_numpy()
    if args.end:
        mask &= (hm <= args.end).to_numpy()
    df_win = df_win.loc[mask].reset_index(drop=True)
    if df_win.empty:
        raise SystemExit("No rows matched time filter")

    win_l90 = df_win[l90_cols].to_numpy(dtype=float)
    win_floor = floor_mat[mask]
    quiet_vec, quiet_la90, quiet_label = select_quiet_baseline(
        df_win["ts_dt"], win_l90, df_win["la90_eff"].to_numpy(dtype=float), args.baseline
    )

    episodes = cluster_hf_episodes(
        df_win, win_l90, quiet_vec, quiet_la90, suffixes, gap_bridge_min=args.gap_bridge
    )
    rejected = find_rejected_clusters(
        df_win, win_l90, win_floor, quiet_vec, suffixes, has_valid_floor=has_valid_floor, band_offsets=band_offsets
    )

    date_str = df_win["ts_dt"].iloc[0].strftime("%Y-%m-%d")
    out_dir = args.out_dir if args.out_dir is not None else Path("reports") / date_str
    out_dir.mkdir(parents=True, exist_ok=True)

    png_path = out_dir / f"{date_str}_evidence_spectrogram.png"
    md_path = out_dir / f"{date_str}_evidence_report.md"
    ep_csv_path = out_dir / f"{date_str}_hf_episodes.csv"

    plot_evidence_spectrogram(
        df_win, win_l90, quiet_vec, quiet_label, episodes, rejected, disp_labels, png_path, unit_lbl
    )

    ep_rows = [
        {
            "episode_id": ep.episode_id,
            "start_ts": ep.start_ts.isoformat(),
            "end_ts": ep.end_ts.isoformat(),
            "span_min": ep.span_min,
            "active_min": ep.active_min,
            "dominant_band_hz": ep.dominant_band,
            "max_l90": round(ep.max_l90, 2),
            "mean_l90": round(ep.mean_l90, 2),
            "max_delta_quiet_db": round(ep.max_delta_quiet_db, 2),
            "max_prom_db": round(ep.max_prom_db, 2),
            "mean_crest_db": round(ep.mean_crest_db, 2),
            "delta_la90_dba": round(ep.delta_la90_dba, 2),
        }
        for ep in episodes
    ]
    pd.DataFrame(ep_rows, columns=EPISODE_COLUMNS).to_csv(ep_csv_path, index=False, encoding="utf-8")

    write_markdown_report(
        df,
        df_win,
        episodes,
        rejected,
        quiet_label,
        quiet_la90,
        md_path,
        png_path.name,
        ep_csv_path.name,
        unit_lbl,
        schema_label,
    )

    print(f"[OK] Schema: {schema_label} | Full rows: {len(df)} | Window rows: {len(df_win)}")
    if args.evening_check:
        evening_alerts = int(((df["ts_dt"].dt.strftime("%H:%M") >= args.evening_check) & df["hf_alert"]).sum())
        print(f"[OK] Evening alerts >={args.evening_check} (Cricket/Ultrasonic False-Positive check): {evening_alerts}")
    print(f"[OK] Quiet Baseline: {quiet_label} (LA90={quiet_la90:.1f})")
    print(f"[OK] Detected HF Episodes ({len(episodes)}, active={sum(e.active_min for e in episodes)}m):")
    for ep in episodes:
        print(
            f"     Ep#{ep.episode_id}: {ep.start_ts.strftime('%H:%M:%S')}..{ep.end_ts.strftime('%H:%M:%S')} "
            f"span={ep.span_min}m active={ep.active_min}m band={ep.dominant_band} "
            f"max_L90={ep.max_l90:.1f} dQuiet=+{ep.max_delta_quiet_db:.1f}dB "
            f"prom=+{ep.max_prom_db:.1f}dB crest={ep.mean_crest_db:.2f}dB dLA90={ep.delta_la90_dba:+.2f}"
        )
    print(f"[OK] Rejected Non-Target Clusters ({len(rejected)}):")
    for cl in rejected:
        print(
            f"     - {cl.category}: {cl.start_ts.strftime('%H:%M')}..{cl.end_ts.strftime('%H:%M')} "
            f"({cl.minutes}m, peak={cl.peak_band}, dQuiet=+{cl.max_delta_quiet_db:.1f}dB, "
            f"medProm={cl.median_prom_db:+.1f}dB, medCrest={cl.median_crest_db:.1f}dB)"
        )
    print(f"[OUT] {png_path}")
    print(f"[OUT] {md_path}")
    print(f"[OUT] {ep_csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
