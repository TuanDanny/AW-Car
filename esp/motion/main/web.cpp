#include "runtime.hpp"
#include "network_manager.hpp"
#include "sensor_telemetry.hpp"
#include <algorithm>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cerrno>
#include <cstring>
#include <memory>
#include "cJSON.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "lwip/sockets.h"

#ifndef SIMPLE_BUILD_ID
#define SIMPLE_BUILD_ID "simplev1-dev"
#endif
extern const char page_start[] asm("_binary_index_html_start");
namespace motion {
namespace {
httpd_handle_t server{};
int owner=-1; // Only the HTTP server task reads/writes the owner and its sensor-report time.
int64_t next_sensor_report_us{};
std::atomic<TaskHandle_t> probe_task{};
uint32_t armed_web_probe{},armed_web_generation{};
std::atomic<uint32_t> opened{},closed{},send_errors{},recv_errors{},status_requests{},status_replies{};
std::atomic<uint32_t> send_max_us{};
using Json=std::unique_ptr<cJSON,decltype(&cJSON_Delete)>;
esp_err_t send_text(httpd_req_t* request,const char* text) {
    httpd_ws_frame_t frame{};frame.type=HTTPD_WS_TYPE_TEXT;
    frame.payload=reinterpret_cast<uint8_t*>(const_cast<char*>(text));frame.len=std::strlen(text);
    const auto started=esp_timer_get_time();
    const auto result=httpd_ws_send_frame(request,&frame);
    const auto elapsed=uint32_t(std::min<int64_t>(esp_timer_get_time()-started,UINT32_MAX));
    if (elapsed>send_max_us.load()) send_max_us.store(elapsed);
    if(result!=ESP_OK) { ++send_errors;ESP_LOGW("simple_web","send_failed fd=%d err=%s",httpd_req_to_sockfd(request),esp_err_to_name(result)); }
    return result;
}
esp_err_t send_json(httpd_req_t* request,cJSON* json) {
    char* text=cJSON_PrintUnformatted(json);if(!text) return ESP_ERR_NO_MEM;
    const auto result=send_text(request,text);cJSON_free(text);return result;
}
esp_err_t result(httpd_req_t* request,bool ok,const char* why) {
    Json root(cJSON_CreateObject(),cJSON_Delete);if(!root) return ESP_ERR_NO_MEM;
    cJSON_AddStringToObject(root.get(),"t","result");cJSON_AddBoolToObject(root.get(),"ok",ok);cJSON_AddStringToObject(root.get(),"reason",why);
    return send_json(request,root.get());
}
esp_err_t status(httpd_req_t* request) {
    const auto s=Runtime::get().snapshot();
    Json root(cJSON_CreateObject(),cJSON_Delete);if(!root) return ESP_ERR_NO_MEM;
    auto* r=root.get();cJSON_AddStringToObject(r,"t","status");cJSON_AddStringToObject(r,"build",SIMPLE_BUILD_ID);
    cJSON_AddStringToObject(r,"mode",s.car.mode==simple::Mode::Manual?"manual":"ai");
    cJSON_AddStringToObject(r,"action",simple::action_name(s.car.action));cJSON_AddNumberToObject(r,"speed",s.car.speed);
    cJSON_AddNumberToObject(r,"left",s.car.left);cJSON_AddNumberToObject(r,"right",s.car.right);
    cJSON_AddNumberToObject(r,"generation",s.car.generation);cJSON_AddStringToObject(r,"reason",simple::reason_name(s.car.reason));
    cJSON_AddBoolToObject(r,"simulator",false);
    cJSON_AddBoolToObject(r,"maintenance",s.maintenance);
    cJSON_AddStringToObject(r, "front_avoidance", FrontAvoidance::phase_name(s.front_avoidance));
    cJSON_AddBoolToObject(r,"autonomous",s.autonomous);
    cJSON_AddNumberToObject(r,"clearance_cm",s.clearance_mm/10);
    cJSON_AddNumberToObject(r,"blocked_ranges",s.blocked_ranges);
    auto* startup=cJSON_AddObjectToObject(r,"startup");
    cJSON_AddBoolToObject(startup,"enabled",s.startup.enabled);
    cJSON_AddNumberToObject(startup,"gain_percent",s.startup.gain_percent);
    cJSON_AddNumberToObject(startup,"tau_ms",s.startup.tau_ms);
    const auto net=network_state();auto* network=cJSON_AddObjectToObject(r,"motion_network");
    cJSON_AddBoolToObject(network,"configured",net.configured);cJSON_AddBoolToObject(network,"online",net.online);
    cJSON_AddBoolToObject(network,"connecting",net.connecting);cJSON_AddStringToObject(network,"ip",net.ip);
    cJSON_AddStringToObject(network,"ssid",net.ssid);cJSON_AddNumberToObject(network,"attempts",net.attempts);
    cJSON_AddNumberToObject(network,"retry_ms",net.retry_ms);cJSON_AddNumberToObject(network,"failures",net.failures);
    cJSON_AddNumberToObject(network,"disconnect_reason",net.disconnect_reason);cJSON_AddNumberToObject(network,"ap_channel",net.ap_channel);
    auto* f=cJSON_AddObjectToObject(r,"fpga");cJSON_AddBoolToObject(f,"connected",s.car.fpga_link);
    cJSON_AddNumberToObject(f,"applied_seq",s.car.applied_seq);cJSON_AddNumberToObject(f,"left_count",s.fpga.left_count);
    cJSON_AddNumberToObject(f,"ack_left",s.ack_left);cJSON_AddNumberToObject(f,"ack_right",s.ack_right);
    cJSON_AddNumberToObject(f,"right_count",s.fpga.right_count);cJSON_AddBoolToObject(f,"left_seen",(s.fpga.flags&2)!=0);
    cJSON_AddBoolToObject(f,"right_seen",(s.fpga.flags&4)!=0);
    cJSON_AddNumberToObject(f,"left_period_ticks",s.fpga.left_period_ticks);cJSON_AddNumberToObject(f,"right_period_ticks",s.fpga.right_period_ticks);
    cJSON_AddNumberToObject(f,"left_age_ticks",s.fpga.left_age_ticks);cJSON_AddNumberToObject(f,"right_age_ticks",s.fpga.right_age_ticks);
    auto* b=cJSON_AddObjectToObject(r,"brain");cJSON_AddBoolToObject(b,"connected",s.brain_connected);
    cJSON_AddBoolToObject(b,"wifi",s.brain_connected&&(s.brain.flags&simple::kWifiReady));
    cJSON_AddBoolToObject(b,"cloud",s.brain_connected&&(s.brain.flags&simple::kCloudReady));
    cJSON_AddBoolToObject(b,"listening",s.brain_connected&&(s.brain.flags&simple::kListening));
    cJSON_AddBoolToObject(b,"speaking",s.brain_connected&&(s.brain.flags&simple::kSpeaking));
    char ssid[33]{};std::memcpy(ssid,s.brain.ssid.data(),32);cJSON_AddStringToObject(b,"ssid",ssid);
    char ip[16]{};std::snprintf(ip,sizeof(ip),"%u.%u.%u.%u",s.brain.ipv4[0],s.brain.ipv4[1],s.brain.ipv4[2],s.brain.ipv4[3]);
    cJSON_AddStringToObject(b,"ip",ip);cJSON_AddNumberToObject(b,"wifi_result",s.brain.wifi_result);
    auto* d=cJSON_AddObjectToObject(r,"diag");cJSON_AddNumberToObject(d,"uart_rx",s.uart_rx);
    cJSON_AddNumberToObject(d,"uart_errors",s.uart_errors);cJSON_AddNumberToObject(d,"uart_tx_errors",s.uart_tx_errors);
    cJSON_AddNumberToObject(d,"spi_ok",s.spi_ok);cJSON_AddNumberToObject(d,"spi_errors",s.spi_errors);
    cJSON_AddNumberToObject(d,"spi_io_errors",s.spi_io_errors);cJSON_AddNumberToObject(d,"spi_frame_errors",s.spi_frame_errors);
    cJSON_AddNumberToObject(d,"spi_ack_errors",s.spi_ack_errors);cJSON_AddNumberToObject(d,"spi_startup",s.spi_startup);
    cJSON_AddNumberToObject(d,"rejected",s.rejected);cJSON_AddNumberToObject(d,"latency_count",s.latency_count);
    auto samples=s.latency_us;const size_t count=std::min<size_t>(s.latency_count,samples.size());
    std::sort(samples.begin(),samples.begin()+count);
    const auto percentile=[&](unsigned p){return count?samples[(count*p+99)/100-1]:0;};
    cJSON_AddNumberToObject(d,"latency_p50_us",percentile(50));cJSON_AddNumberToObject(d,"latency_p95_us",percentile(95));
    cJSON_AddNumberToObject(d,"latency_p99_us",percentile(99));cJSON_AddNumberToObject(d,"latency_max_us",s.latency_max_us);
    cJSON_AddNumberToObject(d,"latency_window",count);cJSON_AddNumberToObject(d,"heap",esp_get_free_heap_size());
    cJSON_AddNumberToObject(d,"uptime_ms",double(esp_timer_get_time()/1000));
    cJSON_AddNumberToObject(d,"ws_opened",opened.load());cJSON_AddNumberToObject(d,"ws_closed",closed.load());
    cJSON_AddNumberToObject(d,"ws_send_errors",send_errors.load());cJSON_AddNumberToObject(d,"ws_receive_errors",recv_errors.load());
    cJSON_AddNumberToObject(d,"ws_send_max_us",send_max_us.load());
    const auto& h=s.hold;
    auto* hold=cJSON_AddObjectToObject(r,"hold_diag");
    cJSON_AddNumberToObject(hold,"rx",h.received);
    cJSON_AddNumberToObject(hold,"batches",h.consumed);
    cJSON_AddNumberToObject(hold,"coalesced",h.coalesced);
    cJSON_AddNumberToObject(hold,"max_batch",h.max_batch);
    cJSON_AddNumberToObject(hold,"seq",h.seq);
    cJSON_AddNumberToObject(hold,"client_ms",h.client_ms);
    cJSON_AddNumberToObject(hold,"generation",h.generation);
    cJSON_AddNumberToObject(hold,"rx_us",double(h.rx_us));
    cJSON_AddNumberToObject(hold,"consume_seq",h.consume_seq);
    cJSON_AddNumberToObject(hold,"last_batch",h.last_batch);
    cJSON_AddNumberToObject(hold,"consume_rx_us",double(h.consume_rx_us));
    cJSON_AddNumberToObject(hold,"consume_us",double(h.consume_us));
    cJSON_AddNumberToObject(hold,"queue_us",double(h.queue_us));
    cJSON_AddNumberToObject(hold,"max_queue_us",double(h.max_queue_us));
    cJSON_AddNumberToObject(hold,"expired",h.expiry_count);
    auto* expiry=cJSON_AddObjectToObject(hold,"expiry");
    cJSON_AddNumberToObject(expiry,"seq",h.expiry_seq);
    cJSON_AddNumberToObject(expiry,"generation",h.expiry_generation);
    cJSON_AddStringToObject(expiry,"phase",FrontAvoidance::phase_name(h.expiry_phase));
    cJSON_AddNumberToObject(expiry,"reason",unsigned(h.expiry_reason));
    cJSON_AddNumberToObject(expiry,"previous_us",double(h.expiry_previous_us));
    cJSON_AddNumberToObject(expiry,"first_us",double(h.expiry_first_us));
    cJSON_AddNumberToObject(expiry,"last_us",double(h.expiry_last_us));
    cJSON_AddNumberToObject(expiry,"gap_us",double(h.expiry_gap_us));
    cJSON_AddNumberToObject(expiry,"at_us",double(h.expiry_at_us));
    cJSON_AddNumberToObject(expiry,"zero_us",double(h.expiry_zero_us));
    const auto now = esp_timer_get_time();
    if (now >= next_sensor_report_us) {
        add_sensor_status(r);
        next_sensor_report_us = now + 500000;
    }
    const auto result=send_json(request,r);
    if(result==ESP_OK) ++status_replies;
    return result;
}
esp_err_t probe_status(httpd_req_t* request,int sent_ms) {
    const auto s=Runtime::get().snapshot();
    const auto ack_age_us=s.ack_edge_us ? uint64_t(esp_timer_get_time())-s.ack_edge_us : 0;
    char reply[256]{};
    std::snprintf(reply,sizeof(reply),
        "{\"t\":\"probe_status\",\"generation\":%lu,\"seq\":%u,\"spi_ok\":%lu,\"left\":%d,\"right\":%d,\"connected\":%s,"
        "\"sent_ms\":%d,\"board_us\":%lu,\"ack_age_us\":%llu}",
        static_cast<unsigned long>(s.car.generation),unsigned(s.car.applied_seq),static_cast<unsigned long>(s.spi_ok),
        int(s.ack_left),int(s.ack_right),s.car.fpga_link && !s.maintenance ? "true" : "false",
        sent_ms,static_cast<unsigned long>(s.drive_to_ack_us),static_cast<unsigned long long>(ack_age_us));
    return send_text(request,reply);
}
void send_probe_ack(void*) {
    if(owner<0 || !armed_web_probe) return;
    const auto s=Runtime::get().snapshot();
    if(s.probe_ack_token!=armed_web_probe || s.probe_ack_generation!=armed_web_generation ||
       s.car.generation!=armed_web_generation || s.maintenance) return;
    armed_web_probe=0;
    char reply[160]{};
    const int length=std::snprintf(reply,sizeof(reply),
        "{\"t\":\"probe_ack\",\"token\":%lu,\"generation\":%lu,\"board_us\":%lu,\"ack_age_us\":%llu}",
        static_cast<unsigned long>(s.probe_ack_token),static_cast<unsigned long>(s.probe_ack_generation),
        static_cast<unsigned long>(s.probe_ack_delay_us),
        static_cast<unsigned long long>(uint64_t(esp_timer_get_time())-s.probe_ack_us));
    if(length<=0 || size_t(length)>=sizeof(reply)) return;
    httpd_ws_frame_t frame{};
    frame.type=HTTPD_WS_TYPE_TEXT;frame.payload=reinterpret_cast<uint8_t*>(reply);frame.len=size_t(length);
    if(httpd_ws_send_frame_async(server,owner,&frame)!=ESP_OK) ++send_errors;
}
void probe_worker(void*) {
    for(;;) {
        ulTaskNotifyTake(pdTRUE,portMAX_DELAY);
        httpd_queue_work(server,send_probe_ack,nullptr);
    }
}
const char* string(cJSON* object,const char* key) {
    const auto* p=cJSON_GetObjectItemCaseSensitive(object,key);return cJSON_IsString(p)?p->valuestring:nullptr;
}
bool integer(cJSON* object,const char* key,int min,int max,int& value) {
    const auto* p=cJSON_GetObjectItemCaseSensitive(object,key);
    if(!cJSON_IsNumber(p) || !std::isfinite(p->valuedouble) || std::floor(p->valuedouble)!=p->valuedouble || p->valuedouble<min || p->valuedouble>max) return false;
    value=int(p->valuedouble);return true;
}
esp_err_t message(httpd_req_t* request,cJSON* json,uint64_t received_us) {
    const char* type=string(json,"t");if(!type) return result(request,false,"invalid_type");
    auto& runtime=Runtime::get();
    if(std::strcmp(type,"status")==0) { ++status_requests; return status(request); }
    if(std::strcmp(type,"probe_status")==0) {
        int sent_ms=-1;
        integer(json,"sent_ms",0,INT32_MAX,sent_ms);
        return probe_status(request,sent_ms);
    }
    if(std::strcmp(type,"latency")==0) {
        const auto* action=string(json,"action");int dispatch=0,confirm=0;
        if(!action || (std::strcmp(action,"forward") && std::strcmp(action,"backward") && std::strcmp(action,"left") && std::strcmp(action,"right")) ||
           !integer(json,"dispatch_us",0,2000000,dispatch) || !integer(json,"confirm_us",dispatch,2000000,confirm))
            return result(request,false,"invalid_latency_sample");
        ESP_LOGI("latency_probe","action=%s dispatch_us=%d confirm_us=%d scope=phone_to_spi_ack",action,dispatch,confirm);
        return result(request,true,"received");
    }
    if(std::strcmp(type,"stop")==0) { armed_web_probe=0;runtime.stop();return result(request,true,"received"); }
    if(runtime.snapshot().maintenance) return result(request,false,"maintenance");
    if(std::strcmp(type,"neutral")==0) { armed_web_probe=0;runtime.drive(simple::Action::Neutral,0);return result(request,true,"received"); }
    if(std::strcmp(type,"mode")==0) {
        const auto* mode=string(json,"mode");if(!mode || (std::strcmp(mode,"manual") && std::strcmp(mode,"ai"))) return result(request,false,"invalid_mode");
        runtime.mode(std::strcmp(mode,"ai")==0?simple::Mode::Ai:simple::Mode::Manual);return result(request,true,"received");
    }
    if(std::strcmp(type,"clearance")==0) {
        int cm=0;
        if(!integer(json,"cm",30,70,cm) || !valid_clearance_mm(uint32_t(cm)*10))
            return result(request,false,"invalid_clearance");
        if(runtime.snapshot().car.mode!=simple::Mode::Manual) return result(request,false,"clearance_manual_only");
        armed_web_probe=0;
        runtime.set_clearance(uint16_t(cm*10));
        return result(request,true,"clearance_received");
    }
    if(std::strcmp(type,"drive")==0) {
        const auto* name=string(json,"action");int speed=0;simple::Action action=simple::Action::Neutral;
        if(!name || !integer(json,"speed",0,100,speed)) return result(request,false,"invalid_drive");
        const bool legacy_avoid=std::strcmp(name,"avoid_front")==0;
        if(legacy_avoid) action=simple::Action::Forward;
        else if(!simple::parse_action(name,action) || action==simple::Action::Neutral)
            return result(request,false,"invalid_action");
        const auto* flag=cJSON_GetObjectItemCaseSensitive(json,"avoid");
        if(flag && !cJSON_IsBool(flag)) return result(request,false,"invalid_avoid");
        const auto* generation=cJSON_GetObjectItemCaseSensitive(json,"generation");
        if(generation && (!cJSON_IsNumber(generation) || !std::isfinite(generation->valuedouble) ||
           generation->valuedouble<1 || generation->valuedouble>UINT32_MAX ||
           std::floor(generation->valuedouble)!=generation->valuedouble))
            return result(request,false,"invalid_generation");
        const auto s=runtime.snapshot();
        if(s.car.mode!=simple::Mode::Manual) return result(request,false,"manual_only");
        if(!s.car.fpga_link) return result(request,false,"fpga_unavailable");
        if(generation && uint32_t(generation->valuedouble)!=s.car.generation)
            return result(request,false,"stale_generation");
        int token=0;
        if(speed>0 && integer(json,"probe",1,INT32_MAX,token)) {
            armed_web_probe=uint32_t(token);
            armed_web_generation=s.car.generation;
        }
        int hold_seq=0,client_ms=0;
        integer(json,"hold_seq",1,INT32_MAX,hold_seq);
        integer(json,"hold_ms",0,INT32_MAX,client_ms);
        runtime.drive(action,uint8_t(speed),uint32_t(token),generation ? uint32_t(generation->valuedouble) : s.car.generation,
                      legacy_avoid || cJSON_IsTrue(flag),received_us,uint32_t(hold_seq),uint32_t(client_ms));
        return result(request,true,"received");
    }
    if(std::strcmp(type,"listen")==0) {
        const auto* enabled=cJSON_GetObjectItemCaseSensitive(json,"enabled");
        if(!cJSON_IsBool(enabled)) return result(request,false,"invalid_listen");
        if(!runtime.snapshot().brain_connected) return result(request,false,"brain_unavailable");
        return result(request,runtime.listen(cJSON_IsTrue(enabled)),"received");
    }
    if(std::strcmp(type,"wifi")==0) {
        const auto* ssid=string(json,"ssid");const auto* password=string(json,"password");
        if(!ssid || !password) return result(request,false,"invalid_wifi");
        const size_t n=std::strlen(ssid),p=std::strlen(password);
        if(!n || n>32 || p>64 || (p>0 && p<8)) return result(request,false,"invalid_wifi");
        runtime.stop();
        const bool motion_ok=configure_network(ssid,n,password,p);
        const bool brain_ok=runtime.snapshot().brain_connected && runtime.wifi(ssid,n,password,p);
        return result(request,motion_ok && brain_ok,motion_ok?(brain_ok?"wifi_both_queued":"motion_queued_brain_unavailable"):"motion_network_queue_failed");
    }
    return result(request,false,"unknown_command");
}
void close_socket(httpd_handle_t,int fd) {
    if(fd==owner) { owner=-1;armed_web_probe=0;Runtime::get().disconnect();++closed;ESP_LOGI("simple_web","peer_closed fd=%d",fd); }
    close(fd);
}
esp_err_t pre_handshake(httpd_req_t* request) {
    if(!request_on_ap(request)) {
        ESP_LOGW("simple_web","STA control denied");return ESP_FAIL;
    }
    // URI/header access happens exactly here, never after WS upgrade.
    char origin[80]{},host[48]{};
    if(httpd_req_get_hdr_value_str(request,"Origin",origin,sizeof(origin))!=ESP_OK ||
       httpd_req_get_hdr_value_str(request,"Host",host,sizeof(host))!=ESP_OK) return ESP_FAIL;
    const bool host_ok=std::strcmp(host,"192.168.4.1")==0 || std::strcmp(host,"192.168.4.1:80")==0;
    const bool origin_ok=std::strcmp(origin,"http://192.168.4.1")==0 || std::strcmp(origin,"http://192.168.4.1:80")==0;
    if(!host_ok || !origin_ok) { ESP_LOGW("simple_web","origin_rejected");return ESP_FAIL; }
    return ESP_OK;
}
esp_err_t post_handshake(httpd_req_t* request) {
    const int fd=httpd_req_to_sockfd(request),previous=owner;owner=fd;
    next_sensor_report_us=0;
    armed_web_probe=0;
    Runtime::get().stop(simple::Reason::Takeover);++opened;
    const int one=1;const auto rc=setsockopt(fd,IPPROTO_TCP,TCP_NODELAY,&one,sizeof(one));
    if(rc!=0) ESP_LOGW("simple_web","TCP_NODELAY failed fd=%d errno=%d",fd,errno);
    if(previous>=0 && previous!=fd) {
        static uint8_t payload[]={0x03,0xe9,'c','o','n','t','r','o','l','l','e','r','_','r','e','p','l','a','c','e','d'};
        httpd_ws_frame_t frame{};frame.type=HTTPD_WS_TYPE_CLOSE;frame.payload=payload;frame.len=sizeof(payload);
        // This call is within the server task, not queued from another task.
        const auto sent=httpd_ws_send_frame_async(server,previous,&frame);
        if(sent!=ESP_OK) ++send_errors;
        const auto closing=httpd_sess_trigger_close(server,previous);
        if(closing!=ESP_OK) ESP_LOGW("simple_web","takeover_close err=%s",esp_err_to_name(closing));
    }
    ESP_LOGI("simple_web","handshake fd=%d takeover=%d",fd,previous);
    return status(request);
}
esp_err_t ws_handler(httpd_req_t* request) {
    if(!request_on_ap(request)) return ESP_FAIL;
    if(httpd_req_to_sockfd(request)!=owner) return ESP_FAIL;
    httpd_ws_frame_t frame{};auto rc=httpd_ws_recv_frame(request,&frame,0);
    if(rc!=ESP_OK) { ++recv_errors;return rc; }
    if(frame.len>512) return ESP_FAIL;
    char bytes[513]{};frame.payload=reinterpret_cast<uint8_t*>(bytes);
    if(frame.len) {
        rc=httpd_ws_recv_frame(request,&frame,frame.len);
        if(rc!=ESP_OK) { ++recv_errors;return rc; }
    }
    if(frame.type==HTTPD_WS_TYPE_CLOSE) { Runtime::get().disconnect();return ESP_FAIL; }
    if(frame.type==HTTPD_WS_TYPE_PING) { frame.type=HTTPD_WS_TYPE_PONG;return httpd_ws_send_frame(request,&frame); }
    if(frame.type==HTTPD_WS_TYPE_PONG) return ESP_OK;
    if(frame.type!=HTTPD_WS_TYPE_TEXT || frame.fragmented || !frame.final) return result(request,false,"invalid_frame");
    const auto received_us=uint64_t(esp_timer_get_time());
    Json json(cJSON_ParseWithLength(bytes,frame.len),cJSON_Delete);
    if(!json || !cJSON_IsObject(json.get())) return result(request,false,"invalid_json");
    return message(request,json.get(),received_us);
}
esp_err_t index(httpd_req_t* request) {
    if(!request_on_ap(request)) return httpd_resp_send_err(request,HTTPD_403_FORBIDDEN,"Dashboard is available on AW-CAR / 192.168.4.1 only");
    httpd_resp_set_type(request,"text/html; charset=utf-8");httpd_resp_set_hdr(request,"Cache-Control","no-store");
    httpd_resp_set_hdr(request,"X-Content-Type-Options","nosniff");httpd_resp_set_hdr(request,"X-Frame-Options","DENY");
    httpd_resp_set_hdr(request,"Connection","close");
    const auto result=httpd_resp_send(request,page_start,HTTPD_RESP_USE_STRLEN);
    if(result==ESP_OK) httpd_sess_trigger_close(request->handle,httpd_req_to_sockfd(request));
    return result;
}
}
WebDiagnostics web_diagnostics() {
    return {opened.load(),closed.load(),status_requests.load(),status_replies.load(),send_errors.load(),recv_errors.load(),send_max_us.load()};
}
void notify_web_probe() {
    if(const auto task=probe_task.load()) xTaskNotifyGive(task);
}
void start_web() {
    httpd_config_t config=HTTPD_DEFAULT_CONFIG();config.task_priority=4;config.core_id=0;config.stack_size=12288;
    config.max_open_sockets=4;config.lru_purge_enable=false;config.recv_wait_timeout=2;config.send_wait_timeout=1;
    config.keep_alive_enable=true;config.keep_alive_idle=10;config.keep_alive_interval=3;config.keep_alive_count=3;
    config.close_fn=close_socket;ESP_ERROR_CHECK(httpd_start(&server,&config));
    httpd_uri_t root{};root.uri="/";root.method=HTTP_GET;root.handler=index;
    ESP_ERROR_CHECK(httpd_register_uri_handler(server,&root));
    httpd_uri_t ws{};ws.uri="/ws";ws.method=HTTP_GET;ws.handler=ws_handler;ws.is_websocket=true;
    ws.handle_ws_control_frames=true;ws.ws_pre_handshake_cb=pre_handshake;ws.ws_post_handshake_cb=post_handshake;
    ESP_ERROR_CHECK(httpd_register_uri_handler(server,&ws));
    TaskHandle_t worker{};
    if(xTaskCreatePinnedToCore(probe_worker,"web_probe",3072,nullptr,3,&worker,0)!=pdPASS)
        ESP_LOGW("simple_web","ACK push task unavailable");
    else probe_task.store(worker);
}
} // namespace motion
