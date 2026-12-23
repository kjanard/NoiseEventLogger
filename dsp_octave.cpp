#include "dsp_octave.h"
#include "calibration.h"

#include <atomic>
#include <esp_dsp.h>
#include <esp_heap_caps.h>
#include <esp_timer.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>
#include <time.h>

const char * const OCTAVE_BAND_LABELS[OCTAVE_BAND_COUNT] = {
  "63", "80", "100", "125", "160", "200", "250", "315",
  "400", "500", "630", "800", "1k", "1.25k", "1.6k", "2k",
  "2.5k", "3.15k", "4k", "5k", "6.3k", "8k", "10k", "12.5k",
  "16k", "20k"
};

namespace {

constexpr float   PCM_FULL_SCALE      = 32768.0f;
constexpr float   INV_PCM_FULL_SCALE  = 1.0f / PCM_FULL_SCALE;
constexpr float   THEORETICAL_SINE_DB = -3.0103f;
constexpr float   SELF_TEST_TOL_DB    = 0.5f;
constexpr uint8_t BAND_IDX_63         = 0;
constexpr uint8_t BAND_IDX_250        = 6;
constexpr uint8_t BAND_IDX_1K         = 12;
constexpr uint8_t BAND_IDX_1K6        = 14;
constexpr uint8_t BAND_IDX_2K         = 15;
constexpr uint8_t BAND_IDX_2K5        = 16;
constexpr uint8_t BAND_IDX_3K15       = 17;
constexpr uint8_t BAND_IDX_4K         = 18;
constexpr uint8_t BAND_IDX_5K         = 19;
constexpr uint8_t BAND_IDX_6K3        = 20;
constexpr uint8_t BAND_IDX_10K        = 22;
constexpr uint8_t BAND_IDX_12K5       = 23;
constexpr uint8_t BAND_IDX_16K        = 24;

std::atomic<float> s_ambient_rh_pct{NAN};

// IEC 61672-1 A-weighting response at 1k, 4k, 16k Hz (dB relative to 1 kHz)
constexpr float   IEC_AW_1K_DB        = 0.000f;
constexpr float   IEC_AW_4K_DB        = +0.963f;
constexpr float   IEC_AW_16K_DB       = -6.706f;

// Exact 4-biquad (8th-order) DF2T IEC 61672-1 A-weighting filter at fs = 48000 Hz
// Verified in float32 (ESP32-S3 hardware FPU): max |error| <= 0.0054 dB (20 Hz .. 20 kHz)
struct BiquadCoeff {
  float b0, b1, b2, a1, a2;
};

constexpr size_t AW_NUM_SECTIONS = 4;
constexpr BiquadCoeff AW_SOS_48K[AW_NUM_SECTIONS] = {
  // Sec 0: max|p| = 0.997307
  { +1.0000000f, -2.0000000f, +1.0000000f, -1.9946145f, +0.9946217f },
  // Sec 1: max|p| = 0.986007
  { +1.0000000f, -2.0000000f, +1.0000000f, -1.8938019f, +0.8950921f },
  // Sec 2: max|p| = 0.912993
  { +0.7687251f, +0.4244548f, -0.0108968f, -1.1176897f, +0.1868866f },
  // Sec 3: max|p| = 0.490387
  { +0.7687251f, -0.5228836f, -0.1632751f, +0.2856912f, -0.1003804f }
};

// Exponential time-weighting constants @ fs = 48000 Hz (float32 FPU):
// alpha = exp(-1 / (fs * tau)), y[n] = alpha * y[n-1] + (1 - alpha) * x_a[n]^2
constexpr float   FAST_TAU_S          = 0.125f;
constexpr float   SLOW_TAU_S          = 1.000f;
const float       kAlphaFast          = expf(-1.0f / (static_cast<float>(AUDIO_SAMPLE_RATE_HZ) * FAST_TAU_S));
const float       kAlphaSlow          = expf(-1.0f / (static_cast<float>(AUDIO_SAMPLE_RATE_HZ) * SLOW_TAU_S));
const float       kOneMinusFast       = 1.0f - kAlphaFast;
const float       kOneMinusSlow       = 1.0f - kAlphaSlow;

// Keep FFT working buffer in 16-byte aligned Internal SRAM for ESP32-S3 PIE SIMD speed;
// allocate large sequential / 1s-history buffers in OPI PSRAM (with Internal SRAM fallback)
// so Internal SRAM retains >100 KB free headroom for repeated mbedTLS HTTPS sync cycles.
alignas(16) float s_fft_buf[2 * AUDIO_FFT_SIZE];
float   *s_hann_win        = nullptr;
float   *s_ring_x          = nullptr;
int8_t  *s_bin_to_band     = nullptr;
bool     s_inited          = false;
float    s_spec_norm_scale = 0.0f;

// Time-domain A-weighting & exponential detector state (Core 1 only, single-precision FPU)
float    s_aw_z1[AW_NUM_SECTIONS] = {};
float    s_aw_z2[AW_NUM_SECTIONS] = {};
float    s_fast_pow        = 0.0f;
float    s_slow_pow        = 0.0f;

// Sliding window & 1s/1m aggregation state (raw uncalibrated dBFS internally)
size_t   s_ring_fill       = 0;
uint32_t s_sec_samples     = 0;
uint32_t s_sec_fft_frames  = 0;
double   s_sec_bb_power    = 0.0;
double   s_sec_a_pow_sum   = 0.0;
float    s_sec_laf_max_pow = 0.0f;
double   s_sec_band_pow[OCTAVE_BAND_COUNT];
int32_t  s_sec_peak_pcm    = 0;
uint32_t s_sec_clips       = 0;
uint32_t s_sec_dsp_sum_us  = 0;
uint32_t s_sec_dsp_max_us  = 0;

uint8_t  s_min_sec_idx     = 0;
float    s_bb_1s_raw[SECONDS_PER_MINUTE];
float    s_la_1s_raw[SECONDS_PER_MINUTE];
float  (*s_oct_1s_raw)[SECONDS_PER_MINUTE] = nullptr;
int32_t  s_min_peak_pcm    = 0;
float    s_min_laf_max_pow = 0.0f;
float    s_min_las_max_pow = 0.0f;
uint32_t s_min_clips       = 0;

struct PersistTrack {
  uint8_t hits;
  uint8_t grace_used;
  bool    active;
};

PersistTrack   s_persist_ab         = {};
PersistTrack   s_persist_broad      = {};
PersistTrack   s_persist_roar       = {};
HfDetectMode_t s_burner_last_mode   = HF_MODE_NONE;

// Causal 5-minute trailing median ring buffer for Mode B2 (Broadband) & B3 (Roar)
float          s_med5_l1k6[MODE_B_MEDIAN_WIN] = {};
float          s_med5_l2k[MODE_B_MEDIAN_WIN]  = {};
float          s_med5_l4k[MODE_B_MEDIAN_WIN]  = {};
float          s_med5_l6k3[MODE_B_MEDIAN_WIN] = {};
float          s_med5_l10k[MODE_B_MEDIAN_WIN] = {};
float          s_med5_cr4[MODE_B_MEDIAN_WIN]  = {};
uint8_t        s_med5_count                   = 0;
uint8_t        s_med5_pos                     = 0;

inline float powerToDb(float power, float offset_db) {
  const float clamped = (power > DBFS_POWER_EPSILON) ? power : DBFS_POWER_EPSILON;
  return 10.0f * log10f(clamped) + offset_db;
}

inline float peakPcmToDb(int32_t peak_pcm, float offset_db) {
  const float norm = static_cast<float>(peak_pcm) * INV_PCM_FULL_SCALE;
  return powerToDb(norm * norm, offset_db);
}

inline float processSampleAWeight(float x) {
  float y = x;
  #pragma GCC unroll 4
  for (size_t s = 0; s < AW_NUM_SECTIONS; ++s) {
    const BiquadCoeff &c = AW_SOS_48K[s];
    const float out = (c.b0 * y) + s_aw_z1[s];
    s_aw_z1[s] = (c.b1 * y) - (c.a1 * out) + s_aw_z2[s];
    s_aw_z2[s] = (c.b2 * y) - (c.a2 * out);
    y = out;
  }
  return y;
}

void sortAscending(float *arr, size_t n) {
  for (size_t i = 1; i < n; ++i) {
    const float key = arr[i];
    size_t j = i;
    while (j > 0 && arr[j - 1] > key) {
      arr[j] = arr[j - 1];
      --j;
    }
    arr[j] = key;
  }
}

void computeMinuteStats(const float raw_values[SECONDS_PER_MINUTE],
                        float offset_db,
                        float *out_leq,
                        float *out_l90) {
  double lin_sum = 0.0;
  float sorted[SECONDS_PER_MINUTE];

  for (size_t i = 0; i < SECONDS_PER_MINUTE; ++i) {
    const float db_raw = raw_values[i];
    sorted[i] = db_raw;
    lin_sum += pow(10.0, static_cast<double>(db_raw) / 10.0);
  }

  const double mean_lin = lin_sum / static_cast<double>(SECONDS_PER_MINUTE);
  *out_leq = powerToDb(static_cast<float>(mean_lin), offset_db);

  // L90 = 10th percentile of 1s levels (rank 0.10 * (60 - 1) = 5.9)
  sortAscending(sorted, SECONDS_PER_MINUTE);
  *out_l90 = (sorted[5] + 0.9f * (sorted[6] - sorted[5])) + offset_db;
}

float medianRing5(const float buf[MODE_B_MEDIAN_WIN], uint8_t count) {
  float tmp[MODE_B_MEDIAN_WIN];
  for (uint8_t i = 0; i < count; ++i) {
    tmp[i] = buf[i];
  }
  sortAscending(tmp, count);
  const uint8_t mid = count / 2U;
  return ((count & 1U) != 0U) ? tmp[mid] : (0.5f * (tmp[mid - 1U] + tmp[mid]));
}

void updatePersistTrack(PersistTrack *tr, bool hit, bool hard_reject, uint8_t min_hits) {
  if (hit) {
    if (tr->hits < 255U) {
      tr->hits++;
    }
    tr->grace_used = 0U;
    if (tr->hits >= min_hits) {
      tr->active = true;
    }
  } else if (!hard_reject && tr->hits > 0U && tr->grace_used < BURNER_GRACE_DIP_MINS) {
    tr->grace_used++;
  } else {
    tr->active     = false;
    tr->hits       = 0U;
    tr->grace_used = 0U;
  }
}

void evaluateHfNuisance(const float raw_leq[OCTAVE_BAND_COUNT],
                        const float raw_l90[OCTAVE_BAND_COUNT],
                        bool *out_alert,
                        HfDetectMode_t *out_mode,
                        uint8_t *out_peak_band,
                        float *out_prom_db,
                        float *out_emerg_db) {
  // Compute gain-normalized levels (@ +33.0 dB ref) for physical thresholds, trimmed levels for
  // cross-band spectral shape, and emergence above hardware self-noise floor for display/peak band.
  float l90_eff[OCTAVE_BAND_COUNT];
  float l90_ref[OCTAVE_BAND_COUNT];
  float ex[OCTAVE_BAND_COUNT];
  const float gain_shift = AnechoicGainShiftDb();
  for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
    l90_eff[b] = raw_l90[b] + Calibration_GetBandOffsetDb(b);
    l90_ref[b] = raw_l90[b] - gain_shift;
    ex[b]      = raw_l90[b] - AnechoicOctL90Dbfs(b);
  }

  // Insect-immune 4 kHz prominence (2.5 kHz & 10 kHz reference; excludes 12.5k / 16k / 20k)
  const float d4_25        = l90_eff[BAND_IDX_4K] - l90_eff[BAND_IDX_2K5];
  const float d2_25        = l90_eff[BAND_IDX_2K] - l90_eff[BAND_IDX_2K5];
  const float prom_4k      = l90_eff[BAND_IDX_4K] - 0.5f * (l90_eff[BAND_IDX_2K5] + l90_eff[BAND_IDX_10K]);
  const float roll_45      = l90_eff[BAND_IDX_4K] - l90_eff[BAND_IDX_5K];
  const float diff_4_315   = l90_eff[BAND_IDX_4K] - l90_eff[BAND_IDX_3K15];
  const float crest_4k     = raw_leq[BAND_IDX_4K] - raw_l90[BAND_IDX_4K];
  const float crest_5k     = raw_leq[BAND_IDX_5K] - raw_l90[BAND_IDX_5K];
  const float core_peak_ex = fmaxf(ex[BAND_IDX_4K], ex[BAND_IDX_5K]);
  const float rh_pct       = s_ambient_rh_pct.load(std::memory_order_relaxed);

  // Push current minute into causal 5-min trailing median ring buffer
  s_med5_l1k6[s_med5_pos] = l90_ref[BAND_IDX_1K6];
  s_med5_l2k[s_med5_pos]  = l90_ref[BAND_IDX_2K];
  s_med5_l4k[s_med5_pos]  = l90_ref[BAND_IDX_4K];
  s_med5_l6k3[s_med5_pos] = l90_ref[BAND_IDX_6K3];
  s_med5_l10k[s_med5_pos] = l90_ref[BAND_IDX_10K];
  s_med5_cr4[s_med5_pos]  = crest_4k;
  s_med5_pos = static_cast<uint8_t>((s_med5_pos + 1U) % MODE_B_MEDIAN_WIN);
  if (s_med5_count < MODE_B_MEDIAN_WIN) {
    s_med5_count++;
  }

  // 5 Physical Hard Negative Vetoes + 10 kHz cleaning/water background guard (v3.2 SSoT)
  const bool heavy_rain   = (isfinite(rh_pct) && rh_pct >= HN_RAIN_MIN_RH_PCT) ||
                            (l90_ref[BAND_IDX_1K] > HN_RAIN_MIN_1K_DBFS &&
                             l90_ref[BAND_IDX_12K5] > HN_RAIN_MIN_12K5_DBFS);
  const bool water_spray  = (l90_ref[BAND_IDX_12K5] > HN_SPRAY_MIN_12K5_DBFS) &&
                            (l90_ref[BAND_IDX_16K] > HN_SPRAY_MIN_16K_DBFS) &&
                            (l90_ref[BAND_IDX_10K] > HN_SPRAY_MIN_10K_DBFS);
  const bool cicada_3k15  = (l90_eff[BAND_IDX_3K15] > (l90_eff[BAND_IDX_4K] + HN_CICADA_DIFF_DB)) &&
                            (l90_ref[BAND_IDX_3K15] > HN_CICADA_MIN_3K15_DBFS);
  const bool heavy_ac     = (l90_ref[BAND_IDX_63] > HN_HEAVY_AC_63_DBFS) &&
                            (l90_ref[BAND_IDX_250] > HN_HEAVY_AC_250_DBFS);
  const bool diesel_truck = (l90_ref[BAND_IDX_63] > HN_DIESEL_63_DBFS) &&
                            (l90_ref[BAND_IDX_250] < HN_DIESEL_250_MAX_DBFS) &&
                            (crest_4k > HN_DIESEL_MIN_CREST_4K_DB);
  const bool hard_reject  = heavy_rain || water_spray || cicada_3k15 || heavy_ac || diesel_truck;
  const bool clean_10k    = (l90_ref[BAND_IDX_10K] <= BURNER_MAX_10K_DBFS);

  // Mode A: Simmer / Mid-fire Twin-Peak (2 kHz + 4 kHz steady L90; no crest_4k cap)
  const bool hit_mode_a = !hard_reject && clean_10k &&
                          (l90_ref[BAND_IDX_4K] >= MODE_A_MIN_4K_DBFS) &&
                          (d4_25 >= MODE_A_MIN_D4_25_DB) &&
                          (prom_4k >= MODE_A_MIN_PROM_4K_DB) &&
                          (d2_25 >= MODE_A_MIN_D2_25_DB);

  // Mode B1: High-fire Narrow Peak (1-min fast path)
  const bool hit_mode_b_peak = !hard_reject && clean_10k &&
                               (l90_ref[BAND_IDX_4K] >= MODE_B_MIN_4K_DBFS) &&
                               (d4_25 >= MODE_B_MIN_D4_25_DB) &&
                               (prom_4k >= MODE_B_MIN_PROM_4K_DB) &&
                               (roll_45 >= MODE_B_MIN_ROLL_4K_5K_DB) &&
                               (diff_4_315 >= MODE_B_MIN_DIFF_4K_3K15_DB) &&
                               (crest_4k <= MODE_B_MAX_CREST_4K_DB) &&
                               (crest_5k <= MODE_B_MAX_CREST_5K_DB);

  // Mode B2 (Broadband Daytime) & B3 (Sustained Roar) via causal 5-min trailing median
  bool hit_mode_b_broad = false;
  bool hit_mode_b_roar  = false;
  if (!hard_reject && clean_10k &&
      (l90_ref[BAND_IDX_63] <= MODE_B_MAX_63_DBFS) &&
      (s_med5_count >= MODE_B_MEDIAN_MIN_PERIODS)) {
    const float s16 = medianRing5(s_med5_l1k6, s_med5_count);
    const float s2  = medianRing5(s_med5_l2k,  s_med5_count);
    const float s4  = medianRing5(s_med5_l4k,  s_med5_count);
    const float s63 = medianRing5(s_med5_l6k3, s_med5_count);
    const float s10 = medianRing5(s_med5_l10k, s_med5_count);
    const float scr = medianRing5(s_med5_cr4,  s_med5_count);

    hit_mode_b_broad = (s4 >= MODE_B_BROAD_MIN_4K_DBFS) &&
                       (s2 >= MODE_B_BROAD_MIN_2K_DBFS) &&
                       ((s4 - s10) >= MODE_B_BROAD_MIN_4K_10K_DB) &&
                       ((s2 - s10) >= MODE_B_BROAD_MIN_2K_10K_DB) &&
                       ((s4 - s16) >= MODE_B_BROAD_MIN_4K_1K6_DB) &&
                       ((s4 - s2)  >= MODE_B_BROAD_MIN_4K_2K_DB) &&
                       (scr <= MODE_B_BROAD_MAX_CREST_4K);

    hit_mode_b_roar  = (s4 >= MODE_B_ROAR_MIN_4K_DBFS) &&
                       (s2 >= MODE_B_ROAR_MIN_2K_DBFS) &&
                       ((s4 - s10) >= MODE_B_ROAR_MIN_4K_10K_DB) &&
                       ((s4 - s63) >= MODE_B_ROAR_MIN_4K_6K3_DB) &&
                       (scr <= MODE_B_ROAR_MAX_CREST_4K);
  }

  // Independent persistence tracks matching Python / Web JS SSoT (3m / 6m / 7m, gap <= 2m).
  // Keep s_persist_*.active alive across <= 2m grace dips to bridge passing vehicles, but emit
  // alert_now only on genuine hit minutes so no 2-minute trailing false-positive tail leaks after shutdown.
  updatePersistTrack(&s_persist_ab,    hit_mode_a || hit_mode_b_peak, hard_reject, BURNER_MIN_CONSEC_MINS);
  updatePersistTrack(&s_persist_broad, hit_mode_b_broad,              hard_reject, BURNER_BROAD_MIN_CONSEC_MINS);
  updatePersistTrack(&s_persist_roar,  hit_mode_b_roar,               hard_reject, BURNER_ROAR_MIN_CONSEC_MINS);

  const bool alert_ab    = s_persist_ab.active    && (hit_mode_a || hit_mode_b_peak);
  const bool alert_broad = s_persist_broad.active && hit_mode_b_broad;
  const bool alert_roar  = s_persist_roar.active  && hit_mode_b_roar;
  const bool alert_now   = alert_ab || alert_broad || alert_roar;

  if (alert_now) {
    const bool is_high_fire = (alert_ab && hit_mode_b_peak) ||
                              alert_roar ||
                              (alert_broad && !(alert_ab && hit_mode_a));
    s_burner_last_mode = is_high_fire ? HF_MODE_HIGH_FIRE : HF_MODE_SIMMER_MID;
  } else {
    s_burner_last_mode = HF_MODE_NONE;
  }

  // Dominant band among 2k, 3.15k, 4k, 5k (highest emergence above hardware floor)
  static const uint8_t kTargetBands[] = { BAND_IDX_2K, BAND_IDX_3K15, BAND_IDX_4K, BAND_IDX_5K };
  uint8_t dom_band = BAND_IDX_4K;
  float   dom_ex   = -999.0f;
  for (uint8_t i = 0; i < sizeof(kTargetBands) / sizeof(kTargetBands[0]); ++i) {
    const uint8_t b = kTargetBands[i];
    if (ex[b] > dom_ex) {
      dom_ex   = ex[b];
      dom_band = b;
    }
  }

  *out_alert     = alert_now;
  *out_mode      = alert_now ? s_burner_last_mode : HF_MODE_NONE;
  *out_peak_band = dom_band;
  *out_prom_db   = prom_4k;
  *out_emerg_db  = core_peak_ex;
}

void processWindowFrame(const float *frame_x,
                        float *out_bb_power,
                        float out_band_power[OCTAVE_BAND_COUNT],
                        float *out_total_spec_power,
                        uint32_t *out_exec_us) {
  const int64_t t_start = esp_timer_get_time();

  double mean_acc = 0.0;
  for (int n = 0; n < AUDIO_FFT_SIZE; ++n) {
    mean_acc += static_cast<double>(frame_x[n]);
  }
  const float dc_mean = static_cast<float>(mean_acc / static_cast<double>(AUDIO_FFT_SIZE));

  double td_sum_sq = 0.0;
  for (int n = 0; n < AUDIO_FFT_SIZE; ++n) {
    const float u = frame_x[n] - dc_mean;
    td_sum_sq += static_cast<double>(u) * static_cast<double>(u);
    s_fft_buf[2 * n]     = u * s_hann_win[n];
    s_fft_buf[2 * n + 1] = 0.0f;
  }

  dsps_fft2r_fc32(s_fft_buf, AUDIO_FFT_SIZE);
  dsps_bit_rev2r_fc32(s_fft_buf, AUDIO_FFT_SIZE);

  for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
    out_band_power[b] = 0.0f;
  }

  double total_spec_pow = 0.0;
  const int max_bin = (AUDIO_FFT_SIZE / 2) - 1;

  for (int k = 1; k <= max_bin; ++k) {
    const float re = s_fft_buf[2 * k];
    const float im = s_fft_buf[2 * k + 1];
    const float p_k = (re * re + im * im) * s_spec_norm_scale;
    total_spec_pow += static_cast<double>(p_k);

    const int8_t band = s_bin_to_band[k];
    if (band >= 0) {
      out_band_power[band] += p_k;
    }
  }

  *out_bb_power = static_cast<float>(td_sum_sq / static_cast<double>(AUDIO_FFT_SIZE));
  if (out_total_spec_power != nullptr) {
    *out_total_spec_power = static_cast<float>(total_spec_pow);
  }
  if (out_exec_us != nullptr) {
    *out_exec_us = static_cast<uint32_t>(esp_timer_get_time() - t_start);
  }
}

bool buildBandBinMap() {
  const float df = static_cast<float>(AUDIO_SAMPLE_RATE_HZ) / static_cast<float>(AUDIO_FFT_SIZE);
  const int max_bin = (AUDIO_FFT_SIZE / 2) - 1;
  const float edge_ratio_low  = powf(2.0f, -1.0f / 6.0f);
  const float edge_ratio_high = powf(2.0f, +1.0f / 6.0f);

  memset(s_bin_to_band, -1, (AUDIO_FFT_SIZE / 2) * sizeof(int8_t));

  bool all_bands_nonempty = true;
  for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
    const float fc = 1000.0f * powf(2.0f, static_cast<float>(b - static_cast<int>(BAND_IDX_1K)) / 3.0f);
    // Clamp lowest band (63 Hz) lower edge to 54.0 Hz so bin 5 (58.59 Hz) @ 48kHz maps cleanly
    const float f_low  = (b == 0) ? 54.0f : (fc * edge_ratio_low);
    const float f_high = fc * edge_ratio_high;

    uint16_t bin_count = 0;
    for (int k = 1; k <= max_bin; ++k) {
      const float fk = static_cast<float>(k) * df;
      if (fk >= f_low && fk < f_high) {
        s_bin_to_band[k] = static_cast<int8_t>(b);
        bin_count++;
      }
    }

    if (bin_count == 0) {
      Serial.printf("[DSP] ERROR: 1/3-octave band %u (%s Hz) has 0 FFT bins!\n", b, OCTAVE_BAND_LABELS[b]);
      all_bands_nonempty = false;
    }
  }
  return all_bands_nonempty;
}

float measureAWeightSineDb(float freq_hz) {
  memset(s_aw_z1, 0, sizeof(s_aw_z1));
  memset(s_aw_z2, 0, sizeof(s_aw_z2));

  constexpr uint32_t TOTAL_SAMPLES  = AUDIO_SAMPLE_RATE_HZ / 2U;  // 0.50 s = 24000
  constexpr uint32_t SETTLE_SAMPLES = AUDIO_SAMPLE_RATE_HZ / 4U;  // discard first 0.25 s
  const double phase_inc = (2.0 * M_PI * static_cast<double>(freq_hz)) /
                           static_cast<double>(AUDIO_SAMPLE_RATE_HZ);

  double sum_sq = 0.0;
  for (uint32_t n = 0; n < TOTAL_SAMPLES; ++n) {
    const float x = static_cast<float>(sin(phase_inc * static_cast<double>(n)));
    const double y = static_cast<double>(processSampleAWeight(x));
    if (n >= SETTLE_SAMPLES) {
      sum_sq += y * y;
    }
  }
  const float mean_pow = static_cast<float>(sum_sq / static_cast<double>(TOTAL_SAMPLES - SETTLE_SAMPLES));
  return powerToDb(mean_pow, 0.0f);
}

}  // namespace

bool DspOctave_Init() {
  if (s_inited) {
    return true;
  }

  auto allocBuf = [](size_t bytes, bool align16) -> void * {
    void *ptr = align16
        ? heap_caps_aligned_alloc(16, bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)
        : heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (ptr == nullptr) {
      ptr = align16
          ? heap_caps_aligned_alloc(16, bytes, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)
          : heap_caps_malloc(bytes, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    }
    return ptr;
  };

  if (s_hann_win == nullptr) {
    s_hann_win = static_cast<float *>(allocBuf(AUDIO_FFT_SIZE * sizeof(float), true));
  }
  if (s_ring_x == nullptr) {
    s_ring_x = static_cast<float *>(allocBuf(AUDIO_FFT_SIZE * sizeof(float), true));
  }
  if (s_bin_to_band == nullptr) {
    s_bin_to_band = static_cast<int8_t *>(allocBuf((AUDIO_FFT_SIZE / 2) * sizeof(int8_t), false));
  }
  if (s_oct_1s_raw == nullptr) {
    s_oct_1s_raw = static_cast<float (*)[SECONDS_PER_MINUTE]>(
        allocBuf(OCTAVE_BAND_COUNT * SECONDS_PER_MINUTE * sizeof(float), false));
  }
  if (s_hann_win == nullptr || s_ring_x == nullptr || s_bin_to_band == nullptr || s_oct_1s_raw == nullptr) {
    Serial.println("[DSP] Failed to allocate DSP buffers");
    return false;
  }

  esp_err_t ret = dsps_fft2r_init_fc32(nullptr, CONFIG_DSP_MAX_FFT_SIZE);
  if (ret != ESP_OK && ret != ESP_ERR_DSP_REINITIALIZED) {
    Serial.printf("[DSP] dsps_fft2r_init_fc32 failed: %d\n", static_cast<int>(ret));
    return false;
  }

  double wss = 0.0;
  for (int n = 0; n < AUDIO_FFT_SIZE; ++n) {
    const float w = 0.5f * (1.0f - cosf((2.0f * static_cast<float>(M_PI) * static_cast<float>(n)) /
                                        static_cast<float>(AUDIO_FFT_SIZE - 1)));
    s_hann_win[n] = w;
    wss += static_cast<double>(w) * static_cast<double>(w);
  }
  s_spec_norm_scale = static_cast<float>(2.0 / (static_cast<double>(AUDIO_FFT_SIZE) * wss));

  if (!buildBandBinMap()) {
    return false;
  }

  DspOctave_ResetState();
  s_inited = true;
  return true;
}

void DspOctave_ResetState() {
  if (s_ring_x != nullptr) {
    memset(s_ring_x, 0, AUDIO_FFT_SIZE * sizeof(float));
  }
  memset(s_fft_buf, 0, sizeof(s_fft_buf));
  memset(s_aw_z1, 0, sizeof(s_aw_z1));
  memset(s_aw_z2, 0, sizeof(s_aw_z2));
  memset(s_sec_band_pow, 0, sizeof(s_sec_band_pow));
  memset(s_bb_1s_raw, 0, sizeof(s_bb_1s_raw));
  memset(s_la_1s_raw, 0, sizeof(s_la_1s_raw));
  if (s_oct_1s_raw != nullptr) {
    memset(s_oct_1s_raw, 0, OCTAVE_BAND_COUNT * SECONDS_PER_MINUTE * sizeof(float));
  }

  s_fast_pow        = 0.0f;
  s_slow_pow        = 0.0f;

  s_ring_fill       = 0;
  s_sec_samples     = 0;
  s_sec_fft_frames  = 0;
  s_sec_bb_power    = 0.0;
  s_sec_a_pow_sum   = 0.0;
  s_sec_laf_max_pow = 0.0f;
  s_sec_peak_pcm    = 0;
  s_sec_clips       = 0;
  s_sec_dsp_sum_us  = 0;
  s_sec_dsp_max_us  = 0;

  s_min_sec_idx     = 0;
  s_min_peak_pcm    = 0;
  s_min_laf_max_pow = 0.0f;
  s_min_las_max_pow = 0.0f;
  s_min_clips       = 0;

  s_persist_ab        = {};
  s_persist_broad     = {};
  s_persist_roar      = {};
  s_burner_last_mode  = HF_MODE_NONE;
  memset(s_med5_l1k6, 0, sizeof(s_med5_l1k6));
  memset(s_med5_l2k,  0, sizeof(s_med5_l2k));
  memset(s_med5_l4k,  0, sizeof(s_med5_l4k));
  memset(s_med5_l6k3, 0, sizeof(s_med5_l6k3));
  memset(s_med5_l10k, 0, sizeof(s_med5_l10k));
  memset(s_med5_cr4,  0, sizeof(s_med5_cr4));
  s_med5_count        = 0;
  s_med5_pos          = 0;
}

bool DspOctave_RunSelfTest(OctaveSelfTestResult_t *out_result) {
  if (!s_inited || out_result == nullptr) {
    return false;
  }

  float band_pow[OCTAVE_BAND_COUNT] = {};
  float bb_pow = 0.0f;
  float spec_pow = 0.0f;
  uint32_t exec_us = 0;

  // Test 1: 1000 Hz sine -> Band 12 (1 kHz) & A(1k) = 0.00 dB
  for (int n = 0; n < AUDIO_FFT_SIZE; ++n) {
    s_ring_x[n] = sinf((2.0f * static_cast<float>(M_PI) * 1000.0f * static_cast<float>(n)) /
                       static_cast<float>(AUDIO_SAMPLE_RATE_HZ));
  }
  processWindowFrame(s_ring_x, &bb_pow, band_pow, &spec_pow, &exec_us);
  out_result->tone1k_td_dbfs     = powerToDb(bb_pow, 0.0f);
  out_result->tone1k_spec_dbfs   = powerToDb(spec_pow, 0.0f);
  out_result->tone1k_band12_dbfs = powerToDb(band_pow[BAND_IDX_1K], 0.0f);
  out_result->tone1k_laeq_dbfs   = measureAWeightSineDb(1000.0f);
  out_result->single_fft_us      = exec_us;

  // Test 2: 4000 Hz sine -> Band 18 (4 kHz) & A(4k) = +0.96 dB
  for (int n = 0; n < AUDIO_FFT_SIZE; ++n) {
    s_ring_x[n] = sinf((2.0f * static_cast<float>(M_PI) * 4000.0f * static_cast<float>(n)) /
                       static_cast<float>(AUDIO_SAMPLE_RATE_HZ));
  }
  processWindowFrame(s_ring_x, &bb_pow, band_pow, &spec_pow, &exec_us);
  out_result->tone4k_td_dbfs     = powerToDb(bb_pow, 0.0f);
  out_result->tone4k_spec_dbfs   = powerToDb(spec_pow, 0.0f);
  out_result->tone4k_band18_dbfs = powerToDb(band_pow[BAND_IDX_4K], 0.0f);
  out_result->tone4k_laeq_dbfs   = measureAWeightSineDb(4000.0f);
  if (exec_us < out_result->single_fft_us) {
    out_result->single_fft_us = exec_us;
  }

  // Test 3: 16000 Hz sine -> Band 24 (16 kHz) & A(16k) = -6.71 dB
  for (int n = 0; n < AUDIO_FFT_SIZE; ++n) {
    s_ring_x[n] = sinf((2.0f * static_cast<float>(M_PI) * 16000.0f * static_cast<float>(n)) /
                       static_cast<float>(AUDIO_SAMPLE_RATE_HZ));
  }
  processWindowFrame(s_ring_x, &bb_pow, band_pow, &spec_pow, &exec_us);
  out_result->tone16k_td_dbfs     = powerToDb(bb_pow, 0.0f);
  out_result->tone16k_spec_dbfs   = powerToDb(spec_pow, 0.0f);
  out_result->tone16k_band24_dbfs = powerToDb(band_pow[BAND_IDX_16K], 0.0f);
  out_result->tone16k_laeq_dbfs   = measureAWeightSineDb(16000.0f);

  DspOctave_ResetState();

  const bool pass_1k = (fabsf(out_result->tone1k_td_dbfs     - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                       (fabsf(out_result->tone1k_spec_dbfs   - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                       (fabsf(out_result->tone1k_band12_dbfs - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                       (fabsf(out_result->tone1k_laeq_dbfs   - (THEORETICAL_SINE_DB + IEC_AW_1K_DB)) <= SELF_TEST_TOL_DB);
  const bool pass_4k = (fabsf(out_result->tone4k_td_dbfs     - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                       (fabsf(out_result->tone4k_spec_dbfs   - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                       (fabsf(out_result->tone4k_band18_dbfs - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                       (fabsf(out_result->tone4k_laeq_dbfs   - (THEORETICAL_SINE_DB + IEC_AW_4K_DB)) <= SELF_TEST_TOL_DB);
  const bool pass_16k = (fabsf(out_result->tone16k_td_dbfs     - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                        (fabsf(out_result->tone16k_spec_dbfs   - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                        (fabsf(out_result->tone16k_band24_dbfs - THEORETICAL_SINE_DB) <= SELF_TEST_TOL_DB) &&
                        (fabsf(out_result->tone16k_laeq_dbfs   - (THEORETICAL_SINE_DB + IEC_AW_16K_DB)) <= SELF_TEST_TOL_DB);

  out_result->passed = (pass_1k && pass_4k && pass_16k);
  return out_result->passed;
}

bool DspOctave_PushHopSamples(const int16_t *hop_pcm,
                              size_t hop_len,
                              int32_t hop_peak_pcm,
                              uint32_t hop_clips,
                              SecondReport_t *out_sec,
                              bool *out_sec_ready,
                              MinuteReport_t *out_min,
                              bool *out_min_ready) {
  if (!s_inited || hop_pcm == nullptr || hop_len == 0 || hop_len > AUDIO_FFT_SIZE) {
    return false;
  }

  if (out_sec_ready != nullptr) {
    *out_sec_ready = false;
  }
  if (out_min_ready != nullptr) {
    *out_min_ready = false;
  }

  // Shift sliding window left by hop_len and append normalized float samples
  const int64_t hop_t0 = esp_timer_get_time();
  const size_t keep_len = AUDIO_FFT_SIZE - hop_len;
  memmove(s_ring_x, &s_ring_x[hop_len], keep_len * sizeof(float));

  // Time-domain IEC 61672-1 A-weighting + Fast/Slow integrators (hardware float32 FPU)
  float fast_pow = s_fast_pow;
  float slow_pow = s_slow_pow;
  float a_pow_sum = 0.0f;
  float sec_laf_max = s_sec_laf_max_pow;
  float min_laf_max = s_min_laf_max_pow;
  float min_las_max = s_min_las_max_pow;

  const BiquadCoeff c0 = AW_SOS_48K[0];
  const BiquadCoeff c1 = AW_SOS_48K[1];
  const BiquadCoeff c2 = AW_SOS_48K[2];
  const BiquadCoeff c3 = AW_SOS_48K[3];
  float z1_0 = s_aw_z1[0], z2_0 = s_aw_z2[0];
  float z1_1 = s_aw_z1[1], z2_1 = s_aw_z2[1];
  float z1_2 = s_aw_z1[2], z2_2 = s_aw_z2[2];
  float z1_3 = s_aw_z1[3], z2_3 = s_aw_z2[3];

  for (size_t i = 0; i < hop_len; ++i) {
    const float x_norm = static_cast<float>(hop_pcm[i]) * INV_PCM_FULL_SCALE;
    s_ring_x[keep_len + i] = x_norm;

    float y = (c0.b0 * x_norm) + z1_0;
    z1_0 = (c0.b1 * x_norm) - (c0.a1 * y) + z2_0;
    z2_0 = (c0.b2 * x_norm) - (c0.a2 * y);

    float y1 = (c1.b0 * y) + z1_1;
    z1_1 = (c1.b1 * y) - (c1.a1 * y1) + z2_1;
    z2_1 = (c1.b2 * y) - (c1.a2 * y1);

    float y2 = (c2.b0 * y1) + z1_2;
    z1_2 = (c2.b1 * y1) - (c2.a1 * y2) + z2_2;
    z2_2 = (c2.b2 * y1) - (c2.a2 * y2);

    float ya = (c3.b0 * y2) + z1_3;
    z1_3 = (c3.b1 * y2) - (c3.a1 * ya) + z2_3;
    z2_3 = (c3.b2 * y2) - (c3.a2 * ya);

    const float p_a = ya * ya;
    a_pow_sum += p_a;

    fast_pow = (kAlphaFast * fast_pow) + (kOneMinusFast * p_a);
    slow_pow = (kAlphaSlow * slow_pow) + (kOneMinusSlow * p_a);

    if (fast_pow > sec_laf_max) sec_laf_max = fast_pow;
    if (fast_pow > min_laf_max) min_laf_max = fast_pow;
    if (slow_pow > min_las_max) min_las_max = slow_pow;
  }

  s_aw_z1[0] = z1_0; s_aw_z2[0] = z2_0;
  s_aw_z1[1] = z1_1; s_aw_z2[1] = z2_1;
  s_aw_z1[2] = z1_2; s_aw_z2[2] = z2_2;
  s_aw_z1[3] = z1_3; s_aw_z2[3] = z2_3;
  s_fast_pow = fast_pow;
  s_slow_pow = slow_pow;
  s_sec_a_pow_sum += static_cast<double>(a_pow_sum);
  s_sec_laf_max_pow = sec_laf_max;
  s_min_laf_max_pow = min_laf_max;
  s_min_las_max_pow = min_las_max;

  s_ring_fill += hop_len;
  if (s_ring_fill > AUDIO_FFT_SIZE) {
    s_ring_fill = AUDIO_FFT_SIZE;
  }

  if (hop_peak_pcm > s_sec_peak_pcm) {
    s_sec_peak_pcm = hop_peak_pcm;
  }
  s_sec_clips += hop_clips;

  if (hop_peak_pcm > s_min_peak_pcm) {
    s_min_peak_pcm = hop_peak_pcm;
  }
  s_min_clips += hop_clips;

  if (s_ring_fill >= AUDIO_FFT_SIZE) {
    float bb_pow = 0.0f;
    float band_pow[OCTAVE_BAND_COUNT] = {};

    processWindowFrame(s_ring_x, &bb_pow, band_pow, nullptr, nullptr);
    const uint32_t exec_us = static_cast<uint32_t>(esp_timer_get_time() - hop_t0);

    s_sec_bb_power += static_cast<double>(bb_pow);
    for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
      s_sec_band_pow[b] += static_cast<double>(band_pow[b]);
    }
    s_sec_fft_frames++;
    s_sec_dsp_sum_us += exec_us;
    if (exec_us > s_sec_dsp_max_us) {
      s_sec_dsp_max_us = exec_us;
    }
  }

  s_sec_samples += static_cast<uint32_t>(hop_len);
  if (s_sec_samples >= AUDIO_SAMPLE_RATE_HZ) {
    const uint32_t now_s = static_cast<uint32_t>(millis() / 1000UL);
    const float inv_frames = (s_sec_fft_frames > 0) ? (1.0f / static_cast<float>(s_sec_fft_frames)) : 1.0f;
    bool  sec_cal = false;
    float cal_ofs = 0.0f;
    Calibration_GetSnapshot(&sec_cal, &cal_ofs);
    if (!sec_cal) {
      cal_ofs = 0.0f;
    }

    const float avg_bb_pow  = static_cast<float>(s_sec_bb_power) * inv_frames;
    const float bb_raw_1s   = powerToDb(avg_bb_pow, 0.0f);
    const float la_raw_1s   = powerToDb(static_cast<float>(s_sec_a_pow_sum / static_cast<double>(s_sec_samples)), 0.0f);

    s_bb_1s_raw[s_min_sec_idx] = bb_raw_1s;
    s_la_1s_raw[s_min_sec_idx] = la_raw_1s;
    for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
      const float avg_band_pow = static_cast<float>(s_sec_band_pow[b]) * inv_frames;
      s_oct_1s_raw[b][s_min_sec_idx] = powerToDb(avg_band_pow, 0.0f);
    }

    if (out_sec != nullptr && out_sec_ready != nullptr) {
      out_sec->uptime_s           = now_s;
      out_sec->fft_frames         = s_sec_fft_frames;
      out_sec->bb_leq_1s          = bb_raw_1s + cal_ofs;
      out_sec->bb_peak_1s         = peakPcmToDb(s_sec_peak_pcm, cal_ofs);
      out_sec->laeq_1s            = la_raw_1s + cal_ofs;
      out_sec->laf_max_1s         = powerToDb(static_cast<float>(s_sec_laf_max_pow), cal_ofs);
      out_sec->clips_1s           = s_sec_clips;
      out_sec->overload_1s        = (s_sec_clips > 0);
      out_sec->underrange_1s      = (bb_raw_1s <= (AnechoicBbLeqDbfs() + UNDER_RANGE_MARGIN_DB));
      for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
        out_sec->oct_1s[b] = s_oct_1s_raw[b][s_min_sec_idx] + cal_ofs + Calibration_GetBandOffsetDb(b);
      }
      out_sec->dsp_avg_us         = (s_sec_fft_frames > 0) ? (s_sec_dsp_sum_us / s_sec_fft_frames) : 0;
      out_sec->dsp_max_us         = s_sec_dsp_max_us;
      out_sec->free_internal_sram = static_cast<uint32_t>(
          heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
      *out_sec_ready = true;
    }

    // Reset 1-second accumulators
    s_sec_samples     = 0;
    s_sec_fft_frames  = 0;
    s_sec_bb_power    = 0.0;
    s_sec_a_pow_sum   = 0.0;
    s_sec_laf_max_pow = 0.0;
    memset(s_sec_band_pow, 0, sizeof(s_sec_band_pow));
    s_sec_peak_pcm    = 0;
    s_sec_clips       = 0;
    s_sec_dsp_sum_us  = 0;
    s_sec_dsp_max_us  = 0;

    s_min_sec_idx++;
    if (s_min_sec_idx >= SECONDS_PER_MINUTE) {
      if (out_min != nullptr && out_min_ready != nullptr) {
        bool  min_cal     = false;
        float min_cal_ofs = 0.0f;
        Calibration_GetSnapshot(&min_cal, &min_cal_ofs);
        if (!min_cal) {
          min_cal_ofs = 0.0f;
        }
        float raw_bb_leq = 0.0f;
        float raw_bb_l90 = 0.0f;
        computeMinuteStats(s_bb_1s_raw, 0.0f, &raw_bb_leq, &raw_bb_l90);

        float raw_oct_leq[OCTAVE_BAND_COUNT] = {};
        float raw_oct_l90[OCTAVE_BAND_COUNT] = {};
        for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
          computeMinuteStats(s_oct_1s_raw[b], 0.0f, &raw_oct_leq[b], &raw_oct_l90[b]);
        }

        out_min->epoch_s       = static_cast<int64_t>(time(nullptr));
        out_min->uptime_s      = now_s;
        out_min->calibrated    = min_cal;
        out_min->cal_offset_db = min_cal_ofs;
        out_min->bb_leq        = raw_bb_leq + min_cal_ofs;
        out_min->bb_l90     = raw_bb_l90 + min_cal_ofs;
        out_min->bb_peak    = peakPcmToDb(s_min_peak_pcm, min_cal_ofs);
        computeMinuteStats(s_la_1s_raw, min_cal_ofs, &out_min->laeq, &out_min->la90);
        out_min->laf_max    = powerToDb(static_cast<float>(s_min_laf_max_pow), min_cal_ofs);
        out_min->las_max    = powerToDb(static_cast<float>(s_min_las_max_pow), min_cal_ofs);
        out_min->clips      = s_min_clips;
        out_min->overload   = (s_min_clips > 0);
        out_min->underrange = (raw_bb_leq <= (AnechoicBbLeqDbfs() + UNDER_RANGE_MARGIN_DB));

        evaluateHfNuisance(raw_oct_leq,
                           raw_oct_l90,
                           &out_min->hf_alert,
                           &out_min->hf_mode,
                           &out_min->hf_peak_band,
                           &out_min->hf_prom_db,
                           &out_min->hf_emerg_db);

        for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
          const float b_trim = Calibration_GetBandOffsetDb(b);
          out_min->oct_leq[b] = raw_oct_leq[b] + min_cal_ofs + b_trim;
          out_min->oct_l90[b] = raw_oct_l90[b] + min_cal_ofs + b_trim;
        }
        *out_min_ready = true;
      }

      // Reset 1-minute accumulators
      s_min_sec_idx     = 0;
      s_min_peak_pcm    = 0;
      s_min_laf_max_pow = 0.0;
      s_min_las_max_pow = 0.0;
      s_min_clips       = 0;
    }
  }

  return true;
}

static bool appendFmt(char *buf, size_t cap, size_t *pos, const char *fmt, ...) {
  if (*pos >= cap) {
    return false;
  }
  va_list ap;
  va_start(ap, fmt);
  const int n = vsnprintf(buf + *pos, cap - *pos, fmt, ap);
  va_end(ap);
  if (n < 0 || static_cast<size_t>(n) >= (cap - *pos)) {
    return false;
  }
  *pos += static_cast<size_t>(n);
  return true;
}

void DspOctave_SetAmbientRh(float rh_pct) {
  s_ambient_rh_pct.store(rh_pct, std::memory_order_relaxed);
}

int DspOctave_FormatMinuteJson(const MinuteReport_t &rec,
                               const MinuteSysInfo_t *sys_info,
                               char *out_buf,
                               size_t out_buf_size) {
  if (out_buf == nullptr || out_buf_size == 0) {
    return -1;
  }

  const bool has_ts = (sys_info != nullptr && sys_info->ts_iso != nullptr && sys_info->ts_iso[0] != '\0');
  const char *unit_lbl = rec.calibrated ? "dBSPL" : "dBFS";
  const float cal_ofs  = rec.calibrated ? rec.cal_offset_db : 0.0f;
  const float gain_db  = (sys_info != nullptr) ? sys_info->gain_db : ES7210_MIC_GAIN_DB;
  const unsigned mark  = (sys_info != nullptr && sys_info->marker) ? 1U : 0U;
  const char *hf_band  = (rec.hf_peak_band < OCTAVE_BAND_COUNT) ? OCTAVE_BAND_LABELS[rec.hf_peak_band] : "4k";
  const char *hf_mode  = (rec.hf_mode == HF_MODE_SIMMER_MID) ? "simmer_mid"
                       : (rec.hf_mode == HF_MODE_HIGH_FIRE)  ? "high_fire"
                                                             : "none";
  const uint32_t hf_day = (sys_info != nullptr) ? sys_info->hf_events_today : 0UL;
  size_t pos = 0;

  bool ok = false;
  if (has_ts) {
    ok = appendFmt(out_buf, out_buf_size, &pos,
                   "{\"device_id\":\"%s\",\"ts\":\"%s\",\"uptime_s\":%lu,"
                   "\"unit\":\"%s\",\"cal_db\":%.2f,\"fs_hz\":%lu,\"gain_db\":%.1f,\"marker\":%u,",
                   DEVICE_ID,
                   sys_info->ts_iso,
                   static_cast<unsigned long>(rec.uptime_s),
                   unit_lbl,
                   cal_ofs,
                   static_cast<unsigned long>(AUDIO_SAMPLE_RATE_HZ),
                   gain_db,
                   mark);
  } else {
    ok = appendFmt(out_buf, out_buf_size, &pos,
                   "{\"device_id\":\"%s\",\"ts\":null,\"uptime_s\":%lu,"
                   "\"unit\":\"%s\",\"cal_db\":%.2f,\"fs_hz\":%lu,\"gain_db\":%.1f,\"marker\":%u,",
                   DEVICE_ID,
                   static_cast<unsigned long>(rec.uptime_s),
                   unit_lbl,
                   cal_ofs,
                   static_cast<unsigned long>(AUDIO_SAMPLE_RATE_HZ),
                   gain_db,
                   mark);
  }
  if (!ok) {
    return -1;
  }

  if (!appendFmt(out_buf, out_buf_size, &pos,
                 "\"bb\":{\"leq\":%.1f,\"l90\":%.1f,\"peak\":%.1f,"
                 "\"laeq\":%.1f,\"la90\":%.1f,\"laf_max\":%.1f,\"las_max\":%.1f,"
                 "\"clips\":%lu,\"ovl\":%s,\"ur\":%s},"
                 "\"hf\":{\"alert\":%s,\"mode\":\"%s\",\"band\":\"%s\",\"prom_db\":%.1f,\"emerg_db\":%.1f,\"min_today\":%lu},"
                 "\"oct_leq\":[",
                 rec.bb_leq,
                 rec.bb_l90,
                 rec.bb_peak,
                 rec.laeq,
                 rec.la90,
                 rec.laf_max,
                 rec.las_max,
                 static_cast<unsigned long>(rec.clips),
                 rec.overload ? "true" : "false",
                 rec.underrange ? "true" : "false",
                 rec.hf_alert ? "true" : "false",
                 hf_mode,
                 hf_band,
                 rec.hf_prom_db,
                 rec.hf_emerg_db,
                 static_cast<unsigned long>(hf_day))) {
    return -1;
  }

  for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
    if (!appendFmt(out_buf, out_buf_size, &pos, "%s%.1f", (b == 0) ? "" : ",", rec.oct_leq[b])) {
      return -1;
    }
  }

  if (!appendFmt(out_buf, out_buf_size, &pos, "],\"oct_l90\":[")) {
    return -1;
  }

  for (uint8_t b = 0; b < OCTAVE_BAND_COUNT; ++b) {
    if (!appendFmt(out_buf, out_buf_size, &pos, "%s%.1f", (b == 0) ? "" : ",", rec.oct_l90[b])) {
      return -1;
    }
  }

  if (sys_info != nullptr) {
    if (sys_info->env_ok && isfinite(sys_info->temp_c) && isfinite(sys_info->rh_pct)) {
      if (!appendFmt(out_buf, out_buf_size, &pos,
                     "],\"sys\":{\"vbat_mv\":%lu,\"rssi\":%d,\"sd_ok\":%s,\"temp_c\":%.1f,\"rh_pct\":%.1f}}",
                     static_cast<unsigned long>(sys_info->vbat_mv),
                     sys_info->rssi,
                     sys_info->sd_ok ? "true" : "false",
                     sys_info->temp_c,
                     sys_info->rh_pct)) {
        return -1;
      }
    } else {
      if (!appendFmt(out_buf, out_buf_size, &pos,
                     "],\"sys\":{\"vbat_mv\":%lu,\"rssi\":%d,\"sd_ok\":%s,\"temp_c\":null,\"rh_pct\":null}}",
                     static_cast<unsigned long>(sys_info->vbat_mv),
                     sys_info->rssi,
                     sys_info->sd_ok ? "true" : "false")) {
        return -1;
      }
    }
  } else {
    if (!appendFmt(out_buf, out_buf_size, &pos, "]}")) {
      return -1;
    }
  }

  return static_cast<int>(pos);
}
