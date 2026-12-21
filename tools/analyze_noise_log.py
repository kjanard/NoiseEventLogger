#!/usr/bin/env python3
"""
NoiseEventLogger — Daily Evidence Analyzer & Dual-Output Report Generator

Decoupled UI / reporting CLI powered by `tools/acoustic_classifier.py` (ML-ready
Classification Core). Supports Phase 3 (24-band @ 32 kHz), Phase 4 (26-band @ 48 kHz),
and Phase 5 (+ cal_db + SHTC3 Temp/RH) CSV logs.

Outputs (under reports/<date>/ by default):
  - <date>_executive_summary.png    (KPI cards, 7-lane swimlane Gantt, 0 dB trend)
  - <date>_evidence_spectrogram.png (L90 + Delta L90 spectrograms + SHTC3 env)
  - <date>_evidence_report.md       (bilingual Thai/English evidence + Placement QA report)
  - <date>_hf_episodes.csv          (structured episode table with detect_mode)
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.patches as patches
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import numpy as np
import pandas as pd

_THIS_DIR = str(Path(__file__).resolve().parent)
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)

from acoustic_classifier import (  # noqa: E402
    ANECHOIC_FLOOR_DBFS_24_G24,
    ANECHOIC_FLOOR_DBFS_26_G33,
    BAND_DISPLAY_LABELS_26,
    BAND_SUFFIXES_26,
    BURNER_GRACE_DIP_MINS,
    BURNER_MAX_HF_SPRAY_EX_DB,
    BURNER_MAX_10K_DBFS,
    BURNER_MIN_2K_EMERG_DB,
    BURNER_MIN_4K_EMERG_DB,
    BURNER_MIN_CONSEC_MINS,
    BURNER_MIN_DIP_4K_2K5_DB,
    BURNER_MIN_EMERG_DB,
    BURNER_MIN_HUMP_6K3_DB,
    BURNER_MIN_HUMP_HF_DB,
    BURNER_MIN_ROLL_4K_5K_DB,
    BURNER_WM_MAX_HF_REF_EX_DB,
    BURNER_WM_MIN_2K_EMERG_DB,
    BURNER_WM_MIN_4K_EMERG_DB,
    BURNER_WM_MIN_DIP_2K_2K5_DB,
    BURNER_WM_MIN_DIP_4K_2K5_DB,
    BURNER_WM_MIN_HUMP_HF_DB,
    BURNER_WM_MIN_ROLL_4K_5K_DB,
    DOMESTIC_CLEANING_END_HM,
    DOMESTIC_CLEANING_START_HM,
    EPISODE_COLUMNS,
    IEC_A_WEIGHT_DB_26,
    MASKING_6K3_EX_DB,
    MASKING_HF_REF_EX_DB,
    MASKING_MIN_CONSEC_MINS,
    MODE_A_MIN_4K_DBFS,
    MODE_A_MIN_D2_25_DB,
    MODE_A_MIN_D4_25_DB,
    MODE_A_MIN_PROM_4K_DB,
    MODE_B_BROAD_MAX_CREST_4K_DB,
    MODE_B_BROAD_MIN_2K_10K_DB,
    MODE_B_BROAD_MIN_2K_DBFS,
    MODE_B_BROAD_MIN_4K_10K_DB,
    MODE_B_BROAD_MIN_4K_1K6_DB,
    MODE_B_BROAD_MIN_4K_2K_DB,
    MODE_B_BROAD_MIN_4K_DBFS,
    MODE_B_MAX_63_DBFS,
    MODE_B_MAX_CREST_4K_DB,
    MODE_B_MAX_CREST_5K_DB,
    MODE_B_MIN_4K_DBFS,
    MODE_B_MIN_D4_25_DB,
    MODE_B_MIN_DIFF_4K_3K15_DB,
    MODE_B_MIN_PROM_4K_DB,
    MODE_B_MIN_ROLL_4K_5K_DB,
    MODE_B_ROAR_MAX_CREST_4K_DB,
    MODE_B_ROAR_MIN_2K_DBFS,
    MODE_B_ROAR_MIN_4K_10K_DB,
    MODE_B_ROAR_MIN_4K_6K3_DB,
    MODE_B_ROAR_MIN_4K_DBFS,
    PERSIST_BROAD_MIN_HITS,
    PERSIST_MAX_GAP_MINS,
    PERSIST_MIN_HITS,
    PERSIST_ROAR_MIN_HITS,
    TARGET_BAND_INDICES,
    AcousticClassifier,
    HfEpisode,
    LocalMaskingInfo,
    OutdoorRegimeInfo,
    RejectedCluster,
    RuleBasedTwinPeakClassifier,
    analyze_local_hf_masking,
    cluster_hf_episodes,
    compute_dew_point_c,
    compute_spectral_a_weighted,
    detect_domestic_cleaning_window,
    detect_hf_minutes,
    detect_outdoor_session,
    extract_valid_env,
    find_rejected_clusters,
    merge_rejected_clusters,
    parse_band_offsets,
    select_quiet_baseline,
)

plt.rcParams["font.sans-serif"] = ["DejaVu Sans", "Segoe UI", "Tahoma", "Arial"]
plt.rcParams["axes.unicode_minus"] = False


def compute_xaxis_bounds(ts: pd.Series, full_day_axis: bool = True) -> Tuple[pd.Timestamp, pd.Timestamp, bool]:
    """Return (x_start, x_end, is_full_day). Locks single-day charts to 00:00–24:00 by default."""
    if full_day_axis and len(ts) > 0 and ts.iloc[0].date() == ts.iloc[-1].date():
        x_start = ts.iloc[0].normalize()
        x_end = x_start + pd.Timedelta(hours=24)
        return x_start, x_end, True
    span_hours = (ts.iloc[-1] - ts.iloc[0]).total_seconds() / 3600.0 if len(ts) > 1 else 0.0
    pad = pd.Timedelta(minutes=10 if span_hours < 0.2 else 6)
    return ts.iloc[0] - pad, ts.iloc[-1] + pad, False


def format_hourly_xaxis(ax: plt.Axes, ts: pd.Series, full_day_axis: bool = True) -> None:
    """Configure 1-hour major ticks (%H:%M, with 24:00 end tick on full-day mode) and 30-min minor ticks."""
    tz_info = ts.dt.tz
    x_start, x_end, is_full_day = compute_xaxis_bounds(ts, full_day_axis=full_day_axis)
    if is_full_day:
        x_end_num = mdates.date2num(x_end)
        major_ticks = [mdates.date2num(x_start + pd.Timedelta(hours=h)) for h in range(25)]
        minor_ticks = [mdates.date2num(x_start + pd.Timedelta(hours=h, minutes=30)) for h in range(24)]
        ax.set_xlim(x_start, x_end)
        ax.xaxis.set_major_locator(mticker.FixedLocator(major_ticks))
        ax.xaxis.set_minor_locator(mticker.FixedLocator(minor_ticks))

        def _fmt_24h(x: float, _pos: int) -> str:
            if x >= x_end_num - 1e-5:
                return "24:00"
            return mdates.num2date(x, tz=tz_info).strftime("%H:%M")

        ax.xaxis.set_major_formatter(mticker.FuncFormatter(_fmt_24h))
        ax.tick_params(axis="x", labelsize=8.1)
        return

    span_hours = (ts.iloc[-1] - ts.iloc[0]).total_seconds() / 3600.0 if len(ts) > 1 else 0.0
    if span_hours < 0.2:
        ax.set_xlim(x_start, x_end)
        ax.xaxis.set_major_locator(mdates.MinuteLocator(interval=5, tz=tz_info))
        ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=tz_info))
        ax.tick_params(axis="x", labelsize=8.5)
        return

    interval = 1 if span_hours <= 26.0 else 2
    ax.xaxis.set_major_locator(mdates.HourLocator(interval=interval, tz=tz_info))
    ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=tz_info))
    if interval == 1:
        ax.xaxis.set_minor_locator(mdates.MinuteLocator(byminute=[0, 30], tz=tz_info))
    ax.tick_params(axis="x", labelsize=8.5)
    ax.set_xlim(x_start, x_end)


def layout_non_overlapping_callouts(
    x_centers: List[float],
    labels: List[str],
    x_min: float,
    x_max: float,
    max_tiers: int = 3,
    char_frac: float = 0.0076,
    pad_frac: float = 0.028,
    gap_frac: float = 0.014,
) -> List[Tuple[float, int]]:
    """Compute (x_text_data_coord, tier) pairs so callout boxes never overlap or clip edges."""
    span = max(x_max - x_min, 1e-6)
    tier_right = [-1e9] * max_tiers
    placed: List[Tuple[float, int]] = []
    for xc, lbl in zip(x_centers, labels):
        xf = (xc - x_min) / span
        half_w = min(0.5 * (len(lbl) * char_frac + pad_frac), 0.25)
        xt = min(max(xf, half_w + 0.006), 1.0 - half_w - 0.006)
        chosen = -1
        for t in range(max_tiers):
            if (xt - half_w) >= (tier_right[t] + gap_frac):
                chosen = t
                break
        if chosen < 0:
            chosen = int(np.argmin(tier_right))
            min_xt = tier_right[chosen] + gap_frac + half_w
            xt = min(max(xt, min_xt), 1.0 - half_w - 0.006)
        tier_right[chosen] = xt + half_w
        placed.append((x_min + xt * span, chosen))
    return placed


def plot_executive_summary(
    df_win: pd.DataFrame,
    df_full: pd.DataFrame,
    l90_mat: np.ndarray,
    quiet_vec: np.ndarray,
    quiet_label: str,
    episodes: List[HfEpisode],
    rejected_merged: List[RejectedCluster],
    regime: OutdoorRegimeInfo,
    out_png: Path,
    unit_lbl: str,
    evening_cutoff: Optional[str] = None,
    rejected_raw: Optional[List[RejectedCluster]] = None,
    masking: Optional[LocalMaskingInfo] = None,
    full_day_axis: bool = True,
) -> None:
    """Render stakeholder-friendly 3-section Executive Summary PNG:
    (a) 4 KPI Cards (+ Placement QA status & optional Local HF Masking warning banner),
    (b) 7-Lane Event Swimlane separating Mode A vs Mode B Burner & Filtered Ambient,
    (c) 0 dB-Referenced 5m Trend.
    """
    _ = (df_full, unit_lbl)
    ts = df_win["ts_dt"]
    tz_info = ts.dt.tz
    tz_lbl = str(tz_info) if tz_info is not None else "Local"
    date_str = ts.iloc[0].strftime("%Y-%m-%d")
    win_t0 = ts.iloc[0].strftime("%H:%M")
    win_t1 = ts.iloc[-1].strftime("%H:%M")

    has_mask_warn = masking is not None and masking.warn
    fig = plt.figure(figsize=(15.5, 11.8 if has_mask_warn else 11.4), facecolor="#ffffff")

    regime_note = ""
    if regime.detected:
        if regime.applied_filter:
            regime_note = f"  |  Outdoor Session Only (Auto-trimmed {regime.indoor_mins}m indoor before {regime.start_ts.strftime('%H:%M')})"
        else:
            regime_note = f"  |  Outdoor Session from {regime.start_ts.strftime('%H:%M')} (Baseline outdoor-only)"
    fig.text(
        0.035,
        0.964,
        f"NoiseEventLogger — Daily Acoustic Executive Summary ({date_str})",
        fontsize=15.5,
        fontweight="bold",
        color="#1a252f",
    )
    fig.text(
        0.035,
        0.935,
        f"Window: {win_t0}–{win_t1} ({len(df_win)} min)  |  Quiet Baseline: {quiet_label}{regime_note}",
        fontsize=9.8,
        color="#566573",
    )

    # --- (a) 4 KPI Cards spanning full width ---
    kpi_bottom = 0.800 if has_mask_warn else 0.788
    kpi_height = 0.118 if has_mask_warn else 0.128
    ax_kpi = fig.add_axes([0.035, kpi_bottom, 0.940, kpi_height])
    ax_kpi.set_xlim(0, 1)
    ax_kpi.set_ylim(0, 1)
    ax_kpi.axis("off")

    modes_arr = (
        df_win["detect_mode"].to_numpy()
        if "detect_mode" in df_win.columns
        else np.where(df_win["hf_alert"].to_numpy(dtype=bool), "clean", "none")
    )
    total_active = sum(ep.active_min for ep in episodes)
    has_v3_modes = bool(np.isin(modes_arr, ("simmer_mid", "high_fire")).any())
    total_mode_a = int(np.isin(modes_arr, ("simmer_mid", "clean")).sum())
    total_mode_b = int(np.isin(modes_arr, ("high_fire", "water_masked")).sum())
    if total_active > 0:
        lbl_a = "Mode A" if has_v3_modes else "Clean"
        lbl_b = "Mode B" if has_v3_modes else "Water-Masked"
        if total_mode_b > 0:
            target_sub = f"{len(episodes)} ep  |  {lbl_a} {total_mode_a}m · {lbl_b} {total_mode_b}m"
        else:
            target_sub = f"{len(episodes)} episode(s)  |  {lbl_a} {total_mode_a}m"
    else:
        target_sub = "0 episodes  |  0 min confirmed burner"

    if episodes:
        peak_ep = max(episodes, key=lambda e: e.max_delta_quiet_db)
        peak_delta_str = f"+{peak_ep.max_delta_quiet_db:.1f} dB"
        peak_sub_str = f"Peak {peak_ep.dominant_band} Hz ({peak_ep.code})  |  Hump +{max(e.max_prom_db for e in episodes):.1f} dB"
    else:
        peak_delta_str = "0.0 dB"
        peak_sub_str = "No persistent 2–5 kHz target detected"

    rej_source = rejected_raw if rejected_raw is not None else rejected_merged
    rej_union_mask = np.zeros(len(df_win), dtype=bool)
    for cl in rej_source:
        rej_union_mask |= ((ts >= cl.start_ts) & (ts <= cl.end_ts)).to_numpy()
    rej_unique_min = int((rej_union_mask & (~df_win["hf_alert"].to_numpy(dtype=bool))).sum())
    ev_str = "0 False Alarms"
    if evening_cutoff:
        ev_alerts = int(((df_win["ts_dt"].dt.strftime("%H:%M") >= evening_cutoff) & df_win["hf_alert"]).sum())
        ev_str = f"{ev_alerts} alerts >= {evening_cutoff}"

    v_start = int(df_win["vbat_mv"].iloc[0])
    v_end = int(df_win["vbat_mv"].iloc[-1])
    hrs = max((ts.iloc[-1] - ts.iloc[0]).total_seconds() / 3600.0, 1e-3)
    drain = (v_start - v_end) / hrs
    clips = int(df_win["clips"].sum())
    has_env, temp_v, rh_v, _ = extract_valid_env(df_win)
    qa_tag = (
        f"QA: MASK {masking.total_mins}m"
        if (masking is not None and masking.warn)
        else "QA: OK"
    )
    if has_env and np.isfinite(temp_v).any():
        env_sub = f"T {np.nanmin(temp_v):.0f}–{np.nanmax(temp_v):.0f}°C · RH {np.nanmin(rh_v):.0f}–{np.nanmax(rh_v):.0f}%  |  {qa_tag}"
    else:
        env_sub = f"Drain {drain:.0f}mV/h · {clips} clips  |  {qa_tag}"

    cards = [
        (
            "TARGET BURNER (2–5 kHz)",
            f"{total_active} min",
            target_sub,
            "#c0392b" if total_active > 0 else "#27ae60",
            "#fdf2f2" if total_active > 0 else "#eefaf2",
        ),
        (
            "MAX EMERGENCE vs QUIET",
            peak_delta_str,
            peak_sub_str,
            "#d35400",
            "#fef6ee",
        ),
        (
            "NON-TARGET FILTERED OUT",
            f"{rej_unique_min} min",
            f"{len(rejected_merged)} merged cluster(s)  |  {ev_str}",
            "#0e8a8a",
            "#eef9f9",
        ),
        (
            "HARDWARE & PLACEMENT QA",
            f"{v_start}→{v_end} mV",
            env_sub,
            "#b95800" if has_mask_warn else "#2c3e50",
            "#fef9f2" if has_mask_warn else "#f4f6f8",
        ),
    ]

    gap_x = 0.020
    pad_b = 0.005
    card_w = (1.0 - 3.0 * gap_x - 2.0 * pad_b) / 4.0
    for idx, (title, value, sub, accent, bg) in enumerate(cards):
        x0 = pad_b + idx * (card_w + gap_x)
        box = patches.FancyBboxPatch(
            (x0, 0.04),
            card_w,
            0.90,
            boxstyle=f"round,pad={pad_b},rounding_size=0.022",
            facecolor=bg,
            edgecolor="#d5dbdb",
            linewidth=1.1,
        )
        ax_kpi.add_patch(box)
        bar = patches.FancyBboxPatch(
            (x0, 0.85),
            card_w,
            0.09,
            boxstyle=f"round,pad={pad_b},rounding_size=0.018",
            facecolor=accent,
            edgecolor="none",
        )
        ax_kpi.add_patch(bar)
        ax_kpi.text(x0 + 0.014, 0.72, title, fontsize=8.2, fontweight="bold", color="#4d5656", va="center")
        ax_kpi.text(x0 + 0.014, 0.43, value, fontsize=18.0, fontweight="bold", color=accent, va="center")
        ax_kpi.text(x0 + 0.014, 0.16, sub, fontsize=7.8, color="#566573", va="center")

    if has_mask_warn and masking is not None:
        ax_qa = fig.add_axes([0.035, 0.748, 0.940, 0.038])
        ax_qa.set_xlim(0, 1)
        ax_qa.set_ylim(0, 1)
        ax_qa.axis("off")
        qa_box = patches.FancyBboxPatch(
            (0.002, 0.08),
            0.996,
            0.84,
            boxstyle="round,pad=0.004,rounding_size=0.014",
            facecolor="#fef5e7",
            edgecolor="#e67e22",
            linewidth=1.1,
        )
        ax_qa.add_patch(qa_box)
        ax_qa.text(
            0.012,
            0.50,
            f"PLACEMENT QA WARNING — High Local HF/Water Masking ({masking.total_mins} min / {masking.pct_window:.0f}% of window; "
            f"longest {masking.longest_window} [{masking.longest_run_min}m]): "
            "Relocate mic farther from nearby water/hiss sources to avoid masking weak burner targets.",
            fontsize=8.3,
            fontweight="bold",
            color="#9c4a00",
            va="center",
        )

    gs = fig.add_gridspec(
        2,
        1,
        height_ratios=[1.54, 1.05],
        hspace=0.45,
        left=0.184,
        right=0.975,
        top=0.710 if has_mask_warn else 0.735,
        bottom=0.062,
    )

    # --- (b) 7-Lane Event Swimlane / Gantt Timeline ---
    ax_gantt = fig.add_subplot(gs[0])
    lane_specs = [
        ("TARGET: Gas Burner\n(Mode A: 2k+4k)", "TARGET_CLEAN", "#c0392b", 0.54),
        ("TARGET: High-Fire Peak\n(Mode B: 3.15–5 kHz)", "TARGET_WM", "#e67e22", 0.54),
        ("Heavy A/C Condenser\n(63 & 250 Hz Load)", "Heavy A/C Condenser (63 & 250 Hz Load)", "#6c5ce7", 0.44),
        ("Water / Rain / Hose /\nOverflow Basin", "WATER_LANE", "#0097a7", 0.44),
        ("Low-Freq Traffic / A/C /\nPump (63–250 Hz)", "Low-Freq Traffic / A/C / Pump (63–250 Hz)", "#b7950b", 0.44),
        ("Crickets (8 kHz)", "Nighttime 8 kHz Insect Tones (Crickets)", "#8d6e63", 0.44),
        ("Ultrasonic (16–20 kHz)", "Evening 16–20 kHz Ultrasonic Events", "#c2185b", 0.44),
    ]
    n_lanes = len(lane_specs)
    y_positions = [n_lanes - 1 - i for i in range(n_lanes)]

    for idx_y, y_pos in enumerate(y_positions):
        if idx_y == 0:
            bg_c = "#fff5f5"
        elif idx_y == 1:
            bg_c = "#fff9f0"
        else:
            bg_c = "#f8f9fa" if y_pos % 2 == 0 else "#ffffff"
        ax_gantt.axhspan(y_pos - 0.45, y_pos + 0.45, facecolor=bg_c, edgecolor="none", zorder=0)
        ax_gantt.axhline(y_pos - 0.48, color="#e5e8e8", linewidth=0.7, zorder=1)
    ax_gantt.axhline(y_positions[1] - 0.48, color="#bdc3c7", linewidth=1.1, linestyle="-", zorder=2)

    x_start_dt, x_end_dt, is_full_day = compute_xaxis_bounds(ts, full_day_axis=full_day_axis)
    x_lo_num = mdates.date2num(x_start_dt)
    x_hi_num = mdates.date2num(x_end_dt)
    span_num = max(x_hi_num - x_lo_num, 1.0 / 1440.0)

    lead_unrec_min = (ts.iloc[0] - x_start_dt).total_seconds() / 60.0 if is_full_day else 0.0
    trail_start_dt = ts.iloc[-1] + pd.Timedelta(seconds=60)
    trail_unrec_min = (x_end_dt - trail_start_dt).total_seconds() / 60.0 if is_full_day else 0.0

    if is_full_day and lead_unrec_min >= 15.0:
        ax_gantt.axvspan(x_start_dt, ts.iloc[0], color="#e5e7eb", alpha=0.58, zorder=1)
        if lead_unrec_min >= 45.0:
            lead_lbl = (
                f"Indoor Session\n(Auto-Trimmed)\n00:00–{ts.iloc[0].strftime('%H:%M')}"
                if (regime.detected and regime.applied_filter)
                else f"No Data / Power Off\n00:00–{ts.iloc[0].strftime('%H:%M')}"
            )
            ax_gantt.text(
                0.5 * (x_lo_num + mdates.date2num(ts.iloc[0])),
                0.5 * (n_lanes - 1),
                lead_lbl,
                ha="center",
                va="center",
                rotation=0 if lead_unrec_min >= 165.0 else 90,
                fontsize=7.3 if lead_unrec_min < 165.0 else 7.6,
                fontweight="bold",
                color="#475569",
                bbox=dict(boxstyle="round,pad=0.22", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.75),
                zorder=5,
            )

    if is_full_day and trail_unrec_min >= 15.0:
        ax_gantt.axvspan(trail_start_dt, x_end_dt, color="#e5e7eb", alpha=0.58, zorder=1)
        if trail_unrec_min >= 45.0:
            ax_gantt.text(
                0.5 * (mdates.date2num(trail_start_dt) + x_hi_num),
                0.5 * (n_lanes - 1),
                f"No Data / Power Off\n{ts.iloc[-1].strftime('%H:%M')}–24:00",
                ha="center",
                va="center",
                rotation=0 if trail_unrec_min >= 165.0 else 90,
                fontsize=7.3 if trail_unrec_min < 165.0 else 7.6,
                fontweight="bold",
                color="#475569",
                bbox=dict(boxstyle="round,pad=0.22", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.75),
                zorder=5,
            )

    if regime.detected and not regime.applied_filter and regime.start_ts > ts.iloc[0]:
        ax_gantt.axvspan(ts.iloc[0], regime.start_ts, color="#bdc3c7", alpha=0.22, zorder=1)
        ax_gantt.axvline(regime.start_ts, color="#34495e", linestyle="--", linewidth=1.1, zorder=4)
        indoor_frac = (mdates.date2num(regime.start_ts) - x_lo_num) / span_num
        if indoor_frac >= 0.12:
            x_in_mid = x_lo_num + 0.5 * (mdates.date2num(regime.start_ts) - x_lo_num)
            ax_gantt.text(
                x_in_mid,
                2.0,
                f"Indoor Session\n(Excluded from Baseline)\n→ Outdoors {regime.start_ts.strftime('%H:%M')}",
                ha="center",
                va="center",
                fontsize=8.2,
                fontweight="bold",
                color="#34495e",
                bbox=dict(boxstyle="round,pad=0.30", facecolor="#f4f6f7", edgecolor="#95a5a6", alpha=0.92, lw=0.8),
                zorder=5,
            )

    min_bar_days = max(3.5 / 1440.0, span_num * 0.004)

    def plot_mode_segments(mode_vals: Tuple[str, ...], y_lane: float, face_c: str, edge_c: str, h_bar: float) -> None:
        m_idx = np.where(np.isin(modes_arr, mode_vals))[0]
        if len(m_idx) == 0:
            return
        segs: List[List[int]] = [[int(m_idx[0])]]
        for k_i in m_idx[1:]:
            dt_m = (ts.iloc[k_i] - ts.iloc[segs[-1][-1]]).total_seconds() / 60.0
            if dt_m <= 2.1:
                segs[-1].append(int(k_i))
            else:
                segs.append([int(k_i)])
        for seg in segs:
            t0 = mdates.date2num(ts.iloc[seg[0]])
            t1 = mdates.date2num(ts.iloc[seg[-1]] + pd.Timedelta(seconds=60))
            w = max(t1 - t0, min_bar_days)
            ax_gantt.barh(
                y_lane,
                w,
                left=t0,
                height=h_bar,
                color=face_c,
                edgecolor=edge_c,
                linewidth=0.75,
                alpha=0.93,
                zorder=3,
            )

    plot_mode_segments(("simmer_mid", "clean"), y_positions[0], "#c0392b", "#7b241c", lane_specs[0][3])
    plot_mode_segments(("high_fire", "water_masked"), y_positions[1], "#e67e22", "#a04000", lane_specs[1][3])

    used_tiers = 0
    if episodes:
        ranked = sorted(enumerate(episodes), key=lambda kv: (kv[1].active_min, kv[1].max_delta_quiet_db), reverse=True)[:5]
        keep_idx = sorted(k for k, _ in ranked)
        ep_centers: List[float] = []
        ep_labels: List[str] = []
        ep_objs: List[HfEpisode] = []
        for k in keep_idx:
            ep = episodes[k]
            t0 = mdates.date2num(ep.start_ts)
            t1 = mdates.date2num(ep.end_ts + pd.Timedelta(seconds=60))
            ep_centers.append(0.5 * (t0 + t1))
            tag = " HF" if ep.detect_mode == "high_fire" else (" WM" if ep.detect_mode == "water_masked" else (" Mix" if ep.detect_mode == "mixed" else ""))
            ep_labels.append(
                f"{ep.code} {ep.start_ts.strftime('%H:%M')}–{ep.end_ts.strftime('%H:%M')} ({ep.active_min}m{tag}, +{ep.max_delta_quiet_db:.0f}dB)"
            )
            ep_objs.append(ep)
        placed = layout_non_overlapping_callouts(
            ep_centers,
            ep_labels,
            x_lo_num,
            x_hi_num,
            max_tiers=3,
            char_frac=0.0080,
            pad_frac=0.028,
            gap_frac=0.015,
        )
        used_tiers = max(t for _, t in placed) + 1
        for ep, xc, txt, (xt, tier) in zip(ep_objs, ep_centers, ep_labels, placed):
            is_wm = ep.detect_mode in ("high_fire", "water_masked")
            y_anchor = (y_positions[1] + 0.27) if is_wm else (y_positions[0] + 0.27)
            y_txt = y_positions[0] + 0.46 + (tier * 0.68)
            txt_c = "#a04000" if is_wm else "#922b21"
            bg_b = "#fef5e7" if is_wm else "#fff5f5"
            ed_b = "#e67e22" if is_wm else "#e6b0aa"
            arr_c = "#d35400" if is_wm else "#c0392b"
            # Draw leader line behind all callout boxes (zorder=4) so lines never cross over text (zorder=7)
            ax_gantt.plot(
                [xc, xt],
                [y_anchor, y_txt],
                color=arr_c,
                linewidth=0.80,
                alpha=0.85,
                zorder=4,
            )
            ax_gantt.text(
                xt,
                y_txt,
                txt,
                ha="center",
                va="bottom",
                fontsize=7.3,
                fontweight="bold",
                color=txt_c,
                bbox=dict(boxstyle="round,pad=0.22", facecolor=bg_b, edgecolor=ed_b, lw=0.85),
                zorder=7,
            )

    cat_to_lane: Dict[str, Tuple[int, str, float]] = {
        spec[1]: (y_positions[i], spec[2], spec[3]) for i, spec in enumerate(lane_specs) if i >= 2
    }
    water_y, water_col, water_h = cat_to_lane["WATER_LANE"]
    cat_to_lane["Broadband Water Spray / Fountain / Hose"] = (water_y, water_col, water_h)
    cat_to_lane["Water: Overflow Basin (16k Steady)"] = (water_y, "#0097a7", water_h)
    cat_to_lane["Water: Hose Carport Wash (12.5–16k Var)"] = (water_y, "#0284c7", water_h)
    cat_to_lane["Water: Brief Rain (1k–16k Flat + RH)"] = (water_y, "#2563eb", water_h)

    longest_by_lane: Dict[int, Tuple[RejectedCluster, str]] = {}
    labeled_ids: set = set()
    for cl in rejected_merged:
        if cl.category not in cat_to_lane:
            continue
        y_l, col, h_l = cat_to_lane[cl.category]
        t0 = mdates.date2num(cl.start_ts)
        t1 = mdates.date2num(cl.end_ts + pd.Timedelta(seconds=60))
        w = max(t1 - t0, min_bar_days)
        ax_gantt.barh(
            y_l,
            w,
            left=t0,
            height=h_l,
            color=col,
            edgecolor="none",
            alpha=0.78,
            zorder=3,
        )
        if y_l not in longest_by_lane or cl.minutes > longest_by_lane[y_l][0].minutes:
            longest_by_lane[y_l] = (cl, col)
        if (t1 - t0) >= 0.14 * span_num and cl.minutes >= 15:
            xm = 0.5 * (t0 + t1)
            ax_gantt.text(
                xm,
                y_l,
                f"{cl.start_ts.strftime('%H:%M')}–{cl.end_ts.strftime('%H:%M')} ({cl.minutes}m)",
                ha="center",
                va="center",
                fontsize=7.6,
                fontweight="bold",
                color="#ffffff",
                zorder=5,
            )
            labeled_ids.add(id(cl))

    for y_l, (cl, col) in longest_by_lane.items():
        if cl.minutes < 10 or id(cl) in labeled_ids:
            continue
        t0 = mdates.date2num(cl.start_ts)
        t1 = mdates.date2num(cl.end_ts + pd.Timedelta(seconds=60))
        xm = min(max(0.5 * (t0 + t1), x_lo_num + 0.08 * span_num), x_hi_num - 0.08 * span_num)
        ax_gantt.text(
            xm,
            y_l,
            f"{cl.start_ts.strftime('%H:%M')}–{cl.end_ts.strftime('%H:%M')} ({cl.minutes}m)",
            ha="center",
            va="center",
            fontsize=7.5,
            fontweight="bold",
            color="#2c3e50",
            bbox=dict(boxstyle="round,pad=0.18", facecolor="#ffffff", edgecolor=col, alpha=0.92, lw=0.75),
            zorder=5,
        )

    ax_gantt.set_yticks(y_positions)
    ax_gantt.set_yticklabels([s[0] for s in lane_specs], fontsize=8.4, fontweight="bold")
    ax_gantt.get_yticklabels()[0].set_color("#a93226")
    ax_gantt.get_yticklabels()[1].set_color("#b95800")
    top_pad = 0.30 + (used_tiers * 0.72) if used_tiers > 0 else -0.20
    ax_gantt.set_ylim(-0.55, n_lanes + top_pad)
    ax_gantt.grid(True, axis="x", linestyle=":", alpha=0.35, zorder=0)
    ax_gantt.set_title(
        "Event Classification Swimlane (Dual-Mode v3.2 Burner Target vs Automatically Filtered Ambient Sources)",
        loc="left",
        fontsize=10.8,
        fontweight="bold",
        color="#1a252f",
        pad=10,
    )
    format_hourly_xaxis(ax_gantt, ts, full_day_axis=full_day_axis)
    ax_gantt.spines["top"].set_visible(False)
    ax_gantt.spines["right"].set_visible(False)

    # --- (c) Simplified 0 dB-Referenced Positive Trend (5-min Rolling Median) ---
    ax_trend = fig.add_subplot(gs[1], sharex=ax_gantt)
    if is_full_day and lead_unrec_min >= 15.0:
        ax_trend.axvspan(x_start_dt, ts.iloc[0], color="#e5e7eb", alpha=0.58, zorder=0)
    if is_full_day and trail_unrec_min >= 15.0:
        ax_trend.axvspan(trail_start_dt, x_end_dt, color="#e5e7eb", alpha=0.58, zorder=0)
    roll_win = min(5, max(1, len(df_win)))
    delta_4k_pos = np.maximum(l90_mat[:, 18] - quiet_vec[18], 0.0)
    delta_4k_smooth = pd.Series(delta_4k_pos).rolling(roll_win, center=True, min_periods=1).median().to_numpy()
    hump_pos = np.maximum(df_win["hf_prom_db"].to_numpy(dtype=float), 0.0)
    hump_smooth = pd.Series(hump_pos).rolling(roll_win, center=True, min_periods=1).median().to_numpy()
    alert_mask = df_win["hf_alert"].to_numpy(dtype=bool)

    # Break background trend lines across power-off gaps (> 5 min) and shade wide gaps (>= 20 min)
    ts_exec_num = mdates.date2num(ts)
    exec_gaps: List[Tuple[float, float]] = []
    trend_x_list: List[float] = []
    trend_d4k_list: List[float] = []
    trend_hump_list: List[float] = []
    for i in range(len(ts_exec_num)):
        trend_x_list.append(ts_exec_num[i])
        trend_d4k_list.append(float(delta_4k_smooth[i]))
        trend_hump_list.append(float(hump_smooth[i]))
        if i + 1 < len(ts_exec_num) and (ts_exec_num[i + 1] - ts_exec_num[i]) > (5.0 / 1440.0):
            g0 = ts_exec_num[i] + (0.5 / 1440.0)
            g1 = ts_exec_num[i + 1] - (0.5 / 1440.0)
            if g1 > g0:
                exec_gaps.append((g0, g1))
            trend_x_list.append(0.5 * (ts_exec_num[i] + ts_exec_num[i + 1]))
            trend_d4k_list.append(np.nan)
            trend_hump_list.append(np.nan)

    for g0, g1 in exec_gaps:
        ax_trend.axvspan(g0, g1, color="#e5e7eb", alpha=0.65, zorder=0)
        if int(round((g1 - g0) * 1440.0)) >= 20:
            ax_gantt.axvspan(g0, g1, color="#e5e7eb", alpha=0.55, zorder=1)
            ax_gantt.text(
                0.5 * (g0 + g1),
                0.5 * (n_lanes - 1),
                f"Power Off\n({int(round((g1 - g0) * 1440.0))}m)",
                ha="center",
                va="center",
                fontsize=7.2,
                fontweight="bold",
                color="#475569",
                bbox=dict(boxstyle="round,pad=0.20", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.7),
                zorder=5,
            )

    # Full background curves rendered in calm muted slate so rejected ambient noise never steals focus
    ax_trend.plot(
        np.asarray(trend_x_list, dtype=float),
        np.asarray(trend_d4k_list, dtype=float),
        color="#94a3b8",
        linewidth=1.35,
        alpha=0.58,
        label="Ambient 4 kHz (Rejected)",
        zorder=2,
    )
    ax_trend.plot(
        np.asarray(trend_x_list, dtype=float),
        np.asarray(trend_hump_list, dtype=float),
        color="#94a3b8",
        linestyle=":",
        linewidth=1.15,
        alpha=0.55,
        label="Ambient Hump (Rejected)",
        zorder=2,
    )
    ax_trend.axhline(
        MODE_A_MIN_PROM_4K_DB,
        color="#94a3b8",
        linestyle="--",
        linewidth=1.0,
        alpha=0.80,
        label=f"Mode A Prom Gate (+{MODE_A_MIN_PROM_4K_DB:.1f} dB)",
        zorder=2,
    )

    # Highlight ONLY Confirmed Burner episodes in vivid Dark Red (Clean) / Orange (Water-Masked) + subtle Green Hump
    def plot_confirmed_segments(mode_vals: Tuple[str, ...], line_c: str, lbl_txt: str) -> None:
        m_idx = np.where(np.isin(modes_arr, mode_vals))[0]
        if len(m_idx) == 0:
            return
        segs: List[List[int]] = [[int(m_idx[0])]]
        for k_i in m_idx[1:]:
            if (k_i - segs[-1][-1]) <= 1:
                segs[-1].append(int(k_i))
            else:
                segs.append([int(k_i)])
        for s_num, seg in enumerate(segs):
            # Extend 1 index into adjacent alert point so clean/wm transitions join cleanly
            i0 = max(0, seg[0] - 1) if (seg[0] > 0 and alert_mask[seg[0] - 1]) else seg[0]
            i1 = seg[-1]
            sl = slice(i0, i1 + 1)
            ax_trend.plot(
                ts.iloc[sl],
                delta_4k_smooth[sl],
                color=line_c,
                linewidth=2.3,
                marker="o" if (i1 == i0) else None,
                markersize=2.8 if (i1 == i0) else 0,
                label=lbl_txt if s_num == 0 else None,
                zorder=5,
            )

    plot_confirmed_segments(("simmer_mid", "clean"), "#c0392b", "Burner 4 kHz (Mode A)")
    plot_confirmed_segments(("high_fire", "water_masked"), "#e67e22", "Burner 4 kHz (Mode B)")

    if alert_mask.any():
        hump_conf = np.where(alert_mask, hump_smooth, np.nan)
        ax_trend.plot(
            ts,
            hump_conf,
            color="#27ae60",
            linewidth=1.55,
            alpha=0.90,
            label="Burner Hump (+dB)",
            zorder=4,
        )

    lbl_clean_done = False
    lbl_wm_done = False
    for ep in episodes:
        is_wm = ep.detect_mode in ("high_fire", "water_masked")
        if is_wm:
            ep_c = "#e67e22"
            ep_lbl = "Mode B / High-Fire Episode" if not lbl_wm_done else None
            lbl_wm_done = True
        else:
            ep_c = "#e74c3c"
            ep_lbl = "Mode A / Mixed Episode" if not lbl_clean_done else None
            lbl_clean_done = True
        ax_trend.axvspan(
            ep.start_ts,
            ep.end_ts + pd.Timedelta(seconds=60),
            color=ep_c,
            alpha=0.14,
            label=ep_lbl,
            zorder=1,
        )

    if regime.detected and not regime.applied_filter and regime.start_ts > ts.iloc[0]:
        ax_trend.axvspan(ts.iloc[0], regime.start_ts, color="#bdc3c7", alpha=0.18, zorder=0)
        ax_trend.axvline(regime.start_ts, color="#34495e", linestyle="--", linewidth=1.0, zorder=3)

    # Anchor Y-axis scale to confirmed burner peaks so brief rejected spikes never squash real episodes
    if alert_mask.any():
        conf_peak = float(max(np.nanmax(delta_4k_smooth[alert_mask]), np.nanmax(hump_smooth[alert_mask]), 10.0))
        y_top = max(12.0, float(np.ceil((conf_peak * 1.24) / 2.0) * 2.0))
    else:
        amb_peak = float(max(np.nanmax(delta_4k_smooth), 10.0))
        y_top = max(12.0, float(np.ceil((amb_peak * 1.22) / 2.0) * 2.0))

    # Label the single largest rejected non-burner spike if prominent (prevents stakeholder confusion)
    non_alert_idx = np.where(~alert_mask)[0]
    if len(non_alert_idx) > 0:
        combined_non = np.maximum(delta_4k_smooth[non_alert_idx], hump_smooth[non_alert_idx])
        best_rel = int(np.argmax(combined_non))
        best_val = float(combined_non[best_rel])
        if best_val >= max(8.5, y_top * 0.62):
            pk_i = int(non_alert_idx[best_rel])
            pk_ts = ts.iloc[pk_i]
            pk_y = min(best_val, y_top * 0.94)
            x_frac = (mdates.date2num(pk_ts) - x_lo_num) / span_num
            dx_pts = -54 if x_frac > 0.78 else (10 if x_frac < 0.22 else -28)
            ax_trend.annotate(
                f"{pk_ts.strftime('%H:%M')} Rejected spike\n(non-burner, +{best_val:.0f} dB)",
                xy=(pk_ts, pk_y),
                xytext=(dx_pts, -14 if best_val >= y_top * 0.85 else 10),
                textcoords="offset points",
                ha="left" if dx_pts > 0 else "right",
                va="top" if best_val >= y_top * 0.85 else "bottom",
                fontsize=7.3,
                color="#475569",
                bbox=dict(boxstyle="round,pad=0.22", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.75),
                arrowprops=dict(arrowstyle="->", color="#64748b", lw=0.75),
                zorder=6,
            )

    ax_trend.set_ylim(0.0, y_top)
    ax_trend.yaxis.set_major_locator(mticker.MaxNLocator(nbins=6, integer=True, steps=[1, 2, 4, 5, 10]))
    ax_trend.yaxis.set_major_formatter(mticker.FuncFormatter(lambda v, _: f"+{int(round(v))} dB" if v > 0 else "0 dB"))
    ax_trend.set_ylabel("Excess Above Quiet (+dB)", fontsize=9.5, fontweight="bold")
    ax_trend.set_xlabel(f"Local Time ({tz_lbl})", fontsize=9.5, fontweight="bold")
    ax_trend.grid(True, linestyle=":", alpha=0.35)
    ax_trend.spines["top"].set_visible(False)
    ax_trend.spines["right"].set_visible(False)
    ax_trend.set_title(
        "Simplified Target Strength Trend (0 dB = Quiet Outdoor Baseline; Positive = Louder)",
        loc="left",
        fontsize=11.0,
        fontweight="bold",
        color="#1a252f",
        pad=36,
    )
    ax_trend.legend(
        loc="lower left",
        bbox_to_anchor=(0.0, 1.015),
        ncol=4,
        frameon=False,
        fontsize=7.8,
        columnspacing=1.0,
    )
    format_hourly_xaxis(ax_trend, ts, full_day_axis=full_day_axis)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=190)
    plt.close(fig)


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
    gain_db_ref: float = 33.0,
    cal_db_ref: float = 0.0,
    has_valid_floor: bool = True,
    regime: Optional[OutdoorRegimeInfo] = None,
    full_day_axis: bool = True,
) -> None:
    """Render clean Technical Deep-Dive PNG:
    Panel 1: L90 Spectrogram (fixed gain-aware contrast + 2-5 kHz target band box)
    Panel 2: Delta L90 vs Quiet Baseline (vmin=-5, vmax=+12 dB) + top hf_alert strip + EP-XX callouts
    Panel 3 (Phase 5 only): SHTC3 Ambient Temp, Dew Point & RH (%) with full spectrogram height preserved.
    """
    _ = rejected
    ts = df["ts_dt"]
    ts_num = mdates.date2num(ts)
    delta_mat = l90_mat - quiet_vec
    n_bands = l90_mat.shape[1]
    has_env, temp_v, rh_v, dew_v = extract_valid_env(df)

    if has_env:
        fig, axes = plt.subplots(
            3,
            1,
            figsize=(15.5, 11.4),
            sharex=True,
            gridspec_kw={"height_ratios": [1.45, 1.55, 0.78]},
            constrained_layout=True,
        )
    else:
        fig, axes = plt.subplots(
            2,
            1,
            figsize=(15.5, 9.2),
            sharex=True,
            gridspec_kw={"height_ratios": [1.45, 1.55]},
            constrained_layout=True,
        )

    if has_valid_floor:
        shift = (gain_db_ref - 33.0) + cal_db_ref
        l90_vmin = -88.0 + shift
        l90_vmax = -65.0 + shift
    else:
        mid_slice = l90_mat[:, 10 : min(24, n_bands)]
        l90_vmin = float(np.percentile(mid_slice, 5))
        l90_vmax = float(np.percentile(mid_slice, 98.5))
        if l90_vmax <= l90_vmin + 5.0:
            l90_vmax = l90_vmin + 20.0

    # Build gap-aware pcolormesh edges (inserting NaN columns whenever dt > 5 min so
    # power-off/battery-sleep gaps show cleanly as blank gray bands instead of smeared colors)
    half_min_days = 0.5 / 1440.0
    gap_threshold_days = 5.0 / 1440.0
    x_edges_list: List[float] = []
    l90_cols: List[np.ndarray] = []
    delta_cols: List[np.ndarray] = []
    gap_spans: List[Tuple[float, float]] = []

    if len(ts_num) == 1:
        x_edges_list = [ts_num[0] - half_min_days, ts_num[0] + half_min_days]
        l90_cols.append(l90_mat[0])
        delta_cols.append(delta_mat[0])
    else:
        x_edges_list.append(ts_num[0] - half_min_days)
        for i in range(len(ts_num)):
            l90_cols.append(l90_mat[i])
            delta_cols.append(delta_mat[i])
            if i + 1 < len(ts_num):
                dt_days = ts_num[i + 1] - ts_num[i]
                if dt_days > gap_threshold_days:
                    g0 = ts_num[i] + half_min_days
                    g1 = ts_num[i + 1] - half_min_days
                    if g1 > g0:
                        x_edges_list.append(g0)
                        l90_cols.append(np.full(n_bands, np.nan, dtype=float))
                        delta_cols.append(np.full(n_bands, np.nan, dtype=float))
                        x_edges_list.append(g1)
                        gap_spans.append((g0, g1))
                    else:
                        x_edges_list.append(0.5 * (ts_num[i] + ts_num[i + 1]))
                else:
                    x_edges_list.append(0.5 * (ts_num[i] + ts_num[i + 1]))
            else:
                x_edges_list.append(ts_num[i] + half_min_days)

    x_mesh = np.asarray(x_edges_list, dtype=float)
    y_mesh = np.arange(n_bands + 1, dtype=float) - 0.5
    l90_plot = np.column_stack(l90_cols)
    delta_plot = np.column_stack(delta_cols)
    mesh_shading = "flat"

    cmap_l90 = plt.get_cmap("magma").copy()
    cmap_l90.set_bad(color="#e5e7eb")
    cmap_delta = plt.get_cmap("RdBu_r").copy()
    cmap_delta.set_bad(color="#e5e7eb")

    date_str = ts.iloc[0].strftime("%Y-%m-%d")
    t_range = f"{ts.iloc[0].strftime('%H:%M')} to {ts.iloc[-1].strftime('%H:%M')}"
    tz_info = ts.dt.tz
    tz_lbl = str(tz_info) if tz_info is not None else "Local"
    x_start_dt, x_end_dt, is_full_day = compute_xaxis_bounds(ts, full_day_axis=full_day_axis)
    x_lo_num = mdates.date2num(x_start_dt)
    x_hi_num = mdates.date2num(x_end_dt)

    # --- Panel 1: 1/3-Octave L90 Spectrogram ---
    ax0 = axes[0]
    ax0.set_facecolor("#e5e7eb")
    im0 = ax0.pcolormesh(
        x_mesh,
        y_mesh,
        l90_plot,
        shading=mesh_shading,
        cmap=cmap_l90,
        vmin=l90_vmin,
        vmax=l90_vmax,
    )
    ax0.set_yticks(np.arange(n_bands))
    ax0.set_yticklabels(labels, fontsize=7.8)
    ax0.set_ylim(-0.5, n_bands - 0.5)
    ax0.set_ylabel("1/3-Octave (Hz)", fontweight="bold")
    ax0.set_title(
        f"{date_str} Technical L90 Spectrogram ({unit_lbl}, contrast [{l90_vmin:.0f}, {l90_vmax:.0f}]) — {t_range}",
        fontweight="bold",
        fontsize=11.0,
    )
    cb0 = fig.colorbar(im0, ax=ax0, pad=0.01)
    cb0.set_label(f"L90 ({unit_lbl})")

    # --- Panel 2: Delta L90 vs Quiet Baseline (vmin=-5, vmax=+12 dB) + top hf_alert / AC strip ---
    ax1 = axes[1]
    ax1.set_facecolor("#e5e7eb")
    im1 = ax1.pcolormesh(
        x_mesh,
        y_mesh,
        delta_plot,
        shading=mesh_shading,
        cmap=cmap_delta,
        vmin=-5.0,
        vmax=12.0,
    )
    ax1.set_yticks(np.arange(n_bands))
    ax1.set_yticklabels(labels, fontsize=7.8)
    top_strip_y = n_bands + 0.55
    ax1.axhline(n_bands - 0.5, color="#2c3e50", linewidth=0.9)
    ax1.set_ylabel("1/3-Octave (Hz)", fontweight="bold")
    ax1.set_title(
        f"Delta L90 vs Quiet Baseline ({quiet_label}) — Positive = Louder (dB)  |  Top Strip: Red=Mode A, Orange=Mode B, Purple=Heavy A/C (Rej)",
        fontweight="bold",
        fontsize=10.3,
    )
    cb1 = fig.colorbar(im1, ax=ax1, pad=0.01)
    cb1.set_label("Delta L90 (dB)")

    for g0, g1 in gap_spans:
        gap_mins = int(round((g1 - g0) * 1440.0))
        if gap_mins >= 20:
            gx = 0.5 * (g0 + g1)
            for ax in (ax0, ax1):
                ax.text(
                    gx,
                    12.0,
                    f"No Data / Power Off\n({gap_mins} min)",
                    ha="center",
                    va="center",
                    rotation=90,
                    fontsize=7.6,
                    fontweight="bold",
                    color="#475569",
                    bbox=dict(boxstyle="round,pad=0.22", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.7),
                    zorder=6,
                )

    lead_unrec_min = (ts.iloc[0] - x_start_dt).total_seconds() / 60.0 if is_full_day else 0.0
    trail_start_dt = ts.iloc[-1] + pd.Timedelta(seconds=60)
    trail_unrec_min = (x_end_dt - trail_start_dt).total_seconds() / 60.0 if is_full_day else 0.0

    if is_full_day and lead_unrec_min >= 30.0:
        gx_lead = 0.5 * (x_lo_num + mdates.date2num(ts.iloc[0]))
        lead_txt = (
            f"Indoor / Trimmed\n(00:00–{ts.iloc[0].strftime('%H:%M')})"
            if (regime is not None and regime.detected and regime.applied_filter)
            else f"No Data / Power Off\n(00:00–{ts.iloc[0].strftime('%H:%M')})"
        )
        rot_lead = 0 if lead_unrec_min >= 165.0 else 90
        for ax in (ax0, ax1):
            ax.text(
                gx_lead,
                7.2,
                lead_txt,
                ha="center",
                va="center",
                rotation=rot_lead,
                fontsize=7.6,
                fontweight="bold",
                color="#475569",
                bbox=dict(boxstyle="round,pad=0.22", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.75),
                zorder=6,
            )

    if is_full_day and trail_unrec_min >= 30.0:
        gx_trail = 0.5 * (mdates.date2num(trail_start_dt) + x_hi_num)
        rot_trail = 0 if trail_unrec_min >= 165.0 else 90
        for ax in (ax0, ax1):
            ax.text(
                gx_trail,
                7.2,
                f"No Data / Power Off\n({ts.iloc[-1].strftime('%H:%M')}–24:00)",
                ha="center",
                va="center",
                rotation=rot_trail,
                fontsize=7.6,
                fontweight="bold",
                color="#475569",
                bbox=dict(boxstyle="round,pad=0.22", facecolor="#f8fafc", edgecolor="#cbd5e1", alpha=0.92, lw=0.75),
                zorder=6,
            )

    for ax in (ax0, ax1):
        ax.axhline(14.5, color="#00e5ff", linestyle="--", linewidth=1.2, alpha=0.92, zorder=4)
        ax.axhline(19.5, color="#00e5ff", linestyle="--", linewidth=1.2, alpha=0.92, zorder=4)
        ax.text(
            0.996,
            17.0,
            "Target 2–5 kHz",
            transform=ax.get_yaxis_transform(),
            ha="right",
            va="center",
            fontsize=7.6,
            fontweight="bold",
            color="#00e5ff",
            bbox=dict(boxstyle="round,pad=0.18", facecolor="#0d1b2a", edgecolor="#00e5ff", alpha=0.78, lw=0.7),
            zorder=5,
        )
        if regime is not None and regime.detected and not regime.applied_filter and regime.start_ts > ts.iloc[0]:
            ax.axvline(regime.start_ts, color="#f1c40f", linestyle="-.", linewidth=1.3, alpha=0.95, zorder=5)

    if regime is not None and regime.detected and not regime.applied_filter and regime.start_ts > ts.iloc[0]:
        ax0.text(
            regime.start_ts + pd.Timedelta(minutes=4),
            n_bands - 1.2,
            f"Outdoor -> {regime.start_ts.strftime('%H:%M')}",
            fontsize=7.8,
            fontweight="bold",
            color="#f9e79f",
            bbox=dict(boxstyle="round,pad=0.18", facecolor="#1c2833", edgecolor="#f1c40f", alpha=0.82, lw=0.7),
            va="top",
            zorder=6,
        )

    min_w = max(2.5 / 1440.0, (ts_num[-1] - ts_num[0]) * 0.0025) if len(ts_num) > 1 else (1.0 / 1440.0)
    if "hallway_inverter_ac" in df.columns:
        ac_idx = np.where(df["hallway_inverter_ac"].to_numpy(dtype=bool) & (~df["hf_alert"].to_numpy(dtype=bool)))[0]
        if len(ac_idx) > 0:
            ac_segs: List[List[int]] = [[int(ac_idx[0])]]
            for k_ac in ac_idx[1:]:
                if (ts_num[k_ac] - ts_num[ac_segs[-1][-1]]) <= (2.1 / 1440.0):
                    ac_segs[-1].append(int(k_ac))
                else:
                    ac_segs.append([int(k_ac)])
            for seg in ac_segs:
                t0_ac = ts_num[seg[0]]
                t1_ac = ts_num[seg[-1]] + (1.0 / 1440.0)
                w_ac = max(t1_ac - t0_ac, min_w)
                ax1.barh(top_strip_y, w_ac, left=t0_ac, height=0.72, color="#6c5ce7", edgecolor="none", alpha=0.80, zorder=3)

    alert_idx = np.where(df["hf_alert"].to_numpy(dtype=bool))[0]
    modes_col = df["detect_mode"].to_numpy() if "detect_mode" in df.columns else np.full(len(df), "clean")
    if len(alert_idx) > 0:
        for i_a in alert_idx:
            t_a = ts_num[i_a]
            c_tick = "#e67e22" if modes_col[i_a] in ("high_fire", "water_masked") else "#c0392b"
            ax1.barh(top_strip_y, min_w, left=t_a, height=0.85, color=c_tick, edgecolor="none", alpha=0.95, zorder=5)

    for ep in episodes:
        t0, t1 = mdates.date2num(ep.start_ts), mdates.date2num(ep.end_ts)
        for ax in (ax0, ax1):
            ax.axvline(t0, color="#00e5ff", linestyle=":", linewidth=0.95, alpha=0.75, zorder=4)
            ax.axvline(t1, color="#00e5ff", linestyle=":", linewidth=0.95, alpha=0.75, zorder=4)

    used_spec_tiers = 0
    if episodes and len(ts_num) > 1:
        ranked = sorted(enumerate(episodes), key=lambda kv: (kv[1].active_min, kv[1].max_delta_quiet_db), reverse=True)[:5]
        keep_idx = sorted(k for k, _ in ranked)
        ep_centers = [0.5 * (mdates.date2num(episodes[k].start_ts) + mdates.date2num(episodes[k].end_ts)) for k in keep_idx]
        ep_labels = [
            f"{episodes[k].code} {episodes[k].start_ts.strftime('%H:%M')}–{episodes[k].end_ts.strftime('%H:%M')} ({episodes[k].active_min}m"
            + (" HF)" if episodes[k].detect_mode == "high_fire" else (" WM)" if episodes[k].detect_mode == "water_masked" else (" Mix)" if episodes[k].detect_mode == "mixed" else ")")))
            for k in keep_idx
        ]
        placed = layout_non_overlapping_callouts(
            ep_centers,
            ep_labels,
            x_lo_num,
            x_hi_num,
            max_tiers=3,
            char_frac=0.0070,
            pad_frac=0.025,
            gap_frac=0.013,
        )
        used_spec_tiers = max(t for _, t in placed) + 1
        for k, xc, lbl, (xt, tier) in zip(keep_idx, ep_centers, ep_labels, placed):
            is_wm = episodes[k].detect_mode in ("high_fire", "water_masked")
            y_box = n_bands + 1.40 + (tier * 1.85)
            arr_c = "#d35400" if is_wm else "#c0392b"
            # Draw leader line behind callout boxes (zorder=4) and box text in front (zorder=7)
            ax1.plot(
                [xc, xt],
                [top_strip_y + 0.42, y_box],
                color=arr_c,
                linewidth=0.75,
                alpha=0.85,
                zorder=4,
            )
            ax1.text(
                xt,
                y_box,
                lbl,
                ha="center",
                va="bottom",
                fontsize=7.3,
                fontweight="bold",
                color="#a04000" if is_wm else "#922b21",
                bbox=dict(
                    boxstyle="round,pad=0.20",
                    facecolor="#fef5e7" if is_wm else "#ffffff",
                    edgecolor="#e67e22" if is_wm else "#c0392b",
                    lw=0.75,
                ),
                zorder=7,
            )

    y_top_lim = n_bands + (1.65 + used_spec_tiers * 1.95 if used_spec_tiers > 0 else 1.5)
    ax1.set_ylim(-0.5, y_top_lim)
    ax1.axhspan(n_bands - 0.5, y_top_lim, facecolor="#f8f9fa", edgecolor="none", zorder=1)

    # --- Panel 3 (Phase 5 only): SHTC3 Ambient Temperature, Dew Point & Relative Humidity ---
    if has_env:
        ax2 = axes[2]
        # Insert NaN breakpoints across power-off gaps (> 5 min) so lines do not connect across missing data
        if gap_spans:
            env_t_list: List[float] = []
            env_temp_list: List[float] = []
            env_dew_list: List[float] = []
            env_rh_list: List[float] = []
            for i in range(len(ts_num)):
                env_t_list.append(ts_num[i])
                env_temp_list.append(float(temp_v[i]))
                env_dew_list.append(float(dew_v[i]))
                env_rh_list.append(float(rh_v[i]))
                if i + 1 < len(ts_num) and (ts_num[i + 1] - ts_num[i]) > gap_threshold_days:
                    env_t_list.append(0.5 * (ts_num[i] + ts_num[i + 1]))
                    env_temp_list.append(np.nan)
                    env_dew_list.append(np.nan)
                    env_rh_list.append(np.nan)
            env_x = np.asarray(env_t_list, dtype=float)
            env_temp_p = np.asarray(env_temp_list, dtype=float)
            env_dew_p = np.asarray(env_dew_list, dtype=float)
            env_rh_p = np.asarray(env_rh_list, dtype=float)
        else:
            env_x = ts_num
            env_temp_p = temp_v
            env_dew_p = dew_v
            env_rh_p = rh_v

        ax2.plot(env_x, env_temp_p, color="#d95f02", linewidth=1.5, label="Ambient Temp (°C)")
        ax2.plot(env_x, env_dew_p, color="#7570b3", linestyle="--", linewidth=1.2, label="Dew Point (°C)")
        if is_full_day and lead_unrec_min >= 15.0:
            ax2.axvspan(x_start_dt, ts.iloc[0], color="#e5e7eb", alpha=0.70, zorder=1)
        if is_full_day and trail_unrec_min >= 15.0:
            ax2.axvspan(trail_start_dt, x_end_dt, color="#e5e7eb", alpha=0.70, zorder=1)
        for g0, g1 in gap_spans:
            ax2.axvspan(g0, g1, color="#e5e7eb", alpha=0.70, zorder=1)
        ax2.set_ylabel("Temp / Dew (°C)", fontweight="bold")
        ax2.grid(True, linestyle=":", alpha=0.35)

        ax2_r = ax2.twinx()
        ax2_r.plot(env_x, env_rh_p, color="#1b9e77", linewidth=1.4, alpha=0.92, label="Relative Humidity (%)")
        ax2_r.axhline(85.0, color="#1b9e77", linestyle=":", linewidth=1.0, alpha=0.85, label="High RH Warn (85%)")
        ax2_r.set_ylim(0, 105)
        ax2_r.set_ylabel("RH (%)", color="#1b9e77", fontweight="bold")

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
                ax2.axvspan(
                    ts.iloc[g[0]],
                    ts.iloc[g[-1]] + pd.Timedelta(seconds=60),
                    color="#17becf",
                    alpha=0.16,
                    label="High RH Risk (>=85%)" if k == 0 else None,
                )

        if regime is not None and regime.detected and not regime.applied_filter and regime.start_ts > ts.iloc[0]:
            ax2.axvline(regime.start_ts, color="#34495e", linestyle="-.", linewidth=1.0, alpha=0.8)

        eh1, el1 = ax2.get_legend_handles_labels()
        eh2, el2 = ax2_r.get_legend_handles_labels()
        all_h = eh1 + eh2
        all_l = el1 + el2
        ax2.legend(
            all_h,
            all_l,
            loc="lower left",
            bbox_to_anchor=(0.0, 1.01),
            ncol=max(1, len(all_h)),
            frameon=False,
            fontsize=7.9,
            columnspacing=1.1,
        )
        ax2.set_title("Ambient Temperature, Relative Humidity & Dew-Point Margin (SHTC3)", loc="left", fontweight="bold", fontsize=10.5, pad=22)
        ax_bottom = ax2
    else:
        ax_bottom = ax1

    ax_bottom.set_xlabel(f"Local Time ({tz_lbl})", fontweight="bold")
    format_hourly_xaxis(ax_bottom, ts, full_day_axis=full_day_axis)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=190)
    plt.close(fig)


def write_markdown_report(
    df_full: pd.DataFrame,
    df_win: pd.DataFrame,
    episodes: List[HfEpisode],
    rejected: List[RejectedCluster],
    quiet_label: str,
    quiet_la90: float,
    out_md: Path,
    exec_png_name: str,
    spec_png_name: str,
    ep_csv_name: str,
    unit_lbl: str,
    schema_label: str,
    regime: Optional[OutdoorRegimeInfo] = None,
    masking: Optional[LocalMaskingInfo] = None,
) -> None:
    """Write bilingual Thai/English noise nuisance evidence report."""
    date_str = df_win["ts_dt"].iloc[0].strftime("%Y-%m-%d")
    full_t0 = df_full["ts_dt"].iloc[0].strftime("%H:%M:%S")
    full_t1 = df_full["ts_dt"].iloc[-1].strftime("%H:%M:%S")
    win_t0 = df_win["ts_dt"].iloc[0].strftime("%H:%M:%S")
    win_t1 = df_win["ts_dt"].iloc[-1].strftime("%H:%M:%S")

    total_active_min = sum(ep.active_min for ep in episodes)
    total_span_min = sum(ep.span_min for ep in episodes)
    total_clean_min = sum(ep.clean_min for ep in episodes)
    total_wm_min = sum(ep.water_masked_min for ep in episodes)
    vbat_start = int(df_win["vbat_mv"].iloc[0])
    vbat_end = int(df_win["vbat_mv"].iloc[-1])
    max_vbat = int(df_win["vbat_mv"].max())
    min_vbat = int(df_win["vbat_mv"].min())
    total_clips = int(df_win["clips"].sum())

    lines: List[str] = []
    lines.append(f"# รายงานหลักฐานเสียงรบกวนประจำวัน (Daily Noise Nuisance Evidence Report — {date_str})")
    lines.append("")
    lines.append("## 1. ภาพรวมการบันทึกข้อมูล (Recording Summary)")
    lines.append(f"- **Schema:** `{schema_label}` (`{unit_lbl}`)")
    lines.append(f"- **ข้อมูลทั้งหมดในไฟล์ (Full CSV):** `{full_t0}` – `{full_t1}` (`{len(df_full)}` นาที)")
    lines.append(f"- **ช่วงเวลาที่วิเคราะห์ (Analyzed Window):** `{win_t0}` – `{win_t1}` (`{len(df_win)}` นาที)")
    if regime is not None and regime.detected:
        indoor_end = df_full["ts_dt"].iloc[max(0, regime.start_idx - 1)].strftime("%H:%M:%S")
        if regime.applied_filter:
            lines.append(
                f"- **การแยกช่วงในบ้าน/นอกบ้าน (Auto Outdoor Trim):** ตรวจพบช่วงวางในบ้าน `{full_t0}` – `{indoor_end}` (`{regime.indoor_mins}` นาที; `{regime.reason}`) "
                f"และตัดออกจากการวิเคราะห์อัตโนมัติ คงไว้เฉพาะเซสชันนอกบ้านตั้งแต่ `{regime.start_ts.strftime('%H:%M:%S')}` (ใช้ `--include-indoor` หากต้องการแสดงทั้งวัน)"
            )
        else:
            lines.append(
                f"- **การแยกช่วงในบ้าน/นอกบ้าน (`--include-indoor`):** ตรวจพบการย้ายออกนอกบ้านเวลา `{regime.start_ts.strftime('%H:%M:%S')}` (`{regime.reason}`, ช่วงในบ้านก่อนหน้า `{regime.indoor_mins}` นาที) "
                f"— ระบบล็อก Quiet Baseline เฉพาะในเซสชันนอกบ้านอัตโนมัติเพื่อไม่ให้สัญญาณในห้องทำให้ `Delta L90` เพี้ยน"
            )
    lines.append(f"- **ฐานเสียงเงียบอ้างอิง (Quiet Baseline):** `{quiet_label}` (`LA90 = {quiet_la90:.1f}`)")
    lines.append(f"- **ความสมบูรณ์ของข้อมูล:** Clipping รวม `{total_clips}` ครั้ง, แรงดันแบตเตอรี่ช่วงวิเคราะห์ `{vbat_start} → {vbat_end} mV` (min `{min_vbat}`, max `{max_vbat} mV`)")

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
    if masking is not None:
        if masking.warn:
            win_list = ", ".join(f"`{w}` ({m}m)" for w, m in masking.windows[:5])
            if len(masking.windows) > 5:
                win_list += f" และอีก {len(masking.windows) - 5} ช่วง"
            lines.append(
                f"- **การตรวจสอบคุณภาพตำแหน่งวางไมค์ (Placement QA — `high_local_hf_masking`):** พบเสียงซ่า/น้ำใกล้ตัวแบบ Broadband (`ex_6k3 >= 4.0 dB` ร่วมกับทั้ง `10k & 12.5k > 4.0 dB` ที่ไม่ใช่เตาฟู่) "
                f"รวม **`{masking.total_mins}` นาที** (`{masking.pct_window:.1f}%` ของช่วงวิเคราะห์; ช่วงต่อเนื่อง >= {MASKING_MIN_CONSEC_MINS}m: {win_list})"
            )
            lines.append("")
            lines.append(
                "> **คำเตือน Placement QA:** High Local HF/Water Masking — แนะนำวางไมค์ให้ห่างจากแหล่งน้ำ/เสียงซ่าใกล้ตัวเพื่อไม่ให้กลบเสียงเป้าหมายระดับอ่อน"
            )
        else:
            lines.append(
                f"- **การตรวจสอบคุณภาพตำแหน่งวางไมค์ (Placement QA — `high_local_hf_masking`):** ปกติ (`{masking.total_mins}` นาที, `{masking.pct_window:.1f}%`)"
            )
    dom_clean_mask = detect_domestic_cleaning_window(df_win["ts_dt"], n_rows=len(df_win))
    if dom_clean_mask.any():
        dc_mins = int(dom_clean_mask.sum())
        dc_alerts = int((dom_clean_mask & df_win["hf_alert"].to_numpy(dtype=bool)).sum())
        lines.append(
            f"- **ช่วงแม่บ้านทำความสะอาดประจำวันเสาร์ (`DOMESTIC_CLEANING_WINDOW`):** วันเสาร์ `{DOMESTIC_CLEANING_START_HM}`–`{DOMESTIC_CLEANING_END_HM}` "
            f"(`{dc_mins}` นาทีในไฟล์, ตรวจพบ alert ช่วงนี้ `{dc_alerts}` นาที) — อาจมีเสียงปั๊มน้ำ/ฉีดน้ำล้างลาน/อุปกรณ์ทำความสะอาดปะปน; **ห้ามนำช่วงนี้ไปจูนเกณฑ์เตาฟู่ (ป้องกัน Overfitting)**"
        )
    lines.append("")
    lines.append("## 2. เหตุการณ์เสียงเตาฟู่แรงดันสูงต่อเนื่องที่ตรวจพบ (Detected 2–5 kHz Gas Burner Episodes)")
    lines.append(
        f"> เกณฑ์ตรวจจับ **Dual-Mode Gas Burner (`v3.2` SSoT ตรงกับ `config.h` และ Web Dashboard)** — ใช้ `prom_4k = l90_4k - 0.5*(l90_2k5 + l90_10k)` (ไม่ถูกรบกวนจากแมลง 16 kHz) ร่วมกับเงื่อนไขกันพื้นน้ำ/ทำความสะอาด `l90_10k <= {BURNER_MAX_10K_DBFS:.1f} dBFS` และตัวคัดออกทางฟิสิกส์ 5 ชนิด (ฝนตกหนัก, ฉีดน้ำแรงดันสูง, จั๊กจั่น 3.15 kHz, คอยล์ร้อนแอร์หนัก, รถขยะดีเซล):"
    )
    lines.append(
        f"> - **Mode A (`simmer_mid` — Twin-Peak 2k+4k, persist ≥ `{PERSIST_MIN_HITS}`m, gap ≤ `{PERSIST_MAX_GAP_MINS}`m):** `l90_4k >= {MODE_A_MIN_4K_DBFS:.1f}`, `4k - 2.5k >= {MODE_A_MIN_D4_25_DB:.1f}`, `prom_4k >= {MODE_A_MIN_PROM_4K_DB:.1f}`, `2k - 2.5k >= {MODE_A_MIN_D2_25_DB:.1f} dB` (ไม่จำกัด crest เพื่อไม่ให้รถ/นกผ่านชั่วคราวตัดนาทีต้มจริง)"
    )
    lines.append(
        f"> - **Mode B (`high_fire` — High-Fire Peak / Causal-5m Broadband Daytime):** "
        f"(B1 Peak ≥ `{PERSIST_MIN_HITS}`m: `4k >= {MODE_B_MIN_4K_DBFS:.1f}`, `4k-2.5k >= {MODE_B_MIN_D4_25_DB:.1f}`, `prom_4k >= {MODE_B_MIN_PROM_4K_DB:.1f}`, `4k-5k >= {MODE_B_MIN_ROLL_4K_5K_DB:.1f}`, `4k-3.15k >= {MODE_B_MIN_DIFF_4K_3K15_DB:.1f}`, `cr4 <= {MODE_B_MAX_CREST_4K_DB:.1f}`, `cr5 <= {MODE_B_MAX_CREST_5K_DB:.1f}`) OR "
        f"(B2 Broadband 5m-median ≥ `{PERSIST_BROAD_MIN_HITS}`m: `s4k >= {MODE_B_BROAD_MIN_4K_DBFS:.1f}`, `s2k >= {MODE_B_BROAD_MIN_2K_DBFS:.1f}`, `s4k-s10k >= {MODE_B_BROAD_MIN_4K_10K_DB:.1f}`, `s2k-s10k >= {MODE_B_BROAD_MIN_2K_10K_DB:.1f}`, `s4k-s1k6 >= {MODE_B_BROAD_MIN_4K_1K6_DB:.1f}`, `s4k-s2k >= {MODE_B_BROAD_MIN_4K_2K_DB:.1f}`, `cr4 <= {MODE_B_BROAD_MAX_CREST_4K_DB:.1f}`, `l90_63 <= {MODE_B_MAX_63_DBFS:.1f}`) OR "
        f"(B3 Sustained Roar 5m-median ≥ `{PERSIST_ROAR_MIN_HITS}`m: `s4k >= {MODE_B_ROAR_MIN_4K_DBFS:.1f}`, `s2k >= {MODE_B_ROAR_MIN_2K_DBFS:.1f}`, `s4k-s10k >= {MODE_B_ROAR_MIN_4K_10K_DB:.1f}`, `s4k-s6k3 >= {MODE_B_ROAR_MIN_4K_6K3_DB:.1f}`, `cr4 <= {MODE_B_ROAR_MAX_CREST_4K_DB:.1f}`, `l90_63 <= {MODE_B_MAX_63_DBFS:.1f}`)"
    )
    lines.append("")
    lines.append(
        f"- **จำนวนเหตุการณ์ที่พบ:** `{len(episodes)}` ช่วงเวลา | **รวมเวลาที่เสียงดังต่อเนื่อง (Active):** `{total_active_min}` นาที "
        f"(แยกเป็น **Mode A (`simmer_mid`):** `{total_clean_min}` นาที | **Mode B (`high_fire`):** `{total_wm_min}` นาที | กรอบเวลารวม `{total_span_min}` นาที)"
    )
    lines.append("")

    if episodes:
        lines.append("| รหัส | เริ่ม (Start) | สิ้นสุด (End) | กรอบเวลา (Span) | นาทีที่พบ (Active) | โหมด (Mode) | ย่านเด่น (Band) | Max L90 | Max ΔL vs Quiet | Max Prominence | Mean (Leq-L90) | ΔLA90 (dBA) |")
        lines.append("| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
        for ep in episodes:
            mode_disp = (
                f"`mixed` ({ep.clean_min}A/{ep.water_masked_min}B)"
                if ep.detect_mode == "mixed"
                else f"`{ep.detect_mode}`"
            )
            lines.append(
                f"| `{ep.code}` | `{ep.start_ts.strftime('%H:%M:%S')}` | `{ep.end_ts.strftime('%H:%M:%S')}` | "
                f"{ep.span_min} min | {ep.active_min} min | {mode_disp} | `{ep.dominant_band} Hz` | "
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
    lines.append("## 3. การคัดแยกเสียงแวดล้อมอื่นที่ระบบปฏิเสธอัตโนมัติ (Rejected Non-Target Sources — Merged)")
    lines.append(
        "เพื่อแสดงความจำเพาะ (Specificity) ว่าตัวตรวจจับไม่นับรวมเสียงน้ำ, คอมเพรสเซอร์/แอร์, จิ้งหรีด `8 kHz`, หรืออัลตราโซนิก `16–20 kHz` เป็นเสียงเตาฟู่ (ยุบรวมคลัสเตอร์ชนิดเดียวกันที่ห่างกัน ≤ 20 นาที และไม่นับซ้อนช่วง `water_masked`):"
    )
    lines.append("")
    if rejected:
        lines.append("| ประเภทเสียงแวดล้อม (Category) | ช่วงเวลา (Window) | จำนวนนาที (Active) | ย่านเด่น (Band) | Max ΔL vs Quiet | Median Prominence | Median Crest |")
        lines.append("| :--- | :---: | :---: | :---: | :---: | :---: | :---: |")
        for cl in rejected:
            sub_note = f" ({cl.sub_count} ช่วง)" if cl.sub_count > 1 else ""
            lines.append(
                f"| {cl.category} | `{cl.start_ts.strftime('%H:%M')}`–`{cl.end_ts.strftime('%H:%M')}` | "
                f"{cl.minutes} min{sub_note} | `{cl.peak_band} Hz` | `+{cl.max_delta_quiet_db:.1f} dB` | "
                f"`{cl.median_prom_db:+.1f} dB` | `{cl.median_crest_db:.1f} dB` |"
            )
    else:
        lines.append("*ไม่พบคลัสเตอร์เสียงน้ำ/คอมเพรสเซอร์ที่โดดเด่นในช่วงเวลานี้*")

    lines.append("")
    lines.append("## 4. ข้อสังเกตสำคัญด้านการวัดและไฟล์แนบ (Key Acoustic Finding & Attachments)")
    lines.append(
        "- เสียงเตาฟู่แรงดันสูงมีทรงสเปกตรัม **Twin-Peak (`2 kHz` + `4 kHz`, หุบเว้าที่ `2.5 kHz` และลาดลงที่ `5 kHz`)** ชัดเจน ขณะที่ค่า **Broadband `dBA` (`LA90`) เปลี่ยนเพียงเล็กน้อย** เพราะถูกเสียงพื้นหลังเมืองย่าน `63–1250 Hz` กลบ "
        "ดังนั้นหลักฐาน **IEC 61260 1/3-Octave `L90`** และ Spectrogram จึงจำเป็นอย่างยิ่งควบคู่กับค่า `dBA`"
    )
    lines.append("")
    lines.append(f"- กราฟสรุปสำหรับผู้บริหาร/เจ้าหน้าที่เขต (Executive Summary): `{exec_png_name}`")
    lines.append(f"- กราฟสเปกโตรแกรมเชิงเทคนิค (Technical Spectrogram): `{spec_png_name}`")
    lines.append(f"- ตารางสรุปเหตุการณ์ (CSV): `{ep_csv_name}`")

    out_md.parent.mkdir(parents=True, exist_ok=True)
    out_md.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Analyze NoiseEventLogger daily CSV and generate Dual-Output evidence reports.")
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
        help="Optional HH:MM cutoff to report evening/nighttime alert count (e.g. 18:30)",
    )
    parser.add_argument(
        "--outdoor-only",
        action="store_true",
        help="Trim leading indoor segment before outdoor deployment (enabled automatically by default when detected)",
    )
    parser.add_argument(
        "--include-indoor",
        "--full-day",
        dest="include_indoor",
        action="store_true",
        help="Keep leading indoor segment in charts/report instead of auto-trimming (baseline still stays outdoor-only)",
    )
    parser.add_argument(
        "--zoom-data",
        action="store_true",
        help="Zoom X-axis tightly to recorded rows instead of the default fixed 00:00–24:00 full-day axis",
    )
    args = parser.parse_args()

    df = pd.read_csv(args.csv_path)
    if df.empty:
        raise SystemExit(f"Empty CSV: {args.csv_path}")

    df["ts_dt"] = pd.to_datetime(df["ts"], errors="coerce")
    df = df.dropna(subset=["ts_dt"]).sort_values("ts_dt").reset_index(drop=True)
    if df.empty:
        raise SystemExit(f"No rows with valid timestamps in CSV: {args.csv_path}")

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

    # Run Classification Core across ALL rows (or fall back to device hf_alert)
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
        df["detect_mode"] = np.where(df["hf_alert"].to_numpy(dtype=bool), "clean", "none")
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
        rh_vec = (
            pd.to_numeric(df["rh_pct"], errors="coerce").to_numpy(dtype=float)
            if "rh_pct" in df.columns
            else None
        )
        dev_alert_vec = (
            pd.to_numeric(df["hf_alert"], errors="coerce").fillna(0).astype(int).to_numpy() == 1
            if "hf_alert" in df.columns
            else None
        )
        det_full = detect_hf_minutes(
            full_l90,
            full_leq,
            floor_mat,
            suffixes,
            ts_dt=df["ts_dt"],
            band_offsets=band_offsets,
            classifier=RuleBasedTwinPeakClassifier(),
            rh_pct=rh_vec,
            device_hf_alert=dev_alert_vec,
        )
        for col in det_full.columns:
            df[col] = det_full[col]

    # Auto-detect indoor-to-outdoor regime shift; auto-trim indoor prefix by default unless --include-indoor / --start
    regime = detect_outdoor_session(df, full_l90)
    should_trim_indoor = regime.detected and (not args.start) and (args.outdoor_only or not args.include_indoor)

    df_win = df.copy()
    hm = df_win["ts_dt"].dt.strftime("%H:%M")
    mask = np.ones(len(df_win), dtype=bool)
    if should_trim_indoor:
        mask &= (np.arange(len(df_win)) >= regime.start_idx)
        regime.applied_filter = True
    if args.start:
        mask &= (hm >= args.start).to_numpy()
    if args.end:
        mask &= (hm <= args.end).to_numpy()
    df_win = df_win.loc[mask].reset_index(drop=True)
    if df_win.empty:
        raise SystemExit("No rows matched time filter")

    win_l90 = df_win[l90_cols].to_numpy(dtype=float)
    win_floor = floor_mat[mask]
    win_gain_ref = float(np.median(gain_vec[mask]))
    win_cal_ref = (
        float(np.median(cal_vec[mask]))
        if "cal_db" in df.columns
        else (float(args.cal_offset) if args.cal_offset is not None else 0.0)
    )

    outdoor_allowed = (df_win["ts_dt"] >= regime.start_ts).to_numpy() if regime.detected else None
    quiet_vec, quiet_la90, quiet_label = select_quiet_baseline(
        df_win["ts_dt"],
        win_l90,
        df_win["la90_eff"].to_numpy(dtype=float),
        args.baseline,
        allowed_mask=outdoor_allowed,
    )

    episodes = cluster_hf_episodes(
        df_win, win_l90, quiet_vec, quiet_la90, suffixes, gap_bridge_min=args.gap_bridge
    )
    rejected_raw = find_rejected_clusters(
        df_win, win_l90, win_floor, quiet_vec, suffixes, has_valid_floor=has_valid_floor, band_offsets=band_offsets
    )
    alert_ts = df_win.loc[df_win["hf_alert"].to_numpy(dtype=bool), "ts_dt"]
    rejected = merge_rejected_clusters(rejected_raw, max_gap_min=20, blocked_ts=alert_ts)
    masking, mask_tag_vec = analyze_local_hf_masking(
        df_win, win_l90, win_floor, has_valid_floor=has_valid_floor, band_offsets=band_offsets
    )
    df_win["high_local_hf_masking"] = mask_tag_vec

    date_str = df_win["ts_dt"].iloc[0].strftime("%Y-%m-%d")
    out_dir = args.out_dir if args.out_dir is not None else Path("reports") / date_str
    out_dir.mkdir(parents=True, exist_ok=True)

    exec_png_path = out_dir / f"{date_str}_executive_summary.png"
    spec_png_path = out_dir / f"{date_str}_evidence_spectrogram.png"
    md_path = out_dir / f"{date_str}_evidence_report.md"
    ep_csv_path = out_dir / f"{date_str}_hf_episodes.csv"

    full_day_axis = (args.start is None) and (args.end is None) and (not args.zoom_data)

    plot_executive_summary(
        df_win,
        df,
        win_l90,
        quiet_vec,
        quiet_label,
        episodes,
        rejected,
        regime,
        exec_png_path,
        unit_lbl,
        evening_cutoff=args.evening_check,
        rejected_raw=rejected_raw,
        masking=masking,
        full_day_axis=full_day_axis,
    )

    plot_evidence_spectrogram(
        df_win,
        win_l90,
        quiet_vec,
        quiet_label,
        episodes,
        rejected,
        disp_labels,
        spec_png_path,
        unit_lbl,
        gain_db_ref=win_gain_ref,
        cal_db_ref=win_cal_ref,
        has_valid_floor=has_valid_floor,
        regime=regime,
        full_day_axis=full_day_axis,
    )

    ep_rows = [
        {
            "episode_id": ep.episode_id,
            "start_ts": ep.start_ts.isoformat(),
            "end_ts": ep.end_ts.isoformat(),
            "span_min": ep.span_min,
            "active_min": ep.active_min,
            "detect_mode": ep.detect_mode,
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
        exec_png_path.name,
        spec_png_path.name,
        ep_csv_path.name,
        unit_lbl,
        schema_label,
        regime=regime,
        masking=masking,
    )

    print(f"[OK] Schema: {schema_label} | Full rows: {len(df)} | Window rows: {len(df_win)}")
    if regime.detected:
        action = "auto-trimmed (outdoor-only)" if regime.applied_filter else "kept (--include-indoor; baseline outdoor-only)"
        print(
            f"[OK] Outdoor Regime Shift: {regime.start_ts.strftime('%H:%M:%S')} "
            f"(indoor prefix={regime.indoor_mins}m; {regime.reason}) -> {action}"
        )
    if masking.warn:
        print(
            f"[WARN] Placement QA (high_local_hf_masking): {masking.total_mins}m ({masking.pct_window:.1f}%, "
            f"longest {masking.longest_window} [{masking.longest_run_min}m])"
        )
    if args.evening_check:
        evening_alerts = int(((df_win["ts_dt"].dt.strftime("%H:%M") >= args.evening_check) & df_win["hf_alert"]).sum())
        print(f"[OK] Evening alerts >={args.evening_check} (Cricket/Ultrasonic False-Positive check): {evening_alerts}")
    print(f"[OK] Quiet Baseline: {quiet_label} (LA90={quiet_la90:.1f})")
    tot_c = sum(e.clean_min for e in episodes)
    tot_w = sum(e.water_masked_min for e in episodes)
    print(f"[OK] Detected HF Episodes ({len(episodes)}, active={sum(e.active_min for e in episodes)}m: mode_a={tot_c}m, mode_b={tot_w}m):")
    for ep in episodes:
        print(
            f"     {ep.code}: {ep.start_ts.strftime('%H:%M:%S')}..{ep.end_ts.strftime('%H:%M:%S')} "
            f"span={ep.span_min}m active={ep.active_min}m mode={ep.detect_mode}({ep.clean_min}A/{ep.water_masked_min}B) "
            f"band={ep.dominant_band} max_L90={ep.max_l90:.1f} dQuiet=+{ep.max_delta_quiet_db:.1f}dB "
            f"prom=+{ep.max_prom_db:.1f}dB crest={ep.mean_crest_db:.2f}dB dLA90={ep.delta_la90_dba:+.2f}"
        )
    print(f"[OK] Rejected Non-Target Clusters (merged {len(rejected_raw)} -> {len(rejected)}):")
    for cl in rejected:
        sub_s = f", {cl.sub_count} bursts" if cl.sub_count > 1 else ""
        print(
            f"     - {cl.category}: {cl.start_ts.strftime('%H:%M')}..{cl.end_ts.strftime('%H:%M')} "
            f"({cl.minutes}m{sub_s}, peak={cl.peak_band}, dQuiet=+{cl.max_delta_quiet_db:.1f}dB, "
            f"medProm={cl.median_prom_db:+.1f}dB, medCrest={cl.median_crest_db:.1f}dB)"
        )
    print(f"[OUT] {exec_png_path}")
    print(f"[OUT] {spec_png_path}")
    print(f"[OUT] {md_path}")
    print(f"[OUT] {ep_csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
