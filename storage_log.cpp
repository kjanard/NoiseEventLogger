#include "storage_log.h"
#include "board_pins.h"
#include "calibration.h"
#include "config.h"

#include <SD_MMC.h>
#include <ctype.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <string.h>

namespace {

constexpr const char *LOG_DIR_PATH = "/logs";
constexpr const char *CSV_HEADER =
    "ts,uptime_s,unit,cal_db,gain_db,marker,bb_leq,bb_l90,bb_peak,laeq,la90,laf_max,las_max,"
    "clips,overload,underrange,hf_alert,hf_band_hz,hf_prom_db,"
    "leq_63,leq_80,leq_100,leq_125,leq_160,leq_200,leq_250,leq_315,"
    "leq_400,leq_500,leq_630,leq_800,leq_1k,leq_1k25,leq_1k6,leq_2k,"
    "leq_2k5,leq_3k15,leq_4k,leq_5k,leq_6k3,leq_8k,leq_10k,leq_12k5,leq_16k,leq_20k,"
    "l90_63,l90_80,l90_100,l90_125,l90_160,l90_200,l90_250,l90_315,"
    "l90_400,l90_500,l90_630,l90_800,l90_1k,l90_1k25,l90_1k6,l90_2k,"
    "l90_2k5,l90_3k15,l90_4k,l90_5k,l90_6k3,l90_8k,l90_10k,l90_12k5,l90_16k,l90_20k,"
    "vbat_mv,rssi,temp_c,rh_pct";

constexpr const char *P5_HEADER_PREFIX = "ts,uptime_s,unit,cal_db,gain_db,marker,";

bool              s_sd_ok                = false;
uint32_t          s_last_mount_try       = 0;
char              s_last_path[48]        = "NONE";
char              s_verified_p5_path[48] = "";
char              s_verified_date[16]    = "";
uint32_t          s_last_file_bytes      = 0;
SemaphoreHandle_t s_sd_mutex             = nullptr;

class SdLockGuard {
 public:
  explicit SdLockGuard(TickType_t timeout = pdMS_TO_TICKS(5000)) {
    if (s_sd_mutex != nullptr) {
      locked_ = (xSemaphoreTake(s_sd_mutex, timeout) == pdTRUE);
    } else {
      locked_ = true;
    }
  }
  ~SdLockGuard() {
    if (locked_ && s_sd_mutex != nullptr) {
      xSemaphoreGive(s_sd_mutex);
    }
  }
  bool ok() const { return locked_; }
 private:
  bool locked_ = false;
};

bool appendFmt(char *buf, size_t cap, size_t *pos, const char *fmt, ...) {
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

const char *cardTypeName(uint8_t t) {
  switch (t) {
    case CARD_MMC:  return "MMC";
    case CARD_SD:   return "SDSC";
    case CARD_SDHC: return "SDHC/SDXC";
    default:        return "UNKNOWN";
  }
}

bool mountSdMmc() {
  s_last_mount_try = millis();
  s_verified_p5_path[0] = '\0';
  s_verified_date[0] = '\0';
  SD_MMC.end();
  if (!SD_MMC.setPins(PIN_SDMMC_CLK, PIN_SDMMC_CMD, PIN_SDMMC_D0)) {
    Serial.println("[SD] SD_MMC.setPins failed");
    s_sd_ok = false;
    return false;
  }

  // 1-bit SD_MMC mode matching Waveshare reference sdcard_bsp.cpp
  if (!SD_MMC.begin("/sdcard", true, false, SDMMC_FREQ_DEFAULT, 5)) {
    Serial.println("[SD] No SD card detected or mount failed (degraded: sd_ok=false)");
    s_sd_ok = false;
    return false;
  }

  const uint8_t card_type = SD_MMC.cardType();
  if (card_type == CARD_NONE) {
    Serial.println("[SD] CARD_NONE (degraded: sd_ok=false)");
    SD_MMC.end();
    s_sd_ok = false;
    return false;
  }

  if (!SD_MMC.exists(LOG_DIR_PATH)) {
    if (!SD_MMC.mkdir(LOG_DIR_PATH)) {
      Serial.println("[SD] Failed to create /logs directory");
      SD_MMC.end();
      s_sd_ok = false;
      return false;
    }
  }

  const uint64_t size_mb = SD_MMC.cardSize() / (1024ULL * 1024ULL);
  const uint64_t total_mb = SD_MMC.totalBytes() / (1024ULL * 1024ULL);
  const uint64_t used_mb = SD_MMC.usedBytes() / (1024ULL * 1024ULL);
  Serial.printf("[SD] Mounted 1-bit %s | Size=%llu MB (Total=%llu MB, Used=%llu MB) | /logs OK\n",
                cardTypeName(card_type),
                static_cast<unsigned long long>(size_mb),
                static_cast<unsigned long long>(total_mb),
                static_cast<unsigned long long>(used_mb));
  s_sd_ok = true;
  return true;
}

bool isPhase5HeaderOrEmpty(const char *path) {
  File rf = SD_MMC.open(path, FILE_READ);
  if (!rf) {
    return false;
  }
  if (rf.size() == 0) {
    rf.close();
    return true;
  }
  char hdr[48] = {};
  const size_t n = rf.readBytes(hdr, sizeof(hdr) - 1U);
  hdr[n] = '\0';
  rf.close();
  return (strncmp(hdr, P5_HEADER_PREFIX, strlen(P5_HEADER_PREFIX)) == 0);
}

}  // namespace

bool StorageLog_Init() {
  if (s_sd_mutex == nullptr) {
    s_sd_mutex = xSemaphoreCreateMutex();
  }
  SdLockGuard guard;
  if (!guard.ok()) {
    return false;
  }
  return mountSdMmc();
}

void StorageLog_Shutdown() {
  SdLockGuard guard;
  if (s_sd_ok) {
    SD_MMC.end();
    s_sd_ok = false;
    s_verified_p5_path[0] = '\0';
    s_verified_date[0] = '\0';
    Serial.println("[SD] Safely unmounted SD_MMC");
  }
}

bool StorageLog_AppendMinute(const MinuteReport_t &rec,
                             const char *ts_iso,
                             const char *date_ymd,
                             float gain_db,
                             bool marker,
                             uint32_t vbat_mv,
                             int rssi,
                             bool env_ok,
                             float temp_c,
                             float rh_pct) {
  SdLockGuard guard;
  if (!guard.ok()) {
    return false;
  }
  if (!s_sd_ok) {
    const uint32_t now_ms = millis();
    if ((now_ms - s_last_mount_try) < SD_REMOUNT_RETRY_MS || !mountSdMmc()) {
      return false;
    }
  }

  char path[48] = {};
  const char *safe_date = (date_ymd != nullptr && date_ymd[0] != '\0') ? date_ymd : "unsynced";
  if (strcmp(safe_date, s_verified_date) == 0 && s_verified_p5_path[0] != '\0') {
    snprintf(path, sizeof(path), "%s", s_verified_p5_path);
  } else {
    snprintf(path, sizeof(path), "%s/%s.csv", LOG_DIR_PATH, safe_date);

    if (!SD_MMC.exists(LOG_DIR_PATH)) {
      SD_MMC.mkdir(LOG_DIR_PATH);
    }

    // Protect legacy 56/67/72-column CSV files from mixed-schema appends on the same date
    if (strcmp(path, s_verified_p5_path) != 0 && SD_MMC.exists(path) && !isPhase5HeaderOrEmpty(path)) {
      snprintf(path, sizeof(path), "%s/%s_p5.csv", LOG_DIR_PATH, safe_date);
      if (strcmp(path, s_verified_p5_path) != 0 && SD_MMC.exists(path) && !isPhase5HeaderOrEmpty(path)) {
        snprintf(path, sizeof(path), "%s/%s_p5v2.csv", LOG_DIR_PATH, safe_date);
      }
      Serial.printf("[SD] Previous CSV header mismatch -> writing Phase 5 schema to %s\n", path);
    }
  }

  bool need_header = !SD_MMC.exists(path);
  File f = SD_MMC.open(path, FILE_APPEND);
  if (!f) {
    Serial.printf("[SD] Open failed for %s -> marking sd_ok=false\n", path);
    s_sd_ok = false;
    return false;
  }

  if (!need_header && f.size() == 0) {
    need_header = true;
  }

  if (need_header) {
    if (f.println(CSV_HEADER) == 0) {
      Serial.printf("[SD] Header write failed for %s\n", path);
      f.close();
      s_sd_ok = false;
      return false;
    }
  }

  char row[1280];
  size_t pos = 0;
  const char *safe_ts = (ts_iso != nullptr && ts_iso[0] != '\0') ? ts_iso : "null";
  const char *hf_band = (rec.hf_peak_band < OCTAVE_BAND_COUNT) ? OCTAVE_BAND_LABELS[rec.hf_peak_band] : "4k";

  bool ok = appendFmt(row, sizeof(row), &pos,
                      "%s,%lu,%s,%.2f,%.1f,%u,%.1f,%.1f,%.1f,%.1f,%.1f,%.1f,%.1f,%lu,%u,%u,%u,%s,%.1f",
                      safe_ts,
                      static_cast<unsigned long>(rec.uptime_s),
                      rec.calibrated ? "dBSPL" : "dBFS",
                      rec.calibrated ? rec.cal_offset_db : 0.0f,
                      gain_db,
                      marker ? 1U : 0U,
                      rec.bb_leq,
                      rec.bb_l90,
                      rec.bb_peak,
                      rec.laeq,
                      rec.la90,
                      rec.laf_max,
                      rec.las_max,
                      static_cast<unsigned long>(rec.clips),
                      rec.overload ? 1U : 0U,
                      rec.underrange ? 1U : 0U,
                      rec.hf_alert ? 1U : 0U,
                      hf_band,
                      rec.hf_prom_db);

  for (uint8_t b = 0; ok && b < OCTAVE_BAND_COUNT; ++b) {
    ok = appendFmt(row, sizeof(row), &pos, ",%.1f", rec.oct_leq[b]);
  }
  for (uint8_t b = 0; ok && b < OCTAVE_BAND_COUNT; ++b) {
    ok = appendFmt(row, sizeof(row), &pos, ",%.1f", rec.oct_l90[b]);
  }
  if (ok) {
    if (env_ok && isfinite(temp_c) && isfinite(rh_pct)) {
      ok = appendFmt(row, sizeof(row), &pos, ",%lu,%d,%.1f,%.1f",
                     static_cast<unsigned long>(vbat_mv),
                     rssi,
                     temp_c,
                     rh_pct);
    } else {
      ok = appendFmt(row, sizeof(row), &pos, ",%lu,%d,,",
                     static_cast<unsigned long>(vbat_mv),
                     rssi);
    }
  }

  if (!ok || f.println(row) == 0) {
    Serial.printf("[SD] Row format/write failed for %s\n", path);
    f.close();
    s_sd_ok = false;
    return false;
  }

  f.flush();
  const uint32_t new_size = static_cast<uint32_t>(f.size());
  f.close();

  snprintf(s_verified_p5_path, sizeof(s_verified_p5_path), "%s", path);
  snprintf(s_verified_date, sizeof(s_verified_date), "%s", safe_date);
  snprintf(s_last_path, sizeof(s_last_path), "%s", path);
  s_last_file_bytes = new_size;
  Serial.printf("[SD] Appended %s (bytes=%lu%s)\n",
                s_last_path,
                static_cast<unsigned long>(s_last_file_bytes),
                need_header ? ", new file+header" : "");
  return true;
}

bool StorageLog_IsOk() {
  return s_sd_ok;
}

const char *StorageLog_GetLastFilePath() {
  return s_last_path;
}

uint32_t StorageLog_GetLastFileBytes() {
  return s_last_file_bytes;
}

size_t StorageLog_ListCsvFiles(StorageLogFileInfo_t *out_files, size_t max_files) {
  if (out_files == nullptr || max_files == 0) {
    return 0;
  }
  SdLockGuard guard(pdMS_TO_TICKS(2000));
  if (!guard.ok() || !s_sd_ok) {
    return 0;
  }

  File dir = SD_MMC.open(LOG_DIR_PATH);
  if (!dir || !dir.isDirectory()) {
    if (dir) dir.close();
    return 0;
  }

  // Keep up to 32 CSV entries in local stack, sort descending by filename (newest YYYY-MM-DD first)
  constexpr size_t MAX_SCAN = 32;
  StorageLogFileInfo_t tmp[MAX_SCAN];
  size_t found = 0;

  File entry = dir.openNextFile();
  while (entry) {
    if (!entry.isDirectory()) {
      const char *raw_name = entry.name();
      const char *base = raw_name;
      if (base != nullptr) {
        const char *slash = strrchr(base, '/');
        if (slash != nullptr) {
          base = slash + 1;
        }
        const size_t nlen = strlen(base);
        const uint32_t sz = static_cast<uint32_t>(entry.size());
        // Skip hidden/OS metadata files (e.g. macOS "._2026-12-19.csv") and require alphanumeric start
        if (sz > 0 && nlen > 4 && nlen < sizeof(tmp[0].name) &&
            isalnum(static_cast<unsigned char>(base[0])) &&
            strcasecmp(base + (nlen - 4), ".csv") == 0) {
          if (found < MAX_SCAN) {
            snprintf(tmp[found].name, sizeof(tmp[found].name), "%s", base);
            tmp[found].size_bytes = sz;
            found++;
          } else {
            // Replace lexicographically oldest entry if this one is newer
            size_t oldest = 0;
            for (size_t i = 1; i < MAX_SCAN; ++i) {
              if (strcmp(tmp[i].name, tmp[oldest].name) < 0) {
                oldest = i;
              }
            }
            if (strcmp(base, tmp[oldest].name) > 0) {
              snprintf(tmp[oldest].name, sizeof(tmp[oldest].name), "%s", base);
              tmp[oldest].size_bytes = sz;
            }
          }
        }
      }
    }
    entry.close();
    entry = dir.openNextFile();
  }
  dir.close();

  // Sort descending (newest date first)
  for (size_t i = 0; i < found; ++i) {
    for (size_t j = i + 1; j < found; ++j) {
      if (strcmp(tmp[j].name, tmp[i].name) > 0) {
        const StorageLogFileInfo_t swap_item = tmp[i];
        tmp[i] = tmp[j];
        tmp[j] = swap_item;
      }
    }
  }

  const size_t count = (found < max_files) ? found : max_files;
  for (size_t i = 0; i < count; ++i) {
    out_files[i] = tmp[i];
  }
  return count;
}

int StorageLog_ReadChunkLineAligned(const char *filename,
                                    uint32_t offset,
                                    uint8_t *out_buf,
                                    size_t max_bytes,
                                    uint32_t *out_total_size) {
  if (filename == nullptr || filename[0] == '\0' || out_buf == nullptr || max_bytes == 0) {
    return -1;
  }
  if (strchr(filename, '/') != nullptr || strstr(filename, "..") != nullptr) {
    return -1;
  }

  SdLockGuard guard(pdMS_TO_TICKS(2000));
  if (!guard.ok() || !s_sd_ok) {
    return -1;
  }

  char path[64];
  snprintf(path, sizeof(path), "%s/%s", LOG_DIR_PATH, filename);
  File f = SD_MMC.open(path, FILE_READ);
  if (!f) {
    return -1;
  }

  const uint32_t total = static_cast<uint32_t>(f.size());
  if (out_total_size != nullptr) {
    *out_total_size = total;
  }
  if (offset >= total) {
    f.close();
    return 0;
  }

  if (!f.seek(offset)) {
    f.close();
    return -1;
  }

  const size_t remaining = static_cast<size_t>(total - offset);
  const size_t want = (remaining < max_bytes) ? remaining : max_bytes;
  const size_t nread = f.read(out_buf, want);
  f.close();

  if (nread == 0) {
    return 0;
  }

  // If more bytes follow in the file, trim chunk back to the last '\n' so every POST is line-aligned
  if (offset + nread < total) {
    for (size_t i = nread; i > 0; --i) {
      if (out_buf[i - 1] == '\n') {
        return static_cast<int>(i);
      }
    }
  }
  return static_cast<int>(nread);
}
