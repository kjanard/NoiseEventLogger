# Noise Event Logger — Firmware Specification (`SPEC.md`)

> **Target Platform:** Waveshare `ESP32-S3-RLCD-4.2` (`ESP32-S3-WROOM-1-N16R8`)  
> **Framework:** Arduino IDE / `arduino-esp32` (`.ino` entry point with modular `.h`/`.cpp` files)  
> **Development Strategy:** Strict Phased Delivery (Phase 1 $\rightarrow$ Phase 2 $\rightarrow$ Phase 3) on USB 5V power first. Power optimization and solar/battery sizing are explicitly deferred until Phase 3 is hardware-verified.

---

## 1. Project Purpose & Scope

Build a dedicated, privacy-preserving **Acoustic Noise Event & 1/3-Octave Spectrum Logger** capable of running continuously 24/7 to log broadband sound levels and **24-band 1/3-octave spectra** ($63\text{ Hz}$ to $12.5\text{ kHz}$, IEC 61260).

The primary analytical goal is to distinguish **continuous stationary mid-to-high-frequency noise** (e.g., $1\text{ kHz} - 12.5\text{ kHz}$) from **transient environmental noise** (vehicles, dogs, birds, wind) by recording both $L_{eq}$ and $L_{90}$ (10th percentile) per 1/3-octave band every minute.

### In Scope (Phases 1–3)
- Fixed-gain I2S audio capture from the onboard `ES7210` dual-microphone ADC.
- Real-time FFT via `esp-dsp` aggregated into 24 standard 1/3-octave bands.
- 1-minute statistical aggregation ($L_{eq}$, $L_{90}$, $L_{\text{peak}}$, clipping counter).
- Timekeeping via onboard `PCF85063` RTC synchronized via NTP.
- Minimal, low-refresh-rate status UI on the 4.2-inch monochrome `ST7305` RLCD ($400 \times 300$).
- Dual persistence: daily rotating CSV/JSONL files on MicroSD (`SD_MMC` 1-bit mode) and HTTP POST JSON delivery over Wi-Fi to a local server/NAS.

### Out of Scope (Completed / Upgraded in Phase 4)
- Deep sleep / light sleep power cycling and solar MPPT management (power profiling deferred after 48 kHz verification).
- Multi-point laboratory IEC 61672-3 periodic verification (see `TODO.md`).

### Phase 4 Additions (Implemented)
- Sampling rate upgraded from $32000\text{ Hz}$ to $48000\text{ Hz}$ ($f_N = 24000\text{ Hz}$, `MCLK = 12.288 MHz` exact from `PLL_F160M`) with **26 IEC 61260 1/3-octave bands** ($63\text{ Hz}$ to $20\text{ kHz}$).
- Time-domain **IEC 61672-1 A-weighting** 4-biquad DF2T IIR filter (`float32` hardware FPU, $\le \pm 0.0054\text{ dB}$ from $20\text{ Hz}$ to $20\text{ kHz}$) with exponential **Fast** ($\tau = 125\text{ ms}$) and **Slow** ($\tau = 1000\text{ ms}$) detectors (`LAeq`, `LA90`, `LAFmax`, `LASmax`, overload/under-range flags).
- NVS-backed SPL calibration (`calibration.h/.cpp`) supporting global offset and per-band frequency trim via non-blocking Serial commands (`CAL 94.0`, `CAL OFFSET`, `CAL BAND`, `CAL STATUS`, `CAL RESET`).
- On-device **Gas Burner Nuisance Detector** (`2 kHz – 5 kHz` L90 hump above `6.3 kHz` & `10–12.5 kHz` + 3-minute L90 persistence) rejecting `8 kHz` crickets, `16–20 kHz` ultrasonic insects, broadband water spray, and low-frequency machinery.
- Offline Python daily evidence analyzer & report generator (`tools/analyze_noise_log.py`).

---

## 2. Target Hardware & Mandatory Pre-Flight Check

### 2.1 Board Summary (`Waveshare ESP32-S3-RLCD-4.2`)
- **MCU:** `ESP32-S3-WROOM-1-N16R8` (Dual-core LX7 @ $240\text{ MHz}$, $16\text{ MB}$ Flash, $8\text{ MB}$ OPI PSRAM)
- **Display:** 4.2-inch Monochrome Reflective LCD ($400 \times 300$), controller `ST7305`
- **Audio Input:** `ES7210` ADC connected to onboard dual-microphone array (board also includes `ES8311` codec — do not initialize speaker/playback path)
- **RTC:** `PCF85063` over I2C
- **Storage:** TF / MicroSD Card slot (`SD_MMC` 1-bit bus, FAT32)
- **Power / Battery:** USB Type-C 5V + 18650 holder + resistor-divider battery voltage ADC pin

### 2.2 Arduino IDE Build Configuration
All generated code MUST compile cleanly under Arduino IDE with the following settings:
- **Board:** `ESP32S3 Dev Module`
- **USB CDC On Boot:** `Enabled` (required for `Serial` output over native USB Type-C)
- **Flash Size:** `16MB (128Mb)`
- **Partition Scheme:** `16M Flash (3MB APP/9.9MB FATFS)` or `Huge APP`
- **PSRAM:** `OPI PSRAM`

### 2.3 MANDATORY PRE-FLIGHT RULE (DO NOT GUESS PINOUTS OR INIT SEQUENCES)
Before writing any hardware driver code:
1. Inspect `./reference/` (official Waveshare `ESP32-S3-RLCD-4.2` Arduino examples and/or schematic PDF).
2. Extract and verify every GPIO pin (`I2C`, `I2S`, `ES7210` I2C address, `ST7305` SPI/control pins, `PCF85063` I2C address, `SD_MMC` pins, Battery ADC pin) into `board_pins.h`.
3. Detect which `arduino-esp32` core version (`v2.x` legacy `driver/i2s.h` vs. `v3.x` `ESP_I2S.h` / `driver/i2s_std.h`) is targeted by the environment and reference demos.
4. For the `ST7305` RLCD (Phase 3), **reuse Waveshare's official initialization sequence** from `./reference/` (e.g., `ST7305_U8g2.cpp` or equivalent). Do NOT invent `ST7305` register init tables from memory.
5. If `./reference/` is missing any required pinout or driver file, **STOP and ask the user** instead of guessing.

---

## 3. Non-Negotiable Engineering & Privacy Guardrails

1. **STRICT PRIVACY-BY-DESIGN (Zero Audio Retention):**
   - **NEVER** record, save, cache to SD/Flash, or transmit raw PCM/WAV/MP3 audio over Wi-Fi or Serial.
   - Audio DMA buffers exist strictly in volatile RAM, are converted immediately into spectral/numeric metrics, and are overwritten/zeroed on the next frame.
2. **Acoustic Measurement Stability (`ES7210`):**
   - Initialize `ES7210` with a **fixed manual microphone gain** defined in `config.h` (e.g., `MIC_GAIN_DB = 24` or nearest valid ES7210 register step, verified against clipping in Phase 1).
   - **Explicitly disable** Automatic Gain Control (AGC), Echo Cancellation (AEC), and any hardware noise suppression.
   - Select a single primary microphone channel (or explicitly document dual-channel handling) consistently across all frames.
3. **Bus Collision Prevention:**
   - **NEVER** call `Wire.begin()` with default arguments. Always call `Wire.begin(PIN_I2C_SDA, PIN_I2C_SCL, I2C_FREQ_HZ)` once during startup and share the initialized I2C bus safely across `ES7210` and `PCF85063` (guarded by a mutex if accessed from multiple tasks).
   - Use `SD_MMC` in **1-bit mode** (`SD_MMC.begin("/sdcard", true)` after `SD_MMC.setPins(...)`). Do NOT use SPI `SD.h`.
4. **Real-Time RTOS Isolation & Memory Discipline:**
   - Pin the audio capture & DSP task to **Core 1** at high priority so Wi-Fi reconnects, HTTP timeouts, SD card writes, or RLCD refreshes on **Core 0** NEVER cause I2S DMA buffer overruns.
   - Keep real-time FFT working arrays in **internal SRAM** (16-byte aligned for ESP32-S3 SIMD). Place large display framebuffers or HTTP retry queues in **OPI PSRAM** (`ps_malloc`).
   - Avoid dynamic `String` heap fragmentation inside 1-second or real-time loops; prefer fixed-size `char[]` buffers with `snprintf`.

---

## 4. Directory & Modular Sketch Architecture

Arduino IDE compiles all `.h`/`.cpp` files inside the sketch folder automatically. Organize the workspace as follows:

```text
.
├── SPEC.md                          # This specification document
├── TODO.md                          # IEC 61672 & PTEC calibration roadmap
├── README.md                        # Quick start & Phase 4 overview
├── requirements.txt                 # Python dependencies for offline analyzer
├── reference/                       # Official Waveshare ESP32-S3-RLCD-4.2 demos & schematic (read-only)
├── tests/
│   └── verify_v37_parity.py         # Bit-exact JS (web/index.html) <-> Python (acoustic_classifier.py) v3.7 parity test
├── tools/
│   ├── acoustic_classifier.py       # Phase 5/6: ML-ready Classifier v3.7 SSoT (Mode C Mild/Low + AC-Masking-Aware + Day Low-Fire + Fountain/Wind F2 + Own-Pump + Rain-Aware + Night Quiet) & Placement QA
│   ├── analyze_noise_log.py         # Phase 4/5: Dual-Output executive/spectrogram PNG (gap-aware) & report generator
│   ├── ground_truth.json            # 18-day labeled field ground truth (Schema v3.1) for regression & future ML
│   └── sync_logs.py                 # Phase 6: Zero-dependency PC incremental pull, --analyze hook & --push backfill
├── web/                             # Phase 6: Self-hosted PHP 8 Batch Sync API & HTML5 Canvas Web Dashboard
│   ├── .htaccess                    # Protects config.php & dotfiles; passes Authorization header to PHP
│   ├── config.example.php           # Copy to web/config.php (gitignored) with 64-hex API token
│   ├── index.html                   # Interactive 26-band L90/Delta spectrogram + SHTC3/VBAT dashboard
│   ├── api/_common.php              # Auth, strict filename/device sanitization & JSON helpers
│   ├── api/upload.php               # Offset-verified incremental chunked CSV receiver (409 self-heal, 400 guards)
│   ├── api/logs.php                 # Authenticated device/file listing & byte-exact CSV download endpoint
│   └── data/.htaccess               # Blocks direct HTTP access to stored CSV logs
└── NoiseEventLogger/
    ├── NoiseEventLogger.ino         # Setup, FreeRTOS task orchestration, KEY tap/hold, main loop watchdog
    ├── config.h                     # Sampling rate (48 kHz), 26 bands, FFT/hop, HF detector & Batch Sync settings
    ├── secrets.example.h            # Template for Wi-Fi, HTTP ingest & Batch Sync credentials
    ├── secrets.h                    # Actual credentials (MUST be in .gitignore)
    ├── board_pins.h                 # Verified GPIO definitions extracted from ./reference/
    ├── calibration.h / .cpp         # Phase 4/6: NVS SPL & Temp offsets + non-blocking Serial CAL / SYNC CLI
    ├── audio_capture.h / .cpp       # Phase 1/4: I2C init, ES7210 fixed-gain driver, 48 kHz I2S TDM RX
    ├── dsp_octave.h / .cpp          # Phase 2/4: esp-dsp 4096-pt FFT, 26 bands, IEC A-wt F/S, HF detector
    ├── env_sensor.h / .cpp          # Phase 5: SHTC3 (0x70) non-blocking T/RH FSM + Magnus RH compensation
    ├── speaker_tone.h / .cpp        # Phase 5: Transient ES8311 startup/shutdown status chimes
    ├── rtc_time.h / .cpp            # Phase 3: PCF85063 driver + NTP synchronization + ISO-8601 helper
    ├── display_ui.h / .cpp          # Phase 3/6: ST7305 26-band RLCD UI + HF alert + T/RH + H:SYNC header
    ├── storage_log.h / .cpp         # Phase 3/6: SD_MMC 1-bit 75-col CSV logger, s_sd_mutex & line-aligned chunk reader
    └── network_sync.h / .cpp        # Phase 3/6: Non-blocking Wi-Fi (W:SLP), HTTP POST queue & Batch CSV Sync task
```

---

## 5. Acoustic & DSP Mathematical Specification

> **Phase 4 Runtime Note:** Sections 5.1–5.5 document the original Phase 2/3 baseline ($32\text{ kHz}$ / 24 bands / `hop = 2000`, `MIC_GAIN_DB = 24.0`). In Phase 4 (`v0.4.0+`), runtime parameters in `config.h` were upgraded to $f_s = 48000\text{ Hz}$, $N = 4096$ ($\Delta f = 11.71875\text{ Hz}$), $H = 3000$ (`16 hops/s`), **26 bands** (`63 Hz – 20 kHz`, `63 Hz` = bin `5` at $58.59\text{ Hz}$), and `ES7210_MIC_GAIN_DB = 33.0`, directly re-measured across all 26 bands in the anechoic chamber (`v0.4.2`).

### 5.1 Sampling & FFT Parameters
- **Sampling Rate ($f_s$):** $32000\text{ Hz}$ (preferred) or $48000\text{ Hz}$.
  - Must satisfy $f_s \ge 32000\text{ Hz}$ so the Nyquist frequency ($f_N = f_s / 2 \ge 16000\text{ Hz}$) comfortably exceeds the upper edge of the $12.5\text{ kHz}$ 1/3-octave band ($14254.4\text{ Hz}$).
- **FFT Size ($N$) & Hop ($H$):** $N = 4096$ samples, $H = 2000$ samples (~51.2% overlap).
  - At $f_s = 32000\text{ Hz}$: frequency resolution $\Delta f = \frac{f_s}{N} = 7.8125\text{ Hz}$, window duration $T = 128\text{ ms}$, hop $H = 62.5\text{ ms}$ (exact $16$ FFT frames per $1.000\text{ s}$).
  - Provides $\ge 2$ FFT bins inside the lowest ($63\text{ Hz}$) 1/3-octave band for stable low-frequency estimation.
- **Bit Depth & Normalization:** Convert raw signed PCM samples (16-bit or 24/32-bit from ES7210) to normalized float32 $x[n] \in [-1.0, 1.0]$.
- **DC Offset Removal:** Subtract the frame mean $\bar{x} = \frac{1}{N}\sum_{n=0}^{N-1} x[n]$ before windowing to eliminate DC leakage into the $63\text{ Hz}$ band.
- **Clipping Detection:** Flag a clip whenever any raw sample reaches $\ge 99.5\%$ of full scale (e.g., $|s| \ge 32600$ for 16-bit signed).

### 5.2 Windowing & Power Spectrum (`esp-dsp`)
1. Apply a precomputed **Hann window**:
   $$w[n] = 0.5 \left(1 - \cos\left(\frac{2\pi n}{N - 1}\right)\right)$$
2. Run hardware-accelerated real/complex FFT using `esp-dsp` (`dsps_fft2r_fc32_aes3`).
3. Compute single-sided power per bin $k \in [1, N/2 - 1]$ with window energy normalization $W_{\text{ss}} = \sum_{n=0}^{N-1} w[n]^2$:
   $$P[k] = \frac{2 \cdot \left(\text{Re}(X[k])^2 + \text{Im}(X[k])^2\right)}{N \cdot W_{\text{ss}}}$$
   (Verify via unit test that a full-scale sine wave $x[n] = \sin(2\pi f_0 n / f_s)$ yields $\approx -3.01\text{ dBFS}$ RMS both in time domain and summed spectral domain — Parseval's theorem check.)

### 5.3 Standard 24 1/3-Octave Bands (IEC 61260 Base-2)
Center frequencies follow $f_{c,b} = 1000 \cdot 2^{(b - 12)/3}$ for $b \in \{0 \dots 23\}$ with band edges $f_{\text{low},b} = f_{c,b} \cdot 2^{-1/6}$ and $f_{\text{high},b} = f_{c,b} \cdot 2^{+1/6}$ (with $b=0$ lower edge clamped to $54.0\text{ Hz}$ so bins $k=7,8$ capture $63\text{ Hz}$):

| Band Index | Label | Exact $f_c$ (Hz) | Lower–Upper Edges (Hz) | FFT Bins ($32\text{ kHz}/4096$) |
| :---: | :---: | :---: | :---: | :---: |
| 0 | `63` | $62.5$ | $54.0 - 70.2$ | `7..8` |
| 1 | `80` | $78.7$ | $70.2 - 88.4$ | `9..11` |
| 2 | `100` | $99.2$ | $88.4 - 111.4$ | `12..14` |
| 3 | `125` | $125.0$ | $111.4 - 140.3$ | `15..17` |
| 4 | `160` | $157.5$ | $140.3 - 176.8$ | `18..22` |
| 5 | `200` | $198.4$ | $176.8 - 222.7$ | `23..28` |
| 6 | `250` | $250.0$ | $222.7 - 280.6$ | `29..35` |
| 7 | `315` | $315.0$ | $280.6 - 353.6$ | `36..45` |
| 8 | `400` | $396.9$ | $353.6 - 445.4$ | `46..57` |
| 9 | `500` | $500.0$ | $445.4 - 561.2$ | `58..71` |
| 10 | `630` | $630.0$ | $561.2 - 707.1$ | `72..90` |
| 11 | `800` | $793.7$ | $707.1 - 890.9$ | `91..114` |
| 12 | `1k` | $1000.0$ | $890.9 - 1122.5$ | `115..143` |
| 13 | `1.25k` | $1259.9$ | $1122.5 - 1414.2$ | `144..181` |
| 14 | `1.6k` | $1587.4$ | $1414.2 - 1781.8$ | `182..228` |
| 15 | `2k` | $2000.0$ | $1781.8 - 2244.9$ | `229..287` |
| 16 | `2.5k` | $2519.8$ | $2244.9 - 2828.4$ | `288..362` |
| 17 | `3.15k` | $3174.8$ | $2828.4 - 3563.6$ | `363..456` |
| 18 | `4k` | $4000.0$ | $3563.6 - 4489.8$ | `457..574` |
| 19 | `5k` | $5039.7$ | $4489.8 - 5656.9$ | `575..724` |
| 20 | `6.3k` | $6349.6$ | $5656.9 - 7127.2$ | `725..912` |
| 21 | `8k` | $8000.0$ | $7127.2 - 8979.7$ | `913..1149` |
| 22 | `10k` | $10079.4$ | $8979.7 - 11313.7$ | `1150..1448` |
| 23 | `12.5k` | $12699.2$ | $11313.7 - 14254.4$ | `1449..1824` |

For each band $b \in \{0\dots 23\}$, accumulate power over all bins $k$ whose center frequency $k \cdot \Delta f \in [f_{\text{low}, b}, f_{\text{high}, b})$:
$$P_{\text{band}}[b] = \sum_{k \in \text{band } b} P[k]$$

### 5.4 Temporal Aggregation (1-Second $\rightarrow$ 1-Minute)
- **1-Second Sub-Frame ($M_f$ FFT frames accumulated over $1\text{ s}$):**
  - Average linear power across all FFT frames in that second for broadband ($P_{\text{bb},1\text{s}}$) and each band ($P_{b,1\text{s}}$).
  - Convert to decibels (clamped with floor $\epsilon = 10^{-12}$ to prevent $-\infty$):
    $$L_{1\text{s}} = 10 \log_{10}(\max(P_{1\text{s}}, \epsilon)) + \text{CALIBRATION\_OFFSET\_DB}$$
  - Store the $60$ one-second values in fixed circular/linear arrays (`float bb_1s[60]`, `float band_1s[24][60]`).
- **1-Minute Summary Record (computed every $60\text{ s}$):**
  - **$L_{eq,1\text{m}}$ (Energy-equivalent mean):**
    $$L_{eq,1\text{m}} = 10 \log_{10}\left(\frac{1}{60}\sum_{i=0}^{59} 10^{L_{1\text{s}}[i] / 10}\right)$$
  - **$L_{90,1\text{m}}$ (Background / Stationary floor):**
    - Copy the $60$ values of $L_{1\text{s}}$ into a scratch buffer, sort ascending ($v_0 \le v_1 \le \dots \le v_{59}$).
    - Take the 10th percentile index ($90\%$ of samples exceed this level): $L_{90,1\text{m}} = v_5$ (or linear interpolation at rank $0.10 \times (60 - 1) = 5.9$).
  - **$L_{\text{peak},1\text{m}}$:** Maximum instantaneous sample peak ($\text{dBFS}$) observed during the minute.
  - **`clips`:** Total count of clipped samples during the minute.

### 5.5 Empirical Self-Noise Baseline (Anechoic Chamber Verified on `rlcd-noise-01`)
Measured over $120\text{ s}$ ($2$ consecutive 1-minute cycles at `MIC_GAIN_DB = 24.0`, $f_s = 32\text{ kHz}$, `FFT = 4096`, 1 Hz RLCD SPI DMA active, `SD_MMC` 1-bit active):
- **Broadband (`bb`):** $L_{eq} = -79.4\text{ dBFS}$ (`1s mean = -79.34 dBFS`, $\sigma = 0.167\text{ dB}$), $L_{90} = -79.6\text{ dBFS}$, $L_{\text{peak}} = -65.2\text{ dBFS}$, `clips = 0`.
- **Reliable Detection Floor:** Per-band levels $\ge \text{ANECHOIC\_OCT\_L90\_DBFS}[b] + 3.0\text{ dB}$ represent genuine external acoustic energy above hardware self-noise (stored in `config.h`).

| Band Index | Label | Anechoic $L_{90}$ (dBFS) | Anechoic $L_{eq}$ (dBFS) | $1\text{s}$ $\sigma$ (dB) |
| :---: | :---: | :---: | :---: | :---: |
| 0 | `63` | `-94.2` | `-92.8` | `1.07` |
| 1 | `80` | `-92.3` | `-91.2` | `0.91` |
| 2 | `100` | `-92.8` | `-91.6` | `0.83` |
| 3 | `125` | `-93.7` | `-92.5` | `0.92` |
| 4 | `160` | `-92.3` | `-91.2` | `0.74` |
| 5 | `200` | `-92.8` | `-92.0` | `0.59` |
| 6 | `250` | `-93.2` | `-92.5` | `0.60` |
| 7 | `315` | `-92.8` | `-92.2` | `0.49` |
| 8 | `400` | `-93.6` | `-93.0` | `0.47` |
| 9 | `500` | `-94.2` | `-93.6` | `0.41` |
| 10 | `630` | `-94.2` | `-93.7` | `0.38` |
| 11 | `800` | `-94.5` | `-94.0` | `0.35` |
| 12 | `1k` | `-95.0` | `-94.7` | `0.32` |
| 13 | `1.25k` | `-95.2` | `-94.9` | `0.27` |
| 14 | `1.6k` | `-95.5` | `-95.2` | `0.24` |
| 15 | `2k` | `-95.9` | `-95.6` | `0.23` |
| 16 | `2.5k` | `-95.8` | `-95.7` | `0.18` |
| 17 | `3.15k` | `-96.0` | `-95.8` | `0.15` |
| 18 | `4k` | `-96.0` | `-95.8` | `0.16` |
| 19 | `5k` | `-95.8` | `-95.6` | `0.13` |
| 20 | `6.3k` | `-95.6` | `-95.4` | `0.12` |
| 21 | `8k` | `-95.2` | `-95.1` | `0.10` |
| 22 | `10k` | `-94.7` | `-94.6` | `0.10` |
| 23 | `12.5k` | `-93.9` | `-93.8` | `0.08` |

#### Phase 4 Empirical Self-Noise Baseline ($48\text{ kHz}$ / $+33.0\text{ dB}$ / 26 Bands)
Measured over $180\text{ s}$ ($3$ clean consecutive 1-minute cycles at `ES7210_MIC_GAIN_DB = 33.0`, $f_s = 48\text{ kHz}$, `FFT = 4096`, `hop = 3000`, 1 Hz RLCD SPI DMA active, `SD_MMC` 1-bit active, `v0.4.2`):
- **Broadband (`bb`):** $L_{eq} = -70.3\text{ dBFS}$ (`1s mean = -70.25 dBFS`, $\sigma = 0.138\text{ dB}$), $L_{90} = -70.4\text{ dBFS}$, $L_{\text{peak,max}} = -55.0\text{ dBFS}$, `clips = 0`.
- **A-weighted:** $LA_{eq} = -74.2\text{ dBFS}$ (`1s mean = -74.18 dBFS`, $\sigma = 0.063\text{ dB}$), $LA_{90} = -74.2\text{ dBFS}$, $LAF_{\max} = -73.7\text{ dBFS}$, $LAS_{\max} = -74.1\text{ dBFS}$.

| Band | `63` | `80` | `100` | `125` | `160` | `200` | `250` | `315` | `400` | `500` | `630` | `800` | `1k` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$L_{90}$ (dBFS)** | `-87.0` | `-83.6` | `-84.1` | `-85.0` | `-82.6` | `-84.1` | `-85.2` | `-84.0` | `-84.8` | `-85.6` | `-85.2` | `-85.8` | `-86.4` |
| **$L_{eq}$ (dBFS)** | `-85.4` | `-82.3` | `-82.9` | `-83.7` | `-81.7` | `-83.2` | `-84.3` | `-83.3` | `-84.1` | `-85.0` | `-84.8` | `-85.3` | `-86.0` |
| **1s $\sigma$ (dB)** | `1.14` | `0.95` | `0.94` | `0.94` | `0.72` | `0.66` | `0.65` | `0.56` | `0.54` | `0.50` | `0.41` | `0.38` | `0.33` |

| Band | `1.25k` | `1.6k` | `2k` | `2.5k` | `3.15k` | `4k` | `5k` | `6.3k` | `8k` | `10k` | `12.5k` | `16k` | `20k` |
| :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **$L_{90}$ (dBFS)** | `-86.6` | `-86.8` | `-87.1` | `-87.3` | `-87.3` | `-87.4` | `-87.3` | `-87.0` | `-86.8` | `-86.3` | `-85.5` | `-82.9` | `-84.3` |
| **$L_{eq}$ (dBFS)** | `-86.1` | `-86.4` | `-86.8` | `-87.0` | `-87.1` | `-87.1` | `-87.1` | `-86.9` | `-86.6` | `-86.2` | `-85.4` | `-82.8` | `-84.2` |
| **1s $\sigma$ (dB)** | `0.30` | `0.28` | `0.25` | `0.22` | `0.20` | `0.17` | `0.16` | `0.15` | `0.13` | `0.12` | `0.10` | `0.08` | `0.08` |

---

## 6. Data Output Schemas

### 6.1 JSON Record (Serial in Phase 2, HTTP POST in Phase 3)
One compact JSON object per minute (no pretty-printing over network):

```json
{
  "device_id": "rlcd-noise-01",
  "ts": "2026-11-27T14:05:00+07:00",
  "uptime_s": 3600,
  "unit": "dBFS",
  "bb": { "leq": -42.3, "l90": -46.1, "peak": -18.4, "clips": 0 },
  "oct_leq": [-51.2, -50.8, -50.1, -49.8, "... 24 bands (63 Hz to 12.5 kHz) ..."],
  "oct_l90": [-55.0, -54.2, -53.6, -53.1, "... 24 bands (63 Hz to 12.5 kHz) ..."],
  "sys": { "vbat_mv": 4120, "rssi": -62, "sd_ok": true }
}
```
*(In Phase 2, `ts` may be omitted or set to `null` and `sys` omitted until RTC/Wi-Fi/SD are added in Phase 3.)*

### 6.2 MicroSD CSV Format (Phase 3)
- Path: `/logs/YYYY-MM-DD.csv` (create `/logs` directory automatically; write header row only if file is newly created).
- Header (24 `leq_*` + 24 `l90_*` columns):
  ```csv
  ts,uptime_s,bb_leq,bb_l90,bb_peak,clips,leq_63,leq_80,leq_100,leq_125,leq_160,leq_200,leq_250,leq_315,leq_400,leq_500,leq_630,leq_800,leq_1k,leq_1k25,leq_1k6,leq_2k,leq_2k5,leq_3k15,leq_4k,leq_5k,leq_6k3,leq_8k,leq_10k,leq_12k5,l90_63,l90_80,l90_100,l90_125,l90_160,l90_200,l90_250,l90_315,l90_400,l90_500,l90_630,l90_800,l90_1k,l90_1k25,l90_1k6,l90_2k,l90_2k5,l90_3k15,l90_4k,l90_5k,l90_6k3,l90_8k,l90_10k,l90_12k5,vbat_mv,rssi
  ```

---

## 7. Phased Implementation Plan & Acceptance Gates

> **STRICT GATING RULE:** Implement **ONLY** the currently active phase. Do **NOT** scaffold or enable code for future phases until the user confirms hardware verification of the current phase.

### Phase 1: Hardware Bring-up & Audio Capture (`ES7210` + `I2S`)
- **Files to create:** `NoiseEventLogger.ino`, `config.h`, `board_pins.h`, `audio_capture.h`, `audio_capture.cpp`.
- **Functional Requirements:**
  1. Initialize USB CDC Serial (`115200` baud) and wait briefly for host attach.
  2. Print chip info, PSRAM size, and verified pinout summary on boot.
  3. Initialize explicit I2C bus and scan for expected device addresses (confirm `ES7210` ACK).
  4. Configure `ES7210` with fixed manual gain and AGC disabled.
  5. Start I2S RX DMA capture at $f_s = 32000\text{ Hz}$ (or $48000\text{ Hz}$ if constrained by ES7210 clock dividers in `./reference/`).
  6. Every $1\text{ s}$, compute DC-removed broadband RMS ($\text{dBFS}$), Peak ($\text{dBFS}$), DC mean, and clip count; print one clean CSV/log line to Serial.
  7. Immediately discard raw audio buffer after metric calculation.
- **Must NOT include:** `esp-dsp` FFT, Display driver, RTC, Wi-Fi, SD card.
- **Phase 1 Acceptance Gate (User Verified on Hardware):**
  - Compiles and flashes cleanly via Arduino IDE.
  - Quiet room noise floor reads stably (e.g., between $-75$ and $-45\text{ dBFS}$ with no sudden AGC drift).
  - Speaking/clapping near the mic increases RMS/Peak predictably and returns immediately to the exact same floor afterward.
  - Zero I2S read timeouts or watchdog resets over a 5-minute burn-in test.

### Phase 2: Real-Time DSP (`esp-dsp` 24 1/3-Octave Bands + $L_{eq}$ / $L_{90}$)
- **Files to add/update:** `dsp_octave.h`, `dsp_octave.cpp`, `NoiseEventLogger.ino`.
- **Functional Requirements:**
  1. Integrate `esp-dsp` (`dsps_fft2r_init_fc32` + Hann window + 4096-pt FFT).
  2. Include a compile-time optional self-test (`RUN_DSP_SELF_TEST`) that feeds a synthetic $1000\text{ Hz}$ and $4000\text{ Hz}$ sine wave into the DSP pipeline on boot to verify bin mapping (`Band 12` = `1k`, `Band 18` = `4k`) and Parseval RMS accuracy within $\pm 0.5\text{ dB}$.
  3. Move audio capture + FFT processing into a dedicated FreeRTOS task pinned to **Core 1**.
  4. Print compact 1-second live telemetry to Serial (optional toggle via `VERBOSE_1S_SERIAL`) AND output the 1-minute JSON record (Section 6.1) every $60\text{ s}$.
  5. Report per-frame DSP execution time ($\mu\text{s}$) and free internal heap to confirm ample CPU headroom.
- **Must NOT include:** Display driver, RTC, Wi-Fi, SD card.
- **Phase 2 Acceptance Gate (User Verified on Hardware):**
  - DSP self-test passes within $\pm 0.5\text{ dB}$ for $1\text{ kHz}$ and $4\text{ kHz}$ synthetic tones.
  - Playing a $1\text{ kHz}$ test tone from a phone visibly spikes Band 12 (`1k`) relative to adjacent bands.
  - Bench test: continuous broadband noise (e.g., hairdryer / white noise) elevates both `oct_leq` and `oct_l90` in $1 - 12.5\text{ kHz}$, whereas intermittent clapping elevates `bb.peak` and `oct_leq` while keeping `oct_l90` flat.
  - Zero dropped audio frames over 15 minutes continuous operation.

### Phase 3: Full System Integration (RTC + RLCD + SD_MMC + Wi-Fi HTTP)
- **Files to add/update:** `secrets.example.h`, `rtc_time.h/.cpp`, `display_ui.h/.cpp`, `storage_log.h/.cpp`, `network_sync.h/.cpp`, `NoiseEventLogger.ino`.
- **Functional Requirements:**
  1. **RTC & NTP (`Core 0`):** Read `PCF85063` at boot so logging starts immediately with valid timestamps even without Wi-Fi. When Wi-Fi connects, sync NTP (`pool.ntp.org`, `UTC+7` / `ICT-7`) and write back to `PCF85063` once per boot and every 24 hours.
  2. **Queue Decoupling:** Core 1 pushes each completed 1-minute `MinuteLogRecord` struct into a FreeRTOS queue (e.g., depth 15) consumed by Core 0. Core 1 NEVER blocks on Wi-Fi, HTTP, SD, or LCD.
  3. **MicroSD Storage (`SD_MMC` 1-bit):** Append each 1-minute record to `/logs/YYYY-MM-DD.csv` and flush/close immediately to prevent FAT corruption on sudden power loss. If no SD card is inserted, degrade gracefully (`sd_ok: false`) without crashing.
  4. **Wi-Fi & HTTP POST:** Connect non-blockingly using credentials from `secrets.h`. POST the 1-minute JSON payload to `INGEST_URL` with a short timeout ($3000\text{ ms}$). If Wi-Fi/server is unreachable, log locally to SD and retry Wi-Fi periodically with exponential backoff.
  5. **RLCD Status Display (`ST7305` $400 \times 300$):**
     - Reuse Waveshare's verified `ST7305` driver from `./reference/`.
     - Configurable refresh rate (`RLCD_REFRESH_INTERVAL_MS`, default `1 s` live on USB power; can be increased to `15 s` / `60 s` in battery mode).
     - Display clean high-contrast text:
       - Top bar: `YYYY-MM-DD HH:MM:SS` | Wi-Fi RSSI | SD status | `VBAT` (mV)
       - Center: Large live 1s `bb_leq` and 1-minute `bb_l90` (`dBFS`)
       - Lower section: Clean 24-bar 1/3-octave spectrum bar graph (`63` to `12.5k`) showing solid 1-minute $L_{90}$ floor + live 1s level overlay box, plus last HTTP POST status (`OK` / `ERR` / `OFF`).
  6. **Battery ADC Reading:** Read battery voltage divider pin (verified in `board_pins.h`) using `analogReadMilliVolts()` multiplied by the schematic divider ratio, averaged over 16 samples.
- **Phase 3 Acceptance Gate (User Verified on Hardware):**
  - Unplugging Wi-Fi router does not interrupt 1-minute SD CSV logging or audio capture; reconnecting resumes HTTP POST automatically.
  - Rebooting without Wi-Fi preserves accurate timestamp from `PCF85063` RTC.
  - Display renders cleanly without artifacts or crashing PSRAM/heap over a 12-hour soak test.

### Phase 4: 48 kHz / 26-Band Upgrade, IEC 61672 L1 Metrics & HF Jet Nuisance Detection
- **Files added/updated:** `config.h`, `calibration.h/.cpp`, `audio_capture.cpp`, `dsp_octave.h/.cpp`, `display_ui.h/.cpp`, `storage_log.cpp`, `network_sync.cpp`, `NoiseEventLogger.ino`, `tools/analyze_noise_log.py`.
- **Acoustic & DSP Changes:**
  1. **48 kHz TDM Capture & 26-Band 1/3-Octave Spectrum:**
     - `AUDIO_SAMPLE_RATE_HZ = 48000` (`Nyquist = 24000 Hz > 22627.4 Hz` upper edge of `20 kHz` band), `AUDIO_FFT_SIZE = 4096` ($\Delta f = 11.71875\text{ Hz}$), `AUDIO_HOP_SAMPLES = 3000` (`16 hops/s`, exact `1.000 s`). `I2S_MCLK_MULTIPLE_256` produces exact `12.288 MHz` MCLK from `PLL_F160M` (`0 ppm` clock divider drift).
     - Adds Band 24 (`16k`, $14254.4 - 17959.4\text{ Hz}$, bins `1217..1532`) and Band 25 (`20k`, $17959.4 - 22627.4\text{ Hz}$, bins `1533..1930`); Band 0 (`63 Hz`) lower edge clamped to $54.0\text{ Hz}$ (bin `5` = $58.59\text{ Hz}$).
  2. **IEC 61672-1 Time-Domain A-Weighting & F/S Detectors:**
     - 4-biquad DF2T IIR filter (`float32` hardware FPU state) in `dsp_octave.cpp` with $\le 0.0054\text{ dB}$ magnitude error across $20\text{ Hz} - 20\text{ kHz}$.
     - Fast ($\tau = 0.125\text{ s}$) and Slow ($\tau = 1.0\text{ s}$) exponential integrators computing `laeq`, `la90`, `laf_max`, `las_max`, plus `overload` (`clips > 0`) and `underrange` (`raw bb_leq <= ANECHOIC_BB_LEQ_DBFS + 1.5 dB`) indicators.
  3. **NVS Calibration CLI (`calibration.h/.cpp`):**
     - Persists `active`, `ofs_db`, `t_ofs` (Phase 5), and `float[26]` per-band trim in NVS namespace `"cal"`.
     - Serial commands (`CAL HELP`, `CAL STATUS`, `CAL <94.0>`, `CAL OFFSET <dB>`, `CAL BAND <idx|label> <dB>`, `CAL TEMP <offset_c>`, `CAL RESET`) update calibration live without reflashing; DSP reads `(calibrated, offset_db)` atomically via spinlock and keeps internal 60s buffers in raw `dBFS` so self-noise comparisons never mix units.
  4. **2–5 kHz Dual-Mode Gas Burner Nuisance Detector (`evaluateHfNuisance()`, upgraded to v3.2 SSoT):**
     - Uses gain-normalized levels (`l90_ref[b] = raw_l90[b] - AnechoicGainShiftDb()`), insect-immune `4 kHz` prominence `prom_4k = l90_4k - 0.5 * (l90_2k5 + l90_10k)` (excluding `12.5k`, `16k`, and `20k` so nighttime insect spillover never degrades `4 kHz` detection), and a `10 kHz` water/cleaning background guard (`l90_10k <= -80.0 dBFS`).
     - Applies 5 physical Hard Negative vetoes before persistence: **Heavy Rain** (`rh_pct >= 96%` via lock-free `DspOctave_SetAmbientRh()` OR `l90_1k > -77` & `l90_12k5 > -74`), **Water Spray** (`10k > -72`, `12.5k > -70`, `16k > -62`), **Cicada/Bird 3.15k** (`3.15k > 4k + 1.5` & `3.15k > -70`), **Heavy AC Condenser** (`63 Hz > -65` & `250 Hz > -74`), and **Diesel Truck** (`63 Hz > -62`, `250 Hz < -76`, `crest_4k > 6.5`).
     - Evaluates **Mode A (`simmer_mid`: `l90_4k >= -81.8`, `d4_25 >= 2.5`, `prom_4k >= 2.0`, `d2_25 >= 1.0`, no `crest_4k` cap, persist ≥ `3m`)** OR **Mode B (`high_fire`: Narrow Peak `4k >= -76.5`, `d4_25 >= 5.0`, `prom_4k >= 5.0`, `4k - 5k >= 1.8`, `4k - 3.15k >= 1.5`, `crest_4k <= 5.5`, `crest_5k <= 5.0` [persist ≥ `3m`] OR Causal-5m Trailing-Median Broadband Daytime `s4k >= -81.6`, `s2k >= -83.3`, `s4k - s10k >= 3.0`, `s2k - s10k >= 1.5`, `s4k - s1k6 >= 1.2`, `s4k - s2k >= 0.8`, `cr4 <= 6.0`, `l90_63 <= -64.0` [persist ≥ `6m`] OR Sustained Roar `s4k >= -77.5`, `s2k >= -83.1`, `s4k - s10k >= 5.5`, `s4k - s6k3 >= 1.8`, `cr4 <= 5.5`, `l90_63 <= -64.0` [persist ≥ `7m`])** via independent gap-bridging persistence tracks (`<= 2 min`, reset on any Hard Negative veto).
     - Reports dominant band in `{2k, 3.15k, 4k, 5k}`, `prom_4k` in `hf_prom_db`, and detection mode (`"simmer_mid"` / `"high_fire"` / `"none"`) in JSON `"hf.mode"` and RLCD (`! BURNER ALERT !` / `! BURNER PEAK !`).
     - **Causal Real-Time Parity Note:** Firmware asserts `hf_alert` strictly on genuine `hit` minutes while keeping `s_persist_*.active` alive across `<= 2 min` grace dips (eliminating 2-minute trailing false positives after burner shutdown: `0` `CppOnly` minutes across `2026-12-10..19`, `~99.27%` overall causal parity vs full-day offline clustering, differing only by the inherent `N-1` minute causal onset latency before confirming `3m`/`6m`/`7m` runs).
  5. **Updated Phase 4 Schemas (superseded by Phase 5 `75`-column `_p5.csv` below):**
     - **Phase 4 MicroSD CSV (`72` columns, legacy):** `ts,uptime_s,unit,gain_db,marker,bb_leq,bb_l90,bb_peak,laeq,la90,laf_max,las_max,clips,overload,underrange,hf_alert,hf_band_hz,hf_prom_db,leq_63..leq_20k,l90_63..l90_20k,vbat_mv,rssi` (superseded in Phase 5 `v0.5.0` by `75` columns `_p5.csv` adding `cal_db`, `temp_c`, and `rh_pct`).
     - **HTTP JSON (`HTTP_JSON_SLOT_SIZE = 1536`):** Includes `"cal_db"`, `"fs_hz":48000`, `"gain_db"`, `"marker"`, `"bb":{..., "laeq", "la90", "laf_max", "las_max", "ovl", "ur"}`, `"hf":{"alert", "mode", "band", "prom_db", "emerg_db", "min_today"}`, and 26-element `oct_leq`/`oct_l90`.
  6. **Manual Ground-Truth `KEY` Tagging, NTP-Only Wi-Fi Auto-Sleep & Low-Battery SD Protection:**
     - `PIN_BTN_KEY` (`GPIO 18`, debounced `50 ms`) toggles live ground-truth `marker` (`0`/`1`), displayed as `*MARK*` alongside `gain_db` (`33.0 dB`, `ES7210` `REG 0x43..0x46 = 0x1B`) on the `ST7305` RLCD.
     - NTP-only Wi-Fi auto power-off (`WIFI_SM_NTP_SLEEP`, RLCD `W:SLP`): when `WIFI_SSID` is configured and `INGEST_URL` is empty, `network_sync.cpp` shuts down the Wi-Fi radio (`WiFi.mode(WIFI_OFF)`) immediately after `PCF85063` is updated from SNTP (`NTP_WIFI_SYNC_TIMEOUT_MS = 30000 ms` fallback to `WIFI_OFF` backoff), waking every `24 h` (`NTP_RTC_SYNC_INTERVAL_MS`) to re-sync RTC time. Backoff states also power down the radio between retries.
     - Low-battery guard: if `2500 mV <= vbat_mv <= 3350 mV` for `3` consecutive minutes, safely unmounts `SD_MMC`, powers down Wi-Fi & `ES7210`, displays `"LOW BATTERY - SLEEP"` (held via `gpio_deep_sleep_hold_en()`), and enters `esp_deep_sleep_start()` (wakeable via `KEY` or reset).
  7. **Offline Evidence Analyzer (`tools/analyze_noise_log.py`):**
     - Supports 24-band Phase 3, 26-band Phase 4, and 75-column Phase 5 CSVs (including `cal_db`, `gain_db` self-noise scaling, `marker`, and `temp_c`/`rh_pct`); outputs `<date>_evidence_spectrogram.png`, `<date>_evidence_report.md`, and `<date>_hf_episodes.csv`.

### Phase 5: Environmental Sensor (`SHTC3`), `75`-Column CSV (`cal_db`) & Dew-Point Analysis (`v0.5.0–v0.5.2`)
- **Files added/updated:** `env_sensor.h/.cpp`, `speaker_tone.h/.cpp`, `config.h`, `calibration.h/.cpp`, `dsp_octave.h/.cpp`, `display_ui.h/.cpp`, `storage_log.h/.cpp`, `NoiseEventLogger.ino`, `tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`, `tools/ground_truth.json`.
- **Capabilities:**
  1. **Non-Blocking `SHTC3` (`0x70`) Driver (`env_sensor.cpp`):** Reuses shared `TwoWire` + `s_i2cMutex` (no duplicate ESP-IDF I2C bus), disables clock stretching (`0x7866`), verifies CRC-8 (`0x31`) on ID (`0x0887` verified) and measurements, and issues `SLEEP (0xB098)` immediately after each 10-second poll to minimize power and PCB heating.
  2. **PCB Self-Heating Trim & Magnus Compensation (`CAL TEMP`):** Corrects enclosure/PCB heat via NVS key `"t_ofs"` (`DEFAULT_TEMP_OFFSET_C = -4.0f`, matching Waveshare `SHTC3_PETP_VOL = 4`) and applies Magnus vapor-pressure conservation so compensated `%RH` tracks true room humidity (`~51–53%` vs `40–41%` raw uncompensated).
  3. **`ES8311` Status Chimes (`speaker_tone.cpp`) & `ST7305` Warm-Reset Fix (`display_ui.cpp`):** Plays transient ascending/descending chimes on boot and low-battery sleep while `ES7210` is idle (then cleanly suspends `ES8311` and sets `PA_CTRL = LOW`), and uses Waveshare's `10 MHz` SPI clock + `SWRESET (0x01)` for reliable warm-reset display wakeups.
  4. **75-Column Schema (`_p5.csv`) & RLCD Header:** Inserts `cal_db` after `unit` and appends `temp_c,rh_pct` after `rssi`, automatically rotating to `/logs/YYYY-MM-DD_p5.csv` if an earlier Phase 3/4 CSV exists for the date; adds `"temp_c"`/`"rh_pct"` to JSON `"sys"` and compact `B:XX% H:... XX.XC XX%` (with `!` warning above `85% RH`) to the RLCD top bar.
  5. **Dual-Output Evidence Analyzer, Modular Classification Core & Ground-Truth Manifest (`tools/acoustic_classifier.py`, `tools/analyze_noise_log.py`, `tools/ground_truth.json`, Dual-Mode `v3.2` SSoT):** Separates the ML-ready Dual-Mode Classification Core (`AcousticClassifier` / `RuleBasedTwinPeakClassifier`), 5 physical Hard Negative vetoes, `10 kHz <= -80.0 dBFS` cleaning-floor guard, 3-class water taxonomy (`brief_rain`, `hose_carport_wash`, `overflow_basin`), target-band-weighted outdoor `Auto Quiet Baseline` (excluding residual burner, insect, and gap windows), Saturday `DOMESTIC_CLEANING_WINDOW` (`08:30–13:00`) tagging, and broadband Placement QA (`high_local_hf_masking`: non-target `ex_6k3 >= 4.0 dB` AND `min(ex_10k, ex_12k5) > 4.0 dB`, or `ex_6k3 > 8.0 dB` AND `min(ex_10k, ex_12k5) > 2.5 dB`, for `>= 10 min`) from gap-aware Dual-Output rendering (`<date>_executive_summary.png` 7-lane Swimlane + `<date>_evidence_spectrogram.png` with `No Data / Power Off` gap masking for `dt > 5 min` and `SHTC3` Temp/Dew/RH bottom panel), auto-trims indoor charging prefixes by default (`--include-indoor`/`--full-day` opt-out), writes `detect_mode` to `<date>_hf_episodes.csv`, and tracks 18 days of labeled field ground truth in `tools/ground_truth.json` (Schema v3.1).

### Phase 6: Incremental HTTPS Batch CSV Cloud Sync & Self-Hosted Web Dashboard
- **Files added/updated:** `config.h`, `secrets.example.h`, `storage_log.h/.cpp`, `network_sync.h/.cpp`, `display_ui.cpp`, `calibration.cpp`, `NoiseEventLogger.ino`, `web/*`, `tools/sync_logs.py`.
- **Architecture & Protocol:**
  1. **Zero-Impact Core 1 Isolation & SD Concurrency (`storage_log.cpp`):** All `SD_MMC` operations (1-minute appends, file listing, and chunk reads) are guarded by `s_sd_mutex` (`portMAX_DELAY` / bounded waits) on Core 0 so Core 1 `AudioDspTask` never blocks. `StorageLog_ListCsvFiles()` skips hidden/OS dotfiles (`isalnum(base[0])`), and `StorageLog_ReadChunkLineAligned()` trims every chunk cleanly at the last `\n` within `BATCH_SYNC_CHUNK_BYTES` (`32,768 B` PSRAM buffer).
  2. **Battery-Aware Wake Scheduler & Long-Run Hardening (`network_sync.cpp`, `dsp_octave.cpp`, `NoiseEventLogger.ino`):** Runs inside a dedicated low-priority Core 0 `BatchSyncTask` (`10 KB` stack, spawned only when `BATCH_SYNC_URL` is configured) with large non-FFT DSP/audio buffers offloaded to OPI PSRAM (`+53 KB` Internal SRAM headroom -> `69.6 KB` largest block / `139.3 KB` free in `W:SLP`, eliminating mbedTLS `-32512` OOM across repeated wakes), reusing a single persistent HTTP/1.1 Keep-Alive TLS session (`http.setReuse(true)`) with zero-heap `FixedResponseStream` response parsing, a 7-entry in-memory `Synced-File Cache` (skipping unchanged older days on scheduled wakeups; full 7-file re-scan on manual `KEY` hold / `SYNC`), 24h-only SNTP refresh, `WiFi.persistent(false)`, `WiFi.setSleep(false)` re-applied on every wake, `15 s` TLS handshake/connect timeouts, and Internal SRAM largest-block (`int_blk/int_free`) telemetry. Preserves `W:SLP` (`WiFi.mode(WIFI_OFF)`) between syncs and wakes every `30 min` when USB/charging (`vbat_mv >= 4120 mV`) or every `1 h` on battery (`BATCH_SYNC_CHARGE_INTERVAL_MS` / `BATCH_SYNC_OUTDOOR_INTERVAL_MS`), plus after boot NTP sync, on-demand `KEY` 1.5s hold, or Serial `SYNC`. Reconnects and retries transient transport errors up to `3` times per chunk while stopping immediately on permanent `401/403` to protect battery and keep MicroSD logging 100% uninterrupted.
  3. **Idempotent Offset-Verified HTTPS Upload (`web/api/upload.php`):**
     - `GET /api/upload.php?action=status&device=<id>&file=<csv>` returns `{"ok":true,"server_bytes":N}`.
     - `POST /api/upload.php` sends headers `Authorization: Bearer <token>` (and `X-Sync-Token`), `X-Device-Id`, `X-Log-File`, and `X-Byte-Offset` with raw `text/csv` chunk payload.
     - Server validates strict alphanumeric filename regex (rejecting dotfiles), verifies exact `CONTENT_LENGTH` and trailing `\n` (`400 incomplete_body` / `incomplete_csv_line`), acquires exclusive `flock()`, returns `409 {"error":"offset_mismatch","server_bytes":N}` on offset drift for automatic self-healing, and appends atomically.
  4. **Web Viewer (`web/index.html`) & PC Sync (`tools/sync_logs.py`):** Browser dashboard loads authenticated CSVs via `web/api/logs.php`, runs **Classifier v3.7 SSoT (Mode C Mild/Low + AC-Masking-Aware + Day Low-Fire + Context-Gated Fountain/Wind-Aware ±20m + Own-Pump + Rain-Aware + Night Quiet `21:00–05:59` Mode A)** in-browser (`100.00%` bit-exact parity with `tools/acoustic_classifier.py` across 31 daily logs / `40,248` rows, verified by `tests/verify_v37_parity.py`), and renders a 9-lane Event Classification Swimlane (including amber `C (Mild)` and concurrent `Mode A` + `AC/Trk`), 26-band `Delta L90`/`L90` spectrograms (`dBFS`/`dBSPL` aware), separated Own-Pump / Fountain-Wind / AC Masking Placement QA banners, admin-only Audit Log dialog, and `Temp/RH/VBAT` charts; `tools/sync_logs.py` performs incremental pulls into `logs/` (with multi-device subfolder safety), optional `--analyze` report generation, and `--push` backfill.

---

## 8. Agent Operating Protocol (For Antigravity IDE)

When working in this workspace, the AI Agent MUST follow these rules:

1. **Read First, Code Second:** Always inspect `SPEC.md` and `./reference/` before proposing changes. Cite exact file paths in `./reference/` when defining `board_pins.h`.
2. **State the Active Phase:** At the start of each response, explicitly state which Phase is active (e.g., `Active Phase: Phase 1`) and verify no out-of-phase modules are being prematurely added.
3. **Explain Hardware Assumptions:** If any register setting (e.g., `ES7210` gain or I2S slot format) depends on board schematic details, list the exact assumption and register values clearly for review.
4. **Keep Diffs Minimal & Compilable:** Every checkpoint must leave `NoiseEventLogger/` in a clean, compilable state for Arduino IDE.
5. **Respect the Gate:** After finishing a phase's code, provide a short **Hardware Verification Checklist** for the user to run on the physical board, and **wait for user confirmation** before starting the next phase.