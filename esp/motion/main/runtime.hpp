#pragma once
#include "simple/control.hpp"
#include "reflex/front_avoidance.hpp"
#include <array>
#include <atomic>
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "driver/spi_master.h"

namespace motion {
struct HoldDiagnostics {
    uint32_t received{}, consumed{}, coalesced{}, max_batch{};
    uint32_t seq{}, client_ms{}, generation{};
    uint32_t consume_seq{}, last_batch{};
    uint64_t rx_us{}, consume_us{}, consume_rx_us{}, queue_us{}, max_queue_us{};
    uint32_t expiry_count{}, expiry_seq{}, expiry_generation{};
    FrontAvoidance::Phase expiry_phase{};
    FrontAvoidance::LeaseFailure expiry_reason{};
    uint64_t expiry_previous_us{}, expiry_first_us{}, expiry_last_us{}, expiry_gap_us{}, expiry_at_us{}, expiry_zero_us{};
};
struct Snapshot {
    simple::MotionState car{};
    simple::BrainState brain{};
    simple::SpiStatus fpga{};
    int16_t ack_left{},ack_right{};
    uint64_t ack_edge_us{};
    uint32_t drive_to_ack_us{};
    uint32_t probe_ack_token{},probe_ack_generation{},probe_ack_delay_us{};
    uint64_t probe_ack_us{};
    bool brain_connected{};
    bool maintenance{},driver_gpio{},autonomous{};
    FrontAvoidance::Phase front_avoidance{};
    uint16_t clearance_mm{kDefaultClearanceMm};
    uint8_t blocked_ranges{};
    simple::StartupConfig startup{};
    uint32_t uart_rx{},uart_errors{},uart_tx_errors{},spi_ok{},spi_errors{},rejected{};
    uint32_t spi_io_errors{},spi_frame_errors{},spi_ack_errors{},spi_startup{};
    uint32_t latency_count{},latency_max_us{};
    HoldDiagnostics hold{};
    std::array<uint32_t,256> latency_us{};
};
class Runtime {
public:
    static Runtime& get();
    static void hold_driver_disabled();
    void start();
    void stop(simple::Reason reason=simple::Reason::Stop);
    void mode(simple::Mode mode);
    void disconnect();
    void drive(simple::Action action,uint8_t speed,uint32_t probe_token=0,uint32_t generation=0,bool avoid=false,
               uint64_t received_us=0,uint32_t hold_seq=0,uint32_t client_ms=0);
    void set_clearance(uint16_t mm);
    void sensor_updated() { if (avoidance_receives_samples_.load(std::memory_order_relaxed)) wake(); }
    bool listen(bool enabled);
    bool wifi(const char* ssid,size_t ssid_len,const char* password,size_t password_len);
    Snapshot snapshot();
    bool network_busy();
    bool begin_update();
    void end_update();
    void check_local_boot();
private:
    enum class Source { None,Manual,Ai };
    struct Pending {
        bool stop{},neutral{},mode{},disconnected{},brain{},avoid{};
        uint16_t clearance_mm{};
        simple::Reason stop_reason{simple::Reason::Stop};
        simple::Mode new_mode{simple::Mode::Manual};
        Source source{Source::None};
        simple::Action action{simple::Action::Neutral};
        uint8_t speed{};
        simple::AiMove ai{};
        bool autonomous{};
        bool voice_mode{};
        simple::ModeRequest voice_request{};
        uint64_t voice_received_us{};
        simple::BrainState brain_state{};
        uint64_t brain_at{},command_us{},probe_us{},stop_us{};
        uint32_t probe_token{},drive_generation{};
        HoldBatch hold{};
        uint32_t hold_seq{};
    };
    void accept(const simple::Frame& frame);
    void control_loop();
    void uart_loop();
    void log_loop();
    static void control_entry(void* self) { static_cast<Runtime*>(self)->control_loop(); }
    static void uart_entry(void* self) { static_cast<Runtime*>(self)->uart_loop(); }
    static void log_entry(void* self) { static_cast<Runtime*>(self)->log_loop(); }
    void wake();
    portMUX_TYPE mux_=portMUX_INITIALIZER_UNLOCKED;
    Pending pending_{};
    Snapshot snapshot_{};
    simple::Control core_{};
    spi_device_handle_t spi_{};
    TaskHandle_t control_task_{};
    QueueHandle_t uart_events_{},uart_out_{};
    std::atomic<bool> maintenance_requested_{false},maintenance_ready_{false};
    std::atomic<uint32_t> control_at_{0};
    std::atomic<bool> avoidance_receives_samples_{false};
};
void start_web();
void notify_web_probe();
struct WebDiagnostics {
    uint32_t opened, closed, status_requests, status_replies, send_errors, recv_errors;
    uint32_t send_max_us;
};
WebDiagnostics web_diagnostics();
} // namespace motion
