#pragma once

#include <Arduino.h>

// ============================================================================
// Noise Event Logger — Phase 5 Firmware Configuration (SPEC.md)
// ============================================================================

static constexpr const char *DEVICE_ID = "rlcd-noise-01";
static constexpr uint32_t SERIAL_BAUD_RATE = 115200;

// --- Audio & DSP Parameters (Phase 4: 48 kHz / 26-Band 1/3-Octave) ---
// fs = 48000 Hz => Nyquist = 24000 Hz (> 22627.4 Hz upper edge of 20 kHz
// 1/3-octave band) and MCLK = 256 * 48000 = 12.288 MHz exact from PLL_F160M.
static constexpr uint32_t AUDIO_SAMPLE_RATE_HZ = 48000;
static constexpr uint8_t AUDIO_BITS_PER_SAMPLE = 16;
static constexpr uint16_t AUDIO_FFT_SIZE = 4096; // df = 11.71875 Hz @ 48 kHz
static constexpr uint16_t AUDIO_HOP_SAMPLES =
    3000; // 16 hops/s => exact 1.000 s / 48000 samples (62.5 ms hop)

// I2S TDM DMA buffer geometry: 12 x 384 4-slot frames = 96.0 ms DMA ring @ 48
// kHz
static constexpr uint32_t AUDIO_DMA_DESC_NUM = 12;
static constexpr uint32_t AUDIO_DMA_FRAME_NUM = 384;
static constexpr uint8_t AUDIO_TDM_SLOTS =
    4; // Slot0=MIC1, Slot1=MIC3, Slot2=MIC2, Slot3=MIC4

// ES7210 fixed manual gain (+33 dB => code 11 / GAIN_33DB; REG 0x43..0x46 =
// 0x1B). +9 dB above initial 24 dB baseline to pull 4-20 kHz L90 out of ADC
// self-noise while preserving headroom for > -9 dBFS outdoor peaks.
// AGC/AEC/automute = OFF.
static constexpr float ES7210_MIC_GAIN_DB = 33.0f;
static constexpr float MIC_GAIN_DB = ES7210_MIC_GAIN_DB;
static constexpr float ANECHOIC_REF_MIC_GAIN_DB = 33.0f;
static constexpr uint8_t AUDIO_PRIMARY_MIC_CHANNEL = 0; // Left I2S slot = MIC1

// Clipping / Overload threshold: >= 99.5% of 16-bit signed full-scale (32768)
static constexpr int32_t AUDIO_CLIP_THRESHOLD_PCM = 32600;

// Default acoustic calibration offset (overridden at runtime by NVS
// calibration)
static constexpr float DEFAULT_CALIBRATION_OFFSET_DB = 0.0f; // 0.0 = raw dBFS
static constexpr float DBFS_POWER_EPSILON = 1e-12f;  // -120.0 dBFS floor
static constexpr float UNDER_RANGE_MARGIN_DB = 1.5f; // Within 1.5 dB of floor

// --- Phase 4: 26-Band IEC 61260 1/3-Octave Spectrum (63 Hz .. 20 kHz) ---
// 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800,
// 1k, 1.25k, 1.6k, 2k, 2.5k, 3.15k, 4k, 5k, 6.3k, 8k, 10k, 12.5k, 16k, 20k Hz
static constexpr uint8_t OCTAVE_BAND_COUNT = 26;
static constexpr uint8_t SECONDS_PER_MINUTE = 60;

// --- 2 kHz - 5 kHz Dual-Mode Gas Burner Detector (v3.2 SSoT) ---
// Single Source of Truth shared with tools/acoustic_classifier.py & web/index.html.
// Uses insect-immune 4 kHz prominence: prom_4k = l90_4k - 0.5 * (l90_2k5 + l90_10k),
// 10 kHz cleaning/water floor guard (<= -80.0 dBFS), Mode A (Simmer/Mid 2k+4k),
// Mode B (High-Fire Narrow Peak OR Causal-5m Broadband Daytime / Sustained Roar),
// and 5 physical Hard Negative vetoes.
static constexpr float BURNER_MAX_10K_DBFS         = -80.0f; // Reject elevated 10 kHz water/cleaning floor

// Mode A: Simmer / Mid-fire (2 kHz + 4 kHz steady L90; no crest_4k cap)
static constexpr float MODE_A_MIN_4K_DBFS          = -81.8f; // l90_4k >= -81.8 dBFS (@ +33 dB)
static constexpr float MODE_A_MIN_D4_25_DB         =   2.5f; // l90_4k - l90_2k5 >= 2.5 dB
static constexpr float MODE_A_MIN_PROM_4K_DB       =   2.0f; // prom_4k >= 2.0 dB
static constexpr float MODE_A_MIN_D2_25_DB         =   1.0f; // l90_2k - l90_2k5 >= 1.0 dB

// Mode B1: High-fire Narrow Peak (prominent 4 kHz peak above 3.15k & 5k)
static constexpr float MODE_B_MIN_4K_DBFS          = -76.5f; // l90_4k >= -76.5 dBFS (@ +33 dB)
static constexpr float MODE_B_MIN_D4_25_DB         =   5.0f; // l90_4k - l90_2k5 >= 5.0 dB
static constexpr float MODE_B_MIN_PROM_4K_DB       =   5.0f; // prom_4k >= 5.0 dB
static constexpr float MODE_B_MIN_ROLL_4K_5K_DB    =   1.8f; // l90_4k - l90_5k >= 1.8 dB
static constexpr float MODE_B_MIN_DIFF_4K_3K15_DB  =   1.5f; // l90_4k - l90_3k15 >= 1.5 dB
static constexpr float MODE_B_MAX_CREST_4K_DB      =   5.5f; // leq_4k - l90_4k <= 5.5 dB
static constexpr float MODE_B_MAX_CREST_5K_DB      =   5.0f; // leq_5k - l90_5k <= 5.0 dB

// Mode B2 (Broadband Daytime 2k+4k) & B3 (Sustained Roar) — causal 5-min trailing median
static constexpr uint8_t MODE_B_MEDIAN_WIN         =   5U;
static constexpr uint8_t MODE_B_MEDIAN_MIN_PERIODS =   3U;
static constexpr float MODE_B_MAX_63_DBFS          = -64.0f; // Reject diesel/motor idle @ 63 Hz
static constexpr float MODE_B_BROAD_MIN_4K_DBFS    = -81.6f; // s4k >= -81.6 dBFS
static constexpr float MODE_B_BROAD_MIN_2K_DBFS    = -83.3f; // s2k >= -83.3 dBFS
static constexpr float MODE_B_BROAD_MIN_4K_10K_DB  =   3.0f; // s4k - s10k >= 3.0 dB
static constexpr float MODE_B_BROAD_MIN_2K_10K_DB  =   1.5f; // s2k - s10k >= 1.5 dB
static constexpr float MODE_B_BROAD_MIN_4K_1K6_DB  =   1.2f; // s4k - s1k6 >= 1.2 dB
static constexpr float MODE_B_BROAD_MIN_4K_2K_DB   =   0.8f; // s4k - s2k >= 0.8 dB
static constexpr float MODE_B_BROAD_MAX_CREST_4K   =   6.0f; // median crest_4k <= 6.0 dB
static constexpr float MODE_B_ROAR_MIN_4K_DBFS     = -77.5f; // s4k >= -77.5 dBFS
static constexpr float MODE_B_ROAR_MIN_2K_DBFS     = -83.1f; // s2k >= -83.1 dBFS
static constexpr float MODE_B_ROAR_MIN_4K_10K_DB   =   5.5f; // s4k - s10k >= 5.5 dB
static constexpr float MODE_B_ROAR_MIN_4K_6K3_DB   =   1.8f; // s4k - s6k3 >= 1.8 dB
static constexpr float MODE_B_ROAR_MAX_CREST_4K    =   5.5f; // median crest_4k <= 5.5 dB

// Physical Hard Negative Vetoes (normalized to +33.0 dB reference via AnechoicGainShiftDb())
static constexpr float HN_RAIN_MIN_RH_PCT          =  96.0f; // Heavy rain: rh_pct >= 96%
static constexpr float HN_RAIN_MIN_1K_DBFS         = -77.0f; // Heavy rain broadband: 1k > -77
static constexpr float HN_RAIN_MIN_12K5_DBFS       = -74.0f; //   AND 12.5k > -74 dBFS
static constexpr float HN_SPRAY_MIN_10K_DBFS       = -72.0f; // High-pressure water spray: 10k > -72
static constexpr float HN_SPRAY_MIN_12K5_DBFS      = -70.0f; //   AND 12.5k > -70
static constexpr float HN_SPRAY_MIN_16K_DBFS       = -62.0f; //   AND 16k > -62 dBFS
static constexpr float HN_CICADA_DIFF_DB           =   1.5f; // Cicada/bird: 3.15k > 4k + 1.5 dB
static constexpr float HN_CICADA_MIN_3K15_DBFS     = -70.0f; //   AND 3.15k > -70 dBFS
static constexpr float HN_HEAVY_AC_63_DBFS         = -65.0f; // Heavy AC condenser: 63 Hz > -65
static constexpr float HN_HEAVY_AC_250_DBFS        = -74.0f; //   AND 250 Hz > -74 dBFS
static constexpr float HN_DIESEL_63_DBFS           = -62.0f; // Diesel truck: 63 Hz > -62
static constexpr float HN_DIESEL_250_MAX_DBFS      = -76.0f; //   AND 250 Hz < -76
static constexpr float HN_DIESEL_MIN_CREST_4K_DB   =   6.5f; //   AND crest_4k > 6.5 dB

// Multi-minute L90 persistence & Local HF Masking QA thresholds
static constexpr uint8_t BURNER_MIN_CONSEC_MINS       = 3U;  // Mode A / B1 confirm after >= 3 hits
static constexpr uint8_t BURNER_BROAD_MIN_CONSEC_MINS = 6U;  // Mode B2 Broadband confirm after >= 6 hits
static constexpr uint8_t BURNER_ROAR_MIN_CONSEC_MINS  = 7U;  // Mode B3 Roar confirm after >= 7 hits
static constexpr uint8_t BURNER_GRACE_DIP_MINS        = 2U;  // Bridge <= 2-min gap (never bridges hard_reject)
static constexpr float MASKING_HF_REF_EX_DB        = 4.5f;   // Placement QA: hf_ref_ex > 4.5 dB
static constexpr float MASKING_6K3_EX_DB           = 8.0f;   // Placement QA: ex_6k3 > 8.0 dB

// Compile-time Phase 2/4 diagnostics
#define RUN_DSP_SELF_TEST 1
#define VERBOSE_1S_SERIAL 1

// --- FreeRTOS Task Isolation (Core 1 = Real-Time Audio/DSP, Core 0 = I/O &
// Logs) ---
static constexpr BaseType_t AUDIO_DSP_TASK_CORE = 1;
static constexpr UBaseType_t AUDIO_DSP_TASK_PRIO = 5;
static constexpr uint32_t AUDIO_DSP_TASK_STACK = 12288;

static constexpr BaseType_t SERIAL_LOG_TASK_CORE = 0;
static constexpr UBaseType_t SERIAL_LOG_TASK_PRIO = 2;
static constexpr uint32_t SERIAL_LOG_TASK_STACK = 6144;

// --- Phase 3/4: RTC + NTP, SD_MMC, Wi-Fi/HTTP, RLCD, Battery ADC ---
// POSIX TZ for UTC+7 (Indochina Time: ICT is UTC+7, POSIX sign is inverted:
// ICT-7)
static constexpr const char *NTP_POSIX_TZ = "ICT-7";
static constexpr const char *NTP_SERVER_1 = "pool.ntp.org";
static constexpr const char *NTP_SERVER_2 = "time.google.com";
static constexpr const char *NTP_SERVER_3 = "time.nist.gov";
static constexpr uint32_t NTP_RTC_SYNC_INTERVAL_MS = 24UL * 3600UL * 1000UL;
static constexpr uint32_t NTP_WIFI_SYNC_TIMEOUT_MS = 30000UL;

static constexpr UBaseType_t SEC_QUEUE_DEPTH = 10;
static constexpr UBaseType_t MIN_QUEUE_DEPTH = 15;
static constexpr size_t HTTP_QUEUE_DEPTH = 16;
static constexpr size_t HTTP_JSON_SLOT_SIZE = 1536;
static constexpr uint16_t HTTP_TIMEOUT_MS = 3000;
static constexpr uint32_t HTTP_RETRY_INTERVAL_MS = 10000UL;

static constexpr uint32_t WIFI_CONNECT_TIMEOUT_MS = 15000UL;
static constexpr uint32_t WIFI_BACKOFF_MIN_MS = 5000UL;
static constexpr uint32_t WIFI_BACKOFF_MAX_MS = 300000UL;

static constexpr uint32_t RLCD_REFRESH_INTERVAL_MS = 1000UL;
static constexpr uint32_t SD_REMOUNT_RETRY_MS = 60000UL;
static constexpr uint8_t BAT_ADC_SAMPLES = 16;

// --- Phase 6: Incremental HTTPS Batch CSV Sync (Battery-Friendly W:SLP) ---
static constexpr uint32_t BATCH_SYNC_OUTDOOR_INTERVAL_MS = 1UL * 3600UL * 1000UL; // 1h on outdoor battery
static constexpr uint32_t BATCH_SYNC_CHARGE_INTERVAL_MS  = 30UL * 60UL * 1000UL;  // 30m while charging/USB
static constexpr uint32_t BATCH_SYNC_CHARGE_VBAT_MV      = 4120U;                 // Charging voltage threshold
static constexpr uint32_t BATCH_SYNC_MIN_VBAT_MV         = 3500U;                 // Skip periodic Wi-Fi sync if low bat
static constexpr size_t   BATCH_SYNC_CHUNK_BYTES         = 32768U;                // 32 KB line-aligned PSRAM chunk
static constexpr uint8_t  BATCH_SYNC_MAX_FILES_PER_RUN   = 7U;                    // Sync up to 7 newest daily CSVs
static constexpr uint16_t BATCH_SYNC_HTTP_TIMEOUT_MS     = 15000U;                // TLS connect/read timeout
static constexpr uint32_t KEY_SYNC_LONG_PRESS_MS         = 1500UL;                // Hold KEY >= 1.5s to trigger SYNC NOW

// --- Phase 5: SHTC3 Ambient Temperature & Humidity Sensor (0x70) ---
static constexpr uint32_t ENV_POLL_INTERVAL_MS = 10000UL; // Non-blocking 10s poll (6x/min)
static constexpr float DEFAULT_TEMP_OFFSET_C = -4.0f;     // Matches Waveshare SHTC3_PETP_VOL = 4 (-4.0C steady-state trim)
static constexpr float ENV_HIGH_RH_WARN_PCT = 85.0f;      // Dew / high-humidity warning threshold

// --- Phase 5: ES8311 Speaker Status Chimes (Startup & Deep-Sleep Shutdown) ---
static constexpr bool    ENABLE_SPEAKER_CHIMES  = true;
static constexpr uint8_t SPEAKER_CHIME_VOL_REG  = 0xB0; // ES8311 REG32 (-7.5 dB, clean chime level)

// --- Physical KEY Button & Low-Battery SD Protection ---
static constexpr uint32_t KEY_DEBOUNCE_MS = 50UL;
static constexpr uint32_t LOW_BAT_MIN_PRESENT_MV =
    2500U; // Ignore <2.5V when USB-powered with battery switch OFF
static constexpr uint32_t LOW_BAT_CUTOFF_MV = 3350U;
static constexpr uint8_t LOW_BAT_CONSECUTIVE_MIN = 3U;

static constexpr BaseType_t SYSTEM_IO_TASK_CORE = 0;
static constexpr UBaseType_t SYSTEM_IO_TASK_PRIO = 2;
static constexpr uint32_t SYSTEM_IO_TASK_STACK = 12288;

// --- Verified Hardware Self-Noise Floor (Anechoic Chamber @ 48 kHz / +33.0 dB)
// --- Directly measured in the anechoic chamber on rlcd-noise-01 (3 consecutive
// 1-minute cycles at 48 kHz, FFT=4096, hop=3000, ES7210_MIC_GAIN_DB = 33.0 dB;
// 1s bb_leq std=0.138 dB, LAeq=-74.2 dBFS, LA90=-74.2 dBFS, clips=0).
// AnechoicGainShiftDb() shifts linearly if ES7210_MIC_GAIN_DB is changed later.
static constexpr float ANECHOIC_BB_LEQ_DBFS = -70.3f;
static constexpr float ANECHOIC_BB_L90_DBFS = -70.4f;
static constexpr float ANECHOIC_OCT_L90_DBFS[OCTAVE_BAND_COUNT] = {
    -87.0f, -83.6f, -84.1f, -85.0f, -82.6f, -84.1f, -85.2f, -84.0f, -84.8f,
    -85.6f, -85.2f, -85.8f, -86.4f, -86.6f, -86.8f, -87.1f, -87.3f, -87.3f,
    -87.4f, -87.3f, -87.0f, -86.8f, -86.3f, -85.5f, -82.9f, -84.3f};

// Scale the +33.0 dB anechoic self-noise reference linearly if gain changes
inline constexpr float AnechoicGainShiftDb() {
  return ES7210_MIC_GAIN_DB - ANECHOIC_REF_MIC_GAIN_DB;
}
inline constexpr float AnechoicBbLeqDbfs() {
  return ANECHOIC_BB_LEQ_DBFS + AnechoicGainShiftDb();
}
inline constexpr float AnechoicOctL90Dbfs(uint8_t b) {
  return ANECHOIC_OCT_L90_DBFS[b] + AnechoicGainShiftDb();
}
