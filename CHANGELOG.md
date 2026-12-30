# Changelog

All notable changes to **NoiseEventLogger** are documented in this file.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

Because this project collects long-term acoustic logs and MicroSD CSV evidence across multiple days, every firmware release that alters sample rate, microphone PGA gain, FFT/band layout, weighting filters, or CSV schema is recorded here for historical log auditability.

---

## [Unreleased]

### Added
- **Classifier v3.7 SSoT — Mode C (Mild / Low) Continuous Simmer (`web/index.html`, `tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`, `tests/verify_v37_parity.py`):**
  - **Mode C (`Mild / Low`) Residual Simmer Detector:** Evaluated strictly on residual minutes not classified as `Mode A`, `Mode B`, `Pump`, `Rain/Spray`, `Fountain/Wind`, `AC/Trk`, or `Cicada` (permitting concurrent overlap with `8 kHz` / `16–20 kHz` nocturnal insects) using `delta_l90_4k >= 2.5`, `(delta_l90_4k - delta_l90_10k) >= 1.8`, `prom_4k >= 0.6`, `delta_l90_10k <= 2.5` (cricket-immune: never filtered on `8 kHz`), `(leq_4k - l90_4k) <= 4.0`, and continuity `>= 3` consecutive minutes (linking seamlessly across adjacent Mode A/B minutes). Preserves all `v3.6` Mode A, Mode B, Masking-Aware, and ambient outputs bit-for-bit.
  - **Dashboard & Export UI (`web/index.html`):** Added 9th Swimlane row `C (Mild)` (`#eab308`, shifting `Cicada` to `#84cc16` to avoid color collision), added `Mode C (Mild / Low)` legends & tooltips across Swimlane, `Delta L90` (amber bottom strip), and PNG snapshot export; kept Burner KPI primary total strictly `Mode A + Mode B` and appended `C (Mild): XXm` in the subtext.
  - **31-Day Bit-Exact Parity & 2026-12-30 Verification (`tests/verify_v37_parity.py`):** Verified **`100.00%` bit-exact JS ↔ Python parity (`40,248` rows across `31` logs `2026-11-28.csv` – `2026-12-30.csv`, `0` diffs)**: on `2026-12-30.csv` (`1,252` rows), `Mode A = 16m` and `Mode B = 3m` (`19m` main total) remain identical to `v3.6`, `18:54–20:08` recovers **`66m` Mode C** (`18:54–19:15` 21m + `19:20–20:07` 45m, including 61m overlapping nocturnal insects), and `20:09–20:51` stays strictly **`0m`**.
- **Classifier v3.6 SSoT — AC-Masking-Aware Burner Recovery (`web/index.html`, `tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`, `tests/verify_v36_parity.py`):**
  - **AC-Masking Gate & AC-Resilient Mode A Recovery (`mode_a_ac_recov_raw`):** Added `ac_lf_mean = (dl_63 + dl_125 + dl_250 + dl_500 + dl_1k) / 5.0` and `is_ac_masked = is_ac_trk || (ac_lf_mean >= 4.0 && dl_1k >= 5.0 && dl_6k3 <= 3.0)` with AC-resilient burner shape features independent of `dl_1k6`: `p4k_narrow = dl_4k - 0.5 * (dl_3k15 + dl_5k) >= 1.2`, `p4k_vs_6k3 = dl_4k - dl_6k3 >= 2.5`, `drop_2k_2k5 = dl_2k - dl_2k5 >= 1.0`, and `dl_4k >= 4.0` (guarded by `!is_pump && !is_rain`, OR'd in Pass 2 so Pass 1 `Fountain / Wind` recovery remains untouched).
  - **Non-Exclusive `AC/Trk` Swimlane & AC-Recov UI:** Removed `!r.v3Alert` suppression from the `AC/Trk` swimlane lane so concurrent AC operation renders alongside recovered `Mode A` burner blocks; tracked `acRecov` / `maskRecov` separately in the Burner KPI (`Mask-Recov: Xm (Fnt/W: Ym, AC: Zm)`) and added an `AC Masking` notice line in the QA banner when `acRecov > 0`.
  - **27-Day Bit-Exact Parity & 2026-12-25 Verification (`tests/verify_v36_parity.py`):** Verified **`100.00%` bit-exact JS ↔ Python parity (`33,493` rows across `27` logs `2026-11-28.csv` – `2026-12-26.csv`, `0` diffs)**: recovers all **80/80 minutes** during `2026-12-25 22:04–23:23` AC overlap (`301m → 375m` Mode A, `AC-Recov: 93m`, continuous through `23:54`) with **`0` FP** on `00:00–14:57`, `17:15–17:53`, `23:55–23:59` (incl. `23:58`), and **`0` FP** across all pure-AC archive controls (`12-02`, `12-09`, `12-11 16:45–19:00`, `12-12 21:00–23:59`, `12-17`, `12-23`, `12-24`, `12-26`).
- **Classifier v3.5 SSoT — Daytime Low-Fire + Context-Gated Fountain-Aware Recovery (`web/index.html`, `tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`, `tests/verify_v35_parity.py`):**
  - **Strict Separation of Concerns with Float-Safe `EPS = 1e-6`:** Keeps all `v3.4` rules (`mode_a_night_quiet`, Mode A, Mode B, and all guards) untouched and adds two disjoint Mode A recovery branches before final `persistFilter(4, 3)`:
    - **Clean Daytime Low-Fire (`mode_a_day_lowfire`):** Clean ambient only (`dl_10k < 2.0 - EPS`, `l90_4k >= -82.0 - EPS`, `!is_pump && !is_rain && !is_ac_trk`) with strict M-shape (`dl_4k >= 5.0`, `r2_25 >= 1.0`, `r4_25 >= 1.2`, `r4_5 >= 1.5`, `r4_10 >= 3.0`, `d2k <= 4.5`, `d4k <= 6.0`) OR weak-2k continuation (`r2_25 >= 0.5`, `r4_5 >= 1.8`, `r4_10 >= 3.5`, `d2k <= 5.0`, `d4k <= 6.5`).
    - **Context-Gated Fountain-Aware Low-Fire (`mode_a_fnt_lowfire`, Variant F2):** Moderate fountain band only (`2.0 - EPS <= dl_10k < 5.0 - EPS`, `!is_pump && !is_rain && !is_ac_trk`, `dl_4k >= 5.5`, `r4_63 >= -0.2`, `r4_5 >= 1.4`, `r4_25 >= 1.0`, `r2_25 >= 0.2`, `r4_10 >= 2.5`, `d4k <= 6.5`) gated via two-pass context check to `±20 min` around already-confirmed clean (non-fountain) Mode A or Mode B minutes.
  - **26-Day Bit-Exact Parity & ONCB Alignment (`tests/verify_v35_parity.py`):** Replaced `verify_v34_parity.py` and verified **`100.00%` bit-exact JS ↔ Python parity (`0` diffs across all 26 logs `2026-11-28.csv` – `2026-12-25.csv`, `32,831` rows)** including `Fnt-Recov` metrics. Recovers `2026-12-25` low-fire arc (`24m → 64m` through `16:44`, `74m` through `17:14`, `0m` before `14:57`), preserves **`0m` FP across all 6 negative control days (`11-28`, `12-02`, `12-04`, `12-05`, `12-17`, `12-23`) and all heavy-fountain days (`12-12`, `12-16`, `12-20`)**, keeps `2026-12-22` at exact `36m` (`22:06–23:04`), and stays within `+12m` (`+2.9%` gap-fill delta inside already-confirmed `12-18`/`12-19` runs; `12-17/20/21/22` unchanged) vs the printed `v3.4` ONCB Executive Summary (`410m → 422m`).
- **Revocable Read-Only Viewer Tokens & JSONL Access Audit Log (`web/api/_common.php`, `web/api/upload.php`, `web/api/logs.php`, `web/config.example.php`, `web/.htaccess`, `web/index.html`):**
  - Added multi-entry `viewer_tokens[]` registry (`token`, `label`, `role: "viewer"`, `enabled`, optional ISO-8601 `expires_at`) validated via constant-time `hash_equals()` while preserving the master ESP32 `upload_token` (`role: "admin"`) untouched.
  - Enforced strict scope separation: `upload.php` and non-`GET` methods reject any viewer token with `403 insufficient_scope`; disabled/expired tokens return `403 token_revoked` / `401 token_expired`; removed URL `?token=` query-parameter auth completely.
  - Added server-side JSONL audit logging (`data/_audit/viewer_access.jsonl`, `+07:00` timestamp, `label`, `action`, `date_requested`, `ip`, `user_agent`, `status`) triple-blocked from HTTP access via `.htaccess` and hidden from `devices[]`.
  - Polished `web/index.html` for shared office PCs: viewer sessions stay strictly in `sessionStorage` (auto-cleared on tab/browser close), `#remember-token` defaults unchecked, `Read-Only Viewer · <label>` badge displayed, and `Logout / Clear Token` wipes both `sessionStorage` and `localStorage`.

### Fixed
- **Long-Run ESP32-S3 Batch Sync Stall, mbedTLS OOM (`-32512`) & Heap Fragmentation Hardening (`dsp_octave.cpp`, `NoiseEventLogger.ino`, `network_sync.cpp`, `config.h`):**
  - **Root-cause hardware fix for `tls_err=-32512 (SSL - Memory allocation failed)` on repeated wake cycles:** Offloaded large non-DMA/non-FFT static buffers to OPI PSRAM (with Internal SRAM fallback) — `s_hann_win` (`16 KB`), `s_ring_x` (`16 KB`), `s_oct_1s_raw` (`6.2 KB`), `s_bin_to_band` (`2 KB`), `s_hop_buf` (`6 KB`), on-demand `s_http_tx_buf` (`1.5 KB`) — and tuned `BATCH_SYNC_TASK_STACK` from `16 KB` to `10 KB` (`~4.8 KB` verified free stack headroom), keeping `s_fft_buf` (`32 KB`) in 16-byte aligned Internal SRAM for PIE SIMD speed. Raised available Internal SRAM by **`+53 KB`** (static globals `132.8 KB → 85.8 KB`; largest contiguous block `31.7 KB → 69.6 KB`, free SRAM `85.6 KB → 139.3 KB` in `W:SLP` and `111.3 KB` with Wi-Fi ON). Hardware-verified across **5 consecutive full HTTPS TLS sync cycles** on `rlcd-noise-01`: `5/5 HTTP 200`, bit-exact `69,620 / 139,296 B` zero-leak SRAM across every cycle, `SelfTest PASS`, and `10.75 ms / 62.5 ms` FFT headroom.
  - Eliminated Arduino `String` (`http.getString()`) heap allocations in `BatchSyncTask` via a zero-heap `FixedResponseStream` (`256 B` static buffer), added a 7-entry `Synced-File Cache` (skipping unchanged older CSVs on scheduled syncs; cleared on manual `KEY` hold / `SYNC`), and gated SNTP restarts to boot + 24h intervals instead of every sync wakeup — cutting TLS/SRAM load by >85%.
  - Set `WiFi.persistent(false)`, re-applied `WiFi.setSleep(false)` on every `WIFI_STA` wake after `WIFI_OFF`, configured `tls_client.setHandshakeTimeout(15)` and `setConnectionTimeout(15000)`, added `int_blk/int_free` Internal SRAM telemetry to sync logs and `SYNC STATUS`, and tuned scheduled cadence to **`30 min` while charging / `1 h` on battery** (without risky automatic MCU reboots so MicroSD logging stays 100% uninterrupted).
- **Web Dashboard PNG Snapshot Export Race Condition & Text Clipping (`web/index.html`):**
  - Bound PNG header title and download filename strictly to the rendered dataset's `activeFilename` / `renderedDate` (never reading in-flight dropdown values), added `AbortController` + monotonic `activeLoadSeq` race protection, and disabled `#btn-export-png` during CSV fetches.
  - Replaced hardcoded `.slice(0, 48)` / `.slice(0, 148)` truncations with `wrapCanvasText()` (breaking KPI subtitles at `" · "` and Thai `Placement QA` banners via `Intl.Segmenter("th")` with dynamic card/banner heights).

### Added (Earlier Unreleased)
- **Classifier v3.4 SSoT — Night Quiet Mode A Branch (`web/index.html`, `tools/acoustic_classifier.py`, `tests/verify_v34_parity.py`):**
  - **Night Quiet Mode A (`mode_a_night_quiet`):** Added a nocturnal quiet-ambient OR-branch into `mode_a_raw` (before `persistFilter(4, 3)`) gated to `hour >= 21 || hour < 6` with `!is_pump && !is_rain && !(dl_10k >= 2.0) && !is_ac_trk` (precomputing `heavy_ac | diesel_truck` before Mode A/B with zero circular dependency), quiet ambient ceiling (`l90_5k <= -84.0 && l90_10k <= -84.0` gain-normalized to `+33 dB` reference), elevation (`l90_4k >= -84.5 && dl_4k >= 2.5`), steady M-shape (`r2_25 >= 0.9 && r4_25 >= 1.0 && r4_5 >= 1.2 && r4_10 >= 1.5`), and steadiness (`d2k <= 4.5 && d4k <= 5.5`). Restricting the branch to `21:00–05:59` eliminates daytime/evening Hallway Inverter A/C ramp-down false positives (`2026-12-06 19:08–19:58`) while keeping a 1-hour safety margin.
  - **24-Day Bit-Exact Parity & Regression Verification (`tests/verify_v34_parity.py`):** Renamed and expanded the parity suite to validate all **24 daily CSV logs (`2026-11-28.csv` – `2026-12-23.csv`, `29,332` rows)**: **`100.00%` bit-exact JS ↔ Python parity (`0` diffs)** across Quiet Baseline and all 9 lanes, recovering **`36m` Mode A on `2026-12-22.csv` (`22:06–23:04`, `0` FP elsewhere)** with **`0` regressions** across all other 23 logs.
- **Classifier v3.3 SSoT — Fountain-Aware + Own-Pump + Rain-Aware (`web/index.html`, `tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`):**
  - **Quiet Baseline & Insect 15th-Percentile Anchoring:** Switched auto quiet baseline to the lowest rolling 30-row median of `(l90_1k + l90_4k + l90_10k) / 3` (immune to nocturnal `16–20 kHz` insect bursts) and anchored insect-prone bands (`8k`, `16k`, `20k`) to `min(quietWindowMedian, quantile15(allRows))`.
  - **Strict Priority Decision Engine (`persistFilter(flags, minRun, maxGap)`):** Evaluates `Rain/Spray` (before pump, SHTC3 RH `>= 92%` + HF shelf) → **Own Water Pump** (new class with 5-row neighbor transient bridging & `persistFilter(3, 2)`) → **Burner Mode A** (fountain-invariant `2k+4k` + `hf_alert` assist, `persistFilter(4, 3)`) → **Burner Mode B** (fountain-aware `3.15k–5k` with `06:00–08:00` Dawn Guard, `MODE_B_MIN_RUN = 3`, `persistFilter(3, 2)`) → **Fountain** (`dl_10k >= 2.0`) → non-exclusive **Nocturnal Insect** (`16k/20k >= +10 dB` or `8k >= +4 dB & 8k-4k >= +3 dB`), while preserving `Cicada` and `AC/Trk` lanes (excluding `Pump` & `Rain`).
  - **Cloud Viewer UI & Placement QA Upgrades (`web/index.html`):** Expanded Event Classification Swimlane to 8 pixel-aligned lanes (`Mode A`, `Mode B`, `Pump #22d3ee`, `Fountain #3b82f6`, `Rain/Spray #6366f1`, `Cicada #eab308`, `AC/Trk #94a3b8`, `Insect #ec4899`), added `Fnt-Recov: Xm` counter to the Burner KPI card, and separated the Placement QA banner into explicit **Own Water Pump** (`>= 20m` continuous runs) and **Fountain Masking** (`total min`, `%`, and recovered burner minutes) with multi-line PNG snapshot export.
  - **Automated Bit-Exact Parity Test (`tests/verify_v33_parity.py`):** Verified **`100.00%` bit-exact row-by-row parity (`0` diffs across all `8,461` rows of `2026-12-14, 15, 17, 18, 19, 20, 21`)** between `web/index.html` (Node.js VM) and `tools/acoustic_classifier.py`: `2026-12-20` = `Mode A 0m`, `Mode B 30m` (`Fnt-Recov 22m`), `Own Pump 113m` (`18:31–20:26`), `Dawn/Night = 0m`; `2026-12-18` rainstorm `14:23–15:00` classified as `Rain/Spray` (`Pump 0m`, `Mode A 90m`); `2026-12-15` recovers `14m` evening `Mode A` (`19:57–20:13`); `2026-12-17` & `2026-12-21` = `0m/0m/0m`; `2026-12-14` (`152m`) & `2026-12-19` (`231m`) preserved with `Pump 0m`.
- **Phase 6: Incremental HTTPS Batch CSV Cloud Sync & Self-Hosted Web Dashboard (`config.h`, `secrets.example.h`, `storage_log.h/.cpp`, `network_sync.h/.cpp`, `display_ui.cpp`, `calibration.cpp`, `NoiseEventLogger.ino`, `web/`, `tools/sync_logs.py`):**
  - **ESP32-S3 Incremental Batch CSV Uploader:** Added mutex-protected SD access (`s_sd_mutex`), filtered SD file listing (`StorageLog_ListCsvFiles`, skipping dotfiles/hidden OS metadata files), and line-aligned `32 KB` PSRAM chunk reading (`StorageLog_ReadChunkLineAligned`) driven by a dedicated Core 0 `BatchSyncTask` (`10 KB` stack; initially `16 KB`) using a single persistent HTTP/1.1 Keep-Alive TLS session (`http.setReuse(true)`). Wakes Wi-Fi from `W:SLP` every `30 min` while charging (`vbat_mv >= 4120 mV`) or every `1 h` on battery (initially `15 min` / `2 h`, retuned after the long-run stall fix) (plus on boot after NTP, `KEY` 1.5s hold, or Serial `SYNC`), queries remote byte size, appends only new complete CSV lines with `X-Byte-Offset` (automatic `409` offset self-heal + per-chunk reconnect retry), shows `H:SYNC` on the RLCD, and returns straight to `W:SLP` (`WIFI_OFF`). Hardware-verified on `rlcd-noise-01`: uploaded `7` daily CSVs (`3.42 MB`) in `~29 s` with `0` dropped Core 1 FFT frames (`16/s`), `11 KB` free stack, and `86 KB` SRAM restored on `W:SLP`. Added `SYNC` / `SYNC STATUS` Serial CLI commands and a `300 ms` post-boot `KEY` bounce guard.
  - **Self-Hosted PHP 8 Batch API & HTML5 Canvas Viewer (`web/`):** Built zero-DB backend (`web/api/_common.php`, `upload.php`, `logs.php`, `config.example.php`, `.htaccess`, `data/.htaccess`) with timing-safe Bearer/`X-Sync-Token` auth, strict filename regex (blocking dotfiles), `CONTENT_LENGTH` and trailing-`\n` chunk integrity guards (`400 incomplete_body` / `incomplete_csv_line`), exclusive `flock()`, and `409` offset self-heal. Built responsive dark/light `web/index.html` running the exact **Dual-Mode Classifier v3.2 SSoT** in-browser (`100%` bit-exact parity with Python across `11` days `2026-12-05..19`) with a 6-lane **Event Classification Swimlane** pixel-aligned directly above the primary **`Delta L90` Spectrogram** (`00:00–24:00` full-day axis + `Zoom Data` toggle, top Mode A/B/`*MARK*`/Filtered strip & class-tagged tooltips), raw `L90` Spectrogram (`dBFS`/`dBSPL` aware), `◀`/`▶` day navigation + `Last Synced` freshness badge, Broadband Placement QA + Saturday `DOMESTIC_CLEANING_WINDOW` (`08:30–13:00`) context banner & battery runtime forecast, touch Pointer Events, click-to-pin **26-Band Spectrum Slice** inspector (`L90`/`LEQ`/Quiet/Floor + `Δ4k`/`prom_4k`), `Temp / RH / VBAT` trend tooltips, and 1-click `Save PNG` snapshot export.
  - **PC Sync Utility (`tools/sync_logs.py`):** Zero-dependency Python CLI reading `.env` (`NOISELOG_URL`, `NOISELOG_TOKEN`) for incremental log pull, multi-device subfolder safety, automatic `--analyze` chaining into `tools/analyze_noise_log.py`, and idempotent `--push` backfill.
- **18-Day Labeled Ground-Truth Manifest (Schema v3.1, `tools/ground_truth.json`):**
  - Expanded from 8 to **18 verified field days** (`2026-11-28` through `2026-12-19`), documenting recurring Saturday `DOMESTIC_CLEANING_WINDOW` (`08:30–13:00`, water pump / carport wash / `2.5 kHz` appliance overlap) in `site.recurring_confounders`, confirming `2026-12-13` as a full negative control day and `2026-12-19 09:00–20:06` as confirmed gas burner (no Inverter A/C during `18:34–20:06`), tagging `2026-12-12 08:52–09:09 & 12:34–13:09` as `housekeeping_cleaning_water` and `2026-12-19 11:00–11:50 & 12:32–12:46` as `housekeeping_cleaning`, plus confirmed True Positives (`11, 14, 15, 18, 19 Dec`), Hard Negatives (`Heavy Rain`, `High-Pressure Water Spray`, `Cicada/Close Bird 3.15 kHz`, `Morning Birds`, `Heavy AC Condenser`, `Diesel Garbage Truck`), and `2026-12-10 12:24–12:29` (`unverified_motor_pump`, `do_not_train_as_negative: true`).
- **Dual-Mode Gas Burner Detector v3.2 SSoT & Insect-Immune Prominence (`config.h`, `dsp_octave.h/.cpp`, `display_ui.cpp`, `NoiseEventLogger.ino`, `tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`, `web/index.html`):**
  - Fixed `hf_prom_db` nighttime `16 kHz` insect spillover bug across **ESP32-S3 firmware, Python analyzer, and Web Dashboard** via **`prom_4k = l90_4k - 0.5 * (l90_2k5 + l90_10k)`** (immune to `12.5k/16k/20k` night insects, recovering `2026-12-15 19:50–20:13` and `2026-12-19 18:32–20:06`) plus a `10 kHz` water/cleaning background floor guard (**`l90_10k <= -80.0 dBFS`**) that eliminates Saturday cleaning tails (`2026-12-12 13:05–13:09` → `0m`, `2026-12-16` → `0m`).
  - Unified **Mode A (`simmer_mid`: `l90_4k >= -81.8`, `d4_25 >= 2.5`, `prom_4k >= 2.0`, `d2_25 >= 1.0`, no `crest_4k` cap, persist ≥ `3m`)** + **Mode B (`high_fire`: Narrow Peak `4k >= -76.5`, `4k-5k >= 1.8`, `4k-3.15k >= 1.5`, `cr4 <= 5.5`, `cr5 <= 5.0` [persist ≥ `3m`] OR Causal-5m Trailing-Median Broadband Daytime `s4k >= -81.6`, `s2k >= -83.3`, `s4k-s10k >= 3.0`, `s2k-s10k >= 1.5`, `s4k-s1k6 >= 1.2`, `s4k-s2k >= 0.8`, `cr4 <= 6.0`, `l90_63 <= -64.0` [persist ≥ `6m`] OR Sustained Roar `s4k >= -77.5`, `s2k >= -83.1`, `s4k-s10k >= 5.5`, `s4k-s6k3 >= 1.8`, `cr4 <= 5.5`, `l90_63 <= -64.0` [persist ≥ `7m`])** with `<= 2 min` passing-vehicle gap bridging and 5 physical Hard Negative vetoes (`Heavy Rain` via lock-free `DspOctave_SetAmbientRh()`, `Water Spray`, `Cicada 3.15k`, `Heavy AC Condenser`, `Diesel Truck`) as a single SSoT: **Python ↔ Web JS `100.00%` bit-exact parity** (verified across 11 days `2026-12-05, 10..19`) and **ESP32-S3 causal real-time streaming parity (`99.27%` across 10 days `2026-12-10..19`, `0` trailing FP / `0` `CppOnly`, differing only by the inherent `N-1` minute causal onset latency)**. Recovers daytime burner periods masked by `2.5 kHz` fill-in (`2026-12-19`: `223m → 303m`, `2026-12-03`: `25m → 33m`, `2026-12-14`: `187m → 204m`, `2026-12-18`: `105m → 111m`) while maintaining **0 FP** across all 8 quiet/negative days (`02, 04, 05, 09, 12, 13, 16, 17 Dec`) and all Hard Negatives. Added automatic Saturday `DOMESTIC_CLEANING_WINDOW` (`08:30–13:00`) tagging in `_evidence_report.md` and `web/index.html`.

### Fixed
- **Eliminated 2-Minute Trailing Grace Tail in ESP32-S3 Detector (`dsp_octave.cpp` — `evaluateHfNuisance()`):** Gated `alert_now` and `is_high_fire` on active per-track `hit` flags (`alert_ab`, `alert_broad`, `alert_roar`) while keeping `s_persist_*.active` alive across `<= 2 min` grace dips, preventing 2-minute trailing false-positive alerts after burner shutdown (`2026-12-19 20:07–20:08` now `false`, `CppOnly = 0` across all 10 days `2026-12-10..19`) and preventing stale mode bleed from a grace-dipping track.
  - Added 3-class water source taxonomy (`brief_rain`, `hose_carport_wash`, `overflow_basin`), 7th Swimlane (`Hallway Inverter A/C`), Purple `Hallway A/C (Rej)` top strip, fixed `00:00–24:00` full-day X-axis alignment across both Python Dual-Output PNGs (`--zoom-data` opt-out) and Web Viewer (`Axis: 00:00–24:00 / Zoom Data` toggle), and gap-masked `pcolormesh` / trend / `SHTC3` breaks (`No Data / Power Off` / `Indoor / Trimmed`).

### Changed
- **Target-Band-Weighted `Auto Quiet Baseline` & Gap/Insect Hardening (`tools/acoustic_classifier.py`):**
  - Updated `select_quiet_baseline()` to score 30-minute outdoor windows using `0.50*mean(2k..5k) + 0.25*l90_4k + 0.15*mean(6.3k..12.5k) + 0.10*la90` while filtering out residual burner (`l90_4k - l90_2k5 > 1.5 dB`), high `6.3k`/`16k` insect windows, and timestamp gaps; hardened Cue 2 indoor-shift detection (preventing false trim on `2026-12-05`) and gap-aware `find_rejected_clusters()`.
- **Broadband `6.3 + 10 + 12.5 kHz` Placement QA & Water-Mask Gating (`tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`):**
  - Hardened `analyze_local_hf_masking()` and `water_mask` confounder classification to require simultaneous broadband water energy across `6.3 kHz >= 4.0 dB` AND **both** `10 kHz` and `12.5 kHz` (`min(ex_10k, ex_12k5) > 4.0 dB`, or `ex_6k3 > 8.0 dB` with `min(ex_10k, ex_12k5) > 2.5 dB`), eliminating false Placement QA warnings caused by narrowband `10 kHz` evening insects and `16 kHz` ultrasonic spillover (`2026-12-02` = `808m / 80.1% WARN`, `2026-12-03` = `45m / 4.9% QA: OK`).
- **Planned (`TODO.md`):** Flash v3.2 SSoT firmware onto ESP32-S3 on next recharge, IEC 61672 / PTEC acoustic & environmental chamber calibration (`L1`/`L2`), outdoor Acoustic Windscreen + Rain Hood, and supervised ML `AcousticClassifier` trained on `tools/ground_truth.json`.

---

## [0.5.2] - 2026-12-03 (Dual-Path Twin-Peak Detector, Placement QA & Dual-Output Reports)

### Added
- **Dual-Path Twin-Peak Gas Burner Detector (`config.h`, `dsp_octave.h/.cpp`, `display_ui.cpp`, `tools/acoustic_classifier.py`):**
  - Upgraded both on-device firmware and offline analyzer using a single shared set of `19` SSoT constants (`Path A OR Path B` before `3`-minute persistence and `1`-minute grace dip when `core_peak_ex >= 5.0 dB`):
    - **Path A (`clean`):** Retains `core_peak_ex >= 5.0`, `ex_4k >= 4.5`, `hump_vs_hf >= 3.0`, `hump_vs_6k3 >= 1.5`, `hf_ref_ex <= 4.0 dB` and adds Twin-Peak shape gates `ex_2k >= 4.0 dB`, `l90_4k - l90_2k5 >= 0.0 dB`, and `l90_4k - l90_5k >= 1.0 dB` to reject short morning spikes and late-night A/C.
    - **Path B (`water_masked`):** Recovers gas-burner emissions masked by nearby fountains/overflow basins via `ex_4k >= 5.0`, `ex_2k >= 4.5`, `l90_2k - l90_2k5 >= 1.8`, `l90_4k - l90_2k5 >= 2.0`, `l90_4k - l90_5k >= 0.8`, `hump_vs_hf >= 0.5`, and `hf_ref_ex <= 7.0 dB`.
  - Added `HfDetectMode_t` (`HF_MODE_NONE`, `HF_MODE_CLEAN`, `HF_MODE_WATER_MASKED`) to `MinuteReport_t`, exposed `"mode":"clean"|"water_masked"|"none"` inside JSON `"hf":{...}`, and displayed `! BURNER+WTR (<band>Hz) !` on the `ST7305` RLCD when Path B triggers (75-column SD CSV schema unchanged for 100% backward compatibility).
- **ML-Ready Modular Classification Core (`tools/acoustic_classifier.py`):**
  - Extracted signal classification (`AcousticClassifier` interface + `RuleBasedTwinPeakClassifier`), indoor/outdoor regime detection, quiet-baseline selection, episode clustering (`EP-01..`), confounder rejection, and Placement QA out of `tools/analyze_noise_log.py` so future ML models can be swapped in cleanly.
- **Auto Indoor-to-Outdoor Trimming & Placement QA (`tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`):**
  - `detect_outdoor_session()` automatically detects indoor charging prefixes (reboot + `bb_l90`/`100 Hz`/`RH` step + `vbat_mv` charge→discharge transition), trims indoor segments by default (with `--include-indoor` / `--full-day` to inspect the full day), and always locks auto Quiet Baseline selection to the outdoor session.
  - Added `high_local_hf_masking` Placement QA detection (`hf_ref_ex > 4.5 dB` or `ex_6k3 > 8.0 dB` non-target runs `>= 10 min`), surfaced in KPI Card #4, an amber QA banner on `_executive_summary.png`, and `_evidence_report.md`.
- **Dual-Output Stakeholder & Technical PNGs (`tools/analyze_noise_log.py`):**
  - `<date>_executive_summary.png`: 4 KPI cards (Clean vs Water-Masked minutes, max emergence, unique filtered non-target minutes, hardware & Placement QA), 6-lane Swimlane Gantt separating dark-red Clean vs orange Water-Masked targets from 4 ambient lanes with non-overlapping `EP-01..` callouts, and 0 dB-referenced 5-min rolling median trend.
  - `<date>_evidence_spectrogram.png`: Fixed gain-aware `L90` contrast (`[-88, -65] dBFS` @ `+33 dB`), `Delta L90` (`[-5, +12] dB`) with Red/Orange `hf_alert` top strip & matching `EP-01..` callouts, cyan `2–5 kHz` target frame on both spectrograms, 1-hour X-axis ticks, and full-height bottom `SHTC3` panel.
  - Added `detect_mode` column (`clean`/`water_masked`/`mixed`) to `<date>_hf_episodes.csv` and merged nearby same-category rejected clusters (`<= 20 min` gap, never bridging across active `water_masked` episodes).

### Verified (Empirical Regression on Outdoor Ground-Truth Logs)
- `2026-11-29.csv`: Morning `07:00–08:50` = `82m`, repeat `10:42–11:00` = `17m`, total `110m` (`108c/2w`), evening `>= 18:42` = `0` alerts.
- `2026-12-01.csv`: Morning `08:07–09:44` = `76m`, recovered noon water-masked `11:29–14:29` = `147m` (up from `10m`), `15:40–17:25` = `0m`, evening `>= 18:00` = `0` alerts.
- `2026-12-02.csv` (Negative Control: indoor Inverter A/C `00:00–06:09` + 797m overflow basin `09:43–23:00`): Auto-trimmed `370m` indoor prefix, **`0` alerts all day** (default & `--include-indoor`), Placement QA flagged `868m` (`86.0%`) Local HF Masking.

---

## [0.5.1] - 2026-12-01 (Phase 5 Audit & Hardening Pass)

### Fixed
- **Non-Blocking HTTP/HTTPS Worker, Degraded Fallback & Permanent 4xx Handling (`network_sync.h/.cpp`, `NoiseEventLogger.ino`):**
  - Offloaded HTTP POST requests to a dedicated low-priority `HttpPostTask` on Core 0 (spawned only when `INGEST_URL` is configured, keeping zero overhead in NTP-only/offline mode) protected by a mutex + sequence counter so `SystemIoTask` (`KEY`, `CAL`, `SHTC3`, RLCD) never stalls during network timeouts; degrades cleanly to NTP-only + local MicroSD logging if HTTP worker allocation/creation fails.
  - Added `https://` support via `WiFiClientSecure` (using optional `INGEST_ROOT_CA` or `setInsecure()`), dropped permanent `4xx` rejections (`!= 408`, `!= 429`) instead of wedging the queue head forever, and added `NetworkSync_Shutdown()` for safe deep sleep.
- **Startup RTOS Task Safety & NVS Persistence Verification (`NoiseEventLogger.ino`, `calibration.h/.cpp`):**
  - Verified `AudioDspTask` and `SystemIoTask` creation results in `setup()` with clean peripheral shutdown on failure, and verified every `Preferences` write (`putBool`, `putFloat`, `putBytes`) in `saveToNvs()` so RAM-only fallback is reported clearly.
- **Atomic Calibration Snapshot, NVS Validation & `KEY` IRQ Hardening (`calibration.h/.cpp`, `dsp_octave.h/.cpp`, `storage_log.h/.cpp`, `NoiseEventLogger.ino`):**
  - Guarded `(s_calibrated, s_offset_db)` under a FreeRTOS spinlock (`Calibration_GetSnapshot()`) so Core 1 never observes a torn pair during live `CAL` commands, stored the per-minute calibration snapshot inside `MinuteReport_t`, validated `(active, ofs)` consistency on NVS load (`Calibration_Init()`), and removed the redundant `cal_db` parameter from `StorageLog_AppendMinute()`.
  - Converted `s_keyIrqPending` to `std::atomic<bool>` (`exchange(false, std::memory_order_acq_rel)`) with a `300 ms` post-boot bounce guard in `pollKeyButton()` so waking from deep sleep via `KEY` cannot accidentally toggle `marker`.
- **`PCF85063` RTC Preservation & Dynamic ISO-8601 Timezone (`rtc_time.cpp`):**
  - Preserved an already-accurate `PCF85063` across firmware uploads when `rtc_epoch` is ahead of `build_epoch` within `5` minutes (preventing compile/upload lag from stepping the clock backwards), and formatted the ISO-8601 offset dynamically via `strftime("%z")` instead of hardcoding `+07:00`.
- **`SHTC3` Runtime Recovery & Delta Health Warnings (`env_sensor.cpp`, `NoiseEventLogger.ino`):**
  - Added non-blocking `60 s` re-probe recovery in `EnvSensor_Poll()` when `SHTC3` misses ACK at boot, and switched `loop()` `[Warn]` printing to delta-based reporting so a single past error does not repeat every `10 s`.
- **`ES8311` DMA Tail Drain & Deep-Sleep Wakeup (`speaker_tone.cpp`, `NoiseEventLogger.ino`):**
  - Increased post-chime silence drain to `45 ms` (`> 32 ms` DMA FIFO) with short-note fade clamping and idle-low `PIN_I2S_DOUT`, and added `gpio_deep_sleep_hold_dis()` in `setup()`.
- **Offline Analyzer Edge Cases & Doc Sync (`tools/analyze_noise_log.py`, `board_pins.h`, `SPEC.md`, `README.md`):**
  - Added single-row CSV `pcolormesh` support, `rh_pct == 0.0` / empty-slice guards, empty valid-timestamp error handling, `--band-offsets` for raw-floor emergence parity with `CAL BAND` trims, tightened `16–20 kHz` rejected-cluster gating (`ex >= 12 dB`, `delta_quiet >= 8 dB`, `prom >= 10 dB`) to exclude daytime outdoor ambient and water spray, and replaced the hardcoded `18:42` check with optional `--evening-check HH:MM`; refreshed comments and docs in `board_pins.h`, `SPEC.md`, and `README.md`.

---

## [0.5.0] - 2026-11-30 (Phase 5: `SHTC3` Environmental Telemetry & 75-Column Schema)

### Added
- **Non-Blocking `SHTC3` (`0x70`) Environmental Driver (`env_sensor.h/.cpp`):**
  - Integrates `SHTC3` onto the shared `TwoWire` + `s_i2cMutex` bus without creating a conflicting ESP-IDF I2C master bus, using polling mode (`0x7866`, no clock stretching), CRC-8 (`0x31`) verification on ID (`0x0887`) and data frames, and mandatory post-read `SLEEP (0xB098)` to minimize PCB self-heating and battery draw.
  - Advances a 3-state non-blocking FSM every `10 s` on Core 0 and logs 1-minute mean `temp_c` and `rh_pct` (with clean `PowerDown()` before deep sleep).
- **NVS `CAL TEMP` & Magnus Psychrometric RH Compensation (`calibration.cpp`, `config.h`):**
  - Added `CAL TEMP <offset_c>` CLI (`-15.0..+15.0 °C`, persisted under NVS `"t_ofs"`), with `DEFAULT_TEMP_OFFSET_C = -4.0f` (matching Waveshare's `SHTC3_PETP_VOL = 4` steady-state trim) and Magnus vapor-pressure compensation so compensated `%RH` tracks true room humidity (`~51–53%` vs `40–41%` raw uncompensated).
- **`ES8311` Speaker Status Chimes (`speaker_tone.h/.cpp`, `NoiseEventLogger.ino`, `config.h`):**
  - Added transient startup (`C6 -> E6`) and low-battery shutdown (`E6 -> A5`) sine chimes over `ES8311` (`0x18`), temporarily configuring `I2S_NUM_0` TX while `ES7210` capture is stopped and fully suspending `ES8311` (`PA_CTRL = LOW`) before acoustic logging begins.

### Fixed
- **`ST7305` RLCD Post-Flash / Warm-Reset Recovery (`display_ui.cpp`):**
  - Lowered SPI clock from `20 MHz` to Waveshare's specification `10 MHz`, cleanly detached `PIN_RLCD_RST` (`GPIO 41`) from JTAG/hold state at init, and added `SWRESET (0x01)` + reset timing margin so the panel wakes reliably without needing manual power cycling after USB uploads.
- **Schema-Safe 75-Column MicroSD CSV (`storage_log.cpp`) & JSON `"sys"` (`dsp_octave.cpp`):**
  - Added `cal_db` (after `unit`) and `temp_c,rh_pct` (after `rssi`) into daily CSVs, rotating cleanly to `/logs/YYYY-MM-DD_p5.csv` when an older Phase 3/4 header exists for the same date, and added `"temp_c"`/`"rh_pct"` to HTTP/Serial JSON `"sys"`.
- **RLCD Environmental Readout (`display_ui.h/.cpp`):**
  - Compact top-bar readout `B:XX% H:... XX.XC XX%` (with `!` warning when `rh_pct >= 85%`), falling back gracefully if the sensor fails.
- **4-Panel Dew-Point Evidence Analyzer (`tools/analyze_noise_log.py`):**
  - Automatically consumes `cal_db`, `temp_c`, and `rh_pct` in 75-column Phase 5 logs, adding a 4th panel (`Temp °C`, Magnus `Dew Point °C`, `RH %` with `85%` condensation-risk shading) and IEC 61672 environmental range checks (`-10..50 °C`, `25..90 %RH`) in the Markdown report while keeping 3-panel output for legacy Phase 3/4 logs.

---

## [0.4.2] - 2026-11-30 (Phase 4 Bug-Fix & Reliability Pass)

### Fixed
- **Deep-Sleep `AudioDspTask` Race Condition (`NoiseEventLogger.ino`):** `enterLowBatteryDeepSleep()` now detaches the `KEY` interrupt and cleanly signals `AudioDspTask` on Core 1 to exit `i2s_channel_read()` (with a `1500 ms` join timeout + `vTaskSuspend` fallback) before calling `AudioCapture_PowerDown()` (`i2s_channel_disable` / `i2s_del_channel`).
- **Interrupt-Assisted `KEY` Button Capture (`NoiseEventLogger.ino`):** Added `IRAM_ATTR onKeyBtnFallingIrq()` (`FALLING` edge) with `250 ms` toggle cooldown and shortened `SystemIoTask` idle delay from `50 ms` to `20 ms` so quick button presses during SD writes or RLCD flushes are never missed.
- **Per-Band Trim Self-Noise Decoupling (`dsp_octave.cpp`, `display_ui.cpp`):** `evaluateHfNuisance()` now computes emergence `ex[b]` from raw uncalibrated `raw_l90[b]` against `AnechoicOctL90Dbfs(b)` so `CAL BAND` acoustic trims cannot falsely inflate emergence over electronic self-noise, while retaining `l90_eff[b]` for cross-band hump shape checks; RLCD floor line now includes `Calibration_GetBandOffsetDb(b)` for visual alignment.
- **`CAL STATUS` Serial Truncation (`calibration.cpp`):** Increased line buffer from `256` to `384` bytes so all `26` band trim entries print cleanly through `16k` and `20k`.
- **SD Daily CSV Path Cache & Footer Fit (`storage_log.cpp`, `display_ui.cpp`):** Cached `s_verified_date` alongside `s_verified_p4_path` so legacy-date fallback (`_p4.csv`) no longer re-opens old files or repeats header-mismatch logs every minute; updated fallback band label from `"8k"` to `"4k"`; stripped `/logs/` prefix in RLCD footer so long `_p4.csv` filenames fit inside `400 px`.
- **Offline Analyzer `dBSPL` Calibration & Gap Handling (`tools/analyze_noise_log.py`):**
  - Added `--cal-offset` and `--use-device-alert` flags plus automatic `cal_db` column support, falling back cleanly to on-device `hf_alert` and quiet-baseline confounder classification when analyzing calibrated `dBSPL` CSVs lacking `cal_db` (instead of comparing `dBSPL` against `dBFS` self-noise).
  - Reset `detect_hf_minutes()` consecutive-minute state across timestamp gaps `> 2.5 min` (e.g., power cycles/reboots).
  - Normalized `hf_band_hz` display labels (`3.15k` $\rightarrow$ `3k15`) and preserved `EPISODE_COLUMNS` headers in `_hf_episodes.csv` even when `0` episodes occur.
- **Documentation Accuracy (`README.md`, `SPEC.md`, `CHANGELOG.md`):** Updated `README.md` target range (`2 kHz – 5 kHz`) and aligned A-weighting spec notes (`float32` hardware FPU, $\le \pm 0.0054\text{ dB}$ at `48 kHz`) plus `SPEC.md` §5 Phase 4 runtime note.

### Changed
- **Empirical `48 kHz / +33.0 dB` 26-Band Anechoic Self-Noise Baseline (`config.h`, `tools/analyze_noise_log.py`, `SPEC.md`, `TODO.md`):**
  - Replaced the `+9.0 dB` linear extrapolation from 32 kHz / +24 dB with direct 3-minute anechoic chamber measurements at `48 kHz / +33.0 dB` (`bb_leq = -70.3 dBFS`, `bb_l90 = -70.4 dBFS`, `laeq = -74.2 dBFS`, `la90 = -74.2 dBFS`, `clips = 0`, 1s $\sigma = 0.063\text{ dBA}`).
  - Updated all 26 `ANECHOIC_OCT_L90_DBFS` entries (`ANECHOIC_REF_MIC_GAIN_DB = 33.0f`) and split `tools/analyze_noise_log.py` into `ANECHOIC_FLOOR_DBFS_24_G24` (Phase 3) and `ANECHOIC_FLOOR_DBFS_26_G33` (Phase 4).

---

## [0.4.1] - 2026-11-29 (Phase 4 Burner Detector Retargeting)

### Changed
- **Retargeted On-Device & Offline Gas Burner Detector to Verified `2 kHz – 5 kHz` Signature (`config.h`, `dsp_octave.cpp`, `tools/analyze_noise_log.py`):**
  - Replaced `8 kHz – 20 kHz` narrowband targeting (`HF_DET_START_BAND = 21`) with empirical `3.15 kHz / 4 kHz` spectral hump detection based on two days of outdoor ground-truth logs (`2026-11-28.csv` at `+24 dB` and `2026-11-29.csv` at `+33 dB` with `KEY` markers).
  - Strictly excludes `8 kHz` nighttime crickets and `16–20 kHz` evening ultrasonic insects from triggering `hf_alert` (all `26` bands continue logging to CSV/JSON).
  - Per-minute candidate thresholds against gain-scaled `AnechoicOctL90Dbfs(b)`: `core_peak_ex >= 5.0 dB`, `ex_4k >= 4.5 dB`, `max(3.15k, 4k) - avg(10k, 12.5k) >= 3.0 dB`, `max(3.15k, 4k) - 6.3k >= 1.5 dB`, and `avg(ex_10k, ex_12.5k) <= 4.0 dB` (hard rejection for broadband water hose / spray bursts).
  - Replaced tight `Leq - L90 <= 2.5 dB` stationarity gate (which caused daytime false negatives under passing traffic/birds) with `BURNER_MIN_CONSEC_MINS = 3` consecutive candidate minutes plus a `1`-minute grace dip (`core_peak_ex >= 5.0 dB`).
  - Telemetry semantics (preserving CSV/JSON field names & 72-column schema): `hf_band_hz` now reports the dominant band among `2k`, `3.15k`, `4k`, `5k`; `hf_prom_db` reports the spectral hump above `avg(10k, 12.5k)`; fallback band updated from `"8k"` to `"4k"`.
- **RLCD Alert UI (`display_ui.cpp`):** Updated right card alert banner to `! BURNER ALERT (%sHz) !` and sub-label to `BRN(%s):%+4.1fdB Day:%lum`.
- **Offline Evidence Analyzer (`tools/analyze_noise_log.py`):** Mirrored exact `v0.4.1` burner detector state machine, classified 4 separate rejected confounder categories (`8 kHz` crickets, `16–20 kHz` ultrasonic, broadband water spray/fountain/hose, low-frequency AC/pump machinery), and updated Panel 3 plots (`4k` / `3.15k` vs `10–12.5k` avg & burner hump).
- **Documentation Sync:** Aligned actual Phase 4 MicroSD CSV column count (`72` columns: `18` scalar + `26 leq_*` + `26 l90_*` + `2 vbat_mv,rssi`) across `SPEC.md`, `README.md`, and `TODO.md`, and updated `TODO.md` §1.1 statuses completed in Phase 4.

---

## [0.4.0] - 2026-11-28 (Phase 4)
**Git commit:** `c91cd2b`

### Added
- **48 kHz TDM Audio & 26-Band `1/3`-Octave Spectrum (`63 Hz – 20 kHz`):**
  - Switched I2S TDM capture to `48,000 Hz` (`I2S_MCLK_MULTIPLE_256`, exact `12.288 MHz` MCLK from `PLL_F160M`) with `4096`-pt Hann FFT (`hop = 3000`, `16 hops/s`, $\Delta f = 11.71875\text{ Hz}$).
  - Extended IEC 61260 bands from 24 to **26 bands**, adding `16 kHz` (bins `1217..1532`) and `20 kHz` (bins `1533..1930`), plus `1k`/`4k`/`16k` boot Parseval self-test (`[SelfTest] ... -> PASS`).
- **IEC 61672-1 Time-Domain A-Weighting & F/S Detectors:**
  - 4-biquad DF2T A-weighting filter (`float32` hardware FPU state, `<= ±0.0054 dB` at `48 kHz`) and Fast (`125 ms`) / Slow (`1.0 s`) exponential integrators producing `laeq`, `la90`, `laf_max`, `las_max`, `overload`, and `underrange`.
- **Stationary High-Frequency Jet Nuisance Detector (`hf_alert`):**
  - Evaluates `8 kHz – 20 kHz` `1/3`-octave $L_{90}$ in real time against hardware self-noise (`>= 6.0 dB` emergence, `Leq - L90 <= 2.5 dB` stationarity, `>= 4.0 dB` adjacent-band prominence, `>= 3.8 dB` emergence over `3.15 – 6.3 kHz`), suppressing broadband water spray and low-frequency compressor false positives while tracking `hf_events_today`.
- **Persistent NVS Calibration & Serial `CAL` CLI (`calibration.h/.cpp`):**
  - Added non-blocking `115200` baud CLI (`CAL HELP`, `CAL STATUS`, `CAL <ref_dBSPL>`, `CAL OFFSET <dB>`, `CAL BAND <idx|label> <dB>`, `CAL RESET`) stored in NVS namespace `"cal"`.
- **Manual Ground-Truth Tagging (`KEY` Button) & Schema-Safe 69-Column CSV:**
  - Mapped onboard `KEY` (`GPIO 18`, `50 ms` debounce + within-minute latch) to toggle ground-truth `marker` (`0`/`1`), displayed as `*MARK*` / `M:OFF` alongside `G:+33dB` on the `ST7305` RLCD.
  - Expanded MicroSD CSV to **69 columns** (adds `gain_db`, `marker`, `laeq`, `la90`, `laf_max`, `las_max`, `overload`, `underrange`, `hf_alert`, `hf_band_hz`, `hf_prom_db`, `leq_16k`, `leq_20k`, `l90_16k`, `l90_20k`). Automatically switches to `_p4.csv` / `_p4v2.csv` when an older schema exists for the same date.
- **Low-Battery Deep Sleep SD Protection:**
  - Enters `esp_deep_sleep_start()` showing `LOW BATTERY - SLEEP` (held via `gpio_deep_sleep_hold_en()`) after safely flushing/unmounting `SD_MMC`, powering down Wi-Fi & `ES7210`, whenever `2500 mV <= vbat_mv <= 3350 mV` persists for `3` consecutive minutes (wakeable via `KEY` or reset).
- **NTP-Only Wi-Fi Auto Power-Off (`WIFI_SM_NTP_SLEEP` / `W:SLP`):**
  - When `WIFI_SSID` is configured and `INGEST_URL` is empty, automatically runs `WiFi.mode(WIFI_OFF)` once `PCF85063` is synced from SNTP (`NTP_WIFI_SYNC_TIMEOUT_MS = 30000 ms` fallback to `WIFI_OFF` backoff) and wakes once every `24 h` (`NTP_RTC_SYNC_INTERVAL_MS`) to re-sync RTC time.
- **Offline Evidence Analyzer (`tools/analyze_noise_log.py`):**
  - Parses both 24-band (Phase 3) and 26-band (Phase 4) logs to produce 3-panel high-resolution spectrograms, rejected non-target event clusters, episode CSV summaries, and bilingual Thai/English Markdown reports.

### Changed
- **Fixed `ES7210` Microphone PGA Gain Increased from `+24.0 dB` to `+33.0 dB`:**
  - Updated `ES7210_MIC_GAIN_DB = 33.0f` (`REG 0x43..0x46 = 0x1B`) and fixed `es7210GainCodeFromDb()` rounding so outdoor `4 kHz – 20 kHz` ambient tails lift clear of the ADC noise floor while keeping AGC/ALC off.
- **HTTP JSON Ring & Serial TX:** Increased PSRAM slot size (`HTTP_JSON_SLOT_SIZE = 1536`) and `Serial.setTxBufferSize(4096)` for non-blocking 1-minute JSON output.

### Fixed
- Guarded `periodic_due` in `RtcTime_Poll()` with `esp_sntp_enabled()` so 24-hour periodic refresh triggers actual Wi-Fi wake & SNTP sync instead of re-stamping stale RTC time while Wi-Fi is sleeping.

---

## [0.3.0] - 2026-11-27 (Phases 1–3)
**Git commits:** `286c184`, `1670bad`, `0447fe3`

### Added
- **Initial Hardware & Dual-Core Firmware Architecture (`Phase 1–3`):**
  - Waveshare `ESP32-S3-RLCD-4.2` pin verification (`board_pins.h`) and Waveshare demo reference archive (`reference/`).
  - Core 1 `ES7210` 4-slot TDM capture (`32 kHz`, `+24 dB` PGA) + `esp-dsp` `2048`-pt Hann FFT into `24` IEC 61260 `1/3`-octave bands (`63 Hz – 12.5 kHz`) with strict RAM zero-wipe privacy.
  - Core 0 `PCF85063` RTC + SNTP (`ICT-7`), 1-bit `SD_MMC` `56`-column daily CSV (`/logs/YYYY-MM-DD.csv`), `ST7305` `400x300` RLCD spectrum & readout UI, and 16-slot PSRAM HTTP POST retry queue.
  - `TODO.md` roadmap covering IEC 61672 L1–L3 compliance and PTEC calibration cost estimates.
