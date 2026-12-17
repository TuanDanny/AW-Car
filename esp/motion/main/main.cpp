#include "runtime.hpp"
#include "laser_diag.hpp"
#include "sensor_telemetry.hpp"
#include "ultrasonic.hpp"
#include "network_manager.hpp"
#include <cstring>
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "nvs_flash.h"
#include "management.hpp"
#ifndef SIMPLE_BUILD_ID
#define SIMPLE_BUILD_ID "simplev1-dev"
#endif

namespace {
constexpr int kPowerWaitMs=1000;
constexpr int kStageGapMs=250;

void startup_stage(const char* stage) {
    ESP_LOGI("simple_motion","startup stage=%s uptime_ms=%lld",stage,esp_timer_get_time()/1000);
}

void wifi_event(void*,esp_event_base_t,int32_t id,void* data) {
    if(id==WIFI_EVENT_AP_STACONNECTED) {
        const auto* event=static_cast<wifi_event_ap_staconnected_t*>(data);
        ESP_LOGI("simple_ap","client_join aid=%d",event->aid);
    } else if(id==WIFI_EVENT_AP_STADISCONNECTED) {
        const auto* event=static_cast<wifi_event_ap_stadisconnected_t*>(data);
        ESP_LOGI("simple_ap","client_leave aid=%d reason=%d",event->aid,event->reason);
        // WS close or the independent Manual500ms deadline owns motion stop.
        // Another station leaving must not stop the current controller.
    }
}
}
extern "C" void app_main() {
    motion::Runtime::hold_driver_disabled();
    ESP_LOGI("simple_motion","startup stage=power_wait reset_reason=%d wait_ms=%d",
             static_cast<int>(esp_reset_reason()),kPowerWaitMs);
    vTaskDelay(pdMS_TO_TICKS(kPowerWaitMs));
    // Refuse NVS init errors; never erase stored identities/configuration implicitly.
    ESP_ERROR_CHECK(nvs_flash_init());
    startup_stage("control_start");
    motion::Runtime::get().start();
    vTaskDelay(pdMS_TO_TICKS(kStageGapMs));
    startup_stage("wifi_start");
    motion::start_network();
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT,ESP_EVENT_ANY_ID,wifi_event,nullptr));
    motion::start_edge_inputs();
    motion::start_web();
    management::start_boot_guard([] { motion::Runtime::get().check_local_boot(); });
    ESP_LOGI("simple_motion","build=%s AP+STA ready http://192.168.4.1; UART13/14 SPI42/41/40/39 STBY10; PID=off",SIMPLE_BUILD_ID);
    vTaskDelay(pdMS_TO_TICKS(kStageGapMs));
    startup_stage("tof_start");
    motion::start_laser_diagnostics();
    vTaskDelay(pdMS_TO_TICKS(kStageGapMs));
    startup_stage("mpu_start");
    motion::start_mpu_telemetry();
    vTaskDelay(pdMS_TO_TICKS(kStageGapMs));
    startup_stage("ultrasonic_start");
    motion::start_ultrasonic_telemetry();
}
