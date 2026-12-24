#pragma once
#include <atomic>
#include <mutex>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>
#include "ai_context.hpp"
#include "mode_turn_guard.hpp"
#include "listen_button.hpp"

class StaNetwork;
class StatusLed;
namespace brain {
class Runtime {
public:
    static Runtime& Get() { static Runtime instance; return instance; }
    void Start(StaNetwork* network, StatusLed* led);
    DriveContext BeginExplicit();
    void BindSession(const DriveContext& context, const std::string& session);
    DriveContext Capture(const std::string& session);
    ModeTurnGuard::Token CaptureModeTurn(const std::string& session);
    bool RequestVoiceMode(const std::string& session, simple::Mode mode);
    bool Move(const DriveContext& context, simple::Action action, int speed, int duration_ms);
    bool StartAuto(const DriveContext& context, int speed);
    bool ArmVoiceIntent(const DriveContext& context, simple::Action action, int speed, int duration_ms);
    bool MarkVoiceIntentPresented(const DriveContext& context, uint64_t dma_tail_ms);
    bool ConfirmVoiceIntent(const DriveContext& context);
    void ClearVoiceIntent();
    void Stop();
    std::string StateJson();
    void Diagnostics(char* output,size_t capacity);
    bool BeginUpdate();
    void EndUpdate();
    bool WorkerHealthy() const;
    bool Updating() const { return updating_.load(); }
    void SetCloud(bool connected);
    void AudioClosed(bool cloud_closed);
    void SetAudio(bool listening, bool speaking);
    void Invalidate();
private:
    struct PendingMove { DriveContext context; simple::AiMove move; bool autonomous{}; };
    bool QueueMoveLocked(const DriveContext& context, const simple::AiMove& move);
    void Run();
    void Receive(const simple::Frame& frame);
    bool Send(simple::Frame frame);
    std::mutex mutex_;
    AiContext context_;
    ModeTurnGuard mode_guard_;
    ModeTurnGuard::Token mode_turn_{};
    uint64_t mode_conversation_{};
    std::string mode_session_;
    simple::ModeRequest mode_request_{};
    uint32_t mode_result_id_{};
    int mode_result_{-1};
    bool mode_pending_{};
    std::atomic<bool> cloud_{false}, listening_{false}, speaking_{false}, stop_pending_{false};
    std::atomic<bool> updating_{false};
    std::atomic<uint32_t> worker_at_{0};
    QueueHandle_t moves_{};
    TaskHandle_t task_{};
    StaNetwork* network_{};
    StatusLed* led_{};
    uint16_t sequence_{};
    ListenGate listen_gate_{}; // Accessed only by the UART worker.
};
} // namespace brain
