#include "voice_turn_protocol.h"

#include "application.h"
#include "board.h"
#include "car/runtime.h"
#include "car/throttle.hpp"
#include "speech_resampler.hpp"
#include "voice_input_level.hpp"

#include <algorithm>
#include <cmath>
#include <cstring>
#include <string_view>
#include <esp_heap_caps.h>
#include <esp_log.h>
#include <esp_network.h>
#include <esp_timer.h>
#include <mbedtls/base64.h>

namespace {
#ifdef SIMPLE_BRAIN_STAGE_CONFIG
#include "voice_stage_config.hpp"
#else
constexpr char kVoiceOrigin[] = CONFIG_GEMINI_TOKEN_URL;
constexpr char kVoiceDeviceToken[] = CONFIG_GEMINI_DEVICE_TOKEN;
constexpr char kVoiceProtection[] = "";
#endif

void SetVoiceAuth(Http& http) {
    http.SetHeader("Authorization", ("Bearer " + std::string(kVoiceDeviceToken)).c_str());
    if (kVoiceProtection[0]) http.SetHeader("X-Vercel-Protection-Bypass", kVoiceProtection);
}

constexpr size_t kHeader = 44;
constexpr size_t kMaxAudio = 16000 * 2 * 8;
constexpr size_t kMaxWavSize = kHeader + kMaxAudio;
constexpr size_t kUploadChunkSize = 4096;
constexpr size_t kMaxVoiceReplySize = 4096;
constexpr int kVoiceTimeoutMs = 13000;
constexpr char kTokenPath[] = "/api/gemini-token";
extern const uint8_t repeat_start[] asm("_binary_repeat_pcm_start");
extern const uint8_t repeat_end[] asm("_binary_repeat_pcm_end");
extern const uint8_t motion_start[] asm("_binary_motion_pcm_start");
extern const uint8_t motion_end[] asm("_binary_motion_pcm_end");
extern const uint8_t cancel_start[] asm("_binary_cancel_pcm_start");
extern const uint8_t cancel_end[] asm("_binary_cancel_pcm_end");

std::string_view LocalPrompt(std::string_view reply) {
    if (reply == "Mình chưa nghe rõ. Bạn nói lại nhé.")
        return {reinterpret_cast<const char*>(repeat_start), size_t(repeat_end - repeat_start)};
    if (reply == "Chưa có phản hồi từ Motion, Brain chưa gửi lệnh chạy.")
        return {reinterpret_cast<const char*>(motion_start), size_t(motion_end - motion_start)};
    if (reply == "Mình đã hủy yêu cầu.")
        return {reinterpret_cast<const char*>(cancel_start), size_t(cancel_end - cancel_start)};
    return {};
}
constexpr char kTag[] = "VoiceTurn";

void PutLE(char* out, size_t offset, uint32_t value, size_t width) {
    for (size_t i = 0; i < width; ++i) out[offset + i] = static_cast<char>(value >> (8 * i));
}

void SetWavHeader(char* wav, size_t wav_size) {
    std::memcpy(wav, "RIFF", 4);
    PutLE(wav, 4, wav_size - 8, 4);
    std::memcpy(wav + 8, "WAVEfmt ", 8);
    PutLE(wav, 16, 16, 4);
    PutLE(wav, 20, 1, 2);
    PutLE(wav, 22, 1, 2);
    PutLE(wav, 24, 16000, 4);
    PutLE(wav, 28, 32000, 4);
    PutLE(wav, 32, 2, 2);
    PutLE(wav, 34, 16, 2);
    std::memcpy(wav + 36, "data", 4);
    PutLE(wav, 40, wav_size - kHeader, 4);
}

std::string ReadVoiceReply(Http& http, const std::weak_ptr<int>& turn, int64_t deadline) {
    std::string body;
    char chunk[512];
    while (!turn.expired() && esp_timer_get_time() < deadline) {
        const auto read = http.Read(chunk, sizeof(chunk));
        if (!read || *read < 0 || static_cast<size_t>(*read) > sizeof(chunk) ||
            static_cast<size_t>(*read) > kMaxVoiceReplySize - body.size()) {
            ESP_LOGW(kTag, "Voice API reply incomplete or too large");
            return {};
        }
        if (*read == 0) return body;
        body.append(chunk, *read);
    }
    return {};
}
}  // namespace

bool VoiceTurnProtocol::Start() {
    endpoint_ = kVoiceOrigin;
    if (endpoint_.size() < sizeof(kTokenPath) - 1 ||
        endpoint_.compare(endpoint_.size() - sizeof(kTokenPath) + 1, sizeof(kTokenPath) - 1, kTokenPath)) {
        SetError("Chưa cấu hình địa chỉ dịch vụ giọng nói");
        return false;
    }
    endpoint_.replace(endpoint_.size() - sizeof(kTokenPath) + 1, sizeof(kTokenPath) - 1, "/api/voice-turn");
    return true;
}

bool VoiceTurnProtocol::OpenAudioChannel() {
    if (endpoint_.empty() || !kVoiceDeviceToken[0]) return false;
    turn_.reset();
    speech_playing_ = false;
    awaiting_confirmation_ = false;
    session_id_ = "voice-" + std::to_string(esp_timer_get_time());
    open_ = true;
    if (on_audio_channel_opened_) on_audio_channel_opened_();
    return true;
}

void VoiceTurnProtocol::CloseAudioChannel(bool) {
    turn_.reset();
    wav_.reset();
    wav_size_ = 0;
    recording_ = false;
    speech_playing_ = false;
    awaiting_confirmation_ = false;
    if (!open_) return;
    history_.Clear();
    open_ = false;
    if (on_audio_channel_closed_) on_audio_channel_closed_();
}

void VoiceTurnProtocol::SendAbortSpeaking(AbortReason) {
    turn_.reset();
    speech_playing_ = false;
}

void VoiceTurnProtocol::OnPlaybackDrained() {
    if (!speech_playing_) return;
    speech_playing_ = false;
    Emit("status", "Sẵn sàng");
}

void VoiceTurnProtocol::SendStartListening(ListeningMode) {
    turn_.reset();
    speech_samples_=silence_samples_=0;
    auto_stop_requested_=false;
    too_long_ = false;
    if (!wav_) {
        wav_.reset(static_cast<char*>(heap_caps_malloc(kMaxWavSize, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT)));
    }
    recording_ = static_cast<bool>(wav_);
    wav_size_ = recording_ ? kHeader : 0;
    capture_started_us_ = esp_timer_get_time();
    Emit("stt", nullptr, "");
    Emit("tts", "sentence_start", "");
    if (!recording_) {
        ESP_LOGW(kTag, "Cannot allocate %u bytes for WAV recording", static_cast<unsigned>(kMaxWavSize));
    }
    Emit("status", recording_ ? "Đang nghe" : "Bộ nhớ đang bận. Bạn thử nói lại nhé.");
}

bool VoiceTurnProtocol::SendAudio(std::unique_ptr<AudioStreamPacket> packet) {
    if (!recording_ || !packet || packet->sample_rate != 16000 || packet->payload.size() % 2) return false;
    if (too_long_ || packet->payload.size() > kMaxWavSize - wav_size_) {
        too_long_ = true;
        return false;
    }
    if (packet->payload.empty()) return true;
    std::memcpy(wav_.get() + wav_size_, packet->payload.data(), packet->payload.size());
    wav_size_ += packet->payload.size();
    const auto samples=packet->payload.size()/sizeof(int16_t);
    if(Application::GetInstance().GetAudioService().IsVoiceDetected()) {
        speech_samples_+=samples;
        silence_samples_=0;
    } else if(speech_samples_>=2400) {
        silence_samples_+=samples;
    }
    if(!auto_stop_requested_ && (silence_samples_>=12800 || wav_size_>=kHeader+16000*2*7)) {
        auto_stop_requested_=true;
        Application::GetInstance().StopListening();
    }
    return true;
}

void VoiceTurnProtocol::SendStopListening() {
    if (!recording_) return;
    recording_ = false;
    const auto released = esp_timer_get_time();
    if (too_long_ || wav_size_ < kHeader + 3200) {
        brain::Runtime::Get().ClearVoiceIntent();
        wav_size_ = 0;
        Emit("tts", "sentence_start", too_long_ ? "Bạn nói ngắn hơn 8 giây nhé." : "Mình chưa nghe thấy câu nói.");
        return;
    }
    SetWavHeader(wav_.get(), wav_size_);
    ESP_LOGI(kTag, "Capture: elapsed_ms=%lld samples=%u", (released - capture_started_us_) / 1000,
             static_cast<unsigned>((wav_size_ - kHeader) / sizeof(int16_t)));
    turn_ = std::make_shared<int>(0);
    struct Request {
        VoiceTurnProtocol* protocol;
        std::weak_ptr<int> turn;
        std::string url;
        WavBuffer wav;
        size_t wav_size;
        std::string motion;
        std::string session;
        std::string dialogue;
        int64_t released;
    };
    auto* request = new Request{this, turn_, endpoint_, std::move(wav_), wav_size_, MotionContext(),
                                session_id_, DialogueHeader(), released};
    wav_size_ = 0;
    Application::GetInstance().Schedule([turn = std::weak_ptr<int>(turn_), this]() {
        if (!turn.expired()) Emit("status", "Đang hiểu yêu cầu");
    });
    if (xTaskCreate([](void* arg) {
        {
            std::unique_ptr<Request> req(static_cast<Request*>(arg));
            const auto start = esp_timer_get_time();
            const auto deadline = req->released + kVoiceTimeoutMs * 1000LL;
            int64_t prepare_ms = 0, connect_ms = 0, upload_ms = 0, reply_ms = 0;
            std::string body;
            int status = 0;
            bool version2 = false;
            auto http = req->turn.expired() ? nullptr : Board::GetInstance().GetNetwork()->CreateHttp(0);
            if (http && start < deadline) {
                const size_t samples = (req->wav_size - kHeader) / sizeof(int16_t);
                const auto level = voice::LevelWavPcm(req->wav.get() + kHeader, samples);
                const auto rms = static_cast<unsigned>(std::sqrt(double(level.square_sum) / samples));
                ESP_LOGI(kTag, "WAV input: samples=%u peak=%u rms=%u clipped=%u gain_q8=%u",
                         static_cast<unsigned>(samples), static_cast<unsigned>(level.peak), rms,
                         static_cast<unsigned>(level.clipped), static_cast<unsigned>(level.gain_q8));
                http->SetTimeout(kVoiceTimeoutMs);
                http->SetHeader("Content-Type", "audio/wav");
                SetVoiceAuth(*http);
                http->SetHeader("X-Brain-Motion", req->motion.c_str());
                http->SetHeader("X-Brain-Voice-Version", "2");
                http->SetHeader("X-Brain-Request", req->session.c_str());
                if (!req->dialogue.empty()) http->SetHeader("X-Brain-Context", req->dialogue.c_str());
                http->SetHeader("Content-Length", std::to_string(req->wav_size));
                size_t sent = 0;
                auto phase_start = esp_timer_get_time();
                prepare_ms = (phase_start - start) / 1000;
                const bool opened = bool(http->Open("POST", req->url));
                connect_ms = (esp_timer_get_time() - phase_start) / 1000;
                phase_start = esp_timer_get_time();
                if (opened) {
                    ESP_LOGI(kTag, "Voice upload: request=%s", req->session.c_str());
                    while (sent < req->wav_size && !req->turn.expired() && esp_timer_get_time() < deadline) {
                        const auto bytes = std::min(kUploadChunkSize, req->wav_size - sent);
                        const auto written = http->Write(req->wav.get() + sent, bytes);
                        if (!written || *written <= 0 || static_cast<size_t>(*written) > bytes) break;
                        sent += *written;
                    }
                }
                upload_ms = (esp_timer_get_time() - phase_start) / 1000;
                req->wav.reset();
                phase_start = esp_timer_get_time();
                if (sent == req->wav_size && !req->turn.expired() && phase_start < deadline) {
                    ESP_LOGI(kTag, "Voice waiting: request=%s", req->session.c_str());
                    http->SetTimeout(std::max<int64_t>(1, (deadline - phase_start) / 1000));
                    const auto code = http->GetStatusCode();
                    if (code) status = *code;
                    body = ReadVoiceReply(*http, req->turn, deadline);
                    const auto request_id = http->GetResponseHeader("X-Brain-Request");
                    version2 = !request_id.empty() && request_id == req->session;
                    if (!request_id.empty() && !version2) {
                        body.clear();
                        status = 502;
                    }
                    const auto timing = http->GetResponseHeader("Server-Timing");
                    if (!timing.empty() && timing.size() <= 150 &&
                        timing.find_first_not_of("abcdefghijklmnopqrstuvwxyz_;=., 0123456789") == std::string::npos) {
                        ESP_LOGI(kTag, "Cloud timing: %s", timing.c_str());
                    }
                }
                reply_ms = (esp_timer_get_time() - phase_start) / 1000;
                http->Close();
            }
            ESP_LOGI(kTag, "Voice API HTTP %d, %lld ms", status, (esp_timer_get_time() - start) / 1000);
            ESP_LOGI(kTag, "Voice stages: prepare_ms=%lld connect_ms=%lld upload_ms=%lld reply_ms=%lld stack_free=%u heap_free=%u psram_free=%u heap_largest=%u",
                     prepare_ms, connect_ms, upload_ms, reply_ms, static_cast<unsigned>(uxTaskGetStackHighWaterMark(nullptr)),
                     static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)),
                     static_cast<unsigned>(heap_caps_get_free_size(MALLOC_CAP_SPIRAM)),
                     static_cast<unsigned>(heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT)));
            Application::GetInstance().Schedule([turn = req->turn, self = req->protocol,
                                                 status, version2, request_id = req->session, released = req->released,
                                                 deadline, body = std::move(body)]() {
                if (turn.expired()) return;
                ESP_LOGI(kTag, "Voice decision: request=%s release_ms=%lld", request_id.c_str(),
                         (esp_timer_get_time() - released) / 1000);
                if (esp_timer_get_time() >= deadline) {
                    self->Finish(R"({"error":"Dịch vụ giọng nói phản hồi quá lâu"})", 504);
                    return;
                }
                self->Finish(body, status, version2);
            });
        }
        vTaskDelete(nullptr);
    }, "voice_turn", 8192, request, 3, nullptr) != pdPASS) {
        delete request;
        turn_.reset();
        brain::Runtime::Get().ClearVoiceIntent();
        Emit("status", "Không tạo được tác vụ gửi âm thanh");
    }
}

void VoiceTurnProtocol::Finish(const std::string& body, int status, bool version2) {
    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> result(cJSON_Parse(body.c_str()), cJSON_Delete);
    const auto* error = cJSON_GetObjectItemCaseSensitive(result.get(), "error");
    if (status != 200) {
        brain::Runtime::Get().SetCloud(false);
        Emit("status", cJSON_IsString(error) ? error->valuestring : "Không kết nối được dịch vụ giọng nói");
        return;
    }
    const auto* heard = cJSON_GetObjectItemCaseSensitive(result.get(), "heard");
    const auto* reply = cJSON_GetObjectItemCaseSensitive(result.get(), "reply");
    const auto* action = cJSON_GetObjectItemCaseSensitive(result.get(), "action");
    if (!cJSON_IsString(heard) || !cJSON_IsString(reply) || !cJSON_IsString(action)) {
        brain::Runtime::Get().ClearVoiceIntent();
        Emit("status", "Phản hồi giọng nói không hợp lệ");
        return;
    }

    if (on_connected_) on_connected_();
    Emit("stt", nullptr, heard->valuestring);
    Emit("status", "Sẵn sàng");
    std::string command = action->valuestring;
    auto& runtime = brain::Runtime::Get();
    const auto* intent_json = cJSON_GetObjectItemCaseSensitive(result.get(), "intent");
    std::string intent = version2 && cJSON_IsString(intent_json) ? intent_json->valuestring : "";
    if (!intent.empty() && command != "none") {
        runtime.ClearVoiceIntent();
        Emit("status", "Phản hồi giọng nói không hợp lệ");
        return;
    }
    if (intent == "confirm" && command == "none" && heard->valuestring[0]) {
        const bool queued = runtime.ConfirmVoiceIntent(runtime.Capture(session_id_));
        Reply(queued ? "Brain đã xếp lệnh, đang chờ Motion." : reply->valuestring);
        return;
    }
    runtime.ClearVoiceIntent();
    ESP_LOGI(kTag, "Voice API action: %s", command.c_str());
    if (intent == "reset_dialogue") history_.Clear();
    if (intent == "repeat") {
        const auto& pairs = history_.Read(esp_timer_get_time() / 1000);
        Reply(pairs.empty() ? reply->valuestring : pairs.back().second.c_str());
        return;
    }
    if (intent == "volume_up" || intent == "volume_down") {
        auto* codec = Board::GetInstance().GetAudioCodec();
        const int current = codec->output_volume();
        const int next = std::clamp(current + (intent == "volume_up" ? 10 : -10), 10, 100);
        if (next != current) codec->SetOutputVolume(next);
        const auto text = "Mức âm lượng hiện là " + std::to_string(next) + "%.";
        Reply(text.c_str());
        return;
    }
    if(intent=="auto_start") {
        last_action_.clear();
        const bool ok=runtime.StartAuto(runtime.Capture(session_id_),brain::ThrottleToDutyPercent(brain::kDefaultThrottlePercent));
        Reply(ok?"Đã gửi yêu cầu tự hành. Nói dừng hoặc bấm STOP để kết thúc.":"Bạn chuyển sang AI trước khi tự hành nhé.");return;
    }
    if (intent == "mode_ai" || intent == "mode_manual") {
        const auto mode=intent=="mode_ai" ? simple::Mode::Ai : simple::Mode::Manual;
        last_action_.clear();
        struct ModeWork { VoiceTurnProtocol* self; std::weak_ptr<int> turn; std::string session; simple::Mode mode; };
        auto* work=new ModeWork{this,turn_,session_id_,mode};
        if(xTaskCreate([](void* arg) {
            std::unique_ptr<ModeWork> request(static_cast<ModeWork*>(arg));
            const bool ok=!request->turn.expired() && brain::Runtime::Get().RequestVoiceMode(request->session,request->mode);
            Application::GetInstance().Schedule([self=request->self,turn=request->turn,mode=request->mode,ok] {
                if(turn.expired()) return;
                self->Reply(ok ? (mode==simple::Mode::Ai ? "Đã chuyển sang AI, xe đang dừng." : "Đã chuyển sang thủ công, xe đang dừng.") :
                    "Chưa xác nhận được chế độ từ Motion. Bạn kiểm tra và thử lại.");
            });
            vTaskDelete(nullptr);
        },"voice_mode",3072,work,3,nullptr)!=pdPASS) {
            delete work;Reply("Không thể yêu cầu chuyển chế độ. Bạn thử lại nhé.");
        }
        return;
    }
    const bool repeat_move=intent=="repeat_drive";
    if(repeat_move) {
        const auto context=runtime.Capture(session_id_);
        if(last_action_.empty() || !context.valid || context.generation!=last_generation_ ||
           esp_timer_get_time()-last_move_at_>30'000'000) {
            Reply("Bạn cho mình biết hướng muốn đi nhé.");return;
        }
        command=last_action_;
        intent.clear();
    }
    const bool defer = intent == "defer" && command == "none";
    if (!heard->valuestring[0] || (command == "none" && !defer)) {
        if (version2 && cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(result.get(), "remember")) && intent.empty()) {
            history_.Add(heard->valuestring, reply->valuestring, esp_timer_get_time() / 1000);
        }
        Reply(reply->valuestring);
        return;
    }
    if (defer) {
        const auto* pending = cJSON_GetObjectItemCaseSensitive(result.get(), "pending_action");
        if (!cJSON_IsString(pending)) return;
        command = pending->valuestring;
        simple::Action check;
        if (!simple::parse_action(command.c_str(), check) || check == simple::Action::Neutral) return;
    } else if (!intent.empty()) return;
    if (command == "stop") {
        runtime.Stop();
        last_action_.clear();
        Reply("Brain đã xếp lệnh dừng, đang chờ Motion.");
        return;
    }

    const auto* mode_json = cJSON_GetObjectItemCaseSensitive(result.get(), "speed_mode");
    const std::string speed_mode = cJSON_IsString(mode_json) ? mode_json->valuestring : "default";
    const auto state_json = runtime.StateJson();
    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> motion(cJSON_Parse(state_json.c_str()), cJSON_Delete);
    if (!cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(motion.get(), "motion_fresh"))) {
        Reply("Chưa có phản hồi từ Motion, Brain chưa gửi lệnh chạy.");
        return;
    }

    auto parameter = [&](const char* name, int min, int max, int fallback) {
        if (!version2) return fallback;
        const auto* item = cJSON_GetObjectItemCaseSensitive(result.get(), name);
        if (!item) return fallback;
        if (!cJSON_IsNumber(item) || item->valuedouble != item->valueint ||
            item->valueint < min || item->valueint > max) return -1;
        return item->valueint;
    };
    const int explicit_throttle = parameter("throttle", 1, 100, 0);
    const int duration = parameter("duration_ms", 100, simple::kAiMaxDurationMs, repeat_move?last_duration_:brain::kPttMoveDurationMs);
    const int delta = parameter("delta", 1, 100, 10);
    if (explicit_throttle < 0 || duration < 0 || delta < 0) {
        Reply("Thông số lệnh chưa hợp lệ.");
        return;
    }
    int throttle = explicit_throttle ? explicit_throttle :
        repeat_move ? last_throttle_ : speed_mode == "max" ? 100 : brain::kDefaultThrottlePercent;
    if (command == "adjust_speed") {
        const auto* active = cJSON_GetObjectItemCaseSensitive(motion.get(), "action");
        const auto* speed = cJSON_GetObjectItemCaseSensitive(motion.get(), "speed");
        if (last_action_.empty() || esp_timer_get_time() - last_move_at_ > 30'000'000 ||
            !cJSON_IsString(active) || last_action_ != active->valuestring ||
            !cJSON_IsNumber(speed) || speed->valueint != brain::ThrottleToDutyPercent(last_throttle_) ||
            (!explicit_throttle && speed_mode != "faster" && speed_mode != "slower")) {
            Reply("Motion chưa báo đang chạy theo lệnh gần nhất. Bạn nói lại hướng và mức ga nhé.");
            return;
        }
        command = last_action_;
        if (speed_mode == "faster" && last_throttle_ == 100) {
            Reply("Motion đang báo mức ga mục tiêu tối đa.");
            return;
        }
        if (!explicit_throttle)
            throttle = std::clamp(last_throttle_ + (speed_mode == "faster" ? delta : -delta), 1, 100);
    }

    simple::Action move;
    if (!simple::parse_action(command.c_str(), move) || move == simple::Action::Neutral) return;
    const auto context = runtime.Capture(session_id_);
    if (defer) {
        if (runtime.ArmVoiceIntent(context, move, brain::ThrottleToDutyPercent(throttle), duration)) {
            awaiting_confirmation_ = true;
            Emit("status", "Đang hỏi xác nhận");
            Reply(reply->valuestring);
        } else {
            Reply("Brain chưa có phiên điều khiển hợp lệ để chờ xác nhận.");
        }
        return;
    }
    if (!runtime.Move(context, move, brain::ThrottleToDutyPercent(throttle), duration)) {
        Reply("Brain chưa xếp được lệnh. Bạn kiểm tra chế độ AI trên Motion.");
        return;
    }

    last_action_ = command;
    last_throttle_ = throttle;
    last_duration_ = duration;
    last_generation_ = context.generation;
    last_move_at_ = esp_timer_get_time();
    const auto answer = "Brain đã xếp lệnh với mức ga yêu cầu " + std::to_string(throttle) +
                        "%, đang chờ Motion.";
    Reply(answer.c_str());
}

std::string VoiceTurnProtocol::DialogueHeader() {
    const auto& pairs = history_.Read(esp_timer_get_time() / 1000);
    if (pairs.empty()) return {};
    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> array(cJSON_CreateArray(), cJSON_Delete);
    if (!array) return {};
    for (const auto& [heard, reply] : pairs) {
        auto* pair = cJSON_CreateArray();
        if (!pair) return {};
        cJSON_AddItemToArray(array.get(), pair);
        cJSON_AddItemToArray(pair, cJSON_CreateString(heard.c_str()));
        cJSON_AddItemToArray(pair, cJSON_CreateString(reply.c_str()));
    }
    while (cJSON_GetArraySize(array.get()) > 0) {
        std::unique_ptr<char, decltype(&cJSON_free)> json(cJSON_PrintUnformatted(array.get()), cJSON_free);
        if (!json) return {};
        std::string encoded(2801, '\0');
        size_t length = 0;
        if (mbedtls_base64_encode(reinterpret_cast<unsigned char*>(encoded.data()), encoded.size(), &length,
                reinterpret_cast<const unsigned char*>(json.get()), std::strlen(json.get())) == 0) {
            encoded.resize(length);
            return encoded;
        }
        cJSON_DeleteItemFromArray(array.get(), 0);
    }
    return {};
}

void VoiceTurnProtocol::Reply(const char* text) {
    Emit("tts", "sentence_start", text);
    if (!text[0] || !turn_) return;
    const auto local = LocalPrompt(text);
    if (!awaiting_confirmation_ && !local.empty()) {
        const auto start = esp_timer_get_time();
        const auto rate = Board::GetInstance().GetAudioCodec()->output_sample_rate();
        std::vector<int16_t> pcm(local.size() / sizeof(int16_t));
        std::memcpy(pcm.data(), local.data(), local.size());
        if (voice::UpsampleSpeech(pcm, 16000, rate) &&
            Application::GetInstance().GetAudioService().PushPcmToPlaybackQueue(std::move(pcm), rate)) {
            speech_playing_ = true;
            Emit("status", "Đang trả lời");
            ESP_LOGI(kTag, "Local prompt queued: request=%s queue_ms=%lld", session_id_.c_str(),
                     (esp_timer_get_time() - start) / 1000);
            return;
        }
    }
    Emit("status", awaiting_confirmation_ ? "Đang hỏi xác nhận" : "Đang chuẩn bị giọng đọc");

    struct SpeechRequest {
        VoiceTurnProtocol* protocol;
        std::weak_ptr<int> turn;
        std::string url;
        std::string text;
        std::string request_id;
    };
    auto url = endpoint_;
    url.replace(url.rfind('/'), std::string::npos, "/speak");
    auto* request = new SpeechRequest{this, turn_, std::move(url), text, session_id_};
    if (xTaskCreate([](void* arg) {
        {
            std::unique_ptr<SpeechRequest> req(static_cast<SpeechRequest*>(arg));
            const auto speech_started = esp_timer_get_time();
            const auto deadline = speech_started + 7'000'000;
            int64_t connect_ms = 0, headers_ms = 0, download_ms = 0;
            bool cache_hit = false;
            constexpr int sample_rate = 22050;
            constexpr size_t max_bytes = sample_rate * 5 * sizeof(int16_t);
            std::vector<int16_t> pcm;
            auto http = Board::GetInstance().GetNetwork()->CreateHttp(0);
            if (http && !req->turn.expired()) {
                http->SetTimeout(5000);
                http->SetHeader("Content-Type", "text/plain; charset=utf-8");
                SetVoiceAuth(*http);
                http->SetContent(std::move(req->text));
                if (http->Open("POST", req->url)) {
                    const auto connected = esp_timer_get_time();
                    connect_ms = (connected - speech_started) / 1000;
                    http->SetTimeout(std::clamp<int64_t>((deadline - connected) / 1000, 1, 5000));
                    const auto status = http->GetStatusCode();
                    const auto headers_at = esp_timer_get_time();
                    headers_ms = (headers_at - connected) / 1000;
                    cache_hit = http->GetResponseHeader("X-Brain-Tts-Cache") == "hit";
                    const size_t bytes = status && *status == 200 ? http->GetBodyLength() : 0;
                    if (status && *status == 200 && bytes <= max_bytes && bytes % sizeof(int16_t) == 0) {
                        // Vercel can stream the PCM without a Content-Length header.
                        const size_t capacity = bytes ? bytes : max_bytes + sizeof(int16_t);
                        pcm.resize(capacity / sizeof(int16_t));
                        auto* out = reinterpret_cast<char*>(pcm.data());
                        size_t offset = 0;
                        bool complete = false;
                        while (offset < capacity && !req->turn.expired() && esp_timer_get_time() < deadline) {
                            http->SetTimeout(std::clamp<int64_t>((deadline - esp_timer_get_time()) / 1000, 1, 5000));
                            auto n = http->Read(out + offset, capacity - offset);
                            if (!n || *n < 0 || static_cast<size_t>(*n) > capacity - offset) break;
                            if (*n == 0) {
                                complete = !bytes;
                                break;
                            }
                            offset += *n;
                        }
                        complete = complete || (bytes && offset == bytes);
                        if (complete && offset && offset <= max_bytes &&
                            offset % sizeof(int16_t) == 0 && !req->turn.expired() &&
                            esp_timer_get_time() < deadline) {
                            pcm.resize(offset / sizeof(int16_t));
                            ESP_LOGI(kTag, "Speech PCM received: %u bytes", static_cast<unsigned>(offset));
                        } else {
                            pcm.clear();
                        }
                        download_ms = (esp_timer_get_time() - headers_at) / 1000;
                    } else {
                        ESP_LOGW(kTag, "Speech API HTTP %d, body bytes %u",
                                 status ? *status : 0, static_cast<unsigned>(bytes));
                    }
                } else {
                    ESP_LOGW(kTag, "Speech API connection failed");
                }
                http->Close();
                http.reset();
            }
            if (!pcm.empty() && !req->turn.expired()) {
                int peak=0;
                for(auto sample:pcm) peak=std::max(peak,std::abs(int(sample)));
                if(peak>0) {
                    const double gain=std::clamp(29490.0/peak,1.0,2.0);
                    for(auto& sample:pcm) sample=static_cast<int16_t>(std::clamp(std::lround(sample*gain),-32768L,32767L));
                }
                const int output_rate = Board::GetInstance().GetAudioCodec()->output_sample_rate();
                const auto resample_started = esp_timer_get_time();
                if (voice::UpsampleSpeech(pcm, sample_rate, output_rate)) {
                    ESP_LOGI(kTag, "Speech stages: request=%s connect_ms=%lld headers_ms=%lld download_ms=%lld resample_ms=%lld cache_hit=%d",
                        req->request_id.c_str(), connect_ms, headers_ms, download_ms,
                        (esp_timer_get_time() - resample_started) / 1000, cache_hit);
                    Application::GetInstance().Schedule(
                        [turn = req->turn, self = req->protocol, pcm = std::move(pcm), output_rate, speech_started]() mutable {
                            if (turn.expired()) return;
                            const auto samples = static_cast<unsigned>(pcm.size());
                            std::function<void()> presented;
                            if (self->awaiting_confirmation_) {
                                auto& runtime = brain::Runtime::Get();
                                const auto context = runtime.Capture(self->session_id_);
                                const uint64_t dma_tail_ms = 1 + (1000ULL * AUDIO_CODEC_DMA_DESC_NUM *
                                    AUDIO_CODEC_DMA_FRAME_NUM + output_rate - 1) / output_rate;
                                presented = [turn, context, dma_tail_ms]() {
                                    if (turn.expired()) return;
                                    const bool marked = brain::Runtime::Get().MarkVoiceIntentPresented(context, dma_tail_ms);
                                    ESP_LOGI(kTag, "Confirmation prompt fully submitted: eligible=%d dma_tail_ms=%llu",
                                             marked, dma_tail_ms);
                                };
                            }
                            if (Application::GetInstance().GetAudioService()
                                    .PushPcmToPlaybackQueue(std::move(pcm), output_rate, std::move(presented))) {
                                self->speech_playing_ = true;
                                self->Emit("status", self->awaiting_confirmation_ ? "Đang hỏi xác nhận" : "Đang trả lời");
                                ESP_LOGI(kTag, "Speech playback queued: %u samples at %d Hz, tts_ms=%lld",
                                         samples, output_rate, (esp_timer_get_time() - speech_started) / 1000);
                            } else {
                                self->Emit("status", "Chưa phát được giọng đọc");
                            }
                        });
                    req->turn.reset();
                } else {
                    ESP_LOGW(kTag, "Speech rate conversion rejected: %d -> %d Hz", sample_rate, output_rate);
                }
            }
            if (!req->turn.expired()) {
                Application::GetInstance().Schedule([turn = req->turn, self = req->protocol]() {
                    if (!turn.expired()) self->Emit("status", "Chưa phát được giọng đọc");
                });
            }
        }
        vTaskDelete(nullptr);
    }, "voice_speech", 7168, request, 3, nullptr) != pdPASS) {
        delete request;
        ESP_LOGW(kTag, "Could not start speech download");
        Emit("status", "Chưa phát được giọng đọc");
    }
}

std::string VoiceTurnProtocol::MotionContext() const {
    const auto state = brain::Runtime::Get().StateJson();
    std::unique_ptr<cJSON, decltype(&cJSON_Delete)> json(cJSON_Parse(state.c_str()), cJSON_Delete);
    if (!json) return "{}";
    cJSON_AddNumberToObject(json.get(), "volume", Board::GetInstance().GetAudioCodec()->output_volume());
    if (!last_action_.empty() && esp_timer_get_time() - last_move_at_ <= 30'000'000) {
        auto* last = cJSON_AddObjectToObject(json.get(), "last_queued");
        cJSON_AddStringToObject(last, "action", last_action_.c_str());
        cJSON_AddNumberToObject(last, "requested_throttle", last_throttle_);
    }
    char* raw = cJSON_PrintUnformatted(json.get());
    const std::string result = raw ? raw : "{}";
    cJSON_free(raw);
    return result;
}

void VoiceTurnProtocol::Emit(const char* type, const char* state, const char* text) {
    if (!on_incoming_json_) return;
    auto* json = cJSON_CreateObject();
    cJSON_AddStringToObject(json, "type", type);
    if (state) cJSON_AddStringToObject(json, "state", state);
    if (text) cJSON_AddStringToObject(json, "text", text);
    on_incoming_json_(json);
    cJSON_Delete(json);
}
