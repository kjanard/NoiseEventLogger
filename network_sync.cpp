#include "network_sync.h"
#include "config.h"
#include "rtc_time.h"
#include "storage_log.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

#ifndef BATCH_SYNC_URL
#define BATCH_SYNC_URL ""
#endif
#ifndef BATCH_SYNC_TOKEN
#define BATCH_SYNC_TOKEN ""
#endif

#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <atomic>
#include <ctype.h>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace {

struct JsonSlot {
  char payload[HTTP_JSON_SLOT_SIZE];
};

enum WifiSmState {
  WIFI_SM_DISABLED = 0,
  WIFI_SM_CONNECTING,
  WIFI_SM_CONNECTED,
  WIFI_SM_BACKOFF,
  WIFI_SM_NTP_SLEEP
};

constexpr uint32_t    HTTP_POST_TASK_STACK  = 8192;
constexpr UBaseType_t HTTP_POST_TASK_PRIO   = 1;
constexpr uint32_t    BATCH_SYNC_TASK_STACK = 10240;  // Peak usage ~5.4 KB; leaves ~4.8 KB headroom while saving 6 KB SRAM
constexpr UBaseType_t BATCH_SYNC_TASK_PRIO  = 1;

JsonSlot         *s_http_ring         = nullptr;
size_t            s_ring_head         = 0;
size_t            s_ring_tail         = 0;
size_t            s_ring_count        = 0;
uint32_t          s_ring_head_seq     = 0;
SemaphoreHandle_t s_http_mutex        = nullptr;
TaskHandle_t      s_http_task_handle  = nullptr;
char             *s_http_tx_buf       = nullptr;

// Zero-heap-allocation Stream sink for small JSON API responses (avoids Arduino String fragmentation)
class FixedResponseStream : public Stream {
 public:
  FixedResponseStream(char *buf, size_t cap) : buf_(buf), cap_(cap), len_(0) {
    if (buf_ != nullptr && cap_ > 0) {
      buf_[0] = '\0';
    }
  }
  size_t write(uint8_t b) override {
    if (buf_ != nullptr && cap_ > 1 && len_ < (cap_ - 1U)) {
      buf_[len_++] = static_cast<char>(b);
      buf_[len_] = '\0';
    }
    return 1;
  }
  size_t write(const uint8_t *data, size_t size) override {
    if (data == nullptr || size == 0) return 0;
    if (buf_ != nullptr && cap_ > 1 && len_ < (cap_ - 1U)) {
      const size_t avail = (cap_ - 1U) - len_;
      const size_t copy_n = (size < avail) ? size : avail;
      memcpy(buf_ + len_, data, copy_n);
      len_ += copy_n;
      buf_[len_] = '\0';
    }
    return size;
  }
  int available() override { return 0; }
  int read() override { return -1; }
  int peek() override { return -1; }
  void flush() override {}
  const char *c_str() const { return (buf_ != nullptr) ? buf_ : ""; }
  size_t length() const { return len_; }

 private:
  char  *buf_;
  size_t cap_;
  size_t len_;
};

struct SyncedFileCacheEntry {
  char     name[40];
  uint32_t synced_bytes;
};

// Phase 6: Incremental Batch CSV Sync state
TaskHandle_t         s_batch_task_handle = nullptr;
uint8_t             *s_batch_chunk_buf   = nullptr;
bool                 s_batch_enabled     = false;
uint32_t             s_last_batch_ms     = 0;
uint32_t             s_last_ntp_wake_ms  = 0;
bool                 s_wifi_need_ntp     = true;
SyncedFileCacheEntry s_synced_cache[BATCH_SYNC_MAX_FILES_PER_RUN] = {};
char                 s_batch_resp_buf[256];

std::atomic<bool>     s_batch_stop_req{false};
std::atomic<bool>     s_batch_stopped{true};
std::atomic<bool>     s_batch_pending{false};
std::atomic<bool>     s_batch_running{false};
std::atomic<bool>     s_batch_force_full_scan{false};
std::atomic<uint8_t>  s_batch_fail_streak{0U};
std::atomic<uint32_t> s_latest_vbat_mv{4000U};
std::atomic<uint32_t> s_batch_total_bytes{0U};
std::atomic<uint32_t> s_batch_last_ok_ms{0U};
std::atomic<uint32_t> s_batch_files_ok{0U};

WifiSmState       s_wifi_state        = WIFI_SM_DISABLED;
uint32_t          s_wifi_state_ts_ms  = 0;
uint32_t          s_backoff_ms        = WIFI_BACKOFF_MIN_MS;
uint32_t          s_ntp_sync_count_seen = 0;

std::atomic<bool>            s_wifi_connected{false};
std::atomic<HttpSyncState_t> s_http_state{HTTP_STATE_DISABLED};
std::atomic<int>             s_last_http_code{0};
std::atomic<size_t>          s_queued_count{0};
std::atomic<bool>            s_http_stop_req{false};
std::atomic<bool>            s_http_stopped{true};

uint32_t          s_last_http_try_ms  = 0;
bool              s_inited            = false;

bool hasStr(const char *s) {
  return (s != nullptr && s[0] != '\0');
}

bool isHttpsUrl(const char *url) {
  return (url != nullptr && strncmp(url, "https://", 8) == 0);
}

const char *activeBatchToken() {
  if (hasStr(BATCH_SYNC_TOKEN)) {
    return BATCH_SYNC_TOKEN;
  }
  return INGEST_AUTH_TOKEN;
}

bool isChargingOrUsbPower(uint32_t vbat_mv) {
  // < 2500 mV => USB-powered with battery switch OFF; >= 4120 mV => charging / full on USB or powerbank
  return (vbat_mv < LOW_BAT_MIN_PRESENT_MV) || (vbat_mv >= BATCH_SYNC_CHARGE_VBAT_MV);
}

void configureTlsClient(WiFiClientSecure &tls_client) {
  tls_client.setHandshakeTimeout(BATCH_SYNC_HTTP_TIMEOUT_MS / 1000UL);
  tls_client.setConnectionTimeout(BATCH_SYNC_HTTP_TIMEOUT_MS);
#ifdef INGEST_ROOT_CA
  if (hasStr(INGEST_ROOT_CA)) {
    tls_client.setCACert(INGEST_ROOT_CA);
  } else {
    tls_client.setInsecure();
  }
#else
  tls_client.setInsecure();
#endif
}

bool isFileCachedSynced(const char *filename, uint32_t size_bytes) {
  if (filename == nullptr || filename[0] == '\0') return false;
  for (size_t i = 0; i < BATCH_SYNC_MAX_FILES_PER_RUN; ++i) {
    if (s_synced_cache[i].name[0] != '\0' && strcmp(s_synced_cache[i].name, filename) == 0) {
      return (size_bytes <= s_synced_cache[i].synced_bytes);
    }
  }
  return false;
}

void updateSyncedCache(const char *filename, uint32_t synced_bytes) {
  if (filename == nullptr || filename[0] == '\0') return;
  size_t empty_slot = BATCH_SYNC_MAX_FILES_PER_RUN;
  size_t oldest_slot = 0;
  for (size_t i = 0; i < BATCH_SYNC_MAX_FILES_PER_RUN; ++i) {
    if (s_synced_cache[i].name[0] != '\0' && strcmp(s_synced_cache[i].name, filename) == 0) {
      if (synced_bytes > s_synced_cache[i].synced_bytes) {
        s_synced_cache[i].synced_bytes = synced_bytes;
      }
      return;
    }
    if (s_synced_cache[i].name[0] == '\0' && empty_slot == BATCH_SYNC_MAX_FILES_PER_RUN) {
      empty_slot = i;
    } else if (s_synced_cache[i].name[0] != '\0' &&
               strcmp(s_synced_cache[i].name, s_synced_cache[oldest_slot].name) < 0) {
      oldest_slot = i;
    }
  }
  const size_t dst = (empty_slot < BATCH_SYNC_MAX_FILES_PER_RUN) ? empty_slot : oldest_slot;
  snprintf(s_synced_cache[dst].name, sizeof(s_synced_cache[dst].name), "%s", filename);
  s_synced_cache[dst].synced_bytes = synced_bytes;
}

void clearSyncedCache() {
  memset(s_synced_cache, 0, sizeof(s_synced_cache));
}

bool parseJsonUint32(const char *json, const char *key, uint32_t *out_val) {
  if (json == nullptr || key == nullptr || out_val == nullptr) {
    return false;
  }
  char pattern[48];
  snprintf(pattern, sizeof(pattern), "\"%s\"", key);
  const char *p = strstr(json, pattern);
  if (p == nullptr) {
    return false;
  }
  p += strlen(pattern);
  while (*p != '\0' && (*p == ' ' || *p == '\t' || *p == ':')) {
    ++p;
  }
  if (!isdigit(static_cast<unsigned char>(*p))) {
    return false;
  }
  char *endptr = nullptr;
  const unsigned long val = strtoul(p, &endptr, 10);
  if (endptr == p) {
    return false;
  }
  *out_val = static_cast<uint32_t>(val);
  return true;
}

void powerDownWifiRadio() {
  s_wifi_connected.store(false, std::memory_order_release);
  WiFi.disconnect(true, false);
  WiFi.mode(WIFI_OFF);
}

void startWifiAttempt(bool run_ntp) {
  s_wifi_connected.store(false, std::memory_order_release);
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);  // Re-apply after WIFI_OFF so Modem-Sleep does not stall TLS
  WiFi.disconnect(false, false);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  s_wifi_state = WIFI_SM_CONNECTING;
  s_wifi_state_ts_ms = millis();
  s_wifi_need_ntp = run_ntp;
  s_ntp_sync_count_seen = RtcTime_GetNtpSyncCount();
  Serial.printf("[WiFi] Connecting (non-blocking, ntp=%u)...\n", run_ntp ? 1U : 0U);
}

bool peekHttpSlot(char *out_buf, size_t out_cap, uint32_t *out_seq) {
  if (s_http_ring == nullptr || s_http_mutex == nullptr || out_buf == nullptr || out_seq == nullptr) {
    return false;
  }
  bool got = false;
  if (xSemaphoreTake(s_http_mutex, pdMS_TO_TICKS(100)) == pdTRUE) {
    if (s_ring_count > 0) {
      snprintf(out_buf, out_cap, "%s", s_http_ring[s_ring_head].payload);
      *out_seq = s_ring_head_seq;
      got = true;
    }
    xSemaphoreGive(s_http_mutex);
  }
  return got;
}

size_t popHttpSlotIfSeq(uint32_t expected_seq) {
  size_t remaining = s_queued_count.load(std::memory_order_relaxed);
  if (s_http_ring == nullptr || s_http_mutex == nullptr) {
    return remaining;
  }
  if (xSemaphoreTake(s_http_mutex, pdMS_TO_TICKS(100)) == pdTRUE) {
    if (s_ring_count > 0 && s_ring_head_seq == expected_seq) {
      s_ring_head = (s_ring_head + 1U) % HTTP_QUEUE_DEPTH;
      s_ring_count--;
      s_ring_head_seq++;
      s_queued_count.store(s_ring_count, std::memory_order_relaxed);
    }
    remaining = s_ring_count;
    xSemaphoreGive(s_http_mutex);
  }
  return remaining;
}

void processOneHttpPost() {
  if (!hasStr(INGEST_URL) || !s_wifi_connected.load(std::memory_order_acquire)) {
    return;
  }
  if (s_queued_count.load(std::memory_order_relaxed) == 0) {
    return;
  }

  const uint32_t now_ms = millis();
  if (s_http_state.load(std::memory_order_relaxed) == HTTP_STATE_ERR &&
      (now_ms - s_last_http_try_ms) < HTTP_RETRY_INTERVAL_MS) {
    return;
  }

  uint32_t slot_seq = 0;
  if (s_http_tx_buf == nullptr || !peekHttpSlot(s_http_tx_buf, HTTP_JSON_SLOT_SIZE, &slot_seq)) {
    return;
  }
  s_last_http_try_ms = now_ms;

  HTTPClient http;
  WiFiClientSecure tls_client;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);

  bool begun = false;
  if (isHttpsUrl(INGEST_URL)) {
    configureTlsClient(tls_client);
    begun = http.begin(tls_client, INGEST_URL);
  } else {
    begun = http.begin(INGEST_URL);
  }

  if (!begun) {
    s_last_http_code.store(-1, std::memory_order_relaxed);
    s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
    Serial.println("[HTTP] http.begin() failed");
    return;
  }

  http.addHeader("Content-Type", "application/json");
  if (hasStr(INGEST_AUTH_TOKEN)) {
    char auth_hdr[192];
    snprintf(auth_hdr, sizeof(auth_hdr), "Bearer %s", INGEST_AUTH_TOKEN);
    http.addHeader("Authorization", auth_hdr);
  }

  const int code = http.POST(reinterpret_cast<uint8_t *>(s_http_tx_buf), strlen(s_http_tx_buf));
  http.end();

  s_last_http_code.store(code, std::memory_order_relaxed);
  if (code >= 200 && code < 300) {
    const size_t rem = popHttpSlotIfSeq(slot_seq);
    s_http_state.store(HTTP_STATE_OK, std::memory_order_relaxed);
    Serial.printf("[HTTP] POST OK (code=%d, remaining=%u)\n", code, static_cast<unsigned>(rem));
  } else if (code >= 400 && code < 500 && code != 408 && code != 429) {
    const size_t rem = popHttpSlotIfSeq(slot_seq);
    s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
    Serial.printf("[HTTP] POST permanently rejected (code=%d) -> dropped (remaining=%u)\n",
                  code,
                  static_cast<unsigned>(rem));
  } else {
    s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
    Serial.printf("[HTTP] POST failed (code=%d, queued=%u)\n",
                  code,
                  static_cast<unsigned>(s_queued_count.load(std::memory_order_relaxed)));
  }
}

void HttpPostTask(void *arg) {
  (void)arg;
  while (!s_http_stop_req.load(std::memory_order_acquire)) {
    processOneHttpPost();
    vTaskDelay(pdMS_TO_TICKS(200));
  }
  s_http_stopped.store(true, std::memory_order_release);
  vTaskDelete(nullptr);
}

// --- Phase 6: Incremental Byte-Offset CSV Batch Sync Helpers ---

bool beginBatchHttp(HTTPClient &http, WiFiClientSecure &tls_client, const char *url) {
  http.setReuse(true);
  http.setConnectTimeout(BATCH_SYNC_HTTP_TIMEOUT_MS);
  http.setTimeout(BATCH_SYNC_HTTP_TIMEOUT_MS);
  http.setUserAgent("NoiseEventLogger-ESP32/0.6");
  if (isHttpsUrl(url)) {
    configureTlsClient(tls_client);
    return http.begin(tls_client, url);
  }
  return http.begin(url);
}

void resetBatchConnection(HTTPClient &http, WiFiClientSecure &tls_client) {
  http.end();
  tls_client.stop();
}

void addBatchAuthHeaders(HTTPClient &http) {
  const char *tok = activeBatchToken();
  if (hasStr(tok)) {
    char auth_hdr[192];
    snprintf(auth_hdr, sizeof(auth_hdr), "Bearer %s", tok);
    http.addHeader("Authorization", auth_hdr);
    http.addHeader("X-Sync-Token", tok);
  }
}

bool queryServerFileBytes(HTTPClient &http,
                          WiFiClientSecure &tls_client,
                          const char *filename,
                          uint32_t *out_server_bytes,
                          int *out_http_code) {
  char url[416];
  const char sep = (strchr(BATCH_SYNC_URL, '?') != nullptr) ? '&' : '?';
  const int n = snprintf(url, sizeof(url), "%s%cdevice=%s&file=%.39s", BATCH_SYNC_URL, sep, DEVICE_ID, filename);
  if (n <= 0 || static_cast<size_t>(n) >= sizeof(url)) {
    if (out_http_code != nullptr) *out_http_code = -1;
    return false;
  }

  for (uint8_t attempt = 0; attempt < 3U; ++attempt) {
    if (s_batch_stop_req.load(std::memory_order_acquire) || !s_wifi_connected.load(std::memory_order_acquire)) {
      if (out_http_code != nullptr) *out_http_code = -1;
      return false;
    }

    if (!beginBatchHttp(http, tls_client, url)) {
      resetBatchConnection(http, tls_client);
      if (out_http_code != nullptr) *out_http_code = -1;
      vTaskDelay(pdMS_TO_TICKS(800));
      continue;
    }
    addBatchAuthHeaders(http);

    const int code = http.GET();
    FixedResponseStream resp_sink(s_batch_resp_buf, sizeof(s_batch_resp_buf));
    if (code == 200) {
      http.writeToStream(&resp_sink);
    }
    http.end();  // Keeps underlying TLS socket alive when setReuse(true) and server sends keep-alive

    if (out_http_code != nullptr) {
      *out_http_code = code;
    }
    if (code == 200) {
      return parseJsonUint32(resp_sink.c_str(), "server_bytes", out_server_bytes);
    }
    if (code < 0 && isHttpsUrl(url)) {
      char tls_err[96] = {};
      const int err_code = tls_client.lastError(tls_err, sizeof(tls_err));
      Serial.printf("[Sync] GET %s HTTP=%d tls_err=%d (%s)\n", filename, code, err_code, tls_err);
    }
    if (code >= 400 && code < 500 && code != 408 && code != 429) {
      resetBatchConnection(http, tls_client);
      return false;  // Permanent client/auth error
    }
    // Transient socket/TLS/5xx failure: drop socket and reconnect cleanly
    resetBatchConnection(http, tls_client);
    vTaskDelay(pdMS_TO_TICKS(1000));
  }
  return false;
}

bool uploadSingleCsvFile(HTTPClient &http,
                         WiFiClientSecure &tls_client,
                         const StorageLogFileInfo_t &finfo,
                         uint32_t *out_sent_bytes,
                         int *out_last_code) {
  if (out_sent_bytes != nullptr) *out_sent_bytes = 0;

  uint32_t server_bytes = 0;
  int code = 0;
  if (!queryServerFileBytes(http, tls_client, finfo.name, &server_bytes, &code)) {
    if (out_last_code != nullptr) *out_last_code = code;
    Serial.printf("[Sync] Query failed for %s (HTTP %d)\n", finfo.name, code);
    return false;
  }
  if (out_last_code != nullptr) *out_last_code = code;

  if (server_bytes >= finfo.size_bytes) {
    updateSyncedCache(finfo.name, server_bytes);
    return true;  // Already fully synced
  }

  uint32_t offset = server_bytes;
  uint32_t total_sent = 0;
  uint8_t conflict_retries = 0;
  uint8_t transport_retries = 0;

  while (!s_batch_stop_req.load(std::memory_order_acquire) &&
         s_wifi_connected.load(std::memory_order_acquire)) {
    uint32_t current_size = finfo.size_bytes;
    const int nread = StorageLog_ReadChunkLineAligned(finfo.name,
                                                      offset,
                                                      s_batch_chunk_buf,
                                                      BATCH_SYNC_CHUNK_BYTES,
                                                      &current_size);
    if (nread < 0) {
      Serial.printf("[Sync] SD read error on %s @ %lu\n", finfo.name, static_cast<unsigned long>(offset));
      return false;
    }
    if (nread == 0) {
      updateSyncedCache(finfo.name, offset);
      break;
    }

    if (!beginBatchHttp(http, tls_client, BATCH_SYNC_URL)) {
      resetBatchConnection(http, tls_client);
      if (++transport_retries <= 3U) {
        vTaskDelay(pdMS_TO_TICKS(1000));
        continue;
      }
      if (out_last_code != nullptr) *out_last_code = -1;
      return false;
    }

    http.addHeader("Content-Type", "text/csv");
    http.addHeader("X-Device-Id", DEVICE_ID);
    http.addHeader("X-Log-File", finfo.name);
    char off_str[20];
    snprintf(off_str, sizeof(off_str), "%lu", static_cast<unsigned long>(offset));
    http.addHeader("X-Byte-Offset", off_str);
    addBatchAuthHeaders(http);

    const int post_code = http.POST(s_batch_chunk_buf, static_cast<size_t>(nread));
    FixedResponseStream resp_sink(s_batch_resp_buf, sizeof(s_batch_resp_buf));
    if (post_code == 200 || post_code == 409) {
      http.writeToStream(&resp_sink);
    }
    http.end();

    if (out_last_code != nullptr) *out_last_code = post_code;
    s_last_http_code.store(post_code, std::memory_order_relaxed);

    if (post_code >= 200 && post_code < 300) {
      uint32_t new_srv = offset + static_cast<uint32_t>(nread);
      parseJsonUint32(resp_sink.c_str(), "server_bytes", &new_srv);
      offset = new_srv;
      total_sent += static_cast<uint32_t>(nread);
      transport_retries = 0;
      if (offset >= current_size) {
        updateSyncedCache(finfo.name, offset);
        break;
      }
      vTaskDelay(pdMS_TO_TICKS(120));  // Gentle pacing over persistent Keep-Alive TLS
    } else if (post_code == 409 && conflict_retries < 3U) {
      uint32_t actual_srv = 0;
      if (parseJsonUint32(resp_sink.c_str(), "server_bytes", &actual_srv)) {
        Serial.printf("[Sync] 409 offset resync on %s: %lu -> %lu\n",
                      finfo.name,
                      static_cast<unsigned long>(offset),
                      static_cast<unsigned long>(actual_srv));
        offset = actual_srv;
        conflict_retries++;
        transport_retries = 0;
        if (offset >= current_size) {
          updateSyncedCache(finfo.name, offset);
          break;
        }
      } else {
        resetBatchConnection(http, tls_client);
        return false;
      }
    } else if ((post_code < 0 || post_code == 408 || post_code == 429 || post_code >= 500) &&
               transport_retries < 3U) {
      transport_retries++;
      Serial.printf("[Sync] Transient HTTP %d on %s @ %lu -> reconnecting (%u/3)\n",
                    post_code,
                    finfo.name,
                    static_cast<unsigned long>(offset),
                    static_cast<unsigned>(transport_retries));
      resetBatchConnection(http, tls_client);
      vTaskDelay(pdMS_TO_TICKS(1200));
    } else {
      Serial.printf("[Sync] POST failed for %s @ %lu (HTTP %d)\n",
                    finfo.name,
                    static_cast<unsigned long>(offset),
                    post_code);
      resetBatchConnection(http, tls_client);
      return false;
    }
  }

  if (out_sent_bytes != nullptr) {
    *out_sent_bytes = total_sent;
  }
  return !s_batch_stop_req.load(std::memory_order_acquire) && s_wifi_connected.load(std::memory_order_acquire);
}

void runBatchSyncPass() {
  if (!s_batch_enabled || s_batch_chunk_buf == nullptr) {
    s_batch_pending.store(false, std::memory_order_release);
    return;
  }

  s_batch_running.store(true, std::memory_order_release);
  s_http_state.store(HTTP_STATE_SYNCING, std::memory_order_relaxed);

  if (s_batch_force_full_scan.exchange(false, std::memory_order_acq_rel)) {
    clearSyncedCache();
  }

  StorageLogFileInfo_t files[BATCH_SYNC_MAX_FILES_PER_RUN];
  const size_t n_files = StorageLog_ListCsvFiles(files, BATCH_SYNC_MAX_FILES_PER_RUN);
  if (n_files == 0) {
    Serial.println("[Sync] No CSV logs found on SD (nothing to upload)");
    s_http_state.store(HTTP_STATE_OK, std::memory_order_relaxed);
    s_batch_last_ok_ms.store(millis(), std::memory_order_relaxed);
    s_batch_pending.store(false, std::memory_order_release);
    s_batch_running.store(false, std::memory_order_release);
    return;
  }

  // Count how many files actually grew since last verified sync (skips unchanged older days)
  size_t need_check = 0;
  for (size_t i = 0; i < n_files; ++i) {
    if (!isFileCachedSynced(files[i].name, files[i].size_bytes)) {
      need_check++;
    }
  }
  if (need_check == 0) {
    Serial.printf("[Sync] All %u newest CSV file(s) already up-to-date (cache hit, 0 TLS calls)\n",
                  static_cast<unsigned>(n_files));
    s_batch_fail_streak.store(0U, std::memory_order_relaxed);
    s_batch_files_ok.store(static_cast<uint32_t>(n_files), std::memory_order_relaxed);
    s_batch_last_ok_ms.store(millis(), std::memory_order_relaxed);
    s_http_state.store(HTTP_STATE_OK, std::memory_order_relaxed);
    s_batch_pending.store(false, std::memory_order_release);
    s_batch_running.store(false, std::memory_order_release);
    return;
  }

  bool all_ok = true;
  uint32_t pass_bytes = 0;
  uint32_t pass_files = 0;
  int last_code = 200;

  Serial.printf("[Sync] Starting incremental batch sync (%u/%u changed CSV file(s), Keep-Alive TLS)...\n",
                static_cast<unsigned>(need_check),
                static_cast<unsigned>(n_files));

  // Single reusable HTTPClient + WiFiClientSecure across changed files & chunks in this pass
  HTTPClient http;
  WiFiClientSecure tls_client;

  for (size_t i = 0; i < n_files; ++i) {
    if (s_batch_stop_req.load(std::memory_order_acquire) || !s_wifi_connected.load(std::memory_order_acquire)) {
      all_ok = false;
      break;
    }
    if (isFileCachedSynced(files[i].name, files[i].size_bytes)) {
      pass_files++;
      continue;
    }
    uint32_t sent = 0;
    int fcode = 0;
    const bool ok = uploadSingleCsvFile(http, tls_client, files[i], &sent, &fcode);
    last_code = fcode;
    if (ok) {
      pass_bytes += sent;
      pass_files++;
      if (sent > 0) {
        Serial.printf("[Sync] %s: +%lu B synced (total %lu B)\n",
                      files[i].name,
                      static_cast<unsigned long>(sent),
                      static_cast<unsigned long>(files[i].size_bytes));
      }
    } else {
      all_ok = false;
      if (fcode == 401 || fcode == 403) {
        Serial.println("[Sync] Auth rejected (401/403) -> check BATCH_SYNC_TOKEN in secrets.h");
        break;
      }
    }
  }

  resetBatchConnection(http, tls_client);

  s_last_http_code.store(last_code, std::memory_order_relaxed);
  const UBaseType_t stack_hwm_bytes = uxTaskGetStackHighWaterMark(nullptr) * sizeof(StackType_t);
  const size_t int_free = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  const size_t int_blk  = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  if (all_ok) {
    s_batch_fail_streak.store(0U, std::memory_order_relaxed);
    s_batch_total_bytes.fetch_add(pass_bytes, std::memory_order_relaxed);
    s_batch_files_ok.store(pass_files, std::memory_order_relaxed);
    s_batch_last_ok_ms.store(millis(), std::memory_order_relaxed);
    s_http_state.store(HTTP_STATE_OK, std::memory_order_relaxed);
    s_batch_pending.store(false, std::memory_order_release);
    Serial.printf("[Sync] Batch sync OK | files=%lu | uploaded=%lu B | total=%lu B | stack=%lu B | int=%u/%u B\n",
                  static_cast<unsigned long>(pass_files),
                  static_cast<unsigned long>(pass_bytes),
                  static_cast<unsigned long>(s_batch_total_bytes.load(std::memory_order_relaxed)),
                  static_cast<unsigned long>(stack_hwm_bytes),
                  static_cast<unsigned>(int_blk),
                  static_cast<unsigned>(int_free));
  } else {
    s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
    const uint8_t fails = static_cast<uint8_t>(s_batch_fail_streak.fetch_add(1U, std::memory_order_relaxed) + 1U);
    const bool permanent_auth = (last_code == 401 || last_code == 403);
    if (permanent_auth || fails >= 2U) {
      // Stop retrying until next scheduled cycle (or manual trigger) to protect 18650 battery
      s_batch_pending.store(false, std::memory_order_release);
      Serial.printf("[Sync] Batch sync stopped (HTTP=%d, attempts=%u, uploaded=%lu B, int=%u/%u B) -> next cycle\n",
                    last_code,
                    static_cast<unsigned>(fails),
                    static_cast<unsigned long>(pass_bytes),
                    static_cast<unsigned>(int_blk),
                    static_cast<unsigned>(int_free));
    } else {
      // Keep s_batch_pending=true for 1 transient retry after brief delay / reconnect
      Serial.printf("[Sync] Batch sync incomplete (HTTP=%d, attempt=%u/2, uploaded=%lu B, int=%u/%u B) -> retry 5s\n",
                    last_code,
                    static_cast<unsigned>(fails),
                    static_cast<unsigned long>(pass_bytes),
                    static_cast<unsigned>(int_blk),
                    static_cast<unsigned>(int_free));
      vTaskDelay(pdMS_TO_TICKS(5000));
    }
  }

  s_batch_running.store(false, std::memory_order_release);
}

void BatchSyncTask(void *arg) {
  (void)arg;
  while (!s_batch_stop_req.load(std::memory_order_acquire)) {
    if (s_batch_pending.load(std::memory_order_acquire) &&
        s_wifi_connected.load(std::memory_order_acquire)) {
      runBatchSyncPass();
    }
    vTaskDelay(pdMS_TO_TICKS(250));
  }
  s_batch_stopped.store(true, std::memory_order_release);
  vTaskDelete(nullptr);
}

void releaseHttpResources() {
  if (s_http_ring != nullptr) {
    free(s_http_ring);
    s_http_ring = nullptr;
  }
  if (s_http_tx_buf != nullptr) {
    free(s_http_tx_buf);
    s_http_tx_buf = nullptr;
  }
  if (s_http_mutex != nullptr) {
    vSemaphoreDelete(s_http_mutex);
    s_http_mutex = nullptr;
  }
  s_ring_head = 0;
  s_ring_tail = 0;
  s_ring_count = 0;
  s_queued_count.store(0, std::memory_order_relaxed);
}

void releaseBatchResources() {
  if (s_batch_chunk_buf != nullptr) {
    free(s_batch_chunk_buf);
    s_batch_chunk_buf = nullptr;
  }
  s_batch_enabled = false;
}

}  // namespace

bool NetworkSync_Init() {
  if (s_inited) {
    return true;
  }

  const bool wifi_cfg  = hasStr(WIFI_SSID);
  const bool http_cfg  = wifi_cfg && hasStr(INGEST_URL);
  const bool batch_cfg = wifi_cfg && hasStr(BATCH_SYNC_URL);

  s_http_state.store((http_cfg || batch_cfg) ? HTTP_STATE_IDLE : HTTP_STATE_DISABLED, std::memory_order_relaxed);

  size_t ring_bytes = 0;
  if (http_cfg) {
    ring_bytes = sizeof(JsonSlot) * HTTP_QUEUE_DEPTH;
    s_http_ring = static_cast<JsonSlot *>(heap_caps_malloc(ring_bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (s_http_ring == nullptr) {
      s_http_ring = static_cast<JsonSlot *>(malloc(ring_bytes));
    }
    if (s_http_ring != nullptr) {
      memset(s_http_ring, 0, ring_bytes);
    }
    s_http_tx_buf = static_cast<char *>(heap_caps_malloc(HTTP_JSON_SLOT_SIZE, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (s_http_tx_buf == nullptr) {
      s_http_tx_buf = static_cast<char *>(malloc(HTTP_JSON_SLOT_SIZE));
    }
    s_http_mutex = xSemaphoreCreateMutex();
    if (s_http_ring == nullptr || s_http_tx_buf == nullptr || s_http_mutex == nullptr) {
      releaseHttpResources();
      ring_bytes = 0;
      s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
      Serial.println("[Net] WARN: Failed to allocate HTTP queue/mutex -> HTTP POST disabled (SD logging continues)");
    }
  }

  if (!wifi_cfg) {
    WiFi.mode(WIFI_OFF);
    s_wifi_state = WIFI_SM_DISABLED;
    Serial.println("[Net] WIFI_SSID empty -> Offline mode (RTC + SD + RLCD only)");
    s_inited = true;
    return true;
  }

  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  WiFi.setSleep(false);
  s_backoff_ms = WIFI_BACKOFF_MIN_MS;
  s_last_batch_ms = millis();
  s_last_ntp_wake_ms = 0;
  s_batch_fail_streak.store(0U, std::memory_order_relaxed);
  clearSyncedCache();

  bool http_ready = false;
  if (http_cfg && s_http_ring != nullptr && s_http_mutex != nullptr) {
    s_http_stop_req.store(false, std::memory_order_release);
    s_http_stopped.store(false, std::memory_order_release);
    const BaseType_t task_result = xTaskCreatePinnedToCore(HttpPostTask,
                                                           "HttpPostTask",
                                                           HTTP_POST_TASK_STACK,
                                                           nullptr,
                                                           HTTP_POST_TASK_PRIO,
                                                           &s_http_task_handle,
                                                           SYSTEM_IO_TASK_CORE);
    if (task_result != pdPASS) {
      s_http_task_handle = nullptr;
      s_http_stop_req.store(true, std::memory_order_release);
      s_http_stopped.store(true, std::memory_order_release);
      releaseHttpResources();
      ring_bytes = 0;
      s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
      Serial.println("[Net] WARN: Failed to create HttpPostTask -> HTTP POST disabled");
    } else {
      http_ready = true;
    }
  }

  if (batch_cfg) {
    s_batch_chunk_buf = static_cast<uint8_t *>(
        heap_caps_malloc(BATCH_SYNC_CHUNK_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT));
    if (s_batch_chunk_buf == nullptr) {
      s_batch_chunk_buf = static_cast<uint8_t *>(malloc(BATCH_SYNC_CHUNK_BYTES));
    }
    if (s_batch_chunk_buf != nullptr) {
      s_batch_stop_req.store(false, std::memory_order_release);
      s_batch_stopped.store(false, std::memory_order_release);
      const BaseType_t bres = xTaskCreatePinnedToCore(BatchSyncTask,
                                                      "BatchSyncTask",
                                                      BATCH_SYNC_TASK_STACK,
                                                      nullptr,
                                                      BATCH_SYNC_TASK_PRIO,
                                                      &s_batch_task_handle,
                                                      SYSTEM_IO_TASK_CORE);
      if (bres == pdPASS) {
        s_batch_enabled = true;
        s_batch_pending.store(true, std::memory_order_release);  // Sync catch-up at boot once Wi-Fi connects
      } else {
        s_batch_task_handle = nullptr;
        s_batch_stop_req.store(true, std::memory_order_release);
        s_batch_stopped.store(true, std::memory_order_release);
        releaseBatchResources();
        Serial.println("[Sync] WARN: Failed to create BatchSyncTask -> Batch CSV sync disabled");
      }
    } else {
      Serial.printf("[Sync] WARN: Failed to allocate %u B chunk buffer -> Batch CSV sync disabled\n",
                    static_cast<unsigned>(BATCH_SYNC_CHUNK_BYTES));
    }
  }

  startWifiAttempt(true);

  Serial.printf("[Net] Live HTTP: %s | Batch CSV Sync: %s (chg=30m, bat=1h, hold KEY 1.5s / 'SYNC')\n",
                http_ready ? "ENABLED" : "OFF",
                s_batch_enabled ? (isHttpsUrl(BATCH_SYNC_URL) ? "ENABLED (HTTPS W:SLP)" : "ENABLED (HTTP W:SLP)")
                                : "DISABLED");

  s_inited = true;
  return (!http_cfg || http_ready) && (!batch_cfg || s_batch_enabled);
}

void NetworkSync_Shutdown() {
  s_wifi_connected.store(false, std::memory_order_release);

  if (s_batch_task_handle != nullptr) {
    s_batch_stop_req.store(true, std::memory_order_release);
    const uint32_t wait_start = millis();
    while (!s_batch_stopped.load(std::memory_order_acquire) &&
           (millis() - wait_start) < (BATCH_SYNC_HTTP_TIMEOUT_MS + 1000UL)) {
      vTaskDelay(pdMS_TO_TICKS(20));
    }
    if (!s_batch_stopped.load(std::memory_order_acquire)) {
      vTaskSuspend(s_batch_task_handle);
    }
    s_batch_task_handle = nullptr;
  }

  if (s_http_task_handle != nullptr) {
    s_http_stop_req.store(true, std::memory_order_release);
    const uint32_t wait_start = millis();
    while (!s_http_stopped.load(std::memory_order_acquire) &&
           (millis() - wait_start) < (HTTP_TIMEOUT_MS + 1000UL)) {
      vTaskDelay(pdMS_TO_TICKS(20));
    }
    if (!s_http_stopped.load(std::memory_order_acquire)) {
      vTaskSuspend(s_http_task_handle);
    }
    s_http_task_handle = nullptr;
  }

  powerDownWifiRadio();
}

void NetworkSync_UpdateBatteryMv(uint32_t vbat_mv) {
  s_latest_vbat_mv.store(vbat_mv, std::memory_order_relaxed);
}

bool NetworkSync_RequestBatchSync(const char *reason) {
  if (!s_inited || !s_batch_enabled || s_wifi_state == WIFI_SM_DISABLED) {
    return false;
  }
  s_batch_fail_streak.store(0U, std::memory_order_relaxed);
  s_batch_force_full_scan.store(true, std::memory_order_release);
  s_batch_pending.store(true, std::memory_order_release);
  s_last_batch_ms = millis();
  Serial.printf("[Sync] Batch sync requested (%s, full 7-file scan)\n", (reason != nullptr) ? reason : "manual");
  if (s_wifi_state == WIFI_SM_NTP_SLEEP || s_wifi_state == WIFI_SM_BACKOFF) {
    s_backoff_ms = WIFI_BACKOFF_MIN_MS;
    startWifiAttempt(!RtcTime_IsNtpSynced());
  }
  return true;
}

void NetworkSync_PrintSyncStatus() {
  const uint32_t vbat = s_latest_vbat_mv.load(std::memory_order_relaxed);
  const bool chg = isChargingOrUsbPower(vbat);
  const uint32_t last_ok = s_batch_last_ok_ms.load(std::memory_order_relaxed);
  const uint32_t age_s = (last_ok > 0) ? ((millis() - last_ok) / 1000UL) : 0UL;
  const size_t int_free = heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  const size_t int_blk  = heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
  Serial.printf("[Sync] enabled=%u | url=%s | state=%d | last_http=%d | pending=%u | running=%u | "
                "files_ok=%lu | total_bytes=%lu | last_ok=%lus ago | vbat=%lumV (%s) | int=%u/%u B\n",
                s_batch_enabled ? 1U : 0U,
                hasStr(BATCH_SYNC_URL) ? BATCH_SYNC_URL : "(none)",
                static_cast<int>(s_http_state.load(std::memory_order_relaxed)),
                s_last_http_code.load(std::memory_order_relaxed),
                s_batch_pending.load(std::memory_order_relaxed) ? 1U : 0U,
                s_batch_running.load(std::memory_order_relaxed) ? 1U : 0U,
                static_cast<unsigned long>(s_batch_files_ok.load(std::memory_order_relaxed)),
                static_cast<unsigned long>(s_batch_total_bytes.load(std::memory_order_relaxed)),
                static_cast<unsigned long>(age_s),
                static_cast<unsigned long>(vbat),
                chg ? "CHARGE/30m" : "BAT/1h",
                static_cast<unsigned>(int_blk),
                static_cast<unsigned>(int_free));
}

bool NetworkSync_IsBatchSyncConfigured() {
  return s_batch_enabled;
}

bool NetworkSync_IsWifiSleeping() {
  return (s_wifi_state == WIFI_SM_NTP_SLEEP);
}

void NetworkSync_Poll() {
  if (!s_inited || s_wifi_state == WIFI_SM_DISABLED) {
    return;
  }

  const uint32_t now_ms = millis();
  const wl_status_t st = WiFi.status();

  // Periodic Phase 6 Batch Sync scheduler (on-charge 30m / outdoor battery 1h)
  if (s_batch_enabled && !s_batch_pending.load(std::memory_order_relaxed) &&
      !s_batch_running.load(std::memory_order_relaxed)) {
    const uint32_t vbat = s_latest_vbat_mv.load(std::memory_order_relaxed);
    const bool charging = isChargingOrUsbPower(vbat);
    const bool enough_bat = charging || (vbat > BATCH_SYNC_MIN_VBAT_MV);
    const uint32_t interval_ms = charging ? BATCH_SYNC_CHARGE_INTERVAL_MS : BATCH_SYNC_OUTDOOR_INTERVAL_MS;
    if (enough_bat && (now_ms - s_last_batch_ms) >= interval_ms) {
      s_last_batch_ms = now_ms;
      s_batch_fail_streak.store(0U, std::memory_order_relaxed);
      s_batch_pending.store(true, std::memory_order_release);
      Serial.printf("[Sync] Scheduled %s batch sync due (vbat=%lu mV)\n",
                    charging ? "30m charging" : "1h outdoor",
                    static_cast<unsigned long>(vbat));
      if (s_wifi_state == WIFI_SM_NTP_SLEEP) {
        const bool ntp_due = !RtcTime_IsNtpSynced() ||
                             (s_last_ntp_wake_ms == 0) ||
                             ((now_ms - s_last_ntp_wake_ms) >= NTP_RTC_SYNC_INTERVAL_MS);
        startWifiAttempt(ntp_due);
        return;
      }
    }
  }

  switch (s_wifi_state) {
    case WIFI_SM_CONNECTING:
      if (st == WL_CONNECTED) {
        s_wifi_state = WIFI_SM_CONNECTED;
        s_wifi_state_ts_ms = now_ms;
        s_backoff_ms = WIFI_BACKOFF_MIN_MS;
        s_wifi_connected.store(true, std::memory_order_release);
        Serial.printf("[WiFi] Connected | IP=%s | RSSI=%d dBm\n",
                      WiFi.localIP().toString().c_str(),
                      WiFi.RSSI());
        if (s_wifi_need_ntp) {
          RtcTime_OnWifiConnected();
        }
      } else if ((now_ms - s_wifi_state_ts_ms) >= WIFI_CONNECT_TIMEOUT_MS) {
        RtcTime_OnWifiDisconnected();
        powerDownWifiRadio();
        // If battery-saving W:SLP mode cannot reach Wi-Fi after 2 attempts (batch sync or 24h NTP),
        // sleep until next scheduled cycle instead of draining the 18650 endlessly.
        if (s_http_task_handle == nullptr && s_batch_enabled) {
          const uint8_t fails = static_cast<uint8_t>(s_batch_fail_streak.fetch_add(1U, std::memory_order_relaxed) + 1U);
          if (fails >= 2U) {
            s_batch_pending.store(false, std::memory_order_release);
            s_http_state.store(HTTP_STATE_ERR, std::memory_order_relaxed);
            s_wifi_state = WIFI_SM_NTP_SLEEP;
            s_wifi_state_ts_ms = now_ms;
            s_last_batch_ms = now_ms;
            Serial.println("[Sync] Wi-Fi unreachable (2 attempts) -> returning to W:SLP until next cycle");
            break;
          }
        }
        s_wifi_state = WIFI_SM_BACKOFF;
        s_wifi_state_ts_ms = now_ms;
        Serial.printf("[WiFi] Connect timeout -> Wi-Fi OFF, retry in %lu ms\n", static_cast<unsigned long>(s_backoff_ms));
      }
      break;

    case WIFI_SM_CONNECTED:
      if (st != WL_CONNECTED) {
        RtcTime_OnWifiDisconnected();
        powerDownWifiRadio();
        s_wifi_state = WIFI_SM_BACKOFF;
        s_wifi_state_ts_ms = now_ms;
        Serial.printf("[WiFi] Disconnected -> Wi-Fi OFF, retry in %lu ms\n", static_cast<unsigned long>(s_backoff_ms));
      } else if (s_http_task_handle == nullptr) {
        const bool ntp_done = (!s_wifi_need_ntp) ||
                              (RtcTime_GetNtpSyncCount() != s_ntp_sync_count_seen) ||
                              ((now_ms - s_wifi_state_ts_ms) >= NTP_WIFI_SYNC_TIMEOUT_MS);
        const bool batch_busy = s_batch_enabled &&
                                (s_batch_pending.load(std::memory_order_acquire) ||
                                 s_batch_running.load(std::memory_order_acquire));
        if (ntp_done && !batch_busy) {
          if (s_wifi_need_ntp && RtcTime_GetNtpSyncCount() != s_ntp_sync_count_seen) {
            s_last_ntp_wake_ms = now_ms;
          }
          RtcTime_OnWifiDisconnected();
          powerDownWifiRadio();
          s_wifi_state = WIFI_SM_NTP_SLEEP;
          s_wifi_state_ts_ms = now_ms;
          s_last_batch_ms = now_ms;
          Serial.println(s_batch_enabled
                             ? "[Net] Batch Sync complete -> Wi-Fi powered OFF (W:SLP)"
                             : "[Net] NTP-only sync complete -> Wi-Fi powered OFF (next sync in 24h)");
        }
      }
      break;

    case WIFI_SM_BACKOFF:
      if ((now_ms - s_wifi_state_ts_ms) >= s_backoff_ms) {
        s_backoff_ms = (s_backoff_ms < WIFI_BACKOFF_MAX_MS) ? (s_backoff_ms * 2UL) : WIFI_BACKOFF_MAX_MS;
        if (s_backoff_ms > WIFI_BACKOFF_MAX_MS) {
          s_backoff_ms = WIFI_BACKOFF_MAX_MS;
        }
        startWifiAttempt(s_wifi_need_ntp);
      }
      break;

    case WIFI_SM_NTP_SLEEP:
      if ((now_ms - s_wifi_state_ts_ms) >= NTP_RTC_SYNC_INTERVAL_MS) {
        Serial.println("[Net] 24h NTP refresh due -> waking Wi-Fi");
        startWifiAttempt(true);
      }
      break;

    default:
      break;
  }
}

bool NetworkSync_EnqueueJson(const char *json_payload) {
  if (!NetworkSync_IsHttpConfigured() || s_http_ring == nullptr || s_http_mutex == nullptr || json_payload == nullptr) {
    return false;
  }
  const size_t len = strlen(json_payload);
  if (len == 0 || len >= HTTP_JSON_SLOT_SIZE) {
    return false;
  }

  if (xSemaphoreTake(s_http_mutex, pdMS_TO_TICKS(50)) != pdTRUE) {
    return false;
  }

  if (s_ring_count >= HTTP_QUEUE_DEPTH) {
    s_ring_head = (s_ring_head + 1U) % HTTP_QUEUE_DEPTH;
    s_ring_count--;
    s_ring_head_seq++;
  }

  memcpy(s_http_ring[s_ring_tail].payload, json_payload, len + 1U);
  s_ring_tail = (s_ring_tail + 1U) % HTTP_QUEUE_DEPTH;
  s_ring_count++;
  s_queued_count.store(s_ring_count, std::memory_order_relaxed);
  xSemaphoreGive(s_http_mutex);
  return true;
}

bool NetworkSync_IsWifiConfigured() {
  return hasStr(WIFI_SSID);
}

bool NetworkSync_IsWifiConnected() {
  return (s_wifi_state == WIFI_SM_CONNECTED && WiFi.status() == WL_CONNECTED);
}

int NetworkSync_GetRssi() {
  return NetworkSync_IsWifiConnected() ? WiFi.RSSI() : -127;
}

bool NetworkSync_IsHttpConfigured() {
  return (hasStr(WIFI_SSID) && hasStr(INGEST_URL));
}

HttpSyncState_t NetworkSync_GetHttpState() {
  return s_http_state.load(std::memory_order_relaxed);
}

int NetworkSync_GetLastHttpCode() {
  return s_last_http_code.load(std::memory_order_relaxed);
}

size_t NetworkSync_GetQueuedCount() {
  return s_queued_count.load(std::memory_order_relaxed);
}
