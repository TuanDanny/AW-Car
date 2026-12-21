#pragma once

#include "protocol.h"

#include <atomic>
#include <freertos/FreeRTOS.h>
#include <freertos/event_groups.h>
#include <mutex>
#include <web_socket.h>

class GeminiLiveProtocol final : public Protocol {
public:
    GeminiLiveProtocol();
    ~GeminiLiveProtocol() override;

    bool Start() override;
    bool OpenAudioChannel() override;
    void CloseAudioChannel(bool send_goodbye = true) override;
    bool IsAudioChannelOpened() const override;
    bool SendAudio(std::unique_ptr<AudioStreamPacket> packet) override;
    bool UsesRawPcmAudio() const override { return true; }
    bool KeepsLiveSessionBetweenTurns() const override { return true; }
    void SendStartListening(ListeningMode mode) override;
    void SendStopListening() override;
    void SendAbortSpeaking(AbortReason reason) override;
    void SendMcpMessage(const std::string& message) override;

private:
    static constexpr EventBits_t kSetupComplete = BIT0;
    static constexpr EventBits_t kSetupFailed = BIT1;

    EventGroupHandle_t events_ = nullptr;
    std::unique_ptr<WebSocket> websocket_;
    std::atomic<uint32_t> generation_{0};
    mutable std::mutex state_mutex_;
    std::mutex open_mutex_;
    std::mutex audio_mutex_;
    std::vector<int16_t> pending_pcm_;
    std::atomic<bool> audio_stream_ended_{true};
    bool speaking_turn_ = false;
    uint32_t next_tool_id_ = 1;

    bool FetchEphemeralToken(std::string& token);
    bool SendSetup();
    bool SendText(const std::string& text) override;
    void HandleMessage(const char* data, size_t size);
    void HandleToolCall(const cJSON* calls);
    void SendFunctionResponse(const std::string& id, const std::string& name,
                              const std::string& mcp_response);
    void EmitJson(const char* type, const char* state, const char* text = nullptr);
    static std::string EncodeBase64(const uint8_t* data, size_t size);
    static bool DecodeBase64(const char* data, size_t size, std::vector<uint8_t>& output);
};
