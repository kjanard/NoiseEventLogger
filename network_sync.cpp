#include "network_sync.h"
#include "config.h"
#include "rtc_time.h"

#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#endif

#include <HTTPClient.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <atomic>
#include <esp_heap_caps.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>
#include <freertos/task.h>
#include <stdio.h>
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

constexpr uint32_t HTTP_POST_TASK_STACK = 8192;
constexpr UBaseType_t HTTP_POST_TASK_PRIO = 1;

JsonSlot         *s_http_ring         = nullptr;
size_t            s_ring_head         = 0;
size_t            s_ring_tail         = 0;
size_t            s_ring_count        = 0;
uint32_t          s_ring_head_seq     = 0;
SemaphoreHandle_t s_http_mutex        = nullptr;
TaskHandle_t      s_http_task_handle  = nullptr;
char              s_http_tx_buf[HTTP_JSON_SLOT_SIZE];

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

void powerDownWifiRadio() {
  s_wifi_connected.store(false, std::memory_order_release);
  WiFi.disconnect(true, false);
  WiFi.mode(WIFI_OFF);
}

void startWifiAttempt() {
  s_wifi_connected.store(false, std::memory_order_release);
  WiFi.mode(WIFI_STA);
  WiFi.disconnect(false, false);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  s_wifi_state = WIFI_SM_CONNECTING;
  s_wifi_state_ts_ms = millis();
  s_ntp_sync_count_seen = RtcTime_GetNtpSyncCount();
  Serial.println("[WiFi] Connecting (non-blocking)...");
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
  if (!peekHttpSlot(s_http_tx_buf, sizeof(s_http_tx_buf), &slot_seq)) {
    return;
  }
  s_last_http_try_ms = now_ms;

  HTTPClient http;
  WiFiClientSecure tls_client;
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);

  bool begun = false;
  if (isHttpsUrl(INGEST_URL)) {
#ifdef INGEST_ROOT_CA
    if (hasStr(INGEST_ROOT_CA)) {
      tls_client.setCACert(INGEST_ROOT_CA);
    } else {
      tls_client.setInsecure();
    }
#else
    tls_client.setInsecure();
#endif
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
    // Permanent client rejection (e.g. 400/401/403/404/422): drop head so later minutes are not blocked forever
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

void releaseHttpResources() {
  if (s_http_ring != nullptr) {
    free(s_http_ring);
    s_http_ring = nullptr;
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

}  // namespace

bool NetworkSync_Init() {
  if (s_inited) {
    return true;
  }

  const bool wifi_cfg = hasStr(WIFI_SSID);
  const bool http_cfg = wifi_cfg && hasStr(INGEST_URL);

  s_http_state.store(http_cfg ? HTTP_STATE_IDLE : HTTP_STATE_DISABLED, std::memory_order_relaxed);

  // Allocate HTTP retry ring buffer in OPI PSRAM only when HTTP ingest is enabled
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
    s_http_mutex = xSemaphoreCreateMutex();
    if (s_http_ring == nullptr || s_http_mutex == nullptr) {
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

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(false);
  WiFi.setSleep(false);
  s_backoff_ms = WIFI_BACKOFF_MIN_MS;
  startWifiAttempt();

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
      Serial.println("[Net] WARN: Failed to create HttpPostTask -> HTTP POST disabled (SD logging continues)");
    } else {
      http_ready = true;
    }
  }

  Serial.printf("[Net] PSRAM HTTP queue=%u slots (%lu B) | HTTP POST: %s\n",
                http_ready ? static_cast<unsigned>(HTTP_QUEUE_DEPTH) : 0U,
                static_cast<unsigned long>(ring_bytes),
                http_ready ? (isHttpsUrl(INGEST_URL) ? "ENABLED (HTTPS async)" : "ENABLED (HTTP async)")
                           : (http_cfg ? "DEGRADED (NTP-only fallback)" : "DISABLED (NTP-only)"));

  s_inited = true;
  return !http_cfg || http_ready;
}

void NetworkSync_Shutdown() {
  s_wifi_connected.store(false, std::memory_order_release);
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

bool NetworkSync_IsWifiSleeping() {
  return (s_wifi_state == WIFI_SM_NTP_SLEEP);
}

void NetworkSync_Poll() {
  if (!s_inited || s_wifi_state == WIFI_SM_DISABLED) {
    return;
  }

  const uint32_t now_ms = millis();
  const wl_status_t st = WiFi.status();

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
        RtcTime_OnWifiConnected();
      } else if ((now_ms - s_wifi_state_ts_ms) >= WIFI_CONNECT_TIMEOUT_MS) {
        RtcTime_OnWifiDisconnected();
        powerDownWifiRadio();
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
        const bool ntp_updated = (RtcTime_GetNtpSyncCount() != s_ntp_sync_count_seen);
        if (ntp_updated) {
          RtcTime_OnWifiDisconnected();
          powerDownWifiRadio();
          s_wifi_state = WIFI_SM_NTP_SLEEP;
          s_wifi_state_ts_ms = now_ms;
          Serial.println("[Net] NTP-only sync complete -> Wi-Fi powered OFF (next sync in 24h)");
        } else if ((now_ms - s_wifi_state_ts_ms) >= NTP_WIFI_SYNC_TIMEOUT_MS) {
          RtcTime_OnWifiDisconnected();
          powerDownWifiRadio();
          s_wifi_state = WIFI_SM_BACKOFF;
          s_wifi_state_ts_ms = now_ms;
          Serial.printf("[Net] NTP sync timeout -> Wi-Fi powered OFF, retry in %lu ms\n",
                        static_cast<unsigned long>(s_backoff_ms));
        }
      }
      break;

    case WIFI_SM_BACKOFF:
      if ((now_ms - s_wifi_state_ts_ms) >= s_backoff_ms) {
        s_backoff_ms = (s_backoff_ms < WIFI_BACKOFF_MAX_MS) ? (s_backoff_ms * 2UL) : WIFI_BACKOFF_MAX_MS;
        if (s_backoff_ms > WIFI_BACKOFF_MAX_MS) {
          s_backoff_ms = WIFI_BACKOFF_MAX_MS;
        }
        startWifiAttempt();
      }
      break;

    case WIFI_SM_NTP_SLEEP:
      if ((now_ms - s_wifi_state_ts_ms) >= NTP_RTC_SYNC_INTERVAL_MS) {
        Serial.println("[Net] 24h NTP refresh due -> waking Wi-Fi");
        startWifiAttempt();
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
    // Drop oldest queued sample to retain freshest telemetry on extended outage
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
