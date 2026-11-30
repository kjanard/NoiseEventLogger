#pragma once

#include <Arduino.h>
#include <Wire.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

// ============================================================================
// Phase 5: SHTC3 (0x70) Non-Blocking Ambient Temp & Humidity Driver
// Reference: reference/examples/arduino/examples/05_I2C_SHTC3/i2c_equipment.h/.cpp
// ============================================================================

typedef struct {
  bool     ok;
  uint16_t sensor_id;
  float    raw_temp_c;
  float    raw_rh_pct;
  float    temp_c;     // Corrected by Calibration_GetTempOffsetC()
  float    rh_pct;     // Psychrometrically compensated to corrected temp_c
} EnvReading_t;

/**
 * Initialize SHTC3 over the shared TwoWire bus (guarded by i2c_mutex), verify
 * Sensirion ID + CRC-8, take one initial reading, and place SHTC3 into sleep.
 */
bool EnvSensor_Init(TwoWire &wire, SemaphoreHandle_t i2c_mutex);

/**
 * Advance the non-blocking SHTC3 state machine (called from SystemIoTask).
 * Never blocks with delay(); releases i2c_mutex across conversion waits.
 */
void EnvSensor_Poll();

/**
 * Retrieve the most recent SHTC3 reading (re-applying current NVS temp offset).
 */
bool EnvSensor_GetLatest(EnvReading_t *out_reading);

/**
 * Consume the 1-minute mean temperature (°C) and relative humidity (%RH),
 * resetting the minute accumulators for the next 60-second window.
 */
bool EnvSensor_ConsumeMinuteMean(float *out_temp_c, float *out_rh_pct);

/**
 * Ensure SHTC3 is placed into ultra-low-power sleep (0xB098, ~0.3 uA) before ESP32 deep sleep.
 */
void EnvSensor_PowerDown(SemaphoreHandle_t i2c_mutex);

/**
 * Apply temperature offset (°C) and Magnus psychrometric vapor-pressure conservation to raw SHTC3 T/RH.
 */
void EnvSensor_ApplyTempOffset(float raw_temp_c,
                               float raw_rh_pct,
                               float temp_ofs_c,
                               float *out_temp_c,
                               float *out_rh_pct);
