#include <esp_log.h>
#include <esp_err.h>
#include <nvs.h>
#include <nvs_flash.h>
#include <driver/gpio.h>
#include <esp_event.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <freertos/FreeRTOS.h>
#include <freertos/task.h>

#include "application.h"
#include "car/runtime.h"
#include "management.hpp"
#include "boards/aw-car/status_led.h"

#define TAG "main"
#ifndef SIMPLE_BUILD_ID
#define SIMPLE_BUILD_ID "simplev1-dev"
#endif

extern "C" void app_main(void)
{
    ESP_LOGI(TAG,"build=%s Brain STA-only / UART17-18 / no dashboard",SIMPLE_BUILD_ID);
    ESP_LOGI(TAG,"startup stage=app reset_reason=%d uptime_ms=%lld",
             static_cast<int>(esp_reset_reason()), esp_timer_get_time()/1000);
    constexpr int kPowerWaitMs = 3000;
    GetAwCarStatusLed().Observe(false, false, false, false);
    ESP_LOGI(TAG,"startup stage=power_wait wait_ms=%d", kPowerWaitMs);
    vTaskDelay(pdMS_TO_TICKS(kPowerWaitMs));
    // Initialize NVS flash for WiFi configuration
    esp_err_t ret = nvs_flash_init();
    ESP_ERROR_CHECK(ret);

    // Initialize and run the application
    auto& app = Application::GetInstance();
    app.Initialize();
    management::start_boot_guard([] {
        Application::GetInstance().Schedule([] {
            if(brain::Runtime::Get().WorkerHealthy()) management::confirm_local_boot();
        });
    });
    app.Run();  // This function runs the main event loop and never returns
}
