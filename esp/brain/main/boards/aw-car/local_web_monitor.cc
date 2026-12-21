#include "local_web_monitor.h"

#include <cJSON.h>
#include <esp_http_server.h>
#include <esp_log.h>
#include <esp_netif.h>
#include <lwip/sockets.h>
#include "simple/network_policy.hpp"

#include <mutex>

namespace LocalWebMonitor {
namespace {
constexpr char TAG[] = "LocalWeb";
std::mutex state_mutex;
std::string current_status = "Đang khởi động";
std::string last_heard;
std::string last_reply;
httpd_handle_t server = nullptr;

// The HTTP server listens on all interfaces. Only the private Brain AP may
// expose conversation text; explicitly reject the router/STA interface.
bool RequestOnBrainAp(httpd_req_t* request) {
    auto* ap = esp_netif_get_handle_from_ifkey("WIFI_AP_DEF");
    esp_netif_ip_info_t info{};
    sockaddr_storage local{};
    socklen_t size = sizeof(local);
    if (!ap || esp_netif_get_ip_info(ap, &info) != ESP_OK ||
        getsockname(httpd_req_to_sockfd(request), reinterpret_cast<sockaddr*>(&local), &size) != 0) return false;
    uint32_t destination = 0;
    bool recognized = false;
    if (local.ss_family == AF_INET && size >= sizeof(sockaddr_in)) {
        const auto* v4 = reinterpret_cast<const sockaddr_in*>(&local);
        recognized = simple::ipv4_destination(reinterpret_cast<const uint8_t*>(&v4->sin_addr.s_addr), 4, destination);
    }
#if CONFIG_LWIP_IPV6
    else if (local.ss_family == AF_INET6 && size >= sizeof(sockaddr_in6)) {
        const auto* v6 = reinterpret_cast<const sockaddr_in6*>(&local);
        recognized = simple::ipv4_destination(v6->sin6_addr.s6_addr, 16, destination);
    }
#endif
    return recognized && simple::on_interface(destination, info.ip.addr);
}

constexpr char kPage[] = R"HTML(<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="theme-color" content="#101116"><title>Brain · Trợ lý tiếng Việt</title>
<style>
:root{color-scheme:dark;--bg:#101116;--card:#191a21;--line:#30323b;--text:#f4f5f8;--muted:#a7a9b5;--cyan:#61d8ee;--pink:#ed4d9d;--green:#59d7a2}
*{box-sizing:border-box}body{margin:0;background:radial-gradient(ellipse at 90% 0,#17313c 0,transparent 36%),var(--bg);color:var(--text);font:16px system-ui,-apple-system,"Segoe UI",sans-serif;min-height:100vh}
main{width:min(760px,100%);margin:auto;padding:26px 18px 40px}h1{font-size:clamp(25px,6vw,35px);margin:8px 0 22px;letter-spacing:-.04em}.sub{color:var(--muted);margin-top:-14px;margin-bottom:22px}
.card{background:linear-gradient(145deg,#1b1d25,#15161c);border:1px solid var(--line);border-radius:22px;padding:21px;margin:14px 0;box-shadow:0 14px 42px #0003}.label{color:var(--muted);font-weight:650;font-size:14px}.statusrow{display:flex;align-items:center;gap:12px}.dot{width:11px;height:11px;border-radius:50%;background:#8b8e9b;box-shadow:0 0 14px currentColor}.dot.on{background:var(--green);color:var(--green)}#status{font-weight:700;font-size:20px}.small{font-size:13px;color:var(--muted);margin-top:9px}
.utterance{min-height:64px;padding:16px 0 6px;font-size:19px;line-height:1.55;overflow-wrap:anywhere}.heard{color:var(--cyan)}.reply{color:#fff}.divider{border-top:1px solid var(--line);margin:12px 0}.tag{color:var(--cyan);font-size:13px;font-weight:750;letter-spacing:.05em;text-transform:uppercase}.replytag{color:var(--pink)}footer{text-align:center;color:var(--muted);font-size:12px;padding:16px 0}
</style></head><body><main><h1>Brain · Trợ lý tiếng Việt</h1><p class="sub">Theo dõi trực tiếp trên ESP32-S3</p>
<section class="card"><div class="label">TRẠNG THÁI</div><div class="statusrow" style="margin-top:12px"><span id="dot" class="dot"></span><span id="status">Đang kết nối…</span></div><div class="small">Wi-Fi điều khiển: Brain-Viet · Trang này chạy trực tiếp trên S3</div></section>
<section class="card"><div class="tag">Bạn nói</div><div id="heard" class="utterance heard">Chưa có câu nói mới</div><div class="divider"></div><div class="tag replytag">Brain trả lời</div><div id="reply" class="utterance reply">Chưa có phản hồi mới</div></section>
<footer>Cập nhật tự động · Chỉ hiển thị nội dung mới nhất</footer></main>
<script>
async function update(){try{const r=await fetch('/api/status',{cache:'no-store'});if(!r.ok)throw Error();const d=await r.json();document.getElementById('status').textContent=d.status||'Chưa rõ';document.getElementById('heard').textContent=d.heard||'Chưa có câu nói mới';document.getElementById('reply').textContent=d.reply||'Chưa có phản hồi mới';document.getElementById('dot').classList.toggle('on',!!d.ready)}catch(e){document.getElementById('status').textContent='Mất kết nối với S3';document.getElementById('dot').classList.remove('on')}}
update();setInterval(update,700);
</script></body></html>)HTML";

esp_err_t PageHandler(httpd_req_t* request) {
    if (!RequestOnBrainAp(request)) return httpd_resp_send_err(request, HTTPD_403_FORBIDDEN, "Brain AP only");
    httpd_resp_set_type(request, "text/html; charset=utf-8");
    httpd_resp_set_hdr(request, "Cache-Control", "no-store");
    return httpd_resp_send(request, kPage, HTTPD_RESP_USE_STRLEN);
}

esp_err_t StatusHandler(httpd_req_t* request) {
    if (!RequestOnBrainAp(request)) return httpd_resp_send_err(request, HTTPD_403_FORBIDDEN, "Brain AP only");
    const auto json = StatusJson();
    httpd_resp_set_type(request, "application/json; charset=utf-8");
    httpd_resp_set_hdr(request, "Cache-Control", "no-store");
    return httpd_resp_send(request, json.c_str(), json.size());
}
}  // namespace

void Start() {
    if (server) return;
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.server_port = 80;
    config.max_uri_handlers = 4;
    // Keep sockets available for the outbound voice and speech requests.
    config.max_open_sockets = 3;
    config.lru_purge_enable = true;
    config.stack_size = 6144;
    if (httpd_start(&server, &config) != ESP_OK) {
        server = nullptr;
        ESP_LOGE(TAG, "Không khởi động được web local");
        return;
    }
    const httpd_uri_t page = {.uri = "/", .method = HTTP_GET, .handler = PageHandler, .user_ctx = nullptr};
    const httpd_uri_t status = {.uri = "/api/status", .method = HTTP_GET, .handler = StatusHandler, .user_ctx = nullptr};
    ESP_ERROR_CHECK(httpd_register_uri_handler(server, &page));
    ESP_ERROR_CHECK(httpd_register_uri_handler(server, &status));
    ESP_LOGI(TAG, "Web local sẵn sàng: http://192.168.4.1/");
}

void SetStatus(const char* status) {
    if (!status) return;
    std::lock_guard<std::mutex> lock(state_mutex);
    current_status = status;
}

void SetHeard(const char* text) {
    if (!text) return;
    std::lock_guard<std::mutex> lock(state_mutex);
    last_heard = text;
}

void SetReply(const char* text) {
    if (!text) return;
    std::lock_guard<std::mutex> lock(state_mutex);
    last_reply = text;
}

std::string StatusJson() {
    std::lock_guard<std::mutex> lock(state_mutex);
    cJSON* root = cJSON_CreateObject();
    if (!root) return "{}";
    cJSON_AddStringToObject(root, "status", current_status.c_str());
    cJSON_AddStringToObject(root, "heard", last_heard.c_str());
    cJSON_AddStringToObject(root, "reply", last_reply.c_str());
    const bool ready = current_status == "Sẵn sàng" || current_status == "Đang nghe" ||
                       current_status == "Đang xử lý" || current_status == "Đang trả lời";
    cJSON_AddBoolToObject(root, "ready", ready);
    char* encoded = cJSON_PrintUnformatted(root);
    std::string result = encoded ? encoded : "{}";
    cJSON_free(encoded);
    cJSON_Delete(root);
    return result;
}
}  // namespace LocalWebMonitor
