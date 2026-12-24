#pragma once

#include "protocol.h"
#include "conversation_memory.hpp"

#include <cstdlib>
#include <memory>

class VoiceTurnProtocol final : public Protocol {
public:
    bool Start() override;
    bool OpenAudioChannel() override;
    void CloseAudioChannel(bool send_goodbye = true) override;
    bool IsAudioChannelOpened() const override { return open_; }
    bool SendAudio(std::unique_ptr<AudioStreamPacket> packet) override;
    bool UsesRawPcmAudio() const override { return true; }
    bool KeepsLiveSessionBetweenTurns() const override { return true; }
    void OnPlaybackDrained() override;
    void SendStartListening(ListeningMode mode) override;
    void SendStopListening() override;
    void SendAbortSpeaking(AbortReason reason) override;

private:
    using WavBuffer = std::unique_ptr<char[], decltype(&std::free)>;
    bool SendText(const std::string&) override { return false; }
    void Emit(const char* type, const char* state, const char* text = nullptr);
    void Reply(const char* text);
    void Finish(const std::string& body, int status, bool version2 = false);
    std::string DialogueHeader();
    std::shared_ptr<int> turn_;
    WavBuffer wav_{nullptr, &std::free};
    size_t wav_size_ = 0;
    int64_t capture_started_us_ = 0;
    std::string endpoint_;
    voice::ConversationMemory history_;
    std::string last_action_;
    int last_throttle_ = 0;
    int last_duration_ = 0;
    uint32_t last_generation_ = 0;
    int64_t last_move_at_ = 0;
    std::string MotionContext() const;
    bool open_ = false;
    bool recording_ = false;
    bool too_long_ = false;
    bool speech_playing_ = false;
    bool awaiting_confirmation_ = false;
    size_t speech_samples_ = 0;
    size_t silence_samples_ = 0;
    bool auto_stop_requested_ = false;
};
