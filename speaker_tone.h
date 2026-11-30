#pragma once

#include <Arduino.h>
#include <Wire.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

// ============================================================================
// Phase 5: Transient ES8311 Speaker Status Chimes (Startup & Deep-Sleep)
// Uses I2S_NUM_0 temporarily ONLY while ES7210 audio capture is stopped so the
// acoustic measurement path stays 100% isolated during logging.
// Reference: reference/examples/arduino/examples/07_Audio_Test/src/ExternLib/
//            esp_codec_dev/device/es8311/es8311.c
// ============================================================================

/**
 * Play ascending 2-note startup chime (C6 -> E6), then fully power down ES8311
 * and disable PA_CTRL (GPIO 46) before AudioCapture_Init() starts I2S TDM RX.
 */
bool SpeakerTone_PlayStartup(TwoWire &wire, SemaphoreHandle_t i2c_mutex);

/**
 * Play descending 2-note shutdown chime (E6 -> A5) after AudioCapture_PowerDown(),
 * then place ES8311 and PA_CTRL into low-power state before deep sleep.
 */
bool SpeakerTone_PlayShutdown(TwoWire &wire, SemaphoreHandle_t i2c_mutex);
