#pragma once

#include <Arduino.h>
#include "dsp_octave.h"

// ============================================================================
// Phase 3/5: MicroSD Daily Rotating 75-Column CSV Logger (SD_MMC 1-bit mode)
// Reference: reference/examples/arduino/examples/06_SD_Card/sdcard_bsp.cpp
// ============================================================================

typedef struct {
  char     name[40];       // Basename inside /logs/ (e.g. "2026-12-19.csv")
  uint32_t size_bytes;
} StorageLogFileInfo_t;

bool StorageLog_Init();

bool StorageLog_AppendMinute(const MinuteReport_t &rec,
                             const char *ts_iso,
                             const char *date_ymd,
                             float gain_db,
                             bool marker,
                             uint32_t vbat_mv,
                             int rssi,
                             bool env_ok,
                             float temp_c,
                             float rh_pct);

void StorageLog_Shutdown();
bool StorageLog_IsOk();
const char *StorageLog_GetLastFilePath();
uint32_t StorageLog_GetLastFileBytes();

// Thread-safe (mutex-guarded) SD read helpers for Phase 6 Batch CSV Sync
size_t StorageLog_ListCsvFiles(StorageLogFileInfo_t *out_files, size_t max_files);
int StorageLog_ReadChunkLineAligned(const char *filename,
                                    uint32_t offset,
                                    uint8_t *out_buf,
                                    size_t max_bytes,
                                    uint32_t *out_total_size);
