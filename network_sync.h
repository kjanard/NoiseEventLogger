#pragma once

#include <Arduino.h>

// ============================================================================
// Phase 3/6: Non-Blocking Wi-Fi Manager, Live HTTP Queue & Incremental CSV Sync
// ============================================================================

typedef enum {
  HTTP_STATE_DISABLED = 0,  // Neither INGEST_URL nor BATCH_SYNC_URL configured
  HTTP_STATE_IDLE     = 1,  // Configured, waiting for next record or sync cycle
  HTTP_STATE_OK       = 2,  // Last POST / Batch Sync succeeded (2xx)
  HTTP_STATE_ERR      = 3,  // Last POST / Batch Sync failed
  HTTP_STATE_SYNCING  = 4   // Phase 6: Active incremental CSV upload in progress
} HttpSyncState_t;

bool NetworkSync_Init();
void NetworkSync_Poll();
void NetworkSync_Shutdown();
bool NetworkSync_EnqueueJson(const char *json_payload);

// Phase 6: Battery-friendly Incremental Batch CSV Sync API
void NetworkSync_UpdateBatteryMv(uint32_t vbat_mv);
bool NetworkSync_RequestBatchSync(const char *reason);
void NetworkSync_PrintSyncStatus();
bool NetworkSync_IsBatchSyncConfigured();

bool NetworkSync_IsWifiConfigured();
bool NetworkSync_IsWifiConnected();
bool NetworkSync_IsWifiSleeping();
int  NetworkSync_GetRssi();
bool NetworkSync_IsHttpConfigured();
HttpSyncState_t NetworkSync_GetHttpState();
int  NetworkSync_GetLastHttpCode();
size_t NetworkSync_GetQueuedCount();
