#include <Arduino.h>
#include "Display_ST77916.h"
#include "LVGL_Driver.h"
#include "I2C_Driver.h"
#include <WiFi.h>
#include <HTTPClient.h>
#include <cJSON.h>
#include <ESP_I2S.h>
#include <Preferences.h>
#include <esp_heap_caps.h>
#include <esp_timer.h>
#include <time.h>
#include "es7210.h"
#include "es8311.h"

static lv_obj_t *status_label;
static lv_obj_t *answer_label;
static lv_obj_t *weather_view;
static lv_obj_t *weather_city;
static lv_obj_t *weather_temperature;
static lv_obj_t *weather_condition;
static lv_obj_t *weather_time;
static lv_obj_t *weather_art;
static lv_obj_t *weather_sun;
static lv_obj_t *weather_moon;
static lv_obj_t *weather_moon_cutout;
static lv_obj_t *weather_lightning;
static lv_obj_t *weather_rain[5];
enum InteractionState { READY, START_RECORDING, RECORDING, STOP_RECORDING, PROCESSING, SPEAKING };
enum SpeechResult { SPEECH_FAILED, SPEECH_PLAYED, SPEECH_STOPPED };
static volatile InteractionState interaction = READY;
static volatile bool stop_speech_requested = false;
static volatile uint32_t last_activity_ms = 0;
static lv_obj_t *clock_view;
static lv_obj_t *clock_time_label;
static lv_obj_t *clock_date_label;
static bool clock_valid = false;
static int64_t clock_epoch = 0;
static int64_t clock_start_us = 0;
static int32_t clock_utc_offset = 0;
static String clock_url;
static lv_obj_t *button_label;
static lv_obj_t *ask_button;
static lv_obj_t *thinking_view;
static lv_obj_t *thinking_spinner;
static lv_obj_t *listening_view;
static lv_obj_t *listening_bars[5];
static I2SClass microphone;
static es7210_dev_handle_t mic_codec = NULL;
static bool mic_ready = false;
static bool speaker_ready = false;
static es8311_handle_t speaker_codec = NULL;
static String speech_url;
static const char *mic_stage = "not initialized";
static const size_t MAX_SAMPLES = 16000 * 10;
// USB test commands are local to the connected computer; no network API can trigger them.
static String serial_command;
static String server_url;
static String conversation_id;
static String api_token;
static Preferences audio_preferences;
static Preferences connection_preferences;
static bool preferences_ready = false;
static int speaker_volume = 75;
static lv_obj_t *volume_overlay;
static lv_obj_t *volume_slider;
static uint32_t volume_activity_ms = 0;
static lv_obj_t *volume_background;
static lv_draw_buf_t volume_snapshot;
static uint16_t *volume_pixels = NULL;
static uint16_t *volume_scratch = NULL;
static volatile bool volume_visible = false;
static lv_obj_t *music_view;
static lv_obj_t *music_art_frame;
static lv_obj_t *music_art_image;
static lv_obj_t *music_art_placeholder;
static lv_obj_t *music_title_label;
static lv_obj_t *music_artist_label;
static lv_obj_t *music_seek_slider;
static lv_obj_t *music_elapsed_label;
static lv_obj_t *music_total_label;
static String music_url;
static String music_artwork_url;
static String music_seek_url;
static uint8_t *music_art_pixels = NULL;
static lv_image_dsc_t music_art_dsc;
static bool music_dsc_ready = false;
static bool music_playing = false;
static bool music_can_seek = false;
static volatile bool music_seeking = false;
static volatile bool music_seek_pending = false;
static volatile double music_seek_seconds = 0.0;
static uint32_t music_duration_ms = 0;
static uint32_t music_base_elapsed_ms = 0;
static uint32_t music_base_ms = 0;
static String music_art_loaded_id;
static String music_art_attempt_id;
static uint32_t music_art_attempt_ms = 0;
static uint32_t last_music_poll_ms = 0;
static const uint32_t MUSIC_POLL_INTERVAL_MS = 3500;
static const size_t MUSIC_ART_BYTES = 140 * 140 * 2;

static void show_text(lv_obj_t *label, const char *value);

// Strip common Markdown markers so raw syntax is not shown on the small screen.
static String clean_display_answer(const String &raw) {
  String out;
  out.reserve(raw.length());
  int start = 0;
  const int total = raw.length();
  bool first_line = true;
  while (start <= total) {
    int newline = raw.indexOf('\n', start);
    String line = raw.substring(start, newline < 0 ? total : newline);
    start = newline < 0 ? total + 1 : newline + 1;
    if (line.endsWith("\r")) line.remove(line.length() - 1);
    int first = 0;
    while (first < line.length() && (line[first] == ' ' || line[first] == '\t')) first++;
    int hashes = 0;
    while (first + hashes < line.length() && line[first + hashes] == '#') hashes++;
    if (hashes >= 1 && hashes <= 6 && first + hashes < line.length() && line[first + hashes] == ' ') {
      line = line.substring(first + hashes + 1);
    } else if (first + 1 < line.length() && (line[first] == '-' || line[first] == '*' || line[first] == '+') && line[first + 1] == ' ') {
      line = String(LV_SYMBOL_BULLET) + " " + line.substring(first + 2);
    } else if (first < line.length() && line[first] == '>') {
      line = line.substring(first + 1);
      line.trim();
    } else if (first > 0) {
      line = line.substring(first);
    }
    line.replace("**", "");
    line.replace("__", "");
    line.replace("`", "");
    if (!first_line) out += "\n";
    out += line;
    first_line = false;
  }
  out.trim();
  return out;
}
static String read_line(const char *prompt);
static void ask_event(lv_event_t *event);
static void volume_slider_event(lv_event_t *event);
static void boot_button_poll(lv_timer_t *timer);
static void create_volume_overlay(lv_obj_t *screen);
static void create_music_view(lv_obj_t *screen);
static void music_slider_event(lv_event_t *event);
static void music_progress_timer_event(lv_timer_t *timer);
static void poll_music();
static void send_music_seek(double position);
static bool microphone_init();
static bool speaker_init();
static SpeechResult speak_answer(const char *answer);
void setup();
void loop();
static void show_text(lv_obj_t *label, const char *value) {
  if (lvgl_port_lock(0)) {
    if (label == answer_label) {
      lv_point_t text_size;
      const lv_font_t *font = lv_obj_get_style_text_font(label, LV_PART_MAIN);
      lv_text_get_size(&text_size, value, font,
                       lv_obj_get_style_text_letter_space(label, LV_PART_MAIN),
                       lv_obj_get_style_text_line_space(label, LV_PART_MAIN),
                       270, LV_TEXT_FLAG_NONE);
      int top_pad = text_size.y < 135 ? (135 - text_size.y) / 2 : 0;
      lv_obj_set_style_pad_top(label, top_pad, 0);
    }
    lv_label_set_text(label, value);
    lvgl_port_unlock();
  }
}

static void set_thinking_view(bool visible) {
  if (lvgl_port_lock(0)) {
    if (visible) {
      lv_obj_add_flag(answer_label, LV_OBJ_FLAG_HIDDEN);
      lv_obj_add_flag(weather_view, LV_OBJ_FLAG_HIDDEN);
      lv_obj_remove_flag(thinking_view, LV_OBJ_FLAG_HIDDEN);
      lv_obj_add_state(ask_button, LV_STATE_DISABLED);
    } else {
      lv_obj_add_flag(thinking_view, LV_OBJ_FLAG_HIDDEN);
      lv_obj_remove_flag(answer_label, LV_OBJ_FLAG_HIDDEN);
    }
    lvgl_port_unlock();
  }
}

static void thinking_timer_event(lv_timer_t *timer) {
  if (!lv_obj_has_flag(thinking_view, LV_OBJ_FLAG_HIDDEN)) {
    lv_arc_set_rotation(thinking_spinner, (millis() * 360ULL / 1400) % 360);
  }
}

static void listening_timer_event(lv_timer_t *timer) {
  if (lv_obj_has_flag(listening_view, LV_OBJ_FLAG_HIDDEN)) return;
  static const int heights[8] = {18, 30, 46, 64, 48, 32, 22, 14};
  unsigned phase = (millis() / 140) % 8;
  for (int i = 0; i < 5; ++i) {
    int height = heights[(phase + i * 2) % 8];
    lv_obj_set_height(listening_bars[i], height);
    lv_obj_align(listening_bars[i], LV_ALIGN_CENTER, (i - 2) * 22, 0);
  }
}

static void set_listening_view(bool visible) {
  if (lvgl_port_lock(0)) {
    if (visible) {
      lv_obj_add_flag(answer_label, LV_OBJ_FLAG_HIDDEN);
      lv_obj_remove_flag(listening_view, LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_add_flag(listening_view, LV_OBJ_FLAG_HIDDEN);
      lv_obj_remove_flag(answer_label, LV_OBJ_FLAG_HIDDEN);
    }
    lvgl_port_unlock();
  }
}

static void enable_ask_button() {
  if (lvgl_port_lock(0)) {
    lv_obj_remove_state(ask_button, LV_STATE_DISABLED);
    lvgl_port_unlock();
  }
}

// Weather artwork is made with LVGL objects so it needs no downloaded assets.
static void show_text_view() {
  if (lvgl_port_lock(0)) {
    lv_obj_t *screen = lv_screen_active();
    lv_obj_set_style_bg_color(screen, lv_color_hex(0xffffff), 0);
    lv_obj_set_style_bg_grad_dir(screen, LV_GRAD_DIR_NONE, 0);
    lv_obj_set_style_text_color(status_label, lv_color_hex(0x202020), 0);
    lv_obj_add_flag(weather_view, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(weather_art, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(thinking_view, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(music_view, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(answer_label, LV_OBJ_FLAG_HIDDEN);
    if (volume_overlay) lv_obj_move_foreground(volume_overlay);
    lvgl_port_unlock();
  }
}

static bool show_weather(cJSON *display) {
  if (!cJSON_IsObject(display)) return false;
  cJSON *type = cJSON_GetObjectItemCaseSensitive(display, "type");
  cJSON *city = cJSON_GetObjectItemCaseSensitive(display, "city");
  cJSON *temp = cJSON_GetObjectItemCaseSensitive(display, "temperature_c");
  cJSON *condition = cJSON_GetObjectItemCaseSensitive(display, "condition");
  cJSON *time = cJSON_GetObjectItemCaseSensitive(display, "observed_at");
  cJSON *background = cJSON_GetObjectItemCaseSensitive(display, "background");
  if (!cJSON_IsString(type) || strcmp(type->valuestring, "weather") || !cJSON_IsString(city) ||
      !cJSON_IsNumber(temp) || !cJSON_IsString(condition) || !cJSON_IsString(time) || !cJSON_IsString(background)) return false;
  const char *kind = background->valuestring;
  bool sunny = strcmp(kind, "clear") == 0;
  bool rainy = strcmp(kind, "rain") == 0;
  bool storm = strcmp(kind, "storm") == 0;
  bool night = strcmp(kind, "night") == 0;
  uint32_t top = sunny ? 0x78c8fb : rainy ? 0x355d80 : storm ? 0x392458 : night ? 0x101c44 : 0x667c91;
  uint32_t bottom = sunny ? 0xd7f2ff : rainy ? 0x7093a9 : storm ? 0x70508d : night ? 0x263a6d : 0xaab9c4;
  lv_color_t foreground = sunny ? lv_color_hex(0x102039) : lv_color_hex(0xffffff);
  char temp_text[32]; snprintf(temp_text, sizeof(temp_text), "%.0f°C", temp->valuedouble);
  const char *clock = strchr(time->valuestring, 'T');
  char time_text[64];
  if (clock && strlen(clock + 1) >= 5) snprintf(time_text, sizeof(time_text), "Open-Meteo  %.5s", clock + 1);
  else snprintf(time_text, sizeof(time_text), "Open-Meteo");
  if (lvgl_port_lock(0)) {
    lv_obj_t *screen = lv_screen_active();
    lv_obj_set_style_bg_opa(screen, LV_OPA_COVER, 0);
    lv_obj_set_style_bg_color(screen, lv_color_hex(top), 0);
    lv_obj_set_style_bg_grad_color(screen, lv_color_hex(bottom), 0);
    lv_obj_set_style_bg_grad_dir(screen, LV_GRAD_DIR_VER, 0);
    lv_obj_set_style_text_color(status_label, foreground, 0);
    lv_obj_set_style_text_color(weather_city, foreground, 0);
    lv_obj_set_style_text_color(weather_temperature, foreground, 0);
    lv_obj_set_style_text_color(weather_condition, foreground, 0);
    lv_obj_set_style_text_color(weather_time, foreground, 0);
    lv_label_set_text(weather_city, city->valuestring);
    lv_label_set_text(weather_temperature, temp_text);
    lv_label_set_text(weather_condition, condition->valuestring);
    lv_label_set_text(weather_time, time_text);
    if (sunny) lv_obj_remove_flag(weather_sun, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(weather_sun, LV_OBJ_FLAG_HIDDEN);
    if (night) {
      lv_obj_remove_flag(weather_moon, LV_OBJ_FLAG_HIDDEN);
      lv_obj_remove_flag(weather_moon_cutout, LV_OBJ_FLAG_HIDDEN);
    } else {
      lv_obj_add_flag(weather_moon, LV_OBJ_FLAG_HIDDEN);
      lv_obj_add_flag(weather_moon_cutout, LV_OBJ_FLAG_HIDDEN);
    }
    if (storm) lv_obj_remove_flag(weather_lightning, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(weather_lightning, LV_OBJ_FLAG_HIDDEN);
    for (int i=0; i<5; ++i) {
      if (rainy) lv_obj_remove_flag(weather_rain[i], LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(weather_rain[i], LV_OBJ_FLAG_HIDDEN);
    }
    lv_obj_add_flag(answer_label, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(weather_art, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(weather_view, LV_OBJ_FLAG_HIDDEN);
    lvgl_port_unlock();
  }
  return true;
}

// Prompt repeatedly: a USB serial monitor often opens after the initial boot output.
static String read_line(const char *prompt) {
  String value;
  unsigned long last_prompt = 0;
  while (true) {
    if (last_prompt == 0 || millis() - last_prompt >= 10000) {
      Serial.println(prompt);
      last_prompt = millis();
    }
    while (Serial.available()) {
      char c = Serial.read();
      if (c == '\r' || c == '\n') {
        if (value.length()) return value;
      } else if (value.length() < 255) {
        value += c;
      }
    }
    delay(10);
  }
}

static void ask_event(lv_event_t *event) {
  last_activity_ms = millis();
  if (interaction == READY) interaction = START_RECORDING;
  else if (interaction == RECORDING) interaction = STOP_RECORDING;
  else if (interaction == SPEAKING) stop_speech_requested = true;
}

// These callbacks run in the LVGL task, under the existing LVGL/I2C lock.
static void volume_slider_event(lv_event_t *event) {
  last_activity_ms = millis();
  volume_activity_ms = millis();
  lv_event_code_t code = lv_event_get_code(event);
  int value = lv_slider_get_value(volume_slider);
  if (code == LV_EVENT_VALUE_CHANGED) {
    if (speaker_ready && es8311_voice_volume_set(speaker_codec, value, NULL) != ESP_OK) {
      lv_label_set_text(status_label, "Volume error");
      return;
    }
    speaker_volume = value;
  } else if (code == LV_EVENT_RELEASED && preferences_ready) {
    audio_preferences.putUChar("volume", (uint8_t)speaker_volume);
  }
}

static void volume_step_event(lv_event_t *event) {
  int step = (int)(intptr_t)lv_event_get_user_data(event);
  int value = max(0, min(100, speaker_volume + step));
  volume_activity_ms = last_activity_ms = millis();
  if (speaker_ready && es8311_voice_volume_set(speaker_codec, value, NULL) != ESP_OK) return;
  speaker_volume = value;
  lv_slider_set_value(volume_slider, value, LV_ANIM_OFF);
  if (preferences_ready) audio_preferences.putUChar("volume", (uint8_t)value);
}

static void volume_dismiss_event(lv_event_t *event) {
  if (lv_event_get_target(event) == volume_overlay) {
    last_activity_ms = millis();
    lv_obj_add_flag(volume_overlay, LV_OBJ_FLAG_HIDDEN);
    volume_visible = false;
  }
}

// Separable box blur on an RGB565 snapshot held in external PSRAM.
// Sliding window keeps each pass linear in the number of pixels.
static void volume_blur_pass(const uint16_t *src, uint16_t *dst, bool vertical) {
  constexpr int width = 360, height = 360, radius = 9;
  if (!vertical) {
    for (int y = 0; y < height; ++y) {
      const int row = y * width;
      unsigned r = 0, g = 0, b = 0;
      int count = 0;
      for (int k = 0; k <= radius; ++k) {
        uint16_t pixel = src[row + k];
        r += (pixel >> 11) & 31; g += (pixel >> 5) & 63; b += pixel & 31; ++count;
      }
      for (int x = 0; x < width; ++x) {
        dst[row + x] = ((r / count) << 11) | ((g / count) << 5) | (b / count);
        int leaving = x - radius;
        if (leaving >= 0) {
          uint16_t pixel = src[row + leaving];
          r -= (pixel >> 11) & 31; g -= (pixel >> 5) & 63; b -= pixel & 31; --count;
        }
        int entering = x + radius + 1;
        if (entering < width) {
          uint16_t pixel = src[row + entering];
          r += (pixel >> 11) & 31; g += (pixel >> 5) & 63; b += pixel & 31; ++count;
        }
      }
    }
  } else {
    for (int x = 0; x < width; ++x) {
      unsigned r = 0, g = 0, b = 0;
      int count = 0;
      for (int k = 0; k <= radius; ++k) {
        uint16_t pixel = src[k * width + x];
        r += (pixel >> 11) & 31; g += (pixel >> 5) & 63; b += pixel & 31; ++count;
      }
      for (int y = 0; y < height; ++y) {
        dst[y * width + x] = ((r / count) << 11) | ((g / count) << 5) | (b / count);
        int leaving = y - radius;
        if (leaving >= 0) {
          uint16_t pixel = src[leaving * width + x];
          r -= (pixel >> 11) & 31; g -= (pixel >> 5) & 63; b -= pixel & 31; --count;
        }
        int entering = y + radius + 1;
        if (entering < height) {
          uint16_t pixel = src[entering * width + x];
          r += (pixel >> 11) & 31; g += (pixel >> 5) & 63; b += pixel & 31; ++count;
        }
      }
    }
  }
}

static bool capture_volume_background() {
  constexpr size_t bytes = 360 * 360 * sizeof(uint16_t);
  if (!volume_pixels) volume_pixels = (uint16_t *)heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!volume_scratch) volume_scratch = (uint16_t *)heap_caps_malloc(bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!volume_pixels || !volume_scratch) {
    Serial.println("TEST_VOLUME snapshot=allocation_failed");
    return false;
  }
  if (lv_draw_buf_init(&volume_snapshot, 360, 360, LV_COLOR_FORMAT_RGB565, 0, volume_pixels, bytes) != LV_RESULT_OK) {
    Serial.println("TEST_VOLUME snapshot=init_failed");
    return false;
  }
  uint32_t started = millis();
  if (lv_snapshot_take_to_draw_buf(lv_screen_active(), LV_COLOR_FORMAT_RGB565, &volume_snapshot) != LV_RESULT_OK) {
    Serial.println("TEST_VOLUME snapshot=take_failed");
    return false;
  }
  uint32_t captured = millis();
  if (volume_snapshot.header.stride != 360 * sizeof(uint16_t)) {
    Serial.println("TEST_VOLUME snapshot=stride_failed");
    return false;
  }
  volume_blur_pass(volume_pixels, volume_scratch, false);
  volume_blur_pass(volume_scratch, volume_pixels, true);
  uint32_t blurred = millis();
  lv_image_cache_drop(&volume_snapshot);
  lv_image_set_src(volume_background, &volume_snapshot);
  lv_obj_set_size(volume_background, 360, 360);
  lv_obj_remove_flag(volume_background, LV_OBJ_FLAG_HIDDEN);
  Serial.printf("TEST_VOLUME snapshot=%lums blur=%lums\n", (unsigned long)(captured - started), (unsigned long)(blurred - captured));
  return true;
}

static void boot_button_poll(lv_timer_t *timer) {
  static bool previous = HIGH;
  static bool stable = HIGH;
  static uint32_t last_change = 0;
  bool reading = digitalRead(0);
  if (reading != previous) { previous = reading; last_change = millis(); }
  if (reading != stable && millis() - last_change >= 40) {
    stable = reading;
    if (stable == LOW) {
      volume_activity_ms = last_activity_ms = millis();
      if (lv_obj_has_flag(volume_overlay, LV_OBJ_FLAG_HIDDEN)) {
        if (!capture_volume_background()) lv_obj_add_flag(volume_background, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(volume_overlay, LV_OBJ_FLAG_HIDDEN);
        lv_obj_move_foreground(volume_overlay);
        volume_visible = true;
      } else {
        lv_obj_add_flag(volume_overlay, LV_OBJ_FLAG_HIDDEN);
        volume_visible = false;
      }
    }
  }
}

static void create_volume_overlay(lv_obj_t *screen) {
  volume_overlay = lv_obj_create(screen);
  lv_obj_set_size(volume_overlay, 360, 360);
  lv_obj_set_pos(volume_overlay, 0, 0);
  lv_obj_set_style_pad_all(volume_overlay, 0, 0);
  lv_obj_set_style_border_width(volume_overlay, 0, 0);
  lv_obj_set_style_bg_color(volume_overlay, lv_color_hex(0x242933), 0);
  lv_obj_set_style_bg_opa(volume_overlay, LV_OPA_COVER, 0);
  lv_obj_remove_flag(volume_overlay, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_event_cb(volume_overlay, volume_dismiss_event, LV_EVENT_CLICKED, NULL);
  volume_background = lv_image_create(volume_overlay);
  lv_obj_set_pos(volume_background, 0, 0);
  lv_obj_remove_flag(volume_background, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_flag(volume_background, LV_OBJ_FLAG_HIDDEN);
  lv_obj_t *dimmer = lv_obj_create(volume_overlay);
  lv_obj_set_size(dimmer, 360, 360);
  lv_obj_set_pos(dimmer, 0, 0);
  lv_obj_set_style_pad_all(dimmer, 0, 0);
  lv_obj_set_style_border_width(dimmer, 0, 0);
  lv_obj_set_style_bg_color(dimmer, lv_color_hex(0x101820), 0);
  lv_obj_set_style_bg_opa(dimmer, LV_OPA_70, 0);
  lv_obj_remove_flag(dimmer, (lv_obj_flag_t)(LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE));
  lv_obj_t *speaker_icon = lv_label_create(volume_overlay);
  lv_label_set_text(speaker_icon, LV_SYMBOL_VOLUME_MAX);
  lv_obj_set_style_text_font(speaker_icon, &lv_font_montserrat_32, 0);
  lv_obj_set_style_text_color(speaker_icon, lv_color_hex(0xffffff), 0);
  lv_obj_align(speaker_icon, LV_ALIGN_CENTER, 0, -55);
  volume_slider = lv_slider_create(volume_overlay);
  lv_slider_set_range(volume_slider, 0, 100);
  lv_slider_set_value(volume_slider, speaker_volume, LV_ANIM_OFF);
  lv_obj_set_size(volume_slider, 190, 14);
  lv_obj_align(volume_slider, LV_ALIGN_CENTER, 0, 15);
  lv_obj_set_style_bg_color(volume_slider, lv_color_hex(0x5f6a80), LV_PART_MAIN);
  lv_obj_set_style_bg_opa(volume_slider, LV_OPA_COVER, LV_PART_MAIN);
  lv_obj_set_style_radius(volume_slider, LV_RADIUS_CIRCLE, LV_PART_MAIN);
  lv_obj_set_style_bg_color(volume_slider, lv_color_hex(0x0878f9), LV_PART_INDICATOR);
  lv_obj_set_style_bg_opa(volume_slider, LV_OPA_COVER, LV_PART_INDICATOR);
  lv_obj_set_style_radius(volume_slider, LV_RADIUS_CIRCLE, LV_PART_INDICATOR);
  lv_obj_set_style_bg_color(volume_slider, lv_color_hex(0xffffff), LV_PART_KNOB);
  lv_obj_set_style_bg_opa(volume_slider, LV_OPA_COVER, LV_PART_KNOB);
  lv_obj_set_style_border_width(volume_slider, 0, LV_PART_KNOB);
  lv_obj_set_style_pad_all(volume_slider, 5, LV_PART_KNOB);
  lv_obj_set_style_shadow_width(volume_slider, 0, LV_PART_KNOB);
  lv_obj_set_ext_click_area(volume_slider, 14);
  lv_obj_add_event_cb(volume_slider, volume_slider_event, LV_EVENT_VALUE_CHANGED, NULL);
  lv_obj_add_event_cb(volume_slider, volume_slider_event, LV_EVENT_RELEASED, NULL);
  for (int i = 0; i < 2; ++i) {
    lv_obj_t *button = lv_button_create(volume_overlay);
    lv_obj_set_size(button, 44, 44);
    lv_obj_set_style_bg_opa(button, LV_OPA_TRANSP, 0);
    lv_obj_set_style_shadow_width(button, 0, 0);
    lv_obj_align(button, LV_ALIGN_CENTER, i == 0 ? -130 : 130, 15);
    lv_obj_add_event_cb(button, volume_step_event, LV_EVENT_CLICKED, (void *)(intptr_t)(i == 0 ? -10 : 10));
    lv_obj_t *label = lv_label_create(button);
    lv_label_set_text(label, i == 0 ? "-" : "+");
    lv_obj_set_style_text_font(label, &lv_font_montserrat_24, 0);
    lv_obj_set_style_text_color(label, lv_color_hex(0xdadada), 0);
    lv_obj_center(label);
  }
  lv_obj_add_flag(volume_overlay, LV_OBJ_FLAG_HIDDEN);
}

static void format_music_time(char *out, size_t size, uint32_t ms) {
  uint32_t seconds = ms / 1000;
  snprintf(out, size, "%u:%02u", (unsigned)(seconds / 60), (unsigned)(seconds % 60));
}

static uint32_t current_music_elapsed_ms() {
  if (!music_playing || music_duration_ms == 0) return 0;
  uint64_t elapsed = (uint64_t)music_base_elapsed_ms + (uint32_t)(millis() - music_base_ms);
  if (elapsed > music_duration_ms) elapsed = music_duration_ms;
  return (uint32_t)elapsed;
}

static void update_music_labels_locked(uint32_t elapsed_ms) {
  char elapsed[16], total[16];
  format_music_time(elapsed, sizeof(elapsed), elapsed_ms);
  format_music_time(total, sizeof(total), music_duration_ms);
  lv_label_set_text(music_elapsed_label, elapsed);
  lv_label_set_text(music_total_label, total);
}

static void show_music_locked() {
  lv_obj_add_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
  lv_obj_remove_flag(music_view, LV_OBJ_FLAG_HIDDEN);
  lv_obj_move_foreground(music_view);
  lv_obj_move_foreground(volume_overlay);
}

static void show_clock_locked() {
  lv_obj_add_flag(music_view, LV_OBJ_FLAG_HIDDEN);
  if (clock_valid) {
    lv_obj_remove_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(clock_view);
  } else {
    lv_obj_add_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
  }
  lv_obj_move_foreground(volume_overlay);
}

// Idle overlays: show music while playing, otherwise the clock. Never appear
// during an active conversation or while the volume overlay is open.
static void update_idle_views_locked() {
  bool volume_hidden = lv_obj_has_flag(volume_overlay, LV_OBJ_FLAG_HIDDEN);
  bool clock_hidden = lv_obj_has_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
  bool music_hidden = lv_obj_has_flag(music_view, LV_OBJ_FLAG_HIDDEN);
  bool idle = interaction == READY && volume_hidden;
  if (!idle) return;
  if (!music_playing && !music_hidden) {
    show_clock_locked();
  } else if (music_playing && !clock_hidden) {
    show_music_locked();
  } else if (music_playing && music_hidden && clock_hidden && millis() - last_activity_ms >= 30000) {
    show_music_locked();
  } else if (!music_playing && clock_hidden && music_hidden && clock_valid && millis() - last_activity_ms >= 30000) {
    show_clock_locked();
  }
}

static void music_tap_event(lv_event_t *event) {
  if (lv_event_get_target(event) == music_view) {
    last_activity_ms = millis();
    lv_obj_add_flag(music_view, LV_OBJ_FLAG_HIDDEN);
  }
}

static void music_slider_event(lv_event_t *event) {
  lv_event_code_t code = lv_event_get_code(event);
  last_activity_ms = millis();
  if (code == LV_EVENT_PRESSED) {
    if (music_can_seek) music_seeking = true;
  } else if (code == LV_EVENT_VALUE_CHANGED) {
    if (music_seeking && music_duration_ms > 0) {
      uint32_t elapsed = (uint32_t)(((uint64_t)music_duration_ms * lv_slider_get_value(music_seek_slider)) / 1000ULL);
      update_music_labels_locked(elapsed);
    }
  } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
    bool was_seeking = music_seeking;
    music_seeking = false;
    if (code == LV_EVENT_RELEASED && was_seeking && music_can_seek && music_duration_ms > 0) {
      uint32_t elapsed = (uint32_t)(((uint64_t)music_duration_ms * lv_slider_get_value(music_seek_slider)) / 1000ULL);
      music_base_elapsed_ms = elapsed;
      music_base_ms = millis();
      update_music_labels_locked(elapsed);
      music_seek_seconds = elapsed / 1000.0;
      music_seek_pending = true;
    } else {
      uint32_t elapsed = current_music_elapsed_ms();
      if (music_duration_ms > 0) {
        uint32_t value = (uint32_t)(((uint64_t)elapsed * 1000ULL) / music_duration_ms);
        lv_slider_set_value(music_seek_slider, (int32_t)value, LV_ANIM_OFF);
      }
      update_music_labels_locked(elapsed);
    }
  }
}

static void music_progress_timer_event(lv_timer_t *timer) {
  if (lv_obj_has_flag(music_view, LV_OBJ_FLAG_HIDDEN) || !music_playing || music_duration_ms == 0) return;
  if (music_seeking) return;
  uint32_t elapsed = current_music_elapsed_ms();
  uint32_t value = (uint32_t)(((uint64_t)elapsed * 1000ULL) / music_duration_ms);
  lv_slider_set_value(music_seek_slider, (int32_t)value, LV_ANIM_OFF);
  update_music_labels_locked(elapsed);
}

static void create_music_view(lv_obj_t *screen) {
  music_view = lv_obj_create(screen);
  lv_obj_set_size(music_view, 360, 360);
  lv_obj_set_pos(music_view, 0, 0);
  lv_obj_set_style_pad_all(music_view, 0, 0);
  lv_obj_set_style_border_width(music_view, 0, 0);
  lv_obj_set_style_radius(music_view, 0, 0);
  lv_obj_set_style_bg_color(music_view, lv_color_hex(0x0f1626), 0);
  lv_obj_set_style_bg_opa(music_view, LV_OPA_COVER, 0);
  lv_obj_remove_flag(music_view, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_flag(music_view, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(music_view, music_tap_event, LV_EVENT_CLICKED, NULL);
  music_art_frame = lv_obj_create(music_view);
  lv_obj_set_size(music_art_frame, 140, 140);
  lv_obj_align(music_art_frame, LV_ALIGN_TOP_MID, 0, 34);
  lv_obj_set_style_pad_all(music_art_frame, 0, 0);
  lv_obj_set_style_border_width(music_art_frame, 0, 0);
  lv_obj_set_style_radius(music_art_frame, 20, 0);
  lv_obj_set_style_bg_color(music_art_frame, lv_color_hex(0x1c2a45), 0);
  lv_obj_set_style_bg_opa(music_art_frame, LV_OPA_COVER, 0);
  lv_obj_set_style_clip_corner(music_art_frame, true, 0);
  lv_obj_remove_flag(music_art_frame, (lv_obj_flag_t)(LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_SCROLLABLE));
  music_art_placeholder = lv_label_create(music_art_frame);
  lv_label_set_text(music_art_placeholder, LV_SYMBOL_AUDIO);
  lv_obj_set_style_text_font(music_art_placeholder, &lv_font_montserrat_48, 0);
  lv_obj_set_style_text_color(music_art_placeholder, lv_color_hex(0x5a7198), 0);
  lv_obj_center(music_art_placeholder);
  music_art_image = lv_image_create(music_art_frame);
  lv_obj_set_size(music_art_image, 140, 140);
  lv_obj_set_pos(music_art_image, 0, 0);
  lv_obj_remove_flag(music_art_image, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_flag(music_art_image, LV_OBJ_FLAG_HIDDEN);
  music_title_label = lv_label_create(music_view);
  lv_obj_set_size(music_title_label, 280, 30);
  lv_label_set_long_mode(music_title_label, LV_LABEL_LONG_DOT);
  lv_obj_set_style_text_align(music_title_label, LV_TEXT_ALIGN_CENTER, 0);
  lv_obj_set_style_text_font(music_title_label, &lv_font_montserrat_24, 0);
  lv_obj_set_style_text_color(music_title_label, lv_color_hex(0xf4f7ff), 0);
  lv_label_set_text(music_title_label, "Not playing");
  lv_obj_align(music_title_label, LV_ALIGN_TOP_MID, 0, 188);
  music_artist_label = lv_label_create(music_view);
  lv_obj_set_size(music_artist_label, 280, 24);
  lv_label_set_long_mode(music_artist_label, LV_LABEL_LONG_DOT);
  lv_obj_set_style_text_align(music_artist_label, LV_TEXT_ALIGN_CENTER, 0);
  lv_obj_set_style_text_font(music_artist_label, &lv_font_montserrat_18, 0);
  lv_obj_set_style_text_color(music_artist_label, lv_color_hex(0xa9b8d6), 0);
  lv_label_set_text(music_artist_label, "");
  lv_obj_align(music_artist_label, LV_ALIGN_TOP_MID, 0, 222);
  music_seek_slider = lv_slider_create(music_view);
  lv_obj_set_size(music_seek_slider, 240, 16);
  lv_obj_align(music_seek_slider, LV_ALIGN_TOP_MID, 0, 252);
  lv_slider_set_range(music_seek_slider, 0, 1000);
  lv_slider_set_value(music_seek_slider, 0, LV_ANIM_OFF);
  lv_obj_set_style_bg_color(music_seek_slider, lv_color_hex(0x2b3854), LV_PART_MAIN);
  lv_obj_set_style_bg_opa(music_seek_slider, LV_OPA_COVER, LV_PART_MAIN);
  lv_obj_set_style_radius(music_seek_slider, LV_RADIUS_CIRCLE, LV_PART_MAIN);
  lv_obj_set_style_bg_color(music_seek_slider, lv_color_hex(0x0878f9), LV_PART_INDICATOR);
  lv_obj_set_style_bg_opa(music_seek_slider, LV_OPA_COVER, LV_PART_INDICATOR);
  lv_obj_set_style_radius(music_seek_slider, LV_RADIUS_CIRCLE, LV_PART_INDICATOR);
  lv_obj_set_style_bg_color(music_seek_slider, lv_color_hex(0x2b3854), LV_PART_MAIN | LV_STATE_DISABLED);
  lv_obj_set_style_bg_color(music_seek_slider, lv_color_hex(0x5d6f8e), LV_PART_INDICATOR | LV_STATE_DISABLED);
  lv_obj_set_style_bg_color(music_seek_slider, lv_color_hex(0xffffff), LV_PART_KNOB);
  lv_obj_set_style_bg_opa(music_seek_slider, LV_OPA_COVER, LV_PART_KNOB);
  lv_obj_set_style_bg_color(music_seek_slider, lv_color_hex(0x5d6f8e), LV_PART_KNOB | LV_STATE_DISABLED);
  lv_obj_set_style_border_width(music_seek_slider, 0, LV_PART_KNOB);
  lv_obj_set_style_pad_all(music_seek_slider, 3, LV_PART_KNOB);
  lv_obj_set_style_shadow_width(music_seek_slider, 0, LV_PART_KNOB);
  lv_obj_set_ext_click_area(music_seek_slider, 14);
  lv_obj_add_state(music_seek_slider, LV_STATE_DISABLED);
  lv_obj_add_event_cb(music_seek_slider, music_slider_event, LV_EVENT_PRESSED, NULL);
  lv_obj_add_event_cb(music_seek_slider, music_slider_event, LV_EVENT_VALUE_CHANGED, NULL);
  lv_obj_add_event_cb(music_seek_slider, music_slider_event, LV_EVENT_RELEASED, NULL);
  lv_obj_add_event_cb(music_seek_slider, music_slider_event, LV_EVENT_PRESS_LOST, NULL);
  music_elapsed_label = lv_label_create(music_view);
  lv_obj_set_style_text_font(music_elapsed_label, &lv_font_montserrat_16, 0);
  lv_obj_set_style_text_color(music_elapsed_label, lv_color_hex(0x9fb0cf), 0);
  lv_label_set_text(music_elapsed_label, "0:00");
  lv_obj_align(music_elapsed_label, LV_ALIGN_TOP_LEFT, 60, 281);
  music_total_label = lv_label_create(music_view);
  lv_obj_set_style_text_font(music_total_label, &lv_font_montserrat_16, 0);
  lv_obj_set_style_text_color(music_total_label, lv_color_hex(0x9fb0cf), 0);
  lv_label_set_text(music_total_label, "0:00");
  lv_obj_align(music_total_label, LV_ALIGN_TOP_RIGHT, -60, 281);
  lv_obj_add_flag(music_view, LV_OBJ_FLAG_HIDDEN);
}

static void music_clear_art_locked() {
  lv_image_set_src(music_art_image, NULL);
  lv_obj_add_flag(music_art_image, LV_OBJ_FLAG_HIDDEN);
  lv_obj_remove_flag(music_art_placeholder, LV_OBJ_FLAG_HIDDEN);
  music_art_loaded_id = "";
}

static bool fetch_music_artwork(const String &id) {
  HTTPClient http;
  http.setTimeout(2000);
  String url = music_artwork_url + id;
  if (!http.begin(url)) return false;
  http.addHeader("Authorization", "Bearer " + api_token);
  int status = http.GET();
  if (status != 200) { http.end(); return false; }
  int length = http.getSize();
  if (length != (int)MUSIC_ART_BYTES) { http.end(); return false; }
  if (!music_art_pixels) {
    music_art_pixels = (uint8_t *)heap_caps_malloc(MUSIC_ART_BYTES, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  }
  if (!music_art_pixels) { http.end(); return false; }
  WiFiClient *stream = http.getStreamPtr();
  size_t received = stream->readBytes(music_art_pixels, MUSIC_ART_BYTES);
  http.end();
  if (received != MUSIC_ART_BYTES) return false;
  if (lvgl_port_lock(0)) {
    if (!music_dsc_ready) {
      music_art_dsc.header.magic = LV_IMAGE_HEADER_MAGIC;
      music_art_dsc.header.cf = LV_COLOR_FORMAT_RGB565;
      music_art_dsc.header.flags = 0;
      music_art_dsc.header.w = 140;
      music_art_dsc.header.h = 140;
      music_art_dsc.header.stride = 140 * 2;
      music_art_dsc.data_size = MUSIC_ART_BYTES;
      music_art_dsc.data = music_art_pixels;
      music_dsc_ready = true;
    }
    lv_image_set_src(music_art_image, NULL);
    lv_image_set_src(music_art_image, &music_art_dsc);
    lv_obj_remove_flag(music_art_image, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(music_art_placeholder, LV_OBJ_FLAG_HIDDEN);
    music_art_loaded_id = id;
    lv_obj_invalidate(music_art_image);
    lvgl_port_unlock();
  }
  return true;
}

static void music_apply_stopped() {
  if (lvgl_port_lock(0)) {
    music_playing = false;
    music_can_seek = false;
    music_seeking = false;
    music_seek_pending = false;
    lv_obj_add_state(music_seek_slider, LV_STATE_DISABLED);
    update_idle_views_locked();
    lvgl_port_unlock();
  }
}

static void poll_music() {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  http.setTimeout(1500);
  if (!http.begin(music_url)) { music_apply_stopped(); return; }
  http.addHeader("Authorization", "Bearer " + api_token);
  int status = http.GET();
  if (status != 200) { http.end(); music_apply_stopped(); return; }
  String payload = http.getString();
  http.end();
  cJSON *json = cJSON_Parse(payload.c_str());
  if (!json) { music_apply_stopped(); return; }
  cJSON *state = cJSON_GetObjectItemCaseSensitive(json, "state");
  cJSON *duration = cJSON_GetObjectItemCaseSensitive(json, "duration");
  cJSON *elapsed = cJSON_GetObjectItemCaseSensitive(json, "elapsed");
  bool playing = cJSON_IsString(state) && state->valuestring && strcmp(state->valuestring, "playing") == 0;
  if (!playing || !cJSON_IsNumber(duration) || !cJSON_IsNumber(elapsed) || duration->valuedouble <= 0.2) {
    cJSON_Delete(json);
    music_apply_stopped();
    return;
  }
  cJSON *title = cJSON_GetObjectItemCaseSensitive(json, "title");
  cJSON *artist = cJSON_GetObjectItemCaseSensitive(json, "artist");
  cJSON *can_seek = cJSON_GetObjectItemCaseSensitive(json, "can_seek");
  cJSON *artwork = cJSON_GetObjectItemCaseSensitive(json, "artwork_id");
  String title_text = cJSON_IsString(title) && title->valuestring && title->valuestring[0] ? String(title->valuestring) : String("Unknown title");
  String artist_text = cJSON_IsString(artist) && artist->valuestring && artist->valuestring[0] ? String(artist->valuestring) : String("Unknown artist");
  double duration_s = min(duration->valuedouble, 86400.0);
  double elapsed_s = max(0.0, min(elapsed->valuedouble, duration_s));
  uint32_t duration_ms = (uint32_t)(duration_s * 1000.0 + 0.5);
  uint32_t elapsed_ms = (uint32_t)(elapsed_s * 1000.0 + 0.5);
  if (elapsed_ms > duration_ms) elapsed_ms = duration_ms;
  bool can_seek_now = cJSON_IsTrue(can_seek);
  String art_id;
  if (cJSON_IsString(artwork) && artwork->valuestring && strlen(artwork->valuestring) == 16) {
    bool hex = true;
    for (int i = 0; i < 16; ++i) {
      if (!isxdigit((unsigned char)artwork->valuestring[i])) { hex = false; break; }
    }
    if (hex) art_id = artwork->valuestring;
  }
  bool fetch_art = false;
  String art_to_fetch;
  if (lvgl_port_lock(0)) {
    music_playing = true;
    music_can_seek = can_seek_now;
    music_duration_ms = duration_ms;
    if (can_seek_now) lv_obj_remove_state(music_seek_slider, LV_STATE_DISABLED);
    else lv_obj_add_state(music_seek_slider, LV_STATE_DISABLED);
    if (!music_seeking && !music_seek_pending) {
      music_base_elapsed_ms = elapsed_ms;
      music_base_ms = millis();
      uint32_t slider_value = duration_ms ? (uint32_t)(((uint64_t)elapsed_ms * 1000ULL) / duration_ms) : 0;
      lv_slider_set_value(music_seek_slider, (int32_t)slider_value, LV_ANIM_OFF);
      update_music_labels_locked(elapsed_ms);
    } else {
      char total[16];
      format_music_time(total, sizeof(total), music_duration_ms);
      lv_label_set_text(music_total_label, total);
    }
    lv_label_set_text(music_title_label, title_text.c_str());
    lv_label_set_text(music_artist_label, artist_text.c_str());
    if (art_id.length() == 0) {
      music_art_attempt_id = "";
      if (music_art_loaded_id.length()) music_clear_art_locked();
    } else if (art_id != music_art_loaded_id) {
      if (music_art_loaded_id.length()) music_clear_art_locked();
      bool recently_failed = music_art_attempt_id == art_id && millis() - music_art_attempt_ms < 15000;
      if (!recently_failed) {
        fetch_art = true;
        art_to_fetch = art_id;
      }
    }
    update_idle_views_locked();
    lvgl_port_unlock();
  }
  cJSON_Delete(json);
  if (fetch_art) {
    if (fetch_music_artwork(art_to_fetch)) music_art_attempt_id = "";
    else {
      music_art_attempt_id = art_to_fetch;
      music_art_attempt_ms = millis();
    }
  }
}

static void send_music_seek(double position) {
  if (WiFi.status() != WL_CONNECTED) return;
  HTTPClient http;
  http.setTimeout(1500);
  if (!http.begin(music_seek_url)) return;
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", "Bearer " + api_token);
  char payload[48];
  snprintf(payload, sizeof(payload), "{\"position\":%.3f}", position);
  int status = http.POST((uint8_t *)payload, strlen(payload));
  http.end();
  Serial.printf("TEST_MUSIC_SEEK status=%d\n", status);
}

static bool sync_clock() {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setTimeout(5000);
  if (!http.begin(clock_url)) return false;
  http.addHeader("Authorization", "Bearer " + api_token);
  int status = http.GET();
  String payload = status == 200 ? http.getString() : "";
  http.end();
  cJSON *json = cJSON_Parse(payload.c_str());
  cJSON *epoch = json ? cJSON_GetObjectItemCaseSensitive(json, "epoch") : NULL;
  cJSON *offset = json ? cJSON_GetObjectItemCaseSensitive(json, "utc_offset_seconds") : NULL;
  bool valid = cJSON_IsNumber(epoch) && cJSON_IsNumber(offset) && epoch->valuedouble > 1600000000 &&
               offset->valueint >= -86400 && offset->valueint <= 86400;
  if (valid && lvgl_port_lock(0)) {
    clock_epoch = (int64_t)epoch->valuedouble;
    clock_start_us = esp_timer_get_time();
    clock_utc_offset = offset->valueint;
    clock_valid = true;
    lvgl_port_unlock();
  }
  if (json) cJSON_Delete(json);
  return valid;
}

static void clock_tap_event(lv_event_t *event) {
  last_activity_ms = millis();
  lv_obj_add_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
}

static void clock_timer_event(lv_timer_t *timer) {
  update_idle_views_locked();
  if (!clock_valid) return;
  if (!lv_obj_has_flag(clock_view, LV_OBJ_FLAG_HIDDEN)) {
    time_t local_seconds = (time_t)(clock_epoch + (esp_timer_get_time() - clock_start_us) / 1000000 + clock_utc_offset);
    struct tm local_time;
    if (gmtime_r(&local_seconds, &local_time)) {
      char time_text[16], date_text[40];
      strftime(time_text, sizeof(time_text), "%H:%M", &local_time);
      strftime(date_text, sizeof(date_text), "%A, %d %b", &local_time);
      lv_label_set_text(clock_time_label, time_text);
      lv_label_set_text(clock_date_label, date_text);
    }
  }
}

static void create_clock_view(lv_obj_t *screen) {
  clock_view = lv_obj_create(screen);
  lv_obj_set_size(clock_view, 360, 360);
  lv_obj_set_pos(clock_view, 0, 0);
  lv_obj_set_style_pad_all(clock_view, 0, 0);
  lv_obj_set_style_border_width(clock_view, 0, 0);
  lv_obj_set_style_bg_color(clock_view, lv_color_hex(0xffffff), 0);
  lv_obj_set_style_bg_opa(clock_view, LV_OPA_COVER, 0);
  lv_obj_remove_flag(clock_view, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_add_flag(clock_view, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_add_event_cb(clock_view, clock_tap_event, LV_EVENT_CLICKED, NULL);
  clock_time_label = lv_label_create(clock_view);
  lv_obj_set_style_text_font(clock_time_label, &lv_font_montserrat_48, 0);
  lv_obj_set_style_transform_scale_x(clock_time_label, 384, 0);
  lv_obj_set_style_transform_scale_y(clock_time_label, 384, 0);
  lv_obj_set_style_transform_pivot_x(clock_time_label, lv_pct(50), 0);
  lv_obj_set_style_transform_pivot_y(clock_time_label, lv_pct(50), 0);
  lv_label_set_text(clock_time_label, "--:--");
  lv_obj_align(clock_time_label, LV_ALIGN_CENTER, 0, -42);
  clock_date_label = lv_label_create(clock_view);
  lv_obj_set_style_text_font(clock_date_label, &lv_font_montserrat_24, 0);
  lv_label_set_text(clock_date_label, "");
  lv_obj_align(clock_date_label, LV_ALIGN_CENTER, 0, 24);
  lv_obj_t *hint = lv_label_create(clock_view);
  lv_obj_set_style_text_font(hint, &lv_font_montserrat_24, 0);
  lv_label_set_text(hint, "Tap to ask");
  lv_obj_align(hint, LV_ALIGN_BOTTOM_MID, 0, -55);
  lv_obj_add_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
}

// Matches Waveshare's Rev 2 ES7210 microphone example.
static bool microphone_init() {
  es7210_i2c_config_t config = {};
  config.i2c_addr = 0x40;
  mic_stage = "codec creation";
  if (es7210_new_codec(&config, &mic_codec) != ESP_OK) return false;
  es7210_codec_config_t codec = {};
  codec.i2s_format = ES7210_I2S_FMT_I2S;
  codec.mclk_ratio = 256;
  codec.sample_rate_hz = 16000;
  codec.bit_width = ES7210_I2S_BITS_16B;
  codec.mic_bias = ES7210_MIC_BIAS_2V87;
  codec.mic_gain = ES7210_MIC_GAIN_36DB;
  codec.flags.tdm_enable = false;
  mic_stage = "codec configuration";
  if (es7210_config_codec(mic_codec, &codec) != ESP_OK) return false;
  mic_stage = "codec volume";
  // Driver expects decibels in [-95, 32]; its demo's value 40 is invalid.
  if (es7210_config_volume(mic_codec, 0) != ESP_OK) return false;
  microphone.setPins(48, 38, 47, 39, 2);
  microphone.setTimeout(500);
  mic_stage = "I2S initialization";
  bool success = microphone.begin(I2S_MODE_STD, 16000, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO);
  if (success) mic_stage = "ready";
  return success;
}

// Rev 2 speaker codec shares the same I2S clock as the microphone.
static bool speaker_init() {
  pinMode(15, OUTPUT);
  digitalWrite(15, LOW);
  speaker_codec = es8311_create(I2C_NUM_0, ES8311_ADDRRES_0);
  if (!speaker_codec) return false;
  es8311_clock_config_t clock = {};
  clock.mclk_inverted = false;
  clock.sclk_inverted = false;
  clock.mclk_from_mclk_pin = true;
  clock.mclk_frequency = 16000 * 256;
  clock.sample_frequency = 16000;
  return es8311_init(speaker_codec, &clock, ES8311_RESOLUTION_16, ES8311_RESOLUTION_16) == ESP_OK &&
         es8311_voice_volume_set(speaker_codec, speaker_volume, NULL) == ESP_OK &&
         es8311_microphone_config(speaker_codec, false) == ESP_OK;
}

static SpeechResult speak_answer(const char *answer) {
  if (!speaker_ready) return SPEECH_FAILED;
  HTTPClient http;
  http.setTimeout(60000);
  if (!http.begin(speech_url)) return SPEECH_FAILED;
  http.addHeader("Content-Type", "application/json");
  http.addHeader("Authorization", "Bearer " + api_token);
  cJSON *body = cJSON_CreateObject();
  if (!body) { http.end(); return SPEECH_FAILED; }
  cJSON_AddStringToObject(body, "message", answer);
  char *encoded = cJSON_PrintUnformatted(body);
  cJSON_Delete(body);
  if (!encoded) { http.end(); return SPEECH_FAILED; }
  int status = http.POST((uint8_t *)encoded, strlen(encoded));
  cJSON_free(encoded);
  int length = http.getSize();
  if (status != 200 || length <= 0 || length > 16000 * 2 * 60 || (length % 2)) {
    Serial.printf("TEST_SPEECH_HTTP status=%d length=%d\n", status, length);
    http.end(); return SPEECH_FAILED;
  }
  uint8_t *pcm = (uint8_t *)heap_caps_malloc(length, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!pcm) { http.end(); return SPEECH_FAILED; }
  WiFiClient *stream = http.getStreamPtr();
  size_t received = stream->readBytes(pcm, length);
  http.end();
  if (received != (size_t)length) { free(pcm); return SPEECH_FAILED; }
  stop_speech_requested = false;
  interaction = SPEAKING;
  show_text(status_label, "");
  show_text(button_label, "Stop");
  enable_ask_button();
  digitalWrite(15, HIGH);
  int16_t stereo[512];
  bool ok = true;
  for (size_t offset = 0; offset < received / 2;) {
    if (stop_speech_requested) break;
    size_t count = min((size_t)256, received / 2 - offset);
    for (size_t i = 0; i < count; ++i) {
      int16_t sample = (int16_t)((uint16_t)pcm[(offset + i) * 2] | ((uint16_t)pcm[(offset + i) * 2 + 1] << 8));
      stereo[i * 2] = sample;
      stereo[i * 2 + 1] = sample;
    }
    if (microphone.write((uint8_t *)stereo, count * 4) != count * 4) { ok = false; break; }
    offset += count;
  }
  bool stopped = stop_speech_requested;
  interaction = PROCESSING;
  if (stopped) digitalWrite(15, LOW);
  delay(100); // Drain the last DMA buffers, muted if interrupted.
  digitalWrite(15, LOW);
  free(pcm);
  Serial.printf("TEST_SPEAKER %s\n", ok ? "played" : "write_failed");
  return stopped ? SPEECH_STOPPED : (ok ? SPEECH_PLAYED : SPEECH_FAILED);
}

void setup() {
  Serial.begin(115200);
  char session_buffer[17];
  snprintf(session_buffer, sizeof(session_buffer), "%08lx%08lx", (unsigned long)esp_random(), (unsigned long)esp_random());
  conversation_id = session_buffer;
  pinMode(0, INPUT_PULLUP);
  preferences_ready = audio_preferences.begin("desk-audio", false);
  if (preferences_ready) speaker_volume = min((int)audio_preferences.getUChar("volume", 75), 100);
  I2C_Init();
  TCA9554PWR_Init(0x00);
  Backlight_Init();
  LCD_Init();
  Lvgl_Init();
  lvgl_port_lock(0);
  lv_obj_t *screen = lv_screen_active();
  lv_obj_remove_flag(screen, LV_OBJ_FLAG_SCROLLABLE);
  weather_art = lv_obj_create(screen);
  lv_obj_set_size(weather_art, 360, 360);
  lv_obj_set_pos(weather_art, 0, 0);
  lv_obj_set_style_pad_all(weather_art, 0, 0);
  lv_obj_set_style_border_width(weather_art, 0, 0);
  lv_obj_set_style_bg_opa(weather_art, LV_OPA_TRANSP, 0);
  lv_obj_remove_flag(weather_art, LV_OBJ_FLAG_CLICKABLE);
  lv_obj_remove_flag(weather_art, LV_OBJ_FLAG_SCROLLABLE);
  weather_sun = lv_obj_create(weather_art);
  lv_obj_set_size(weather_sun, 45, 45); lv_obj_set_pos(weather_sun, 265, 52);
  lv_obj_set_style_radius(weather_sun, LV_RADIUS_CIRCLE, 0);
  lv_obj_set_style_bg_color(weather_sun, lv_color_hex(0xffd65a), 0);
  lv_obj_set_style_border_width(weather_sun, 0, 0); lv_obj_remove_flag(weather_sun, LV_OBJ_FLAG_CLICKABLE);
  weather_moon = lv_obj_create(weather_art);
  lv_obj_set_size(weather_moon, 38, 38); lv_obj_set_pos(weather_moon, 268, 55);
  lv_obj_set_style_radius(weather_moon, LV_RADIUS_CIRCLE, 0);
  lv_obj_set_style_bg_color(weather_moon, lv_color_hex(0xffe9a2), 0);
  lv_obj_set_style_border_width(weather_moon, 0, 0); lv_obj_remove_flag(weather_moon, LV_OBJ_FLAG_CLICKABLE);
  weather_moon_cutout = lv_obj_create(weather_art);
  lv_obj_set_size(weather_moon_cutout, 34, 34); lv_obj_set_pos(weather_moon_cutout, 278, 49);
  lv_obj_set_style_radius(weather_moon_cutout, LV_RADIUS_CIRCLE, 0);
  lv_obj_set_style_bg_color(weather_moon_cutout, lv_color_hex(0x182850), 0);
  lv_obj_set_style_border_width(weather_moon_cutout, 0, 0); lv_obj_remove_flag(weather_moon_cutout, LV_OBJ_FLAG_CLICKABLE);
  weather_lightning = lv_label_create(weather_art);
  lv_label_set_text(weather_lightning, LV_SYMBOL_CHARGE);
  lv_obj_set_style_text_font(weather_lightning, &lv_font_montserrat_42, 0);
  lv_obj_set_style_text_color(weather_lightning, lv_color_hex(0xffe580), 0);
  lv_obj_set_pos(weather_lightning, 270, 55);
  static lv_point_precise_t rain_points[5][2] = {{{0,0},{-5,13}},{{0,0},{-5,13}},{{0,0},{-5,13}},{{0,0},{-5,13}},{{0,0},{-5,13}}};
  static const int rain_x[5] = {35, 55, 300, 320, 310};
  static const int rain_y[5] = {115, 155, 115, 155, 195};
  for (int i=0; i<5; ++i) {
    weather_rain[i] = lv_line_create(weather_art);
    lv_line_set_points(weather_rain[i], rain_points[i], 2);
    lv_obj_set_style_line_color(weather_rain[i], lv_color_hex(0xb7e8ff), 0);
    lv_obj_set_style_line_width(weather_rain[i], 3, 0);
    lv_obj_set_pos(weather_rain[i], rain_x[i], rain_y[i]);
    lv_obj_remove_flag(weather_rain[i], LV_OBJ_FLAG_CLICKABLE);
  }
  lv_obj_add_flag(weather_art, LV_OBJ_FLAG_HIDDEN);
  status_label = lv_label_create(screen);
  lv_label_set_text(status_label, "Configure via USB serial");
  lv_obj_align(status_label, LV_ALIGN_TOP_MID, 0, 42);
  answer_label = lv_label_create(screen);
  lv_label_set_long_mode(answer_label, LV_LABEL_LONG_DOT);
  lv_obj_set_size(answer_label, 270, 135);
  lv_obj_set_style_text_font(answer_label, &lv_font_montserrat_42, 0);
  lv_obj_set_style_text_align(answer_label, LV_TEXT_ALIGN_CENTER, 0);
  lv_label_set_text(answer_label, "Waiting for setup");
  lv_obj_align(answer_label, LV_ALIGN_CENTER, 0, -25);
  weather_view = lv_obj_create(screen);
  lv_obj_set_size(weather_view, 300, 185); lv_obj_align(weather_view, LV_ALIGN_CENTER, 0, -15);
  lv_obj_set_style_bg_opa(weather_view, LV_OPA_TRANSP, 0);
  lv_obj_set_style_border_width(weather_view, 0, 0); lv_obj_set_style_pad_all(weather_view, 0, 0);
  lv_obj_remove_flag(weather_view, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_remove_flag(weather_view, LV_OBJ_FLAG_CLICKABLE);
  weather_city = lv_label_create(weather_view);
  lv_obj_set_width(weather_city, 280); lv_label_set_long_mode(weather_city, LV_LABEL_LONG_DOT);
  lv_obj_set_style_text_align(weather_city, LV_TEXT_ALIGN_CENTER, 0);
  lv_obj_set_style_text_font(weather_city, &lv_font_montserrat_32, 0); lv_obj_align(weather_city, LV_ALIGN_TOP_MID, 0, 0);
  weather_temperature = lv_label_create(weather_view);
  lv_obj_set_style_text_font(weather_temperature, &lv_font_montserrat_48, 0); lv_obj_align(weather_temperature, LV_ALIGN_TOP_MID, 0, 38);
  weather_condition = lv_label_create(weather_view);
  lv_obj_set_width(weather_condition, 280); lv_obj_set_style_text_align(weather_condition, LV_TEXT_ALIGN_CENTER, 0);
  lv_obj_set_style_text_font(weather_condition, &lv_font_montserrat_28, 0); lv_obj_align(weather_condition, LV_ALIGN_TOP_MID, 0, 100);
  weather_time = lv_label_create(weather_view); lv_obj_set_style_text_font(weather_time, &lv_font_montserrat_18, 0); lv_obj_align(weather_time, LV_ALIGN_BOTTOM_MID, 0, 0);
  lv_obj_add_flag(weather_view, LV_OBJ_FLAG_HIDDEN);
  thinking_view = lv_obj_create(screen);
  lv_obj_set_size(thinking_view, 270, 135);
  lv_obj_align(thinking_view, LV_ALIGN_CENTER, 0, -25);
  lv_obj_set_style_bg_opa(thinking_view, LV_OPA_TRANSP, 0);
  lv_obj_set_style_border_width(thinking_view, 0, 0);
  lv_obj_set_style_pad_all(thinking_view, 0, 0);
  lv_obj_remove_flag(thinking_view, LV_OBJ_FLAG_SCROLLABLE);
  lv_obj_remove_flag(thinking_view, LV_OBJ_FLAG_CLICKABLE);
  thinking_spinner = lv_arc_create(thinking_view);
  lv_obj_set_size(thinking_spinner, 64, 64);
  lv_obj_align(thinking_spinner, LV_ALIGN_TOP_MID, 0, 2);
  lv_arc_set_bg_angles(thinking_spinner, 0, 360);
  lv_arc_set_angles(thinking_spinner, 0, 90);
  lv_obj_set_style_arc_color(thinking_spinner, lv_color_hex(0xcfe2ff), LV_PART_MAIN);
  lv_obj_set_style_arc_color(thinking_spinner, lv_color_hex(0x0878f9), LV_PART_INDICATOR);
  lv_obj_set_style_arc_width(thinking_spinner, 7, LV_PART_MAIN);
  lv_obj_set_style_arc_width(thinking_spinner, 7, LV_PART_INDICATOR);
  lv_obj_set_style_opa(thinking_spinner, LV_OPA_TRANSP, LV_PART_KNOB);
  lv_obj_remove_flag(thinking_spinner, LV_OBJ_FLAG_CLICKABLE);
  lv_timer_create(thinking_timer_event, 30, NULL);
  lv_obj_t *thinking_label = lv_label_create(thinking_view);
  lv_label_set_text(thinking_label, "Thinking...");
  lv_obj_set_style_text_font(thinking_label, &lv_font_montserrat_32, 0);
  lv_obj_align(thinking_label, LV_ALIGN_BOTTOM_MID, 0, -2);
  lv_obj_add_flag(thinking_view, LV_OBJ_FLAG_HIDDEN);
  listening_view = lv_obj_create(screen);
  lv_obj_set_size(listening_view, 200, 100);
  lv_obj_align(listening_view, LV_ALIGN_CENTER, 0, -25);
  lv_obj_set_style_bg_opa(listening_view, LV_OPA_TRANSP, 0);
  lv_obj_set_style_border_width(listening_view, 0, 0);
  lv_obj_set_style_pad_all(listening_view, 0, 0);
  lv_obj_remove_flag(listening_view, (lv_obj_flag_t)(LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE));
  for (int i = 0; i < 5; ++i) {
    listening_bars[i] = lv_obj_create(listening_view);
    lv_obj_set_size(listening_bars[i], 12, 30);
    lv_obj_set_style_radius(listening_bars[i], LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(listening_bars[i], lv_color_hex(0x0878f9), 0);
    lv_obj_set_style_border_width(listening_bars[i], 0, 0);
    lv_obj_remove_flag(listening_bars[i], (lv_obj_flag_t)(LV_OBJ_FLAG_SCROLLABLE | LV_OBJ_FLAG_CLICKABLE));
    lv_obj_align(listening_bars[i], LV_ALIGN_CENTER, (i - 2) * 22, 0);
  }
  lv_obj_add_flag(listening_view, LV_OBJ_FLAG_HIDDEN);
  lv_timer_create(listening_timer_event, 140, NULL);
  ask_button = lv_button_create(screen);
  lv_obj_set_size(ask_button, 150, 62);
  lv_obj_align(ask_button, LV_ALIGN_BOTTOM_MID, 0, -30);
  lv_obj_add_event_cb(ask_button, ask_event, LV_EVENT_CLICKED, NULL);
  button_label = lv_label_create(ask_button);
  lv_obj_set_style_text_font(button_label, &lv_font_montserrat_32, 0);
  lv_label_set_text(button_label, "Ask");
  lv_obj_center(button_label);
  create_music_view(screen);
  create_clock_view(screen);
  create_volume_overlay(screen);
  lv_timer_create(boot_button_poll, 30, NULL);
  lv_timer_create(clock_timer_event, 1000, NULL);
  lv_timer_create(music_progress_timer_event, 500, NULL);
  lvgl_port_unlock();

  // The touch driver shares Wire with the microphone codec.
  lvgl_port_lock(0);
  mic_ready = microphone_init();
  speaker_ready = mic_ready && speaker_init();
  lvgl_port_unlock();
  if (!speaker_ready) Serial.println("Speaker initialization failed.");
  if (!mic_ready) Serial.println("Microphone initialization failed; check Rev 2 hardware.");
  bool storage_ready = connection_preferences.begin("desk-connect", false);
  bool configure = !storage_ready || connection_preferences.getBool("configure", false);
  if (storage_ready && configure) connection_preferences.putBool("configure", false);
  bool server_setup = storage_ready && connection_preferences.getBool("server_cfg", false);
  if (storage_ready && server_setup) connection_preferences.putBool("server_cfg", false);
  String host = storage_ready ? connection_preferences.getString("host", "") : "";
  String port = storage_ready ? connection_preferences.getString("port", "") : "";
  api_token = storage_ready ? connection_preferences.getString("token", "") : "";
  WiFi.mode(WIFI_STA);
  WiFi.persistent(false);
  WiFi.setAutoReconnect(true);
  if (!host.length() || !port.length() || !api_token.length()) configure = true;
  if (!configure) {
    show_text(status_label, "Connecting to Wi-Fi...");
    int recent = connection_preferences.getUChar("recent", 0);
    for (int attempt = 0; attempt < 4 && WiFi.status() != WL_CONNECTED; ++attempt) {
      int slot = (recent + attempt) % 4;
      String ssid_key = "ssid" + String(slot), password_key = "pass" + String(slot);
      String saved_ssid = connection_preferences.getString(ssid_key.c_str(), "");
      String saved_password = connection_preferences.getString(password_key.c_str(), "");
      if (!saved_ssid.length()) continue;
      WiFi.disconnect();
      WiFi.begin(saved_ssid.c_str(), saved_password.c_str());
      unsigned long start = millis();
      while (WiFi.status() != WL_CONNECTED && millis() - start < 15000) delay(250);
      if (WiFi.status() == WL_CONNECTED) connection_preferences.putUChar("recent", slot);
    }
    if (WiFi.status() != WL_CONNECTED) {
      Serial.println("Saved Wi-Fi unavailable. Configure over USB serial.");
      configure = true;
    }
  }
  if (configure) {
    String ssid = read_line("Wi-Fi network name:");
    String password = read_line("Wi-Fi password:");
    host = read_line("Mac IP address:");
    port = read_line("Server port:");
    api_token = read_line("Assistant access token:");
    WiFi.disconnect();
    WiFi.begin(ssid.c_str(), password.c_str());
    show_text(status_label, "Connecting to Wi-Fi...");
    unsigned long start = millis();
    while (WiFi.status() != WL_CONNECTED && millis() - start < 30000) delay(250);
    if (WiFi.status() != WL_CONNECTED) {
      show_text(status_label, "Wi-Fi failed; reset to retry");
      Serial.println("Wi-Fi connection failed. Reset to retry.");
      return;
    }
    if (storage_ready) {
      int slot = -1;
      for (int i = 0; i < 4; ++i) {
        String key = "ssid" + String(i);
        String saved = connection_preferences.getString(key.c_str(), "");
        if (saved == ssid) { slot = i; break; }
        if (!saved.length() && slot < 0) slot = i;
      }
      if (slot < 0) slot = (connection_preferences.getUChar("recent", 0) + 1) % 4;
      String ssid_key = "ssid" + String(slot), password_key = "pass" + String(slot);
      connection_preferences.putString(ssid_key.c_str(), ssid);
      connection_preferences.putString(password_key.c_str(), password);
      connection_preferences.putString("host", host);
      connection_preferences.putString("port", port);
      connection_preferences.putString("token", api_token);
      connection_preferences.putUChar("recent", slot);
      Serial.println("Connection settings saved.");
    }
    password = "";
  }
  if (server_setup && !configure) {
    Serial.println("Server settings update.");
    show_text(status_label, "Configuring server...");
    host = read_line("Mac IP address:");
    port = read_line("Server port:");
    api_token = read_line("Assistant access token:");
    if (storage_ready) {
      connection_preferences.putString("host", host);
      connection_preferences.putString("port", port);
      connection_preferences.putString("token", api_token);
      Serial.println("Server settings saved.");
    }
  }
  server_url = "http://" + host + ":" + port + "/v1/assistant/voice";
  speech_url = "http://" + host + ":" + port + "/v1/assistant/speech";
  clock_url = "http://" + host + ":" + port + "/v1/device/time";
  music_url = "http://" + host + ":" + port + "/v1/device/music";
  music_artwork_url = "http://" + host + ":" + port + "/v1/device/music/artwork/";
  music_seek_url = "http://" + host + ":" + port + "/v1/device/music/seek";
  Serial.print("Connected. Device IP: "); Serial.println(WiFi.localIP());
  show_text(status_label, mic_ready ? "Ready: tap Ask" : "Microphone failed");
  if (lvgl_port_lock(0)) {
    lv_obj_set_style_text_font(answer_label, &lv_font_montserrat_32, 0);
    lvgl_port_unlock();
  }
  show_text(answer_label, "Tap Ask, then speak.");
  if (sync_clock() && lvgl_port_lock(0)) {
    lv_obj_remove_flag(clock_view, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_foreground(clock_view);
    lvgl_port_unlock();
  }
  last_activity_ms = millis();
}

void loop() {
  if (interaction == READY && Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (serial_command == "configure") {
        connection_preferences.putBool("configure", true);
        ESP.restart();
      }
      if (serial_command == "server-config") {
        connection_preferences.putBool("server_cfg", true);
        ESP.restart();
      }
      if (serial_command == "test-start") interaction = START_RECORDING;
      if (serial_command == "test-status") Serial.printf("TEST_MIC status=%s\n", mic_stage);
      serial_command = "";
    } else if (serial_command.length() < 24) serial_command += c;
  }
  if (interaction == READY && WiFi.status() == WL_CONNECTED && !volume_visible) {
    if (music_seek_pending && lvgl_port_lock(0)) {
      double position = music_seek_seconds;
      music_seek_pending = false;
      lvgl_port_unlock();
      send_music_seek(position);
      last_music_poll_ms = 0;
    }
    if (interaction == READY && (last_music_poll_ms == 0 || millis() - last_music_poll_ms >= MUSIC_POLL_INTERVAL_MS)) {
      last_music_poll_ms = millis();
      poll_music();
    }
  }
  if (interaction != START_RECORDING) { delay(20); return; }
  if (WiFi.status() != WL_CONNECTED || !mic_ready) {
    show_text(status_label, mic_ready ? "Wi-Fi disconnected" : "Microphone failed");
    Serial.printf("TEST_START_FAILED wifi=%d mic=%s\n", (int)WiFi.status(), mic_stage);
    interaction = READY;
    return;
  }
  int16_t *audio = (int16_t *)heap_caps_malloc(MAX_SAMPLES * sizeof(int16_t), MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
  if (!audio) { show_text(status_label, "Out of memory"); interaction = READY; return; }
  show_text_view();
  last_activity_ms = millis();
  show_text(status_label, "Listening - 10s left");
  set_listening_view(true);
  show_text(button_label, "Send");
  interaction = RECORDING;
  Serial.println("TEST_LISTENING");
  size_t samples = 0;
  int peak = 0;
  int16_t stereo[1024];
  unsigned long started = millis();
  unsigned long last_voice = started;
  unsigned long shown_second = 0;
  uint64_t noise_sum = 0;
  size_t noise_frames = 0;
  unsigned voiced_blocks = 0;
  bool heard_speech = false;
  while (interaction == RECORDING && samples < MAX_SAMPLES && millis() - started < 10000) {
    size_t bytes = microphone.readBytes((char *)stereo, sizeof(stereo));
    size_t frames = bytes / (2 * sizeof(int16_t));
    uint64_t block_energy = 0;
    for (size_t i = 0; i < frames && samples < MAX_SAMPLES; ++i) {
      int16_t value = stereo[i * 2];
      block_energy += abs((int)value);
      audio[samples++] = value;
      int magnitude = abs((int)value);
      if (magnitude > peak) peak = magnitude;
    }
    if (frames) {
      unsigned long elapsed = millis() - started;
      unsigned long second = elapsed / 1000;
      if (second != shown_second && interaction == RECORDING) {
        shown_second = second;
        char listen_status[32];
        snprintf(listen_status, sizeof(listen_status), "Listening - %lus left", 10 - min(10UL, second));
        show_text(status_label, listen_status);
      }
      unsigned level = block_energy / frames;
      if (elapsed < 400) { noise_sum += block_energy; noise_frames += frames; }
      else {
        unsigned noise = noise_frames ? noise_sum / noise_frames : 0;
        unsigned threshold = max(350U, min(4000U, noise * 3U));
        if (level >= threshold) {
          if (++voiced_blocks >= 3) { heard_speech = true; last_voice = millis(); }
        } else voiced_blocks = 0;
        if (heard_speech && millis() - last_voice >= 1500) break;
        if (!heard_speech && elapsed >= 6000) break;
      }
    }
    while (Serial.available()) {
      char c = Serial.read();
      if (c == '\n' || c == '\r') {
        if (serial_command == "test-stop") interaction = STOP_RECORDING;
        serial_command = "";
      } else if (serial_command.length() < 24) serial_command += c;
    }
    if (!bytes) delay(10);
  }
  interaction = PROCESSING;
  set_listening_view(false);
  bool limit_reached = millis() - started >= 10000 || samples >= MAX_SAMPLES;
  Serial.printf("TEST_RECORDED samples=%u peak=%d\n", (unsigned)samples, peak);
  show_text(button_label, "Wait");
  if (!heard_speech || samples < 4000) {
    free(audio);
    show_text(status_label, "No speech detected. Try again.");
    show_text(answer_label, "Tap Ask, then speak.");
    show_text(button_label, "Ask");
    interaction = READY;
    return;
  }
  show_text(status_label, limit_reached ? "10 second limit reached" : "");
  set_thinking_view(true);
  HTTPClient http;
  http.setTimeout(60000);
  if (!http.begin(server_url)) {
    free(audio);
    set_thinking_view(false);
    enable_ask_button();
    show_text(status_label, "Invalid server address");
    show_text(button_label, "Ask");
    interaction = READY;
    return;
  }
  http.addHeader("Content-Type", "application/octet-stream");
  http.addHeader("X-Desk-Session", conversation_id);
  http.addHeader("Authorization", "Bearer " + api_token);
  int status = http.POST((uint8_t *)audio, samples * sizeof(int16_t));
  set_thinking_view(false);
  Serial.printf("TEST_HTTP status=%d\n", status);
  free(audio);
  if (status == 200) {
    String payload = http.getString();
    cJSON *json = cJSON_Parse(payload.c_str());
    cJSON *transcript = json ? cJSON_GetObjectItemCaseSensitive(json, "transcript") : NULL;
    cJSON *answer = json ? cJSON_GetObjectItemCaseSensitive(json, "answer") : NULL;
    if (cJSON_IsString(transcript) && cJSON_IsString(answer) && transcript->valuestring && answer->valuestring) {
      String display_answer = clean_display_answer(String(answer->valuestring));
      show_text(answer_label, display_answer.c_str());
      show_weather(cJSON_GetObjectItemCaseSensitive(json, "display"));
      show_text(status_label, "Preparing speech...");
      SpeechResult spoken = speak_answer(answer->valuestring);
      show_text(status_label, spoken == SPEECH_STOPPED ? "Stopped. Tap Ask" :
                spoken == SPEECH_PLAYED ? "" : "Speech failed; text shown");
    } else show_text(status_label, "Invalid response");
    if (json) cJSON_Delete(json);
  } else {
    String payload = status > 0 ? http.getString() : "";
    cJSON *json = cJSON_Parse(payload.c_str());
    cJSON *error = json ? cJSON_GetObjectItemCaseSensitive(json, "error") : NULL;
    cJSON *message = error ? cJSON_GetObjectItemCaseSensitive(error, "message") : NULL;
    show_text(answer_label, cJSON_IsString(message) && message->valuestring ? message->valuestring : "Could not reach the server.");
    if (json) cJSON_Delete(json);
    show_text(status_label, "Request failed; try again");
    Serial.printf("Voice request failed: %d\n", status);
  }
  http.end();
  show_text(button_label, "Ask");
  enable_ask_button();
  interaction = READY;
  last_activity_ms = millis();
}

