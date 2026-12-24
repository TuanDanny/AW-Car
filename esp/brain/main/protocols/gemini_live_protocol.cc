#include "gemini_live_protocol.h"

#include "application.h"
#include "audio_service.h"
#include "board.h"
#include "mcp_server.h"
#include "car/runtime.h"
#include "settings.h"

#include <esp_log.h>
#include <esp_timer.h>
#include <mbedtls/base64.h>
#include <esp_network.h>

#include <algorithm>
#include <cstring>

#define TAG "GeminiLive"

namespace {
constexpr char kLiveUrl[] =
    "wss://generativelanguage.googleapis.com/ws/google.ai.generativelanguage.v1beta."
    "GenerativeService.BidiGenerateContentConstrained";
constexpr int kInputRate = 16000;
constexpr size_t kLiveChunkSamples = 1600;  // 100 ms mono PCM16 input

cJSON* MakeToolDeclarations() {
    auto* tools = cJSON_CreateArray();
    auto* tool = cJSON_CreateObject();
    auto* declarations = cJSON_CreateArray();
    auto* move = cJSON_CreateObject();
    cJSON_AddStringToObject(move, "name", "self.car.move");
    cJSON_AddStringToObject(move, "description",
        "Chỉ gọi khi người dùng yêu cầu xe di chuyển rõ ràng. forward tiến, backward lùi, "
        "left/right quay tại chỗ, forward_left/right tiến rẽ. Không tự suy đoán hướng khi câu nói mơ hồ.");
    auto* params = cJSON_CreateObject();
    cJSON_AddStringToObject(params, "type", "OBJECT");
    auto* properties = cJSON_CreateObject();
    auto* action = cJSON_CreateObject();
    cJSON_AddStringToObject(action, "type", "STRING");
    cJSON_AddStringToObject(action, "description",
        "Một trong: forward, backward, left, right, forward_left, forward_right, "
        "backward_left, backward_right, pivot_left, pivot_right");
    auto* action_enum = cJSON_CreateArray();
    for (const char* value : {"forward", "backward", "left", "right", "forward_left",
                              "forward_right", "backward_left", "backward_right",
                              "pivot_left", "pivot_right"}) {
        cJSON_AddItemToArray(action_enum, cJSON_CreateString(value));
    }
    cJSON_AddItemToObject(action, "enum", action_enum);
    cJSON_AddItemToObject(properties, "action", action);
    auto* speed = cJSON_CreateObject();
    cJSON_AddStringToObject(speed, "type", "INTEGER");
    cJSON_AddNumberToObject(speed, "minimum", 0);
    cJSON_AddNumberToObject(speed, "maximum", 100);
    cJSON_AddStringToObject(speed, "description", "Mức ga phần trăm; mặc định 15");
    cJSON_AddItemToObject(properties, "speed", speed);
    auto* duration = cJSON_CreateObject();
    cJSON_AddStringToObject(duration, "type", "INTEGER");
    cJSON_AddNumberToObject(duration, "minimum", 100);
    cJSON_AddNumberToObject(duration, "maximum", simple::kAiMaxDurationMs);
    cJSON_AddStringToObject(duration, "description", "Thời gian chạy tính bằng mili giây");
    cJSON_AddItemToObject(properties, "duration", duration);
    cJSON_AddItemToObject(params, "properties", properties);
    auto* required = cJSON_CreateArray();
    cJSON_AddItemToArray(required, cJSON_CreateString("action"));
    cJSON_AddItemToObject(params, "required", required);
    cJSON_AddItemToObject(move, "parameters", params);
    cJSON_AddItemToArray(declarations, move);

    auto* stop = cJSON_CreateObject();
    cJSON_AddStringToObject(stop, "name", "self.car.stop");
    cJSON_AddStringToObject(stop, "description", "Dừng xe ngay khi người dùng yêu cầu dừng.");
    auto* stop_params = cJSON_CreateObject();
    cJSON_AddStringToObject(stop_params, "type", "OBJECT");
    cJSON_AddItemToObject(stop, "parameters", stop_params);
    cJSON_AddItemToArray(declarations, stop);

    cJSON_AddItemToObject(tool, "functionDeclarations", declarations);
    cJSON_AddItemToArray(tools, tool);
    return tools;
}
}  // namespace

GeminiLiveProtocol::GeminiLiveProtocol() {
    events_ = xEventGroupCreate();
    pending_pcm_.reserve(kLiveChunkSamples * 2);
}

GeminiLiveProtocol::~GeminiLiveProtocol() {
    CloseAudioChannel(false);
    if (events_) vEventGroupDelete(events_);
}

bool GeminiLiveProtocol::Start() {
    last_incoming_time_ = std::chrono::steady_clock::now();
    EmitJson("status", "Đang kết nối Gemini Live...");
    // Warm the direct cloud session while the car is idle. This removes the
    // token + WebSocket handshake from the first spoken command after boot.
    if (xTaskCreate([](void* arg) {
            auto* self = static_cast<GeminiLiveProtocol*>(arg);
            if (!self->OpenAudioChannel()) {
                ESP_LOGW(TAG, "Gemini Live warm-up failed; next button press will retry");
            }
            vTaskDelete(nullptr);
        }, "gemini_warmup", 8192, this, 3, nullptr) != pdPASS) {
        SetError("Không tạo được tác vụ kết nối Gemini Live");
        return false;
    }
    ESP_LOGI(TAG, "Gemini Live selected; Vietnamese audio, direct S3 Wi-Fi connection");
    return true;
}

bool GeminiLiveProtocol::FetchEphemeralToken(std::string& token) {
    const std::string url = CONFIG_GEMINI_TOKEN_URL;
    const std::string device_token = CONFIG_GEMINI_DEVICE_TOKEN;
    if (url.empty() || device_token.empty()) {
        SetError("Chưa cấu hình dịch vụ cấp token Gemini. Xem hướng dẫn Gemini Live.");
        return false;
    }
    auto http = Board::GetInstance().GetNetwork()->CreateHttp(0);
    if (!http) {
        SetError("Không tạo được kết nối HTTPS tới dịch vụ Gemini");
        return false;
    }
    http->SetTimeout(10000);
    http->SetHeader("Content-Type", "application/json");
    http->SetHeader("Authorization", ("Bearer " + device_token).c_str());
    http->SetContent("{}");
    auto opened = http->Open("POST", url);
    if (!opened) {
        SetError("Không lấy được token Gemini", opened.error().ToString());
        http->Close();
        return false;
    }
    const auto status = http->GetStatusCode();
    const std::string body = http->ReadAll();
    http->Close();
    if (!status || *status < 200 || *status >= 300) {
        SetError("Dịch vụ Gemini từ chối cấp token", body.substr(0, 180));
        return false;
    }
    cJSON* json = cJSON_Parse(body.c_str());
    if (!json) {
        SetError("Dịch vụ Gemini trả JSON không hợp lệ");
        return false;
    }
    auto* value = cJSON_GetObjectItemCaseSensitive(json, "token");
    if (!cJSON_IsString(value)) value = cJSON_GetObjectItemCaseSensitive(json, "name");
    if (cJSON_IsString(value)) token = value->valuestring;
    cJSON_Delete(json);
    if (token.empty()) {
        SetError("Phản hồi cấp token Gemini không có token");
        return false;
    }
    return true;
}

bool GeminiLiveProtocol::OpenAudioChannel() {
    std::lock_guard<std::mutex> open_lock(open_mutex_);
    {
        std::lock_guard<std::mutex> lock(state_mutex_);
        session_id_ = "gemini-" + std::to_string(esp_timer_get_time());
    }
    {
        std::lock_guard<std::mutex> lock(audio_mutex_);
        pending_pcm_.clear();
        audio_stream_ended_ = false;
    }
    xEventGroupClearBits(events_, kSetupComplete | kSetupFailed);

    if (websocket_ && websocket_->IsConnected()) {
        if (on_audio_channel_opened_) on_audio_channel_opened_();
        return true;
    }

    std::string token;
    if (!FetchEphemeralToken(token)) return false;

    auto network = Board::GetInstance().GetNetwork();
    websocket_ = network->CreateWebSocket(1);
    if (!websocket_) {
        SetError("Không tạo được WebSocket Gemini");
        return false;
    }
    websocket_->SetReceiveBufferSize(32768);
    websocket_->SetHeader("Authorization", ("Token " + token).c_str());
    const uint32_t generation = ++generation_;
    websocket_->OnData([this, generation](const char* data, size_t size, bool binary) {
        if (generation != generation_ || binary) return;
        HandleMessage(data, size);
    });
    websocket_->OnDisconnected([this, generation]() {
        if (generation != generation_) return;
        ESP_LOGW(TAG, "Gemini Live WebSocket disconnected");
        xEventGroupSetBits(events_, kSetupFailed);
        if (on_audio_channel_closed_) on_audio_channel_closed_();
    });

    ESP_LOGI(TAG, "Connecting to Gemini Live over Wi-Fi");
    if (auto connected = websocket_->Connect(kLiveUrl); !connected) {
        SetError("Không kết nối được Gemini Live", connected.error().ToString());
        websocket_.reset();
        return false;
    }
    if (!SendSetup()) {
        SetError("Không gửi được cấu hình Gemini Live");
        CloseAudioChannel(false);
        return false;
    }
    const auto bits = xEventGroupWaitBits(events_, kSetupComplete | kSetupFailed, pdTRUE,
                                          pdFALSE, pdMS_TO_TICKS(15000));
    if (!(bits & kSetupComplete)) {
        if (!(bits & kSetupFailed)) SetError("Gemini Live không xác nhận phiên trong 15 giây");
        CloseAudioChannel(false);
        return false;
    }
    if (on_audio_channel_opened_) on_audio_channel_opened_();
    if (on_connected_) on_connected_();
    return true;
}

bool GeminiLiveProtocol::SendSetup() {
    cJSON* root = cJSON_CreateObject();
    cJSON* setup = cJSON_CreateObject();
    cJSON_AddStringToObject(setup, "model", CONFIG_GEMINI_LIVE_MODEL);
    cJSON* generation = cJSON_CreateObject();
    cJSON* modalities = cJSON_CreateArray();
    cJSON_AddItemToArray(modalities, cJSON_CreateString("AUDIO"));
    cJSON_AddItemToObject(generation, "responseModalities", modalities);
    cJSON* speech = cJSON_CreateObject();
    cJSON* voice = cJSON_CreateObject();
    cJSON* prebuilt = cJSON_CreateObject();
    cJSON_AddStringToObject(prebuilt, "voiceName", "Aoede");
    cJSON_AddItemToObject(voice, "prebuiltVoiceConfig", prebuilt);
    cJSON_AddItemToObject(speech, "voiceConfig", voice);
    cJSON_AddStringToObject(speech, "languageCode", "vi-VN");
    cJSON_AddItemToObject(generation, "speechConfig", speech);
    cJSON_AddItemToObject(setup, "generationConfig", generation);

    cJSON* instruction = cJSON_CreateObject();
    cJSON* parts = cJSON_CreateArray();
    cJSON_AddItemToArray(parts, cJSON_CreateObject());
    cJSON_AddStringToObject(cJSON_GetArrayItem(parts, 0), "text",
        "Bạn là trợ lý giọng nói tiếng Việt gắn trên xe AW-Car. Luôn trả lời ngắn gọn bằng tiếng Việt. "
        "Hiểu các cách nói tự nhiên như đi tới, chạy thẳng, tiến lên, lùi lại, quay sang trái/phải. "
        "Chỉ gọi self.car.move khi người dùng thực sự yêu cầu xe di chuyển rõ ràng; câu hỏi, phủ định, "
        "lời kể và câu mơ hồ thì không điều khiển xe. Dùng đúng hướng mà người dùng nói; không tự bịa "
        "đường đi. Mỗi lệnh di chuyển tối đa 10000 ms, mức ga mặc định 15 phần trăm. Khi người dùng yêu "
        "cầu dừng, gọi self.car.stop ngay. Không khẳng định xe đã chạy khi kết quả tool chỉ báo đã xếp hàng.");
    cJSON_AddItemToObject(instruction, "parts", parts);
    cJSON_AddItemToObject(setup, "systemInstruction", instruction);
    cJSON_AddItemToObject(setup, "inputAudioTranscription", cJSON_CreateObject());
    cJSON_AddItemToObject(setup, "outputAudioTranscription", cJSON_CreateObject());
    cJSON_AddItemToObject(setup, "tools", MakeToolDeclarations());
    cJSON_AddItemToObject(root, "setup", setup);
    char* raw = cJSON_PrintUnformatted(root);
    const bool sent = raw && SendText(raw);
    cJSON_free(raw);
    cJSON_Delete(root);
    return sent;
}

bool GeminiLiveProtocol::SendAudio(std::unique_ptr<AudioStreamPacket> packet) {
    if (!packet || packet->sample_rate != kInputRate || packet->payload.size() % 2 != 0) return false;
    std::lock_guard<std::mutex> lock(audio_mutex_);
    if (!websocket_ || !websocket_->IsConnected() || audio_stream_ended_) return false;
    const auto* samples = reinterpret_cast<const int16_t*>(packet->payload.data());
    pending_pcm_.insert(pending_pcm_.end(), samples, samples + packet->payload.size() / 2);
    while (pending_pcm_.size() >= kLiveChunkSamples) {
        const size_t bytes = kLiveChunkSamples * sizeof(int16_t);
        const std::string encoded = EncodeBase64(reinterpret_cast<const uint8_t*>(pending_pcm_.data()), bytes);
        const std::string message = "{\"realtimeInput\":{\"audio\":{\"mimeType\":\"audio/pcm;rate=16000\",\"data\":\"" + encoded + "\"}}}";
        if (!SendText(message)) return false;
        pending_pcm_.erase(pending_pcm_.begin(), pending_pcm_.begin() + kLiveChunkSamples);
    }
    return true;
}

void GeminiLiveProtocol::SendStartListening(ListeningMode) {
    {
        std::lock_guard<std::mutex> lock(audio_mutex_);
        pending_pcm_.clear();
        audio_stream_ended_ = false;
    }
    EmitJson("status", "Đang nghe... giữ nút khi nói");
}

void GeminiLiveProtocol::SendStopListening() {
    std::lock_guard<std::mutex> lock(audio_mutex_);
    if (!websocket_ || !websocket_->IsConnected() || audio_stream_ended_) return;
    if (!pending_pcm_.empty()) {
        const std::string encoded = EncodeBase64(
            reinterpret_cast<const uint8_t*>(pending_pcm_.data()), pending_pcm_.size() * sizeof(int16_t));
        const std::string message = "{\"realtimeInput\":{\"audio\":{\"mimeType\":\"audio/pcm;rate=16000\",\"data\":\"" + encoded + "\"}}}";
        if (!SendText(message)) ESP_LOGW(TAG, "Failed to flush final PCM audio chunk");
        pending_pcm_.clear();
    }
    SendText("{\"realtimeInput\":{\"audioStreamEnd\":true}}");
    audio_stream_ended_ = true;
    EmitJson("status", "Đang hiểu yêu cầu...");
}

void GeminiLiveProtocol::SendAbortSpeaking(AbortReason) {
    SendText("{\"realtimeInput\":{\"audioStreamEnd\":true}}");
}

void GeminiLiveProtocol::SendMcpMessage(const std::string&) {}

void GeminiLiveProtocol::CloseAudioChannel(bool) {
    ++generation_;
    {
        std::lock_guard<std::mutex> lock(audio_mutex_);
        pending_pcm_.clear();
        audio_stream_ended_ = true;
    }
    auto socket = std::move(websocket_);
    if (socket) {
        socket->Close();
        socket.reset();
        if (on_audio_channel_closed_) on_audio_channel_closed_();
    }
}

bool GeminiLiveProtocol::IsAudioChannelOpened() const {
    return websocket_ && websocket_->IsConnected();
}

bool GeminiLiveProtocol::SendText(const std::string& text) {
    return websocket_ && websocket_->IsConnected() && websocket_->Send(text);
}

void GeminiLiveProtocol::EmitJson(const char* type, const char* state, const char* text) {
    if (!on_incoming_json_) return;
    cJSON* root = cJSON_CreateObject();
    cJSON_AddStringToObject(root, "type", type);
    if (state) cJSON_AddStringToObject(root, "state", state);
    if (text) cJSON_AddStringToObject(root, "text", text);
    on_incoming_json_(root);
    cJSON_Delete(root);
}

void GeminiLiveProtocol::HandleMessage(const char* data, size_t size) {
    cJSON* root = cJSON_ParseWithLength(data, size);
    if (!root) {
        ESP_LOGW(TAG, "Ignoring malformed Gemini Live JSON frame");
        return;
    }
    last_incoming_time_ = std::chrono::steady_clock::now();
    if (cJSON_GetObjectItemCaseSensitive(root, "setupComplete")) {
        xEventGroupSetBits(events_, kSetupComplete);
        EmitJson("status", "Đã kết nối Gemini Live");
    }
    auto* error = cJSON_GetObjectItemCaseSensitive(root, "error");
    if (cJSON_IsObject(error)) {
        auto* message = cJSON_GetObjectItemCaseSensitive(error, "message");
        SetError("Gemini Live báo lỗi", cJSON_IsString(message) ? message->valuestring : "");
        xEventGroupSetBits(events_, kSetupFailed);
    }
    auto* tool_call = cJSON_GetObjectItemCaseSensitive(root, "toolCall");
    if (cJSON_IsObject(tool_call)) {
        HandleToolCall(cJSON_GetObjectItemCaseSensitive(tool_call, "functionCalls"));
    }

    auto* server = cJSON_GetObjectItemCaseSensitive(root, "serverContent");
    if (cJSON_IsObject(server)) {
        auto* input = cJSON_GetObjectItemCaseSensitive(server, "inputTranscription");
        auto* input_text = input ? cJSON_GetObjectItemCaseSensitive(input, "text") : nullptr;
        if (cJSON_IsString(input_text) && input_text->valuestring[0]) {
            EmitJson("stt", nullptr, input_text->valuestring);
        }
        auto* output = cJSON_GetObjectItemCaseSensitive(server, "outputTranscription");
        auto* output_text = output ? cJSON_GetObjectItemCaseSensitive(output, "text") : nullptr;
        if (cJSON_IsString(output_text) && output_text->valuestring[0]) {
            if (!speaking_turn_) {
                speaking_turn_ = true;
                EmitJson("tts", "start");
            }
            EmitJson("tts", "sentence_start", output_text->valuestring);
        }
        auto* model_turn = cJSON_GetObjectItemCaseSensitive(server, "modelTurn");
        auto* model_parts = model_turn ? cJSON_GetObjectItemCaseSensitive(model_turn, "parts") : nullptr;
        if (cJSON_IsArray(model_parts)) {
            cJSON* part = nullptr;
            cJSON_ArrayForEach(part, model_parts) {
                auto* inline_data = cJSON_GetObjectItemCaseSensitive(part, "inlineData");
                auto* audio = inline_data ? cJSON_GetObjectItemCaseSensitive(inline_data, "data") : nullptr;
                if (cJSON_IsString(audio)) {
                    std::vector<uint8_t> pcm_bytes;
                    if (DecodeBase64(audio->valuestring, std::strlen(audio->valuestring), pcm_bytes) &&
                        pcm_bytes.size() >= 2 && pcm_bytes.size() % 2 == 0) {
                        if (!speaking_turn_) {
                            speaking_turn_ = true;
                            EmitJson("tts", "start");
                        }
                        std::vector<int16_t> pcm(pcm_bytes.size() / 2);
                        std::memcpy(pcm.data(), pcm_bytes.data(), pcm_bytes.size());
                        Application::GetInstance().GetAudioService().PushPcmToPlaybackQueue(
                            std::move(pcm), 24000);
                    }
                }
            }
        }
        auto* turn_complete = cJSON_GetObjectItemCaseSensitive(server, "turnComplete");
        if (cJSON_IsTrue(turn_complete) && speaking_turn_) {
            speaking_turn_ = false;
            EmitJson("tts", "stop");
            EmitJson("status", "Sẵn sàng");
        }
    }
    cJSON_Delete(root);
}

void GeminiLiveProtocol::HandleToolCall(const cJSON* calls) {
    if (!cJSON_IsArray(calls)) return;
    cJSON* call = nullptr;
    cJSON_ArrayForEach(call, calls) {
        auto* name_json = cJSON_GetObjectItemCaseSensitive(call, "name");
        auto* id_json = cJSON_GetObjectItemCaseSensitive(call, "id");
        auto* args = cJSON_GetObjectItemCaseSensitive(call, "args");
        if (!cJSON_IsString(name_json) || !cJSON_IsString(id_json) ||
            (std::strcmp(name_json->valuestring, "self.car.move") != 0 &&
             std::strcmp(name_json->valuestring, "self.car.stop") != 0)) {
            ESP_LOGW(TAG, "Rejecting unknown Gemini function call");
            continue;
        }
        const auto name = std::string(name_json->valuestring);
        const auto function_id = std::string(id_json->valuestring);
        const uint32_t rpc_id = next_tool_id_++;
        cJSON* request = cJSON_CreateObject();
        cJSON_AddStringToObject(request, "jsonrpc", "2.0");
        cJSON_AddNumberToObject(request, "id", rpc_id);
        cJSON_AddStringToObject(request, "method", "tools/call");
        cJSON* params = cJSON_CreateObject();
        cJSON_AddStringToObject(params, "name", name.c_str());
        if (cJSON_IsObject(args)) cJSON_AddItemToObject(params, "arguments", cJSON_Duplicate(args, true));
        cJSON_AddItemToObject(request, "params", params);
        char* serialized = cJSON_PrintUnformatted(request);
        cJSON_Delete(request);
        if (!serialized) continue;
        const auto context = brain::Runtime::Get().Capture(session_id_);
        McpServer::GetInstance().ParseMessage(serialized,
            [this, function_id, name](const std::string& response) {
                SendFunctionResponse(function_id, name, response);
            }, context);
        cJSON_free(serialized);
    }
}

void GeminiLiveProtocol::SendFunctionResponse(const std::string& id, const std::string& name,
                                               const std::string& mcp_response) {
    cJSON* rpc = cJSON_Parse(mcp_response.c_str());
    cJSON* function = cJSON_CreateObject();
    cJSON_AddStringToObject(function, "id", id.c_str());
    cJSON_AddStringToObject(function, "name", name.c_str());
    cJSON* response = cJSON_CreateObject();
    auto* result = rpc ? cJSON_GetObjectItemCaseSensitive(rpc, "result") : nullptr;
    auto* error = rpc ? cJSON_GetObjectItemCaseSensitive(rpc, "error") : nullptr;
    if (result) cJSON_AddItemToObject(response, "result", cJSON_Duplicate(result, true));
    else if (error) cJSON_AddItemToObject(response, "error", cJSON_Duplicate(error, true));
    else cJSON_AddStringToObject(response, "error", "Không xử lý được lệnh xe");
    cJSON_AddItemToObject(function, "response", response);
    cJSON* responses = cJSON_CreateArray();
    cJSON_AddItemToArray(responses, function);
    cJSON* tool_response = cJSON_CreateObject();
    cJSON_AddItemToObject(tool_response, "functionResponses", responses);
    cJSON* root = cJSON_CreateObject();
    cJSON_AddItemToObject(root, "toolResponse", tool_response);
    char* serialized = cJSON_PrintUnformatted(root);
    if (serialized) SendText(serialized);
    cJSON_free(serialized);
    cJSON_Delete(root);
    cJSON_Delete(rpc);
}

std::string GeminiLiveProtocol::EncodeBase64(const uint8_t* data, size_t size) {
    std::string out(4 * ((size + 2) / 3), '\0');
    size_t written = 0;
    if (mbedtls_base64_encode(reinterpret_cast<unsigned char*>(out.data()), out.size(), &written,
                               data, size) != 0) return {};
    out.resize(written);
    return out;
}

bool GeminiLiveProtocol::DecodeBase64(const char* data, size_t size, std::vector<uint8_t>& output) {
    output.resize((size * 3) / 4 + 4);
    size_t written = 0;
    if (mbedtls_base64_decode(output.data(), output.size(), &written,
                              reinterpret_cast<const unsigned char*>(data), size) != 0) {
        output.clear();
        return false;
    }
    output.resize(written);
    return true;
}
