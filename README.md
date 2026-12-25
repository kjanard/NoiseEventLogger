# NoiseEventLogger

Privacy-preserving **26-band IEC 61260 1/3-octave acoustic noise event & spectrum logger** (`63 Hz – 20 kHz`) + **IEC 61672-1 A-weighting (`LAeq`, `LA90`, `LAFmax`, `LASmax`)** for the **Waveshare `ESP32-S3-RLCD-4.2`** (`ESP32-S3-WROOM-1-N16R8`, 16 MB Flash, 8 MB OPI PSRAM).

Designed for continuous 24/7 deployment to separate stationary high-frequency jet emissions (`2 kHz – 5 kHz`, e.g., high-pressure gas burners / เตาฟู่) from broadband water spray and low-frequency compressor/traffic ambient noise.

> Release history & acoustic parameter changes are tracked in [CHANGELOG.md](CHANGELOG.md). Technical architecture & math are documented in [SPEC.md](SPEC.md).

### On-Device UI Preview (`ST7305` $400 \times 300$ Reflective LCD)

| Normal Outdoor Monitoring (`1m L90 FLOOR`) | Active Target Detection (`! BURNER ALERT !` + `*MARK*`) |
| :---: | :---: |
| ![RLCD Normal Monitoring](docs/images/rlcd_normal.png) | ![RLCD Clean Burner Alert](docs/images/rlcd_burner_alert.png) |

*Pixel-accurate `400×300` renders directly from [display_ui.cpp](display_ui.cpp) using real field log frames (`2026-12-01`, `+33 dB` gain, `W:SLP` NTP auto-sleep).*

---

## System Architecture & Dataflow

```mermaid
flowchart LR
  subgraph HW["Hardware Front-End (Waveshare ESP32-S3-RLCD-4.2)"]
    MIC["ES7210 Dual-Mic ADC<br/>48 kHz TDM (+33 dB fixed)"]
    ENV["SHTC3 Temp/RH<br/>PCF85063 RTC · KEY · VBAT"]
  end

  subgraph C1["Core 1: Real-Time DSP (Zero Audio Retention)"]
    FFT["4096-pt Hann FFT (16 hops/s)<br/>26 x 1/3-Octave (63 Hz - 20 kHz)"]
    AWT["IEC 61672-1 A-Weighting<br/>Fast/Slow (LAeq, LA90, LAFmax)"]
    DET["Dual-Path Twin-Peak Detector<br/>Path A Clean / Path B Water-Masked"]
    WIPE["Zero-Wipe PCM RAM Buffer<br/>(No Audio Saved or Streamed)"]
  end

  subgraph C0["Core 0: Display, Storage & Power"]
    RLCD["ST7305 400x300 RLCD<br/>Live 1s + 1m L90 + Alert Banner"]
    SD["SD_MMC 75-Col Daily CSV<br/>(/logs/YYYY-MM-DD.csv)"]
    NET["Wi-Fi NTP Auto-Sleep (W:SLP)<br/>+ Incremental Batch CSV Sync"]
  end

  subgraph CLOUD["Self-Hosted Cloud & Web Viewer (Phase 6)"]
    WEB["PHP Batch API + HTML5 Canvas<br/>(upload.php / logs.php / index.html)"]
  end

  subgraph PY["Offline Evidence Analyzer (Python)"]
    SYNC["tools/sync_logs.py<br/>Incremental Pull & Backfill"]
    CLF["tools/acoustic_classifier.py<br/>SSoT Core + A/C Gate + Placement QA"]
    REP["tools/analyze_noise_log.py<br/>Dual-Output PNGs + MD + CSV"]
  end

  MIC --> FFT & AWT
  FFT --> DET
  MIC -.-> WIPE
  FFT & AWT & DET --> RLCD & SD & NET
  ENV --> RLCD & SD
  SD <--> NET --> WEB --> SYNC --> CLF --> REP
  SD -.-> CLF
```

---

## Key Features (Phase 5–6 / `v0.5.2` + Batch Cloud Sync)
- **Privacy-by-Design (Zero Raw Audio Retention):** Raw PCM DMA and hop buffers live strictly in RAM and are zero-wiped (`memset(..., 0, ...)`) immediately after DSP/FFT processing. Audio is never saved or streamed.
- **48 kHz Precision Acoustic Front-End:** `ES7210` dual-mic ADC in 4-slot TDM Master RX at `48,000 Hz` (`MCLK = 12.288 MHz`, `0 ppm` divider error on `PLL_F160M`), fixed manual PGA gain (`+33.0 dB` via `ES7210_MIC_GAIN_DB` / `REG 0x43..0x46 = 0x1B`), AGC and automute disabled.
- **Real-Time Core 1 DSP (`esp-dsp` + Time-Domain IEC 61672-1):**
  - `4096`-pt Hann-windowed FFT (`hop = 3000`, `16 frames/s`, $\Delta f = 11.71875\text{ Hz}$) into **26 IEC 61260 1/3-octave bands (`63 Hz – 20 kHz`)** with boot Parseval self-test (`1k`, `4k`, `16k`).
  - Time-domain 4-biquad DF2T **A-weighting** filter (`float32` hardware FPU, $\le \pm 0.0054\text{ dB}$ from `20 Hz – 20 kHz`), **Fast (`125 ms`)** & **Slow (`1000 ms`)** time-weighted detectors (`laeq`, `la90`, `laf_max`, `las_max`), plus `overload` & `underrange` flags.
- **Gas Burner & Acoustic Event Classifier (`v3.6 SSoT` Python/Web + `v3.2 SSoT` Firmware):**
  - **Python (`tools/acoustic_classifier.py`) & Web Dashboard (`web/index.html`) — Classifier v3.6 SSoT (`100.00%` bit-exact parity across all 27 daily logs / `33,493` rows, verified via `tests/verify_v36_parity.py`):** **AC-Masking-Aware** + Day Low-Fire + Context-Gated Fountain/Wind-Aware (`±20 min`, Variant F2) + Own-Pump + Rain-Aware + **Night Quiet Mode A (`21:00–05:59`)** engine using a 30-row rolling-median `(l90_1k + l90_4k + l90_10k)/3` Quiet Baseline with 15th-percentile insect anchoring (`8k/16k/20k`), float-safe `EPS = 1e-6` thresholds, and strict priority classification (**Rain/Spray** → **Own Water Pump** with 5-row neighbor bridging → precomputed **AC/Trk** → **Burner Mode A** fountain-invariant `2k+4k` + `mode_a_night_quiet` + clean-ambient `mode_a_day_lowfire` [strict/weak-2k] + two-pass context-gated `mode_a_fnt_lowfire` + AC-resilient `mode_a_ac_recov` → **Burner Mode B** high-fire/broad `3.15k–5k` with `06:00–08:00` Dawn Guard → **Fountain / Wind** → non-exclusive **Nocturnal Insect** & **AC/Trk**, plus **Cicada**), recovering burner minutes under active fountain/wind and A/C masking (`Mask-Recov: Fnt/W + AC`) while keeping `AC/Trk` visible concurrently on the swimlane.
  - **On-Device ESP32-S3 Firmware (`config.h` / `dsp_octave.cpp`) — Dual-Mode v3.2 SSoT:** Runs causal real-time streaming detection (`prom_4k`, `10 kHz <= -80.0 dBFS`, Mode A + Mode B1/B2/B3 + 5 physical Hard Negative vetoes, `0` trailing FP) with zero audio retention; `hf_alert` on CSV feeds Mode A's secondary assist branch in v3.6.
- **Incremental HTTPS Batch CSV Cloud Sync & Web Dashboard (`Phase 6`):** Wakes Wi-Fi briefly from `W:SLP` on a battery-aware schedule (`30 min` when charging / `1 h` on battery, or on demand via `KEY` 1.5s hold / Serial `SYNC`), skips unchanged older days via an in-memory 7-file cache, appends only new line-aligned `32 KB` PSRAM chunks over zero-heap Keep-Alive TLS (`X-Byte-Offset` with `409` self-heal, `15 s` TLS handshake/connect timeouts, `WiFi.persistent(false)`, and 24h-only SNTP) to a self-hosted PHP 8 + HTML5 Canvas spectrogram dashboard (`web/`, supporting revocable Read-Only Viewer Tokens & JSONL access audit logging), then returns straight to `W:SLP` (`WIFI_OFF`). Zero raw audio leaves the device.
- **NTP-Only Wi-Fi Auto-Sleep (`W:SLP`):** When `WIFI_SSID` is set and `INGEST_URL` is empty, Wi-Fi automatically powers off (`WiFi.mode(WIFI_OFF)`) as soon as `PCF85063` is synced from SNTP (and after each scheduled Batch CSV sync if enabled), waking every `24 h` for NTP re-sync.
- **Low-Battery SD Protection & Environmental Guard:** `SHTC3` (`0x70`) non-blocking ambient temperature/humidity telemetry (`temp_c`, `rh_pct`, NVS `CAL TEMP`), `KEY` (`GPIO 18`) short-tap `*MARK*` & 1.5s-hold `SYNC NOW`, schema-safe 75-column daily CSV (`_p5.csv` with `cal_db`), and Deep Sleep protection when battery $\le 3350\text{ mV}$ for `3` consecutive minutes.

---

## RLCD Display & Onboard Button Guide (`ST7305` $400 \times 300$)

### Top Black Header Bar
| Indicator | Meaning |
| :--- | :--- |
| `YYYY-MM-DD HH:MM:SS` | Local system time (`ICT-7`, UTC+7). |
| `NTP` / `RTC` / `SYS` | Active clock confidence: synced from SNTP (`NTP`), `PCF85063` RTC (`RTC`), or build-time fallback (`SYS`). |
| `W:-XXdB` / `W:SLP` / `W:OFF` / `W:...` | Wi-Fi state: connected with RSSI (`W:-73dB`), sleeping between 24h NTP syncs (`W:SLP`), disabled (`W:OFF`), or connecting/backing off (`W:...`). |
| `SD:OK` / `SD:ERR` | MicroSD mount state. |
| `B:XX% H:... XX.XC XX%` | Battery `%` (`3000..4120 mV`), Sync/HTTP state (`OFF`/`IDLE`/`OK`/`ERR`/`SYNC`), and calibrated `SHTC3` Temp/RH (`!` flagged if `RH >= 85%`; falls back to `BAT:XX% HTTP:...` if sensor absent). |

### Broadband & Alert Cards
- **Left Card (`LIVE 1s`):** Shows `1s LAeq (dBA)` when calibrated (`LIVE 1s LAeq (dBA)`) or broadband `dBFS` when uncalibrated (`LIVE 1s LEQ (dBFS)`), plus `LAFmax`/`LZ` (calibrated) or `A-wt`/`Pk` (uncalibrated), `1m` running averages (`1m Avg: Warmup XX/60s` during the first minute), and an inverted **`OVL`** badge if ADC clipping occurs.
- **Right Card (`1m L90 FLOOR` / `! BURNER ALERT (<band>Hz) !` / `! BURNER PEAK (<band>Hz) !`):** Displays 1-minute stationary background floor (`la90` or `bb_l90`), insect-immune `4 kHz` prominence & daily active alert minutes (`BRN(4k):+X.XdB Day:Xm`), plus second countdown `Sec:XX/60`, clip/queue counters (`Clp:X Q:X`), or **`OVL!`** / **`UR`** badges. When the Dual-Mode v3.2 detector triggers, the card header inverts to `! BURNER ALERT (...) !` (Mode A Simmer/Mid) or `! BURNER PEAK (...) !` (Mode B High-Fire / Broadband).

### 26-Band Spectrum Graph (`63 Hz – 20 kHz`)
- `G:+33dB`: Configured fixed `ES7210` mic PGA gain (`ES7210_MIC_GAIN_DB`).
- `*MARK*` (inverted black pill) / `M:OFF`: Live ground-truth `marker` state toggled by a **short tap** (`< 1.5 s`) on the onboard `KEY` button (`GPIO 18`). A press during any 1-minute window latches `marker=1` for that minute's CSV/JSON record even if toggled back off before the minute rolls over. **Long-pressing `KEY` for `>= 1.5 s`** triggers an immediate on-demand Batch CSV cloud sync (`H:SYNC`) without toggling `*MARK*`.
- **Bars & Overlay (`Bar=L90 Box=1s --=Floor`):**
  - **Solid black bars:** Completed 1-minute `1/3`-octave $L_{90}$ (or live `1s` bars during the first 60-second warmup).
  - **Hollow outline box above bar:** Live `1s` level exceeding `1m L90`.
  - **Contrast-inverting dashed line (`--=Floor`):** Measured anechoic self-noise floor reference across all 26 bands.

<details>
<summary>Preview: Path B Water-Masked Burner Alert (<code>! BURNER+WTR (4kHz) !</code>)</summary>

![RLCD Water-Masked Burner Alert](docs/images/rlcd_water_masked.png)

*When a nearby fountain or water spray raises `6.3–12.5 kHz` ambient energy (`hf_ref_ex <= 7.0 dB`), Path B still detects the `2 kHz + 4 kHz` Twin-Peak burner signature and displays `! BURNER+WTR (4kHz) !`.*

</details>

---

## Power, `secrets.h` Modes & Low-Battery Protection

Copy [secrets.example.h](secrets.example.h) to `secrets.h` (gitignored) and choose one of four operating profiles:

| Mode | `WIFI_SSID` | `INGEST_URL` | `BATCH_SYNC_URL` | Wi-Fi Behavior |
| :--- | :---: | :---: | :---: | :--- |
| **1. Pure Offline** | `""` | `""` | `""` | Wi-Fi disabled (`W:OFF`). Uses `PCF85063` RTC + MicroSD + RLCD only. |
| **2. NTP-Only Auto-Sleep** | `"YourSSID"` | `""` | `""` | Connects at boot, updates `PCF85063` via SNTP, then powers off (`W:SLP`, `~26 mV/hr` field drain). Wakes once every `24 h` to re-sync NTP. |
| **3. Scheduled Batch CSV Cloud Sync** *(Recommended for daily cloud backup)* | `"YourSSID"` | `""` | `"https://.../api/upload.php"` | Keeps battery-friendly `W:SLP` between syncs. Wakes Wi-Fi every **`30 min`** when USB/charging (`vbat_mv >= 4120 mV`) or every **`1 h`** on battery (plus on boot after NTP, `KEY` 1.5s hold, or Serial `SYNC`), skips unchanged older days via a 7-file cache, uploads only new CSV bytes in `32 KB` line-aligned chunks over zero-heap Keep-Alive TLS (`H:SYNC`), then turns Wi-Fi back off (`W:SLP`). |
| **4. Live HTTP/HTTPS Ingest** | `"YourSSID"` | `"https://..."` | *(optional)* | Keeps Wi-Fi active (`W:-XXdB`) and flushes the 16-slot PSRAM ring buffer asynchronously via dedicated Core 0 `HttpPostTask` (`WiFiClientSecure` for `https://`, Bearer auth if `INGEST_AUTH_TOKEN` is set, drops permanent `4xx`). |

### Low-Battery SD Card Integrity Guard
- Reads `PIN_BAT_ADC` (`GPIO 4`) each minute.
- If `2500 mV <= vbat_mv <= 3350 mV` (`LOW_BAT_MIN_PRESENT_MV` .. `LOW_BAT_CUTOFF_MV`) for **`3` consecutive minutes**:
  1. Safely stops `AudioDspTask`, flushes and unmounts `SD_MMC` (`StorageLog_Shutdown()`).
  2. Shuts down Wi-Fi/HTTP (`NetworkSync_Shutdown()`), `SHTC3` (`EnvSensor_PowerDown()`), and `ES7210` (`AudioCapture_PowerDown()`), then plays the `ES8311` descending shutdown chime (`SpeakerTone_PlayShutdown()`).
  3. Renders **`LOW BATTERY - SLEEP`** on the `ST7305` RLCD and locks `PIN_RLCD_RST` via `gpio_deep_sleep_hold_en()` so the alert remains visible.
  4. Enters `esp_deep_sleep_start()` (wakeable via `KEY` on `GPIO 18` or `RESET` / charging).

---

## Serial Calibration & Sync CLI (`115200 baud`)

No reflashing is needed when calibrating with a 94 dB / 1 kHz IEC 60942 calibrator or triggering a manual cloud upload. Calibration offsets persist in ESP32 NVS namespace `"cal"` while internal DSP buffers remain in raw `dBFS`.

| Command | Description |
| :--- | :--- |
| `CAL HELP` | Print supported calibration & sync commands. |
| `CAL STATUS` | Show current calibration status (`dBFS`/`dBSPL`), global offset, per-band trims, and live 1s readings. |
| `CAL <ref_dBSPL>` | Calibrate global offset from the live 1 kHz (`1k` band) level (e.g. `CAL 94.0`). |
| `CAL OFFSET <dB>` | Set global offset directly (`-20` to `+160` dB). |
| `CAL BAND <idx\|label> <dB>` | Apply per-band trim by index `0..25` or label (e.g. `CAL BAND 8k -0.8`). |
| `CAL TEMP <offset_c>` | Set NVS `SHTC3` PCB self-heating offset in °C (`-15.0` to `+15.0`, default `-4.0`). |
| `CAL RESET` | Clear SPL offsets (`dBFS`, `0.0 dB`) and restore default `SHTC3` temperature offset. |
| `SYNC` | Trigger an immediate non-blocking Batch CSV sync pass (`H:SYNC`, waking Wi-Fi from `W:SLP` if needed). |
| `SYNC STATUS` | Print Batch Sync state, cumulative bytes uploaded, active cadence, failure streak, and Wi-Fi state. |

---

## MicroSD CSV & JSON Schemas

- **MicroSD Path:** `/logs/YYYY-MM-DD.csv` (`unsynced.csv` if RTC/NTP has not set year $\ge 2026$).
  - If an existing same-date CSV uses an older 56/67/72-column header, Phase 5 automatically protects it by writing to `_p5.csv` (or `_p5v2.csv`).
- **75 CSV Columns (`1`-minute cadence):**
  `ts,uptime_s,unit,cal_db,gain_db,marker,bb_leq,bb_l90,bb_peak,laeq,la90,laf_max,las_max,clips,overload,underrange,hf_alert,hf_band_hz,hf_prom_db,leq_63..leq_20k (26),l90_63..l90_20k (26),vbat_mv,rssi,temp_c,rh_pct`
- **Serial & HTTP JSON (`HTTP_JSON_SLOT_SIZE = 1536`):**
  Includes `"device_id"`, `"ts"`, `"uptime_s"`, `"unit"`, `"cal_db"`, `"fs_hz":48000`, `"gain_db"`, `"marker"`, `"bb":{leq,l90,peak,laeq,la90,laf_max,las_max,clips,ovl,ur}`, `"hf":{alert,mode,band,prom_db,emerg_db,min_today}`, 26-element `"oct_leq"` / `"oct_l90"`, and `"sys":{vbat_mv,rssi,sd_ok,temp_c,rh_pct}`. When Wi-Fi is sleeping/off, `"rssi"` reports `-127`.

---

## Repository Layout
```text
NoiseEventLogger/
├── reference/              # Official Waveshare ESP32-S3-RLCD-4.2 demos (read-only, Waveshare license)
├── docs/images/            # Pixel-accurate RLCD UI previews & sample Dual-Output analyzer charts
├── LICENSE                 # Non-Commercial & Share-Alike software license (NC-SA 1.0)
├── CHANGELOG.md            # Versioned acoustic/firmware/schema changelog
├── SPEC.md                 # Full engineering & mathematical specification (Phases 1–5)
├── TODO.md                 # IEC 61672 L1–L3 PTEC roadmap & outdoor enclosure backlog
├── requirements.txt        # Python packages for offline analyzer
├── tests/
│   └── verify_v34_parity.py    # Bit-exact JS (web/index.html) <-> Python (acoustic_classifier.py) v3.4 parity test
├── tools/
│   ├── acoustic_classifier.py  # ML-ready Classifier v3.4 SSoT (Fountain-Aware + Own-Pump + Rain-Aware + Night Quiet) & Placement QA
│   ├── analyze_noise_log.py    # Dual-Output executive/spectrogram PNG (gap-aware) & evidence report generator
│   ├── ground_truth.json       # 18-day labeled field ground truth (Schema v3.1) for regression & future ML
│   └── sync_logs.py            # Phase 6: Zero-dependency PC incremental pull, --analyze hook & --push backfill
├── web/                        # Phase 6: Self-hosted PHP 8 Batch Sync API & HTML5 Canvas Web Dashboard
│   ├── .htaccess               # Blocks config.php & dotfiles; forwards Authorization header to PHP
│   ├── config.example.php      # Copy to web/config.php (gitignored) with 64-hex API token
│   ├── index.html              # Responsive dark/light dashboard (26-band L90/Delta spectrogram + SHTC3/VBAT)
│   ├── api/
│   │   ├── _common.php         # Auth (timing-safe), strict filename/device sanitization, CORS/JSON helpers
│   │   ├── upload.php          # Incremental offset-verified chunked CSV receiver (409 self-heal, 400 line guard)
│   │   └── logs.php            # Authenticated device/file list & byte-exact CSV download endpoint
│   └── data/.htaccess          # Denies direct HTTP access to uploaded CSV data directory
├── NoiseEventLogger.ino    # Boot sequence, dual-core FreeRTOS orchestration, KEY tap/hold handler
├── config.h                # 48 kHz DSP constants, 26 bands, HF detector, battery & Batch Sync thresholds
├── board_pins.h            # Verified Waveshare ESP32-S3-RLCD-4.2 pinout
├── secrets.example.h       # Copy to secrets.h with Wi-Fi / HTTP / Batch Sync credentials (gitignored)
├── calibration.h / .cpp    # NVS SPL & Temp calibration + non-blocking Serial CAL / SYNC CLI
├── audio_capture.h / .cpp  # I2S TDM (48 kHz) + fixed-gain ES7210 driver
├── dsp_octave.h / .cpp     # esp-dsp 4096-pt FFT, 26 bands, IEC A-wt F/S, HF detector
├── env_sensor.h / .cpp     # Phase 5: SHTC3 (0x70) non-blocking T/RH + Magnus compensation
├── speaker_tone.h / .cpp   # Phase 5: Transient ES8311 startup & shutdown status chimes
├── rtc_time.h / .cpp       # PCF85063 driver + NTP sync (UTC+7 / ICT-7)
├── storage_log.h / .cpp    # SD_MMC 1-bit 75-col CSV logger (_p5.csv guard, s_sd_mutex, line-aligned chunk reader)
├── network_sync.h / .cpp   # Non-blocking Wi-Fi (W:SLP), async HTTP ingest & Phase 6 Batch CSV Sync task
└── display_ui.h / .cpp     # ST7305 400x300 26-band RLCD driver, live spectrum & H:SYNC status UI
```

---

## Arduino IDE Quick Start
1. **Board Package:** `arduino-esp32` `3.3.12` (ESP-IDF `v5.5.5`) — **no external libraries required**.
2. **Board Settings:**
   - **Board:** `ESP32S3 Dev Module`
   - **USB CDC On Boot:** `Enabled`
   - **Flash Size:** `16MB (128Mb)`
   - **Partition Scheme:** `16M Flash (3MB APP/9.9MB FATFS)`
   - **PSRAM:** `OPI PSRAM`
3. **Credentials:** Copy `secrets.example.h` to `secrets.h` (gitignored). Leave `INGEST_URL` empty for battery-friendly NTP-only auto-sleep, or leave `WIFI_SSID` empty for pure offline logging.

---

## Cloud Sync & Self-Hosted Web Dashboard (`web/` + [tools/sync_logs.py](tools/sync_logs.py))

No more pulling the MicroSD card out every day. Deploy the lightweight `web/` directory to any PHP 8+ shared host (zero database required):

1. **Server Setup:** Copy `web/config.example.php` to `web/config.php` (gitignored), set a strong 64-character hex `api_token`, and upload `web/` to your HTTPS host (e.g. `https://example.com/noiselog/`). Direct access to `config.php` and `data/` is blocked by `.htaccess`.
2. **Firmware Setup:** Set `BATCH_SYNC_URL` (`https://example.com/noiselog/api/upload.php`) and `BATCH_SYNC_TOKEN` in `secrets.h`.
3. **PC Sync Setup:** Create a gitignored `.env` in the repo root with `NOISELOG_URL=https://example.com/noiselog` and `NOISELOG_TOKEN=<token>`, then pull new logs and auto-generate Dual-Output reports in one command:

```powershell
# Pull only new or grown CSV files into logs/
.\.venv\Scripts\python.exe tools\sync_logs.py

# Pull new/updated CSVs AND automatically run tools/analyze_noise_log.py on each updated day
.\.venv\Scripts\python.exe tools\sync_logs.py --analyze

# Backfill existing local SD CSVs up to the server (idempotent, chunked, offset-verified)
.\.venv\Scripts\python.exe tools\sync_logs.py --push logs\2026-12-06.csv

# View summarized Read-Only Viewer Access Audit Log (admin token only; supports --label, --since, --exclude-ip, --raw)
python tools\view_audit_log.py
```

The browser viewer (`web/index.html`) asks for your read token once (viewer tokens stay in `sessionStorage`, or auto-login via `#token=` QR fragment) and runs the exact **Classifier v3.6 SSoT (AC-Masking-Aware + Day Low-Fire + Context-Gated Fountain/Wind-Aware + Own-Pump + Rain-Aware + Night Quiet Mode A)** in-browser (`100.00%` bit-exact parity with Python verified by `tests/verify_v36_parity.py`) to render an 8-lane **Event Classification Swimlane** (`Mode A`, `Mode B`, `Pump`, `Fnt/Wind`, `Rain/Spray`, `Cicada`, non-exclusive `AC/Trk`, `Insect`) pixel-aligned directly above the primary **`Delta L90` Spectrogram** (`00:00–24:00` full-day axis + `Axis: 00:00–24:00 / Zoom Data` toggle), raw `L90` Spectrogram (`dBFS`/`dBSPL` aware), `Mask-Recov` (`Fnt/W` + `AC`) KPI counter, `◀` / `▶` day navigation (+ keyboard arrows & `Last Synced` freshness badge), `*MARK*` ground-truth pins, separated **Own Water Pump** (`>= 20m` run), **Fountain / Wind Masking**, **AC Masking**, and Saturday `DOMESTIC_CLEANING_WINDOW` (`08:30–13:00`) context banners & battery runtime forecast, mobile touch Pointer Events with `[Class]` tags in tooltips, click/tap-to-pin **26-Band 1/3-Octave Spectrum Slice** diagnostics (`L90` + `LEQ` + `Quiet Baseline` + self-noise floor + `Δ4k`/`prom_4k`), `Temp / RH / VBAT` trend charts, admin-only **Audit Log** modal, and 1-click **Save PNG** snapshot export.

---

## Python Dual-Output Evidence Analyzer ([tools/analyze_noise_log.py](tools/analyze_noise_log.py))

Powered by the decoupled ML-ready Classification Core ([tools/acoustic_classifier.py](tools/acoustic_classifier.py), **Classifier v3.6 SSoT** with `100.00%` parity against `web/index.html`) and backed by the 18-day labeled ground-truth manifest ([tools/ground_truth.json](tools/ground_truth.json), Schema v3.1), works seamlessly on legacy 24-band Phase 3 CSVs, 26-band Phase 4 CSVs, and 75-column Phase 5 CSVs (auto-trimming indoor charging prefixes by default, selecting a rolling 30-row `(1k+4k+10k)/3` Quiet Baseline with 15th-percentile insect anchoring, running v3.6 AC-Masking-Aware + Day Low-Fire + Context-Gated Fountain/Wind-Aware + Own-Pump + Rain-Aware + Night Quiet (`21:00–05:59`) classification with `06:00–08:00` Dawn Guard and `Mask-Recov` recovery, tagging Saturday `DOMESTIC_CLEANING_WINDOW` (`08:30–13:00`), flagging `high_local_hf_masking` Placement QA, masking `dt > 5 min` power-off gaps cleanly on `00:00–24:00` daily spectrograms, and matching `EP-01..` episode IDs across both PNGs and reports):

Rows without valid timestamps are ignored; if no valid timestamp remains, the analyzer exits with a clear error.

```powershell
python -m venv .venv
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\python.exe tools\analyze_noise_log.py logs\2026-12-02.csv --evening-check 18:30
# Optional: keep indoor charging segment in charts (baseline remains outdoor-only)
.\.venv\Scripts\python.exe tools\analyze_noise_log.py logs\2026-12-02.csv --include-indoor --evening-check 18:30
```

| Option | Default | Description |
| :--- | :--- | :--- |
| `csv_path` | *(required)* | Path to daily CSV log file (`YYYY-MM-DD.csv`, `_p4.csv`, or `_p5.csv`). |
| `--out-dir` | `reports/<date>` | Output folder for generated evidence artifacts. |
| `--outdoor-only` | Auto (`True` when shift detected) | Explicitly trim leading indoor charging segment before outdoor deployment. |
| `--include-indoor` / `--full-day` | `False` | Keep leading indoor segment in charts/report instead of auto-trimming (baseline stays outdoor-only). |
| `--zoom-data` | `False` | Zoom X-axis tightly to recorded rows instead of the default fixed `00:00–24:00` full-day axis. |
| `--start` | Full file start | Optional window start (`HH:MM`, automatically disables fixed 24h axis). |
| `--end` | Full file end | Optional window end (`HH:MM`). |
| `--baseline` | Auto outdoor target-quietest 30m | Quiet baseline range (`HH:MM-HH:MM`) for $\Delta L_{90}$ contrast plots (auto mode weights `2–5 kHz` + `4 kHz` and excludes residual `4k - 2.5k > 1.5 dB` burner windows). |
| `--gap-bridge` | `3` | Maximum gap (minutes) bridged inside one continuous HF episode. |
| `--cal-offset` | `None` | Optional global calibration offset (dB) for legacy `dBSPL` CSVs lacking `cal_db`. |
| `--band-offsets` | `None` | Optional per-band `CAL BAND` trims (e.g. `3.15k:-1.0,4k:0.5`) to match firmware raw-floor emergence. |
| `--use-device-alert` | `False` | Use on-device `hf_alert`/`hf_band_hz`/`hf_prom_db` columns instead of recomputing. |
| `--evening-check` | `None` | Optional `HH:MM` cutoff (e.g. `18:30`) to print evening/nighttime false-positive alert count. |

Generated outputs under `reports/<date>/`:
- `<date>_executive_summary.png`: Stakeholder-ready summary with 4 KPI cards (Clean vs Water-Masked minutes, peak emergence, filtered ambient minutes, hardware & Placement QA), 7-lane Event Swimlane Gantt (including `Hallway Inverter A/C`) with non-overlapping `EP-01..` callouts, and gap-aware 0 dB-referenced 5-minute rolling median trend.
- `<date>_evidence_spectrogram.png`: Technical appendix with gap-masked (`No Data / Power Off` for `dt > 5 min`) gain-aware `L90` spectrogram (`[-88, -65] dBFS` @ `+33 dB`), `Delta L90` (`[-5, +12] dB`) + Red/Orange `hf_alert` & Purple `Hallway A/C (Rej)` top strip with `EP-01..` callouts, cyan `2–5 kHz` framing, and bottom `SHTC3` Temp/Dew/RH panel (Phase 5).
- `<date>_evidence_report.md`: Bilingual Thai/English evidence summary, Dual-Path detector breakdown (`clean` vs `water_masked`), Placement QA (`high_local_hf_masking`), environmental dew-point checks, and merged rejected non-target clusters.
- `<date>_hf_episodes.csv`: Per-episode timestamps, `detect_mode` (`clean`/`water_masked`/`mixed`), dominant band, max emergence, prominence, and `delta_la90_dba`.

### Sample Dual-Output Evidence Charts (`2026-12-01` Field Log)

**1. Stakeholder Executive Summary (`_executive_summary.png`)**
![Sample Executive Summary](docs/images/sample_executive_summary.png)

<details>
<summary><strong>2. Technical L90 / Delta-L90 Spectrogram &amp; SHTC3 Environmental Panel (<code>_evidence_spectrogram.png</code>)</strong></summary>

![Sample Evidence Spectrogram](docs/images/sample_evidence_spectrogram.png)

</details>

---

## License

This project is licensed under the **Custom Non-Commercial & Share-Alike License (NC-SA 1.0)** — see the [LICENSE](LICENSE) file for details. Vendor hardware demonstration files under `reference/` remain subject to Waveshare Electronics' original license terms.

---

**Hardware Reference:** [waveshareteam/ESP32-S3-RLCD-4.2](https://github.com/waveshareteam/ESP32-S3-RLCD-4.2) · [Waveshare Wiki](https://docs.waveshare.com/ESP32-S3-RLCD-4.2) · [SPEC.md](SPEC.md) · [CHANGELOG.md](CHANGELOG.md) · [LICENSE](LICENSE)
