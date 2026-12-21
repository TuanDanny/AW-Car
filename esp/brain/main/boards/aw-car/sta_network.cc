#include "sta_network.h"
#include "car/runtime.h"
#include "local_web_monitor.h"
#include "management.hpp"
#include <ssid_manager.h>
#include <cJSON.h>
#include <esp_log.h>
#include <esp_netif_sntp.h>
#include <esp_timer.h>
#include <esp_wifi.h>
#include <algorithm>
#include <cstdlib>
#include <cstring>
#include <ctime>
#ifdef SIMPLE_BRAIN_BENCH_WIFI_FAULT
#include <driver/usb_serial_jtag.h>
#include <driver/usb_serial_jtag_vfs.h>
#include <fcntl.h>
#include <unistd.h>
#endif

namespace {
#ifndef SIMPLE_BUILD_ID
#define SIMPLE_BUILD_ID "simplev1-dev"
#endif
void DescribeBrain(char* output,size_t capacity) { brain::Runtime::Get().Diagnostics(output,capacity); }
bool EnterUpdate() { return brain::Runtime::Get().BeginUpdate(); }
void LeaveUpdate() { brain::Runtime::Get().EndUpdate(); }
constexpr uint32_t kUp = 1, kDown = 2;
bool sntp_ready = false;
uint64_t Now() { return esp_timer_get_time()/1000; }
void Disconnect() {
    const auto err=esp_wifi_disconnect();
    if(err!=ESP_OK && err!=ESP_ERR_WIFI_NOT_CONNECT)
        ESP_LOGW("BrainSTA","disconnect failed: %s",esp_err_to_name(err));
}
}
void StaNetwork::Notify(NetworkEvent event, const std::string& data) {
    if (callback_) callback_(event, data);
}
void StaNetwork::Start(NetworkEventCallback callback) {
    callback_ = std::move(callback);
    configurations_ = xQueueCreate(1, sizeof(Credentials));
    ESP_ERROR_CHECK(configurations_ ? ESP_OK : ESP_ERR_NO_MEM);
    ESP_ERROR_CHECK(esp_netif_init());
    auto err = esp_event_loop_create_default();
    ESP_ERROR_CHECK(err == ESP_ERR_INVALID_STATE ? ESP_OK : err);
    // SNTP runs asynchronously; certificate validation remains enabled.
    // Set local display time for Vietnam without changing the system's UTC clock.
    setenv("TZ", "ICT-7", 1);
    tzset();
    esp_sntp_config_t time_config = ESP_NETIF_SNTP_DEFAULT_CONFIG("pool.ntp.org");
    time_config.start = false;
    time_config.wait_for_sync = false;
    time_config.sync_cb = [](struct timeval*) { ESP_LOGI("BrainSTA", "System clock synchronized"); };
    const auto time_err = esp_netif_sntp_init(&time_config);
    sntp_ready = time_err == ESP_OK;
    if (!sntp_ready) ESP_LOGW("BrainSTA", "Clock sync init failed: %s", esp_err_to_name(time_err));
    netif_ = esp_netif_create_default_wifi_sta();
    ESP_ERROR_CHECK(netif_ ? ESP_OK : ESP_ERR_NO_MEM);
    constexpr char kApSsid[] = "Brain-Viet";
    constexpr char kApPassword[] = CONFIG_BRAIN_SOFTAP_PASSWORD;
    constexpr size_t kPasswordLength = sizeof(kApPassword) - 1;
    const bool ap_enabled = kPasswordLength >= 8 && kPasswordLength <= 63;
    if (ap_enabled) {
        ap_netif_ = esp_netif_create_default_wifi_ap();
        ESP_ERROR_CHECK(ap_netif_ ? ESP_OK : ESP_ERR_NO_MEM);
    }
    ESP_ERROR_CHECK(esp_netif_set_hostname(netif_, "AW-Car-Brain"));
    wifi_init_config_t init = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&init));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));
    ESP_ERROR_CHECK(esp_wifi_set_mode(ap_enabled ? WIFI_MODE_APSTA : WIFI_MODE_STA));
    if (ap_enabled) {
        wifi_config_t ap_config{};
        std::memcpy(ap_config.ap.ssid, kApSsid, sizeof(kApSsid) - 1);
        ap_config.ap.ssid_len = sizeof(kApSsid) - 1;
        std::memcpy(ap_config.ap.password, kApPassword, kPasswordLength);
        ap_config.ap.channel = 1;
        ap_config.ap.max_connection = 4;
        ap_config.ap.authmode = WIFI_AUTH_WPA2_PSK;
        ap_config.ap.pmf_cfg.capable = true;
        ap_config.ap.pmf_cfg.required = false;
        ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_AP, &ap_config));
    }
    ESP_ERROR_CHECK(esp_event_handler_instance_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, OnEvent, this, &wifi_handler_));
    ESP_ERROR_CHECK(esp_event_handler_instance_register(IP_EVENT, IP_EVENT_STA_GOT_IP, OnEvent, this, &ip_handler_));
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
    if (ap_enabled) {
        LocalWebMonitor::Start();
        ESP_LOGI("BrainSTA", "SoftAP started: SSID=Brain-Viet, page=http://192.168.4.1/");
    } else {
        ESP_LOGW("BrainSTA", "SoftAP and local monitor disabled: no valid private password");
    }
    ESP_ERROR_CHECK(xTaskCreate([](void* p) { static_cast<StaNetwork*>(p)->Run(); },
        "brain_sta", 6144, this, 3, &task_) == pdPASS ? ESP_OK : ESP_ERR_NO_MEM);
}
void StaNetwork::OnEvent(void* arg, esp_event_base_t base, int32_t id, void* data) {
    auto* self = static_cast<StaNetwork*>(arg);
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        if (sntp_ready) {
            const auto err = esp_netif_sntp_start();
            if (err != ESP_OK) ESP_LOGW("BrainSTA", "Clock sync start failed: %s", esp_err_to_name(err));
        }
        const auto* event = static_cast<ip_event_got_ip_t*>(data);
        {
            std::lock_guard lock(self->state_mutex_);
            std::memcpy(self->ip_.data(), &event->ip_info.ip.addr, 4);
        }
        self->connected_ = true;
        self->result_ = 2;
        if (self->task_) xTaskNotify(self->task_, kUp, eSetBits);
    } else {
        self->connected_ = false;
        brain::Runtime::Get().SetCloud(false);
        if (self->task_) xTaskNotify(self->task_, kDown, eSetBits);
    }
}
bool StaNetwork::Configure(const simple::Frame& frame) {
    if (frame.size < 3) return false;
    const auto ss = frame.payload[0], pw = frame.payload[1];
    if (ss < 1 || ss > 32 || pw > 64 || frame.size != 2+ss+pw ||
        std::memchr(frame.payload.data()+2, 0, ss+pw)) return false;
    Credentials credentials;
    credentials.ssid_len = ss; credentials.pass_len = pw;
    std::memcpy(credentials.ssid, frame.payload.data()+2, ss);
    std::memcpy(credentials.password, frame.payload.data()+2+ss, pw);
    result_ = 1;
    const bool queued = xQueueOverwrite(configurations_, &credentials) == pdPASS;
    explicit_bzero(&credentials, sizeof(credentials));
    return queued;
}
void StaNetwork::FillState(simple::BrainState& state) {
    state.wifi_result = result_;
    {
        std::lock_guard lock(state_mutex_);
        std::memcpy(state.ssid.data(), ssid_.data(), std::min(ssid_.size(), state.ssid.size()));
        if (connected_) { state.flags |= simple::kWifiReady; state.ipv4 = ip_; }
    }
    wifi_ap_record_t ap{};
    if (connected_ && esp_wifi_sta_get_ap_info(&ap) == ESP_OK) state.rssi = ap.rssi;
}
std::string StaNetwork::Json() {
    simple::BrainState state;
    FillState(state);
    char ip[16];
    snprintf(ip, sizeof(ip), "%u.%u.%u.%u", state.ipv4[0],state.ipv4[1],state.ipv4[2],state.ipv4[3]);
    auto* json = cJSON_CreateObject();
    cJSON_AddStringToObject(json, "type", "wifi");
    cJSON_AddStringToObject(json, "name", "aw-car-simplev1");
    cJSON_AddStringToObject(json, "ssid", std::string(state.ssid.data(), strnlen(state.ssid.data(),32)).c_str());
    cJSON_AddStringToObject(json, "ip", ip);
    cJSON_AddNumberToObject(json, "rssi", state.rssi);
    char* encoded = cJSON_PrintUnformatted(json);
    std::string result = encoded ? encoded : "{}";
    cJSON_free(encoded); cJSON_Delete(json);
    return result;
}
void StaNetwork::Run() {
    auto& store = SsidManager::GetInstance();
    uint64_t next_attempt = Now(), connect_deadline = 0;
    uint32_t backoff = 1000;
    size_t index = 0;
    bool connecting = false;
    uint64_t publish_connected_at = 0;
#ifdef SIMPLE_BRAIN_BENCH_WIFI_FAULT
    uint64_t bench_resume_at = 0;
    std::string bench_command;
    bool bench_overflow = false;
    // ESP-IDF 6.1 VFS nonblocking reads query the driver's RX ring buffer.
    // Without the USB serial driver that buffer never receives any bytes.
    bool bench_console = usb_serial_jtag_is_driver_installed();
    if (!bench_console) {
        usb_serial_jtag_driver_config_t config = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
        const auto err = usb_serial_jtag_driver_install(&config);
        bench_console = err == ESP_OK;
        if (!bench_console) ESP_LOGW("BrainBench", "USB test driver failed: %s", esp_err_to_name(err));
    }
    if (bench_console) {
        usb_serial_jtag_vfs_use_driver();
        bench_console = fcntl(STDIN_FILENO, F_SETFL, O_NONBLOCK) == 0;
    }
    ESP_LOGI("BrainBench", "USB Wi-Fi test command %s", bench_console ? "ready" : "unavailable");
#endif
    for (;;) {
        uint32_t events = 0;
        xTaskNotifyWait(0, UINT32_MAX, &events, pdMS_TO_TICKS(100));
        const auto now = Now();
        if (events & kDown) {
            publish_connected_at = 0;
            connecting = false;
            if (result_ != 0) result_ = 3;
            Notify(NetworkEvent::Disconnected);
            next_attempt = now + backoff;
            backoff = std::min(backoff * 2, uint32_t(30000));
            ++index;
        }
        if (events & kUp) {
            connecting = false; backoff = 1000;
            const auto rc=management::start("brain",SIMPLE_BUILD_ID,DescribeBrain,{EnterUpdate,LeaveUpdate});
            if(rc!=ESP_OK) ESP_LOGE("BrainSTA","management start failed: %s",esp_err_to_name(rc));
            // Reuse this worker's timed wait: no extra task or blocking sleep.
            // Cloud starts after local management init, never after a client request.
            publish_connected_at = Now()+300;
            ESP_LOGI("BrainSTA", "startup stage=management_ready cloud_gap_ms=300");
        }
#ifdef SIMPLE_BRAIN_BENCH_WIFI_FAULT
        if (bench_console) {
            char input[32];
            const auto size = read(STDIN_FILENO, input, sizeof(input));
            for (int i = 0; i < size; ++i) {
                if (input[i] == '\n' || input[i] == '\r') {
                    if (!bench_overflow && bench_command == "WIFI-DROP" && connected_ && !bench_resume_at) {
                        const auto error = esp_wifi_disconnect();
                        if (error == ESP_OK) {
                            bench_resume_at = now + 6000;
                            ESP_LOGI("BrainBench", "STA disconnect accepted hold_ms=6000");
                        } else ESP_LOGW("BrainBench", "STA disconnect rejected: %s", esp_err_to_name(error));
                    }
                    bench_command.clear();
                    bench_overflow = false;
                } else if (bench_command.size() < 16 && !bench_overflow) bench_command += input[i];
                else bench_overflow = true;
            }
            if (bench_resume_at) {
                if (now < bench_resume_at) continue;
                ESP_LOGI("BrainBench", "STA reconnect released");
                bench_resume_at = 0;
                next_attempt = now;
            }
        }
#endif
        Credentials credentials;
        if (xQueueReceive(configurations_, &credentials, 0) == pdPASS) {
            // Same manager/namespace/keys as the activated firmware; never log credentials.
            const bool saved = store.AddSsid(credentials.ssid, credentials.password);
            if (saved) {
                publish_connected_at = 0;
                connected_ = false; connecting = false;
                brain::Runtime::Get().SetCloud(false);
                Disconnect();
                Notify(NetworkEvent::Disconnected);
                result_ = 1; index = 0; backoff = 1000; next_attempt = now+500;
            } else result_ = 3;
            explicit_bzero(&credentials, sizeof(credentials));
        }
        if (connected_) {
            if (publish_connected_at && Now() >= publish_connected_at) {
                publish_connected_at = 0;
                std::string ssid;
                { std::lock_guard lock(state_mutex_); ssid = ssid_; }
                Notify(NetworkEvent::Connected, ssid);
            }
            continue;
        }
        if (connecting && now >= connect_deadline) {
            Disconnect(); connecting = false;
            next_attempt = now+backoff;
            backoff = std::min(backoff*2, uint32_t(30000));
        }
        const auto& list = store.GetSsidList();
        if (connecting || now < next_attempt || list.empty()) continue;
        const auto& item = list[index % list.size()];
        wifi_config_t config{};
        std::memcpy(config.sta.ssid, item.ssid.data(), std::min(item.ssid.size(),sizeof(config.sta.ssid)));
        std::memcpy(config.sta.password, item.password.data(), std::min(item.password.size(),sizeof(config.sta.password)));
        config.sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
        config.sta.threshold.authmode = item.password.empty() ? WIFI_AUTH_OPEN : WIFI_AUTH_WPA2_PSK;
        config.sta.pmf_cfg.capable = true;
        config.sta.failure_retry_cnt = 0;
        {
            std::lock_guard lock(state_mutex_); ssid_ = item.ssid;
        }
        auto err = esp_wifi_set_config(WIFI_IF_STA, &config);
        explicit_bzero(&config, sizeof(config));
        if (err == ESP_OK) { Notify(NetworkEvent::Connecting, item.ssid); err = esp_wifi_connect(); }
        if (err == ESP_OK) { connecting = true; connect_deadline = now+15000; }
        else { result_ = 3; next_attempt = now+backoff; backoff = std::min(backoff*2,uint32_t(30000)); }
    }
}
