#include "ultrasonic.hpp"
#include "runtime.hpp"
#include "ultrasonic_schedule.hpp"
#include <atomic>
#include <cstring>

#include "driver/gpio.h"
#include "driver/mcpwm_cap.h"
#include "esp_log.h"
#include "esp_rom_sys.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"

namespace motion {
namespace {
constexpr char kTag[] = "ultrasonic";

struct Channel {
    const char* name;
    gpio_num_t trigger;
    gpio_num_t echo;
    mcpwm_cap_channel_handle_t capture{};
};

Channel channels[] = {
    {"front", GPIO_NUM_1, GPIO_NUM_15},  // U19
    {"left", GPIO_NUM_2, GPIO_NUM_16},   // U20
    {"right", GPIO_NUM_21, GPIO_NUM_4},  // U21
};

struct Reading {
    const char* status = "initializing";
    uint32_t mm{};
    int64_t started_us{};
};

Reading readings[3]{};
std::atomic<UltrasonicSchedule::Priority> priority{UltrasonicSchedule::Priority::Normal};
portMUX_TYPE readings_mux = portMUX_INITIALIZER_UNLOCKED;

void publish(size_t index, Reading sample) {
    portENTER_CRITICAL(&readings_mux);
    readings[index] = sample;
    portEXIT_CRITICAL(&readings_mux);
    Runtime::get().sensor_updated();
}

bool capture_edge(mcpwm_cap_channel_handle_t, const mcpwm_capture_event_data_t* edge, void* arg) {
    BaseType_t higher_priority_woken = pdFALSE;
    xQueueSendFromISR(static_cast<QueueHandle_t>(arg), edge, &higher_priority_woken);
    return higher_priority_woken == pdTRUE;
}

bool configure_channel(Channel& channel, mcpwm_cap_timer_handle_t timer, QueueHandle_t edges) {
    gpio_config_t output{};
    output.pin_bit_mask = 1ULL << channel.trigger;
    output.mode = GPIO_MODE_OUTPUT;
    if (gpio_set_level(channel.trigger, 0) != ESP_OK || gpio_config(&output) != ESP_OK)
        return false;

    mcpwm_capture_channel_config_t config{};
    config.gpio_num = channel.echo;
    config.prescale = 1;
    config.flags.pos_edge = true;
    config.flags.neg_edge = true;
    if (mcpwm_new_capture_channel(timer, &config, &channel.capture) != ESP_OK)
        return false;
    mcpwm_capture_event_callbacks_t callbacks{};
    callbacks.on_cap = capture_edge;
    if (mcpwm_capture_channel_register_event_callbacks(channel.capture, &callbacks, edges) == ESP_OK)
        return true;
    mcpwm_del_capture_channel(channel.capture);
    channel.capture = nullptr;
    return false;
}

TickType_t wait_ticks(int64_t us) {
    // Round up so a short wait always yields to other tasks.
    return pdMS_TO_TICKS((us + 999) / 1000) + 1;
}

Reading read_echo(QueueHandle_t edges, uint32_t resolution_hz, int64_t deadline) {
    uint32_t rising_tick{};
    bool saw_rise = false;
    bool invalid_pulse = false;
    for (auto remaining = deadline - esp_timer_get_time(); remaining > 0;
         remaining = deadline - esp_timer_get_time()) {
        mcpwm_capture_event_data_t edge{};
        if (xQueueReceive(edges, &edge, wait_ticks(remaining)) != pdTRUE) break;
        if (edge.cap_edge == MCPWM_CAP_EDGE_POS) {
            rising_tick = edge.cap_value;
            saw_rise = true;
        } else if (saw_rise) {
            saw_rise = false;
            const uint32_t ticks = edge.cap_value - rising_tick;  // Unsigned timer wrap.
            // Round-trip sound at 343 m/s (about 20 °C), rounded to mm.
            const uint64_t scale = 2ULL * resolution_hz;
            const uint64_t mm = (uint64_t(ticks) * 343000 + scale / 2) / scale;
            const auto distance_class = ultrasonic_distance_class(mm);
            if (distance_class == EchoDistance::InRange) return {"ok", uint32_t(mm)};
            if (distance_class == EchoDistance::TooFar) return {"no_echo"};
            invalid_pulse = true;
        }
    }
    return {ultrasonic_timeout_status(invalid_pulse)};
}

Reading measure(const Channel& channel, QueueHandle_t edges, uint32_t resolution_hz) {
    if (gpio_get_level(channel.echo)) return {"echo_busy"};
    xQueueReset(edges);
    if (mcpwm_capture_channel_enable(channel.capture) != ESP_OK) return {"driver_error"};

    gpio_set_level(channel.trigger, 1);
    esp_rom_delay_us(12);
    gpio_set_level(channel.trigger, 0);

    const auto result = read_echo(edges, resolution_hz, esp_timer_get_time() + UltrasonicSchedule::kEchoTimeoutUs);
    if (mcpwm_capture_channel_disable(channel.capture) != ESP_OK) return {"driver_error"};
    return result;
}

void ultrasonic_task(void*) {
    const auto edges = xQueueCreate(8, sizeof(mcpwm_capture_event_data_t));
    mcpwm_cap_timer_handle_t timer{};
    mcpwm_capture_timer_config_t config{};
    config.clk_src = MCPWM_CAPTURE_CLK_SRC_APB;
    uint32_t resolution_hz{};
    const bool timer_ready = edges && mcpwm_new_capture_timer(&config, &timer) == ESP_OK &&
        mcpwm_capture_timer_get_resolution(timer, &resolution_hz) == ESP_OK && resolution_hz &&
        mcpwm_capture_timer_enable(timer) == ESP_OK;
    if (!timer_ready || mcpwm_capture_timer_start(timer) != ESP_OK) {
        if (timer_ready) mcpwm_capture_timer_disable(timer);
        if (timer) mcpwm_del_capture_timer(timer);
        if (edges) vQueueDelete(edges);
        ESP_LOGW(kTag, "Capture timer setup failed");
        for (size_t i = 0; i < 3; ++i) publish(i, {"driver_error"});
        vTaskDelete(nullptr);
        return;
    }
    for (size_t i = 0; i < 3; ++i) {
        if (!configure_channel(channels[i], timer, edges)) {
            ESP_LOGW(kTag, "%s channel setup failed", channels[i].name);
            publish(i, {"driver_error"});
        }
    }
    UltrasonicSchedule schedule;
    for (;;) {
        const auto index = schedule.index();
        const auto slot_end = esp_timer_get_time() + UltrasonicSchedule::kSlotUs;
        if (channels[index].capture) {
            const auto started_us = esp_timer_get_time();
            auto sample = measure(channels[index], edges, resolution_hz);
            sample.started_us = started_us;
            publish(index, sample);
        }
        const auto remaining = slot_end - esp_timer_get_time();
        if (remaining > 0) vTaskDelay(wait_ticks(remaining));

        schedule.advance(priority.load(std::memory_order_relaxed));
    }
}
} // namespace

void start_ultrasonic_telemetry() {
    if (xTaskCreatePinnedToCore(ultrasonic_task, "ultrasonic", 4096, nullptr, 1, nullptr, 0) != pdPASS) {
        for (size_t i = 0; i < 3; ++i) publish(i, {"driver_error"});
    }
}

void prioritize_ultrasonic(UltrasonicSchedule::Priority selected) {
    priority.store(selected, std::memory_order_relaxed);
}

UltrasonicRanges ultrasonic_ranges() {
    UltrasonicRanges result{};
    portENTER_CRITICAL(&readings_mux);
    for (size_t i = 0; i < result.size(); ++i)
        result[i] = {readings[i].mm, uint64_t(readings[i].started_us)};
    portEXIT_CRITICAL(&readings_mux);
    return result;
}

std::array<UltrasonicDiagnostic, 3> ultrasonic_diagnostics() {
    std::array<UltrasonicDiagnostic, 3> result{};
    portENTER_CRITICAL(&readings_mux);
    for (size_t i = 0; i < result.size(); ++i)
        result[i] = {{readings[i].mm, uint64_t(readings[i].started_us)}, readings[i].status};
    portEXIT_CRITICAL(&readings_mux);
    return result;
}

UltrasonicRanges ultrasonic_guard_ranges(uint16_t clearance) {
    UltrasonicRanges result{};
    portENTER_CRITICAL(&readings_mux);
    const auto now = uint64_t(esp_timer_get_time());
    for (size_t i = 0; i < result.size(); ++i)
        result[i] = guard_sample(readings[i].mm, readings[i].started_us,
                                 std::strcmp(readings[i].status, "ok") == 0, clearance, now);
    portEXIT_CRITICAL(&readings_mux);
    return result;
}

void add_ultrasonic_status(cJSON* sensors) {
    auto* ultrasonic = cJSON_AddObjectToObject(sensors, "ultrasonic");
    if (!ultrasonic) return;
    Reading snapshot[3];
    portENTER_CRITICAL(&readings_mux);
    for (size_t i = 0; i < 3; ++i) snapshot[i] = readings[i];
    portEXIT_CRITICAL(&readings_mux);
    const auto now = esp_timer_get_time();
    for (size_t i = 0; i < 3; ++i) {
        const auto& sample = snapshot[i];
        auto* channel = cJSON_AddObjectToObject(ultrasonic, channels[i].name);
        if (!channel) continue;
        const bool stale = sample.started_us && now - sample.started_us > kUltrasonicDisplayMaxAgeUs;
        cJSON_AddStringToObject(channel, "status", stale ? "stale" : sample.status);
        if (!stale && sample.mm) cJSON_AddNumberToObject(channel, "mm", sample.mm);
    }
}
} // namespace motion
