#include "env_sensor.h"
#include "board_pins.h"
#include "calibration.h"
#include "config.h"

#include <math.h>
#include <string.h>

namespace {

// Sensirion SHTC3 16-bit commands (verified in reference/05_I2C_SHTC3/i2c_equipment.h)
constexpr uint16_t SHTC3_CMD_WAKEUP            = 0x3517;
constexpr uint16_t SHTC3_CMD_SLEEP             = 0xB098;
constexpr uint16_t SHTC3_CMD_SOFT_RESET        = 0x805D;
constexpr uint16_t SHTC3_CMD_READ_ID           = 0xEFC8;
constexpr uint16_t SHTC3_CMD_MEAS_T_RH_POLLING = 0x7866;  // T first, no clock stretching

constexpr uint8_t  SHTC3_CRC_POLY              = 0x31;
constexpr uint8_t  SHTC3_CRC_INIT              = 0xFF;
constexpr uint32_t ENV_REINIT_RETRY_MS         = 60000UL;  // Retry SHTC3 probe every 60s if missed at boot

enum EnvFsmState {
  ENV_FSM_IDLE = 0,
  ENV_FSM_WAKE_WAIT,
  ENV_FSM_MEAS_WAIT,
  ENV_FSM_REINIT_WAKE_WAIT
};

TwoWire          *s_wire             = nullptr;
SemaphoreHandle_t s_i2c_mutex        = nullptr;
bool              s_present          = false;
bool              s_ok               = false;
bool              s_has_reading      = false;
uint16_t          s_sensor_id        = 0;

EnvFsmState       s_fsm              = ENV_FSM_IDLE;
uint32_t          s_fsm_ts_ms        = 0;
uint32_t          s_last_poll_ms     = 0;
uint32_t          s_last_good_ms     = 0;
uint8_t           s_consec_errors    = 0;

float             s_latest_raw_temp  = 0.0f;
float             s_latest_raw_rh    = 0.0f;

double            s_min_raw_temp_sum = 0.0;
double            s_min_raw_rh_sum   = 0.0;
uint32_t          s_min_sample_count = 0;

bool lockI2c() {
  if (s_i2c_mutex == nullptr) {
    return true;
  }
  return (xSemaphoreTake(s_i2c_mutex, pdMS_TO_TICKS(100)) == pdTRUE);
}

void unlockI2c() {
  if (s_i2c_mutex != nullptr) {
    xSemaphoreGive(s_i2c_mutex);
  }
}

uint8_t computeCrc8(const uint8_t *data, size_t len) {
  uint8_t crc = SHTC3_CRC_INIT;
  for (size_t i = 0; i < len; ++i) {
    crc ^= data[i];
    for (uint8_t bit = 0; bit < 8; ++bit) {
      if ((crc & 0x80U) != 0) {
        crc = static_cast<uint8_t>((crc << 1) ^ SHTC3_CRC_POLY);
      } else {
        crc = static_cast<uint8_t>(crc << 1);
      }
    }
  }
  return crc;
}

bool writeCmdUnlocked(uint16_t cmd) {
  if (s_wire == nullptr) {
    return false;
  }
  s_wire->beginTransmission(I2C_ADDR_SHTC3);
  s_wire->write(static_cast<uint8_t>(cmd >> 8));
  s_wire->write(static_cast<uint8_t>(cmd & 0xFFU));
  return (s_wire->endTransmission() == 0);
}

bool writeCmdLocked(uint16_t cmd) {
  if (!lockI2c()) {
    return false;
  }
  const bool ok = writeCmdUnlocked(cmd);
  unlockI2c();
  return ok;
}

bool readBytesUnlocked(uint8_t *out_buf, size_t len) {
  if (s_wire == nullptr || out_buf == nullptr) {
    return false;
  }
  const size_t got = s_wire->requestFrom(I2C_ADDR_SHTC3, static_cast<uint8_t>(len));
  if (got != len) {
    return false;
  }
  for (size_t i = 0; i < len; ++i) {
    out_buf[i] = static_cast<uint8_t>(s_wire->read());
  }
  return true;
}

bool readIdLocked(uint16_t *out_id) {
  if (!lockI2c()) {
    return false;
  }
  uint8_t buf[3] = {};
  bool ok = writeCmdUnlocked(SHTC3_CMD_READ_ID) && readBytesUnlocked(buf, sizeof(buf));
  unlockI2c();
  if (!ok) {
    return false;
  }
  if (computeCrc8(buf, 2) != buf[2]) {
    return false;
  }
  const uint16_t id = static_cast<uint16_t>((static_cast<uint16_t>(buf[0]) << 8) | buf[1]);
  // Sensirion SHTC3 datasheet product ID mask: (id & 0x083F) == 0x0807
  if ((id & 0x083FU) != 0x0807U) {
    return false;
  }
  if (out_id != nullptr) {
    *out_id = id;
  }
  return true;
}

bool parseAndStoreMeasurement(const uint8_t raw[6], uint32_t now_ms) {
  if (computeCrc8(&raw[0], 2) != raw[2] || computeCrc8(&raw[3], 2) != raw[5]) {
    return false;
  }

  const uint16_t raw_t  = static_cast<uint16_t>((static_cast<uint16_t>(raw[0]) << 8) | raw[1]);
  const uint16_t raw_rh = static_cast<uint16_t>((static_cast<uint16_t>(raw[3]) << 8) | raw[4]);

  const float t_c = -45.0f + (175.0f * static_cast<float>(raw_t) / 65536.0f);
  float rh_pct    = 100.0f * static_cast<float>(raw_rh) / 65536.0f;
  if (rh_pct < 0.0f) rh_pct = 0.0f;
  if (rh_pct > 100.0f) rh_pct = 100.0f;

  if (!isfinite(t_c) || !isfinite(rh_pct) || t_c < -45.0f || t_c > 125.0f) {
    return false;
  }

  s_latest_raw_temp   = t_c;
  s_latest_raw_rh     = rh_pct;
  s_min_raw_temp_sum += static_cast<double>(t_c);
  s_min_raw_rh_sum   += static_cast<double>(rh_pct);
  s_min_sample_count++;

  s_has_reading   = true;
  s_ok            = true;
  s_consec_errors = 0;
  s_last_good_ms  = now_ms;
  return true;
}

}  // namespace

void EnvSensor_ApplyTempOffset(float raw_temp_c,
                               float raw_rh_pct,
                               float temp_ofs_c,
                               float *out_temp_c,
                               float *out_rh_pct) {
  const float corr_t = raw_temp_c + temp_ofs_c;
  float corr_rh = raw_rh_pct;

  // Psychrometric Magnus vapor-pressure conservation when correcting enclosure/PCB self-heating
  if (fabsf(temp_ofs_c) >= 0.01f) {
    const float gamma_raw  = (17.62f * raw_temp_c) / (243.12f + raw_temp_c);
    const float gamma_corr = (17.62f * corr_t) / (243.12f + corr_t);
    corr_rh = raw_rh_pct * expf(gamma_raw - gamma_corr);
  }
  if (corr_rh < 0.0f) corr_rh = 0.0f;
  if (corr_rh > 100.0f) corr_rh = 100.0f;

  if (out_temp_c != nullptr) *out_temp_c = corr_t;
  if (out_rh_pct != nullptr) *out_rh_pct = corr_rh;
}

bool EnvSensor_Init(TwoWire &wire, SemaphoreHandle_t i2c_mutex) {
  s_wire             = &wire;
  s_i2c_mutex        = i2c_mutex;
  s_present          = false;
  s_ok               = false;
  s_has_reading      = false;
  s_fsm              = ENV_FSM_IDLE;
  s_consec_errors    = 0;
  s_min_raw_temp_sum = 0.0;
  s_min_raw_rh_sum   = 0.0;
  s_min_sample_count = 0;
  s_last_poll_ms     = millis();

  // Wake -> Soft Reset -> Verify SHTC3 ID
  writeCmdLocked(SHTC3_CMD_WAKEUP);
  delay(2);
  if (!writeCmdLocked(SHTC3_CMD_SOFT_RESET)) {
    Serial.printf("[Env] SHTC3 (0x%02X) did not ACK (degraded: env_ok=false; retrying every 60s)\n", I2C_ADDR_SHTC3);
    return false;
  }
  delay(2);

  if (!readIdLocked(&s_sensor_id)) {
    writeCmdLocked(SHTC3_CMD_SLEEP);
    Serial.printf("[Env] SHTC3 (0x%02X) ID/CRC check failed (degraded: env_ok=false; retrying every 60s)\n", I2C_ADDR_SHTC3);
    return false;
  }
  s_present = true;

  // Perform one initial measurement at boot (releasing mutex during 20 ms conversion)
  if (writeCmdLocked(SHTC3_CMD_MEAS_T_RH_POLLING)) {
    delay(20);
    uint8_t raw[6] = {};
    bool got = false;
    if (lockI2c()) {
      got = readBytesUnlocked(raw, sizeof(raw));
      writeCmdUnlocked(SHTC3_CMD_SLEEP);
      unlockI2c();
    }
    if (got) {
      parseAndStoreMeasurement(raw, millis());
    }
  } else {
    writeCmdLocked(SHTC3_CMD_SLEEP);
  }

  s_last_poll_ms = millis();

  EnvReading_t r = {};
  if (EnvSensor_GetLatest(&r)) {
    Serial.printf("[Env] SHTC3 (0x%02X) OK | ID=0x%04X | Temp=%.2f C RH=%.1f%% (raw=%.2f C / %.1f%%, ofs=%+.2f C)\n",
                  I2C_ADDR_SHTC3,
                  s_sensor_id,
                  r.temp_c,
                  r.rh_pct,
                  r.raw_temp_c,
                  r.raw_rh_pct,
                  Calibration_GetTempOffsetC());
  } else {
    Serial.printf("[Env] SHTC3 (0x%02X) ID=0x%04X detected, initial read pending\n",
                  I2C_ADDR_SHTC3,
                  s_sensor_id);
  }
  return s_ok;
}

void EnvSensor_Poll() {
  if (s_wire == nullptr) {
    return;
  }

  const uint32_t now_ms = millis();
  if (!s_present) {
    if (s_fsm == ENV_FSM_REINIT_WAKE_WAIT) {
      if ((now_ms - s_fsm_ts_ms) >= 2UL) {
        if (readIdLocked(&s_sensor_id)) {
          s_present = true;
          s_consec_errors = 0;
          Serial.printf("[Env] SHTC3 (0x%02X) recovered | ID=0x%04X\n", I2C_ADDR_SHTC3, s_sensor_id);
          if (writeCmdLocked(SHTC3_CMD_MEAS_T_RH_POLLING)) {
            s_fsm       = ENV_FSM_MEAS_WAIT;
            s_fsm_ts_ms = now_ms;
          } else {
            writeCmdLocked(SHTC3_CMD_SLEEP);
            s_fsm          = ENV_FSM_IDLE;
            s_last_poll_ms = now_ms;
          }
        } else {
          writeCmdLocked(SHTC3_CMD_SLEEP);
          s_fsm          = ENV_FSM_IDLE;
          s_last_poll_ms = now_ms;
        }
      }
    } else if ((now_ms - s_last_poll_ms) >= ENV_REINIT_RETRY_MS) {
      if (writeCmdLocked(SHTC3_CMD_WAKEUP)) {
        s_fsm       = ENV_FSM_REINIT_WAKE_WAIT;
        s_fsm_ts_ms = now_ms;
      } else {
        s_last_poll_ms = now_ms;
      }
    }
    return;
  }

  switch (s_fsm) {
    case ENV_FSM_IDLE:
      if ((now_ms - s_last_poll_ms) >= ENV_POLL_INTERVAL_MS) {
        if (writeCmdLocked(SHTC3_CMD_WAKEUP)) {
          s_fsm       = ENV_FSM_WAKE_WAIT;
          s_fsm_ts_ms = now_ms;
        } else {
          s_last_poll_ms = now_ms;
          if (++s_consec_errors >= 3U) {
            s_ok = false;
          }
        }
      }
      break;

    case ENV_FSM_WAKE_WAIT:
      if ((now_ms - s_fsm_ts_ms) >= 2UL) {
        if (writeCmdLocked(SHTC3_CMD_MEAS_T_RH_POLLING)) {
          s_fsm       = ENV_FSM_MEAS_WAIT;
          s_fsm_ts_ms = now_ms;
        } else {
          writeCmdLocked(SHTC3_CMD_SLEEP);
          s_fsm          = ENV_FSM_IDLE;
          s_last_poll_ms = now_ms;
          if (++s_consec_errors >= 3U) {
            s_ok = false;
          }
        }
      }
      break;

    case ENV_FSM_MEAS_WAIT:
      if ((now_ms - s_fsm_ts_ms) >= 20UL) {
        uint8_t raw[6] = {};
        bool got = false;
        if (lockI2c()) {
          got = readBytesUnlocked(raw, sizeof(raw));
          writeCmdUnlocked(SHTC3_CMD_SLEEP);
          unlockI2c();
        }
        if (!got || !parseAndStoreMeasurement(raw, now_ms)) {
          if (++s_consec_errors >= 3U) {
            s_ok = false;
          }
        }
        s_fsm          = ENV_FSM_IDLE;
        s_last_poll_ms = now_ms;
      }
      break;

    default:
      s_fsm = ENV_FSM_IDLE;
      break;
  }
}

bool EnvSensor_GetLatest(EnvReading_t *out_reading) {
  if (out_reading == nullptr) {
    return false;
  }
  memset(out_reading, 0, sizeof(*out_reading));
  out_reading->ok        = s_ok && s_has_reading;
  out_reading->sensor_id = s_sensor_id;
  if (!out_reading->ok) {
    return false;
  }
  out_reading->raw_temp_c = s_latest_raw_temp;
  out_reading->raw_rh_pct = s_latest_raw_rh;
  EnvSensor_ApplyTempOffset(s_latest_raw_temp,
                            s_latest_raw_rh,
                            Calibration_GetTempOffsetC(),
                            &out_reading->temp_c,
                            &out_reading->rh_pct);
  return true;
}

bool EnvSensor_ConsumeMinuteMean(float *out_temp_c, float *out_rh_pct) {
  if (out_temp_c == nullptr || out_rh_pct == nullptr) {
    return false;
  }

  float mean_raw_t  = 0.0f;
  float mean_raw_rh = 0.0f;

  if (s_min_sample_count > 0) {
    const double inv_n = 1.0 / static_cast<double>(s_min_sample_count);
    mean_raw_t  = static_cast<float>(s_min_raw_temp_sum * inv_n);
    mean_raw_rh = static_cast<float>(s_min_raw_rh_sum * inv_n);
    s_min_raw_temp_sum = 0.0;
    s_min_raw_rh_sum   = 0.0;
    s_min_sample_count = 0;
  } else if (s_ok && s_has_reading && (millis() - s_last_good_ms) <= 30000UL) {
    mean_raw_t  = s_latest_raw_temp;
    mean_raw_rh = s_latest_raw_rh;
  } else {
    *out_temp_c = NAN;
    *out_rh_pct = NAN;
    return false;
  }

  EnvSensor_ApplyTempOffset(mean_raw_t,
                            mean_raw_rh,
                            Calibration_GetTempOffsetC(),
                            out_temp_c,
                            out_rh_pct);
  return true;
}

void EnvSensor_PowerDown(SemaphoreHandle_t i2c_mutex) {
  if (!s_present || s_wire == nullptr) {
    return;
  }
  bool locked = true;
  if (i2c_mutex != nullptr) {
    locked = (xSemaphoreTake(i2c_mutex, pdMS_TO_TICKS(100)) == pdTRUE);
  }
  if (locked) {
    writeCmdUnlocked(SHTC3_CMD_SLEEP);
    if (i2c_mutex != nullptr) {
      xSemaphoreGive(i2c_mutex);
    }
  }
  s_fsm = ENV_FSM_IDLE;
}
