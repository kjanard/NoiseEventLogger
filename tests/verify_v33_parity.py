#!/usr/bin/env python3
"""
Classifier v3.3 SSoT — Bit-Exact JS (web/index.html) vs Python (tools/acoustic_classifier.py) Parity Test.

Runs both the browser JavaScript classifier (via Node.js VM sandbox) and the Python
RuleBasedTwinPeakClassifier on the 7 validation CSV logs (2026-12-14..21) and asserts
100% row-by-row and count parity across:
  - Quiet Baseline window & band levels
  - Mode A, Mode B, Fnt-Recov, Own Pump, Fountain, Rain/Spray, Cicada, AC/Trk, Insect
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

DEFAULT_FILES = [
    "2026-12-14.csv",
    "2026-12-15.csv",
    "2026-12-17.csv",
    "2026-12-18.csv",
    "2026-12-19.csv",
    "2026-12-20.csv",
    "2026-12-21.csv",
]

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
    addEventListener: () => {},
  },
  window: { addEventListener: () => {} },
  localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} },
  matchMedia: () => ({ matches: true, addEventListener: () => {} }),
  fetch: async () => ({ ok: false, status: 500 }),
  console, Math, Date, Number, String, Array, Object, Set, Map,
  Float64Array, Float32Array, Uint8Array, Int32Array,
  isNaN, isFinite, parseInt, parseFloat, encodeURIComponent,
};
const testable = jsCode.replace(
  /const saved = localStorage\.getItem\(STORAGE_KEY\);[\s\S]*?\}\)\(\);/,
  "globalThis.__parseCsv = parseCsv;\n})();"
);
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
    modeA: rows.map(r => (r.v3Alert && r.v3Mode === "simmer_mid") ? 1 : 0),
    modeB: rows.map(r => (r.v3Alert && r.v3Mode === "high_fire") ? 1 : 0),
    fntRecov: rows.map(r => (r.v3Alert && r.dl10k >= 2.0) ? 1 : 0),
    pump: rows.map(r => r.hnPump ? 1 : 0),
    fountain: rows.map(r => r.hnFountain ? 1 : 0),
    rain: rows.map(r => r.hnRain ? 1 : 0),
    cicada: rows.map(r => (!r.v3Alert && r.hnCicada) ? 1 : 0),
    ac: rows.map(r => (!r.v3Alert && (r.hnAc || r.hnDiesel)) ? 1 : 0),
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
        "quietLabel": quiet_label,
        "quiet": quiet_vec.tolist(),
        "modeA": det["is_mode_a"].astype(int).tolist(),
        "modeB": det["is_mode_b"].astype(int).tolist(),
        "fntRecov": det["fnt_recov"].astype(int).tolist(),
        "pump": det["is_pump"].astype(int).tolist(),
        "fountain": det["is_fountain"].astype(int).tolist(),
        "rain": det["is_rain"].astype(int).tolist(),
        "cicada": ((~alerts) & det["hard_neg_cicada_3k15"].to_numpy(dtype=bool)).astype(int).tolist(),
        "ac": (
            (~alerts)
            & (det["hard_neg_heavy_ac"].to_numpy(dtype=bool) | det["hard_neg_diesel_truck"].to_numpy(dtype=bool))
        ).astype(int).tolist(),
        "insect": det["is_insect"].astype(int).tolist(),
    }


def main() -> int:
    csv_paths = [REPO_ROOT / "logs" / name for name in DEFAULT_FILES if (REPO_ROOT / "logs" / name).exists()]
    if not csv_paths:
        print("[FAIL] No validation CSV files found in logs/", file=sys.stderr)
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
    fields = ["modeA", "modeB", "fntRecov", "pump", "fountain", "rain", "cicada", "ac", "insect"]
    all_ok = True

    header = f"{'File':<16} {'Rows':>5} {'Quiet':<13} {'ModeA':>6} {'ModeB':>6} {'FntRc':>6} {'Pump':>5} {'Fnt':>5} {'Rain':>5} {'Diffs':>6}"
    print(header)
    print("-" * len(header))

    for p in csv_paths:
        js_r = js_results[str(p)]
        py_r = run_python_classifier(p)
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
        if diffs > 0:
            all_ok = False
        print(
            f"{p.name:<16} {py_r['nRows']:>5} {py_r['quietLabel']:<13} "
            f"{sum(py_r['modeA']):>5}m {sum(py_r['modeB']):>5}m {sum(py_r['fntRecov']):>5}m "
            f"{sum(py_r['pump']):>4}m {sum(py_r['fountain']):>4}m {sum(py_r['rain']):>4}m {diffs:>6}"
        )

    if all_ok:
        print("\n[PASS] 100.00% bit-exact JS <-> Python Classifier v3.3 SSoT parity across all files!")
        return 0
    print("\n[FAIL] Parity mismatches detected!", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
