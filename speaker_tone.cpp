#include "speaker_tone.h"
#include "board_pins.h"
#include "config.h"

#include <driver/i2s_std.h>
#include <math.h>
#include <string.h>

namespace {

constexpr uint32_t TONE_SAMPLE_RATE_HZ = AUDIO_SAMPLE_RATE_HZ;  // 48000 Hz => 12.288 MHz MCLK
constexpr float    TONE_AMPLITUDE      = 0.35f * 32767.0f;
constexpr uint32_t CHUNK_FRAMES        = 256U;

struct ToneNote {
  float    freq_hz;
  uint16_t duration_ms;
  uint16_t gap_ms;
};

bool es8311WriteReg(TwoWire &wire, uint8_t reg, uint8_t val) {
  wire.beginTransmission(I2C_ADDR_ES8311);
  wire.write(reg);
  wire.write(val);
  return (wire.endTransmission() == 0);
}

bool lockI2c(SemaphoreHandle_t i2c_mutex) {
  if (i2c_mutex == nullptr) {
    return true;
  }
  return (xSemaphoreTake(i2c_mutex, pdMS_TO_TICKS(150)) == pdTRUE);
}

void unlockI2c(SemaphoreHandle_t i2c_mutex) {
  if (i2c_mutex != nullptr) {
    xSemaphoreGive(i2c_mutex);
  }
}

bool initEs8311Dac48k(TwoWire &wire, SemaphoreHandle_t i2c_mutex) {
  if (!lockI2c(i2c_mutex)) {
    return false;
  }

  wire.beginTransmission(I2C_ADDR_ES8311);
  if (wire.endTransmission() != 0) {
    unlockI2c(i2c_mutex);
    return false;
  }

  // Exact 48 kHz / 12.288 MHz Slave DAC register sequence from reference es8311.c
  bool ok = true;
  ok &= es8311WriteReg(wire, 0x44, 0x08);  // Enhance I2C noise immunity (x2 per es8311.c L496-498)
  ok &= es8311WriteReg(wire, 0x44, 0x08);
  ok &= es8311WriteReg(wire, 0x01, 0x30);
  ok &= es8311WriteReg(wire, 0x02, 0x00);
  ok &= es8311WriteReg(wire, 0x03, 0x10);
  ok &= es8311WriteReg(wire, 0x16, 0x24);
  ok &= es8311WriteReg(wire, 0x04, 0x10);
  ok &= es8311WriteReg(wire, 0x05, 0x00);
  ok &= es8311WriteReg(wire, 0x0B, 0x00);
  ok &= es8311WriteReg(wire, 0x0C, 0x00);
  ok &= es8311WriteReg(wire, 0x10, 0x1F);
  ok &= es8311WriteReg(wire, 0x11, 0x7F);
  ok &= es8311WriteReg(wire, 0x00, 0x80);  // Slave mode, CSM active

  // Clock config for 48000 Hz @ MCLK = 12.288 MHz (es8311.c L111: pre_div=1, mult=1, bclk_div=4 -> reg 0x03)
  ok &= es8311WriteReg(wire, 0x01, 0x3F);
  ok &= es8311WriteReg(wire, 0x06, 0x03);
  ok &= es8311WriteReg(wire, 0x07, 0x00);
  ok &= es8311WriteReg(wire, 0x08, 0xFF);

  ok &= es8311WriteReg(wire, 0x13, 0x10);
  ok &= es8311WriteReg(wire, 0x1B, 0x0A);
  ok &= es8311WriteReg(wire, 0x1C, 0x6A);
  ok &= es8311WriteReg(wire, 0x44, 0x08);

  // 16-bit Philips I2S, DAC active, ADC tri-stated
  ok &= es8311WriteReg(wire, 0x09, 0x0C);
  ok &= es8311WriteReg(wire, 0x0A, 0x4C);

  // Enable analog/DAC playback path
  ok &= es8311WriteReg(wire, 0x0E, 0x02);
  ok &= es8311WriteReg(wire, 0x12, 0x00);
  ok &= es8311WriteReg(wire, 0x14, 0x1A);
  ok &= es8311WriteReg(wire, 0x0D, 0x01);
  ok &= es8311WriteReg(wire, 0x15, 0x40);
  ok &= es8311WriteReg(wire, 0x37, 0x08);
  ok &= es8311WriteReg(wire, 0x45, 0x00);
  ok &= es8311WriteReg(wire, 0x31, 0x00);  // Unmute DAC
  ok &= es8311WriteReg(wire, 0x32, SPEAKER_CHIME_VOL_REG);

  unlockI2c(i2c_mutex);
  return ok;
}

void suspendEs8311Dac(TwoWire &wire, SemaphoreHandle_t i2c_mutex) {
  if (!lockI2c(i2c_mutex)) {
    return;
  }
  // Exact es8311_suspend() sequence from reference es8311.c L241-259 + L340
  es8311WriteReg(wire, 0x31, 0x60);  // Soft mute DAC
  es8311WriteReg(wire, 0x32, 0x00);
  es8311WriteReg(wire, 0x17, 0x00);
  es8311WriteReg(wire, 0x0E, 0xFF);
  es8311WriteReg(wire, 0x12, 0x02);
  es8311WriteReg(wire, 0x14, 0x00);
  es8311WriteReg(wire, 0x0D, 0xFA);
  es8311WriteReg(wire, 0x15, 0x00);
  es8311WriteReg(wire, 0x02, 0x10);
  es8311WriteReg(wire, 0x00, 0x00);
  es8311WriteReg(wire, 0x00, 0x1F);
  es8311WriteReg(wire, 0x01, 0x30);
  es8311WriteReg(wire, 0x01, 0x00);
  es8311WriteReg(wire, 0x45, 0x00);
  es8311WriteReg(wire, 0x0D, 0xFC);
  es8311WriteReg(wire, 0x02, 0x00);
  unlockI2c(i2c_mutex);
}

void writeSilenceMs(i2s_chan_handle_t tx_chan, uint16_t ms) {
  int16_t buf[CHUNK_FRAMES * 2U] = {};
  uint32_t remaining = (TONE_SAMPLE_RATE_HZ * static_cast<uint32_t>(ms)) / 1000UL;
  while (remaining > 0) {
    const uint32_t n = (remaining < CHUNK_FRAMES) ? remaining : CHUNK_FRAMES;
    size_t written = 0;
    i2s_channel_write(tx_chan, buf, n * 2U * sizeof(int16_t), &written, pdMS_TO_TICKS(200));
    remaining -= n;
  }
}

void writeSineToneMs(i2s_chan_handle_t tx_chan, float freq_hz, uint16_t ms) {
  int16_t buf[CHUNK_FRAMES * 2U];
  const uint32_t total_frames = (TONE_SAMPLE_RATE_HZ * static_cast<uint32_t>(ms)) / 1000UL;
  const uint32_t max_fade     = (TONE_SAMPLE_RATE_HZ * 10UL) / 1000UL;  // 10 ms max smooth envelope
  const uint32_t fade_frames  = ((total_frames / 2U) < max_fade) ? (total_frames / 2U) : max_fade;
  const float phase_inc = (2.0f * static_cast<float>(M_PI) * freq_hz) /
                          static_cast<float>(TONE_SAMPLE_RATE_HZ);

  float phase = 0.0f;
  uint32_t idx = 0;
  while (idx < total_frames) {
    const uint32_t chunk = ((total_frames - idx) < CHUNK_FRAMES) ? (total_frames - idx) : CHUNK_FRAMES;
    for (uint32_t i = 0; i < chunk; ++i) {
      const uint32_t f = idx + i;
      float env = 1.0f;
      if (fade_frames > 0U && f < fade_frames) {
        env = 0.5f * (1.0f - cosf((static_cast<float>(M_PI) * static_cast<float>(f)) /
                                  static_cast<float>(fade_frames)));
      } else if (fade_frames > 0U && (total_frames - f) <= fade_frames) {
        const uint32_t tail = total_frames - f;
        env = 0.5f * (1.0f - cosf((static_cast<float>(M_PI) * static_cast<float>(tail)) /
                                  static_cast<float>(fade_frames)));
      }

      const int16_t sample = static_cast<int16_t>(lroundf(TONE_AMPLITUDE * env * sinf(phase)));
      buf[2U * i]      = sample;
      buf[2U * i + 1U] = sample;

      phase += phase_inc;
      if (phase >= (2.0f * static_cast<float>(M_PI))) {
        phase -= (2.0f * static_cast<float>(M_PI));
      }
    }

    size_t written = 0;
    i2s_channel_write(tx_chan, buf, chunk * 2U * sizeof(int16_t), &written, pdMS_TO_TICKS(200));
    idx += chunk;
  }
}

bool playSequence(TwoWire &wire,
                  SemaphoreHandle_t i2c_mutex,
                  const ToneNote *notes,
                  size_t note_count) {
  if (!ENABLE_SPEAKER_CHIMES) {
    return true;
  }

  i2s_chan_handle_t tx_chan = nullptr;
  i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
  chan_cfg.auto_clear = true;
  chan_cfg.dma_desc_num = 6;
  chan_cfg.dma_frame_num = CHUNK_FRAMES;

  esp_err_t err = i2s_new_channel(&chan_cfg, &tx_chan, nullptr);
  if (err != ESP_OK || tx_chan == nullptr) {
    Serial.printf("[Speaker] i2s_new_channel TX failed: %d\n", static_cast<int>(err));
    return false;
  }

  i2s_std_config_t std_cfg = {};
  std_cfg.clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(TONE_SAMPLE_RATE_HZ);
  std_cfg.clk_cfg.mclk_multiple = I2S_MCLK_MULTIPLE_256;
  std_cfg.slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(
      I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO);
  std_cfg.gpio_cfg.mclk = static_cast<gpio_num_t>(PIN_I2S_MCLK);
  std_cfg.gpio_cfg.bclk = static_cast<gpio_num_t>(PIN_I2S_BCLK);
  std_cfg.gpio_cfg.ws   = static_cast<gpio_num_t>(PIN_I2S_WS);
  std_cfg.gpio_cfg.dout = static_cast<gpio_num_t>(PIN_I2S_DOUT);
  std_cfg.gpio_cfg.din  = I2S_GPIO_UNUSED;

  err = i2s_channel_init_std_mode(tx_chan, &std_cfg);
  if (err != ESP_OK) {
    Serial.printf("[Speaker] i2s_channel_init_std_mode failed: %d\n", static_cast<int>(err));
    i2s_del_channel(tx_chan);
    return false;
  }

  err = i2s_channel_enable(tx_chan);
  if (err != ESP_OK) {
    Serial.printf("[Speaker] i2s_channel_enable failed: %d\n", static_cast<int>(err));
    i2s_del_channel(tx_chan);
    return false;
  }

  delay(10);  // Allow 12.288 MHz MCLK to stabilize for ES8311

  const bool dac_ok = initEs8311Dac48k(wire, i2c_mutex);
  if (dac_ok) {
    delay(15);
    writeSilenceMs(tx_chan, 20);
    digitalWrite(PIN_PA_CTRL, HIGH);
    delay(10);

    for (size_t i = 0; i < note_count; ++i) {
      writeSineToneMs(tx_chan, notes[i].freq_hz, notes[i].duration_ms);
      if (notes[i].gap_ms > 0) {
        writeSilenceMs(tx_chan, notes[i].gap_ms);
      }
    }

    writeSilenceMs(tx_chan, 45);
    digitalWrite(PIN_PA_CTRL, LOW);
    delay(10);
  } else {
    digitalWrite(PIN_PA_CTRL, LOW);
    Serial.println("[Speaker] ES8311 init failed; skipping chime");
  }

  suspendEs8311Dac(wire, i2c_mutex);
  i2s_channel_disable(tx_chan);
  i2s_del_channel(tx_chan);
  pinMode(PIN_I2S_DOUT, OUTPUT);
  digitalWrite(PIN_I2S_DOUT, LOW);
  return dac_ok;
}

}  // namespace

bool SpeakerTone_PlayStartup(TwoWire &wire, SemaphoreHandle_t i2c_mutex) {
  // Ascending chime: C6 (1046.5 Hz) -> E6 (1318.5 Hz)
  static const ToneNote kStartupNotes[] = {
    { 1046.5f,  90, 20 },
    { 1318.5f, 130,  0 }
  };
  return playSequence(wire, i2c_mutex, kStartupNotes, sizeof(kStartupNotes) / sizeof(kStartupNotes[0]));
}

bool SpeakerTone_PlayShutdown(TwoWire &wire, SemaphoreHandle_t i2c_mutex) {
  // Descending chime: E6 (1318.5 Hz) -> A5 (880.0 Hz)
  static const ToneNote kShutdownNotes[] = {
    { 1318.5f, 100, 20 },
    {  880.0f, 160,  0 }
  };
  return playSequence(wire, i2c_mutex, kShutdownNotes, sizeof(kShutdownNotes) / sizeof(kShutdownNotes[0]));
}
