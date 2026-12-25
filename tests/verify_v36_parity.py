#!/usr/bin/env python3
"""
Classifier v3.6 SSoT — Bit-Exact JS (web/index.html) vs Python (tools/acoustic_classifier.py) Parity Test.

Runs both the browser JavaScript classifier (via Node.js VM sandbox) and the Python
RuleBasedTwinPeakClassifier across all daily CSV logs in logs/*.csv (or CLI-specified files)
and asserts 100.00% row-by-row and count parity across:
  - Quiet Baseline window & all band levels
  - Mode A (v3.4 + Night Quiet + v3.5 Day Low-Fire + v3.5 Context-Gated Fountain/Wind Low-Fire
    + v3.6 AC-Masking-Aware Recovery), Mode B, Fnt-Recov, AC-Recov, Mask-Recov, Own Pump,
    Fountain/Wind, Rain/Spray, Cicada, non-exclusive AC/Trk, and Insect
  - Mandatory 2026-12-25.csv verification gates:
      * 22:04-23:23 AC window: all 80/80 minutes detected as Mode A (continuous through 23:54)
      * 23:55-23:59 shutoff (incl. 23:58 spike): 0 FP
      * 00:00-14:57 & 17:15-17:53 clean/break windows: 0 FP
  - Archive regression checks:
      * All negative controls = 0m (`11-28`, `12-02`, `12-04`, `12-05`, `12-17`, `12-23`, `12-26`)
      * Pure-AC windows (`12-11 16:45-19:00`, `12-12 21:00-23:59`) = 0 FP
      * `2026-12-22.csv` = 36m Mode A (`22:06-23:04`, 0 FP elsewhere)
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "tools"))

from acoustic_classifier import (  # noqa: E402
    ANECHOIC_FLOOR_DBFS_24_G24,
    ANECHOIC_FLOOR_DBFS_26_G33,
    BAND_SUFFIXES_26,
    RuleBasedTwinPeakClassifier,
    compute_v33_quiet_baseline,
)

# Expected v3.6 SSoT (Mode A, Mode B) minutes across completed archive logs
EXPECTED_MODE_AB: dict[str, tuple[int, int]] = {
    "2026-11-28.csv": (0, 0),
    "2026-11-29.csv": (93, 0),
    "2026-12-01.csv": (176, 0),
    "2026-12-02.csv": (0, 0),
    "2026-12-03.csv": (24, 0),
    "2026-12-04.csv": (0, 0),
    "2026-12-05.csv": (0, 0),
    "2026-12-06.csv": (71, 8),
    "2026-12-08.csv": (10, 14),
    "2026-12-09.csv": (0, 3),
    "2026-12-10.csv": (33, 19),
    "2026-12-11.csv": (27, 18),
    "2026-12-12.csv": (0, 13),
    "2026-12-13.csv": (0, 10),
    "2026-12-14.csv": (172, 4),
    "2026-12-15.csv": (14, 4),
    "2026-12-16.csv": (0, 8),
    "2026-12-17.csv": (0, 0),
    "2026-12-18.csv": (100, 19),
    "2026-12-19.csv": (211, 31),
    "2026-12-20.csv": (0, 30),
    "2026-12-21.csv": (0, 4),
    "2026-12-22.csv": (36, 0),
    "2026-12-23.csv": (0, 0),
    "2026-12-24.csv": (55, 5),
    "2026-12-25.csv": (375, 0),
}

NODE_HARNESS = r"""
const fs = require("fs");
const vm = require("vm");

const [htmlPath, ...csvPaths] = process.argv.slice(1);
const html = fs.readFileSync(htmlPath, "utf8");
const m = html.match(/<script>([\s\S]*?)<\/script>/);
if (!m) throw new Error("No <script> block found in web/index.html");
const jsCode = m[1];
new vm.Script(jsCode, { filename: htmlPath });

const sandbox = {
  document: {
    getElementById: () => ({ addEventListener: () => {}, className: "", hidden: true, style: {} }),
    querySelectorAll: () => [],
    addEventListener: () => {},
  },
  window: { addEventListener: () => {}, location: { hash: "", pathname: "/", search: "" }, history: { replaceState: () => {} } },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  sessionStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  matchMedia: () => ({ matches: true, addEventListener: () => {} }),
  URLSearchParams,
  fetch: async () => ({ ok: false, status: 500 }),
  console, Math, Date, Number, String, Array, Object, Set, Map,
  Float64Array, Float32Array, Uint8Array, Int32Array, Int16Array,
  isNaN, isFinite, parseInt, parseFloat, encodeURIComponent,
};
const testable = jsCode.replace(
  /const hashToken = consumeHashToken\(\);[\s\S]*?\}\)\(\);/,
  "globalThis.__parseCsv = parseCsv;\n})();"
);
if (!testable.includes("globalThis.__parseCsv")) {
  throw new Error("Failed to instrument web/index.html bootstrap block");
}
vm.runInNewContext(testable, sandbox);
const parseCsv = sandbox.__parseCsv;

const out = {};
for (const p of csvPaths) {
  const txt = fs.readFileSync(p, "utf8");
  const res = parseCsv(txt);
  const rows = res.rows;
  out[p] = {
    nRows: rows.length,
    quietLabel: res.quietLabel,
    quiet: Array.from(res.quiet),
    v3Stats: res.v3Stats,
    modeA: rows.map(r => (r.v3Alert && r.v3Mode === "simmer_mid") ? 1 : 0),
    modeB: rows.map(r => (r.v3Alert && r.v3Mode === "high_fire") ? 1 : 0),
    fntRecov: rows.map(r => r.fntRecov ? 1 : 0),
    acRecov: rows.map(r => r.acRecov ? 1 : 0),
    maskRecov: rows.map(r => r.maskRecov ? 1 : 0),
    pump: rows.map(r => r.hnPump ? 1 : 0),
    fountain: rows.map(r => r.hnFountain ? 1 : 0),
    rain: rows.map(r => r.hnRain ? 1 : 0),
    cicada: rows.map(r => (!r.v3Alert && r.hnCicada) ? 1 : 0),
    ac: rows.map(r => (r.hnAc || r.hnDiesel) ? 1 : 0),
    insect: rows.map(r => r.hnInsect ? 1 : 0),
  };
}
process.stdout.write(JSON.stringify(out));
"""


def run_python_classifier(csv_path: Path) -> dict:
    df = pd.read_csv(csv_path)
    df["ts_dt"] = pd.to_datetime(df["ts"], errors="coerce")
    df = df.dropna(subset=["ts_dt"]).sort_values("ts_dt").reset_index(drop=True)

    has_26 = "l90_16k" in df.columns and "l90_20k" in df.columns
    n_bands = 26 if has_26 else 24
    suffixes = BAND_SUFFIXES_26[:n_bands]
    l90_mat = df[[f"l90_{s}" for s in suffixes]].to_numpy(dtype=float)
    leq_mat = df[[f"leq_{s}" for s in suffixes]].to_numpy(dtype=float)

    gain_vec = df["gain_db"].astype(float).to_numpy() if "gain_db" in df.columns else np.full(len(df), 33.0 if has_26 else 24.0)
    cal_vec = pd.to_numeric(df["cal_db"], errors="coerce").fillna(0.0).to_numpy(dtype=float) if "cal_db" in df.columns else np.zeros(len(df))
    base_floor = ANECHOIC_FLOOR_DBFS_26_G33 if has_26 else ANECHOIC_FLOOR_DBFS_24_G24
    ref_gain = 33.0 if has_26 else 24.0
    floor_mat = base_floor[None, :] + ((gain_vec - ref_gain) + cal_vec)[:, None]

    rh_vec = pd.to_numeric(df["rh_pct"], errors="coerce").to_numpy(dtype=float) if "rh_pct" in df.columns else None
    dev_alert = (
        pd.to_numeric(df["hf_alert"], errors="coerce").fillna(0).astype(int).to_numpy() == 1
        if "hf_alert" in df.columns
        else None
    )

    quiet_vec, q_start, q_end = compute_v33_quiet_baseline(l90_mat)
    quiet_label = f"{df['ts_dt'].iloc[q_start].strftime('%H:%M')}–{df['ts_dt'].iloc[q_end].strftime('%H:%M')}"

    clf = RuleBasedTwinPeakClassifier()
    det = clf.predict_minutes(
        l90_mat=l90_mat,
        leq_mat=leq_mat,
        floor_mat=floor_mat,
        suffixes=suffixes,
        ts_dt=df["ts_dt"],
        rh_pct=rh_vec,
        quiet_vec=quiet_vec,
        device_hf_alert=dev_alert,
    )

    alerts = det["hf_alert"].to_numpy(dtype=bool)
    return {
        "nRows": len(df),
        "lastTs": str(df["ts"].iloc[-1]),
        "tsHm": df["ts_dt"].dt.strftime("%H:%M").tolist(),
        "quietLabel": quiet_label,
        "quiet": quiet_vec.tolist(),
        "modeA": det["is_mode_a"].astype(int).tolist(),
        "modeB": det["is_mode_b"].astype(int).tolist(),
        "fntRecov": det["fnt_recov"].astype(int).tolist(),
        "acRecov": det["ac_recov"].astype(int).tolist(),
        "maskRecov": det["mask_recov"].astype(int).tolist(),
        "pump": det["is_pump"].astype(int).tolist(),
        "fountain": det["is_fountain"].astype(int).tolist(),
        "rain": det["is_rain"].astype(int).tolist(),
        "cicada": ((~alerts) & det["hard_neg_cicada_3k15"].to_numpy(dtype=bool)).astype(int).tolist(),
        "ac": (
            det["hard_neg_heavy_ac"].to_numpy(dtype=bool) | det["hard_neg_diesel_truck"].to_numpy(dtype=bool)
        ).astype(int).tolist(),
        "insect": det["is_insect"].astype(int).tolist(),
    }


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args:
        csv_paths = [Path(a).resolve() for a in args if Path(a).exists()]
    else:
        csv_paths = sorted((REPO_ROOT / "logs").glob("*.csv"))
    if not csv_paths:
        print("[FAIL] No CSV files found in logs/", file=sys.stderr)
        return 1

    proc = subprocess.run(
        ["node", "-e", NODE_HARNESS, str(REPO_ROOT / "web" / "index.html"), *(str(p) for p in csv_paths)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    if proc.returncode != 0:
        print("[FAIL] Node.js harness failed:\n", proc.stderr, file=sys.stderr)
        return 1

    js_results = json.loads(proc.stdout)
    fields = ["modeA", "modeB", "fntRecov", "acRecov", "maskRecov", "pump", "fountain", "rain", "cicada", "ac", "insect"]
    all_ok = True
    total_rows = 0
    total_diffs = 0

    header = f"{'File':<16} {'Rows':>5} {'Quiet':<13} {'ModeA':>6} {'ModeB':>6} {'FntRc':>6} {'ACRc':>5} {'Pump':>5} {'Fnt':>5} {'AC':>4} {'Diffs':>6} {'Reg':>4}"
    print(header)
    print("-" * len(header))

    for p in csv_paths:
        js_r = js_results[str(p)]
        py_r = run_python_classifier(p)
        total_rows += py_r["nRows"]
        diffs = 0
        if js_r["nRows"] != py_r["nRows"]:
            diffs += abs(js_r["nRows"] - py_r["nRows"])
        if js_r["quietLabel"] != py_r["quietLabel"]:
            print(f"  [MISMATCH] {p.name} quietLabel JS={js_r['quietLabel']} PY={py_r['quietLabel']}")
            diffs += 1
        max_q_err = float(np.max(np.abs(np.array(js_r["quiet"]) - np.array(py_r["quiet"]))))
        if max_q_err > 1e-9:
            print(f"  [MISMATCH] {p.name} quiet max_err={max_q_err:.3e}")
            diffs += 1
        for k in fields:
            mism = sum(1 for a, b in zip(js_r[k], py_r[k]) if a != b)
            if mism > 0:
                print(f"  [MISMATCH] {p.name} {k}: JS={sum(js_r[k])}m PY={sum(py_r[k])}m row_diffs={mism}")
                diffs += mism
        for stat_k, py_k in [("fntRecov", "fntRecov"), ("acRecov", "acRecov"), ("maskRecov", "maskRecov")]:
            if js_r["v3Stats"][stat_k] != sum(py_r[py_k]):
                print(f"  [MISMATCH] {p.name} v3Stats.{stat_k} JS={js_r['v3Stats'][stat_k]} PY={sum(py_r[py_k])}")
                diffs += 1

        ma, mb = sum(py_r["modeA"]), sum(py_r["modeB"])
        reg_str = "-"
        if p.name in EXPECTED_MODE_AB:
            exp_a, exp_b = EXPECTED_MODE_AB[p.name]
            if ma == exp_a and mb == exp_b:
                reg_str = "OK"
            else:
                reg_str = "FAIL"
                print(f"  [REGRESSION] {p.name}: expected ModeA/B={exp_a}/{exp_b}, got {ma}/{mb}")
                all_ok = False

        if p.name == "2026-12-11.csv":
            ac_fp = sum(1 for hm, a, b in zip(py_r["tsHm"], py_r["modeA"], py_r["modeB"]) if (a or b) and "16:45" <= hm <= "19:00")
            if ac_fp > 0:
                print(f"  [REGRESSION] 2026-12-11.csv pure-AC 16:45-19:00 FP={ac_fp}")
                reg_str = "FAIL"
                all_ok = False

        if p.name == "2026-12-12.csv":
            ac_fp = sum(1 for hm, a, b in zip(py_r["tsHm"], py_r["modeA"], py_r["modeB"]) if (a or b) and hm >= "21:00")
            if ac_fp > 0:
                print(f"  [REGRESSION] 2026-12-12.csv pure-AC 21:00-23:59 FP={ac_fp}")
                reg_str = "FAIL"
                all_ok = False

        if p.name == "2026-12-22.csv":
            outside = sum(1 for hm, flag in zip(py_r["tsHm"], py_r["modeA"]) if flag and (hm < "22:06" or hm > "23:04"))
            if outside > 0 or ma != 36 or mb != 0:
                print(f"  [REGRESSION] 2026-12-22.csv night window check failed: ma={ma}, mb={mb}, outside={outside}")
                reg_str = "FAIL"
                all_ok = False

        if p.name == "2026-12-25.csv":
            hm_arr = py_r["tsHm"]
            ac_win_hits = sum(1 for hm, a in zip(hm_arr, py_r["modeA"]) if a and "22:04" <= hm <= "23:23")
            shutoff_fp = sum(1 for hm, a, b in zip(hm_arr, py_r["modeA"], py_r["modeB"]) if (a or b) and hm >= "23:55")
            clean_fp = sum(1 for hm, a, b in zip(hm_arr, py_r["modeA"], py_r["modeB"]) if (a or b) and hm < "14:57")
            break_fp = sum(1 for hm, a, b in zip(hm_arr, py_r["modeA"], py_r["modeB"]) if (a or b) and "17:15" <= hm <= "17:53")
            concurrent_ac = sum(1 for hm, a, ac_f in zip(hm_arr, py_r["modeA"], py_r["ac"]) if a and ac_f and "22:04" <= hm <= "23:23")
            if ac_win_hits != 80 or shutoff_fp != 0 or clean_fp != 0 or break_fp != 0 or concurrent_ac < 70:
                print(
                    f"  [REGRESSION] 2026-12-25.csv gate failed: ac_win={ac_win_hits}/80, "
                    f"shutoff_fp={shutoff_fp}, clean_fp={clean_fp}, break_fp={break_fp}, concurrent_ac={concurrent_ac}"
                )
                reg_str = "FAIL"
                all_ok = False

        if diffs > 0:
            all_ok = False
        total_diffs += diffs
        print(
            f"{p.name:<16} {py_r['nRows']:>5} {py_r['quietLabel']:<13} "
            f"{ma:>5}m {mb:>5}m {sum(py_r['fntRecov']):>5}m {sum(py_r['acRecov']):>4}m "
            f"{sum(py_r['pump']):>4}m {sum(py_r['fountain']):>4}m {sum(py_r['ac']):>3}m {diffs:>6} {reg_str:>4}"
        )

    if all_ok:
        print(
            f"\n[PASS] 100.00% bit-exact JS <-> Python Classifier v3.6 SSoT parity "
            f"({total_rows:,} rows across {len(csv_paths)} files, {total_diffs} diffs)!"
        )
        return 0
    print("\n[FAIL] Parity or regression mismatches detected!", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
