#pragma once

#include <cstdint>
#include <deque>
#include <string>
#include <utility>

namespace voice {
class ConversationMemory {
public:
    static constexpr size_t kMaxPairs = 5;
    static constexpr size_t kMaxTextBytes = 200;
    static constexpr uint64_t kTtlMs = 300000;
    using Pair = std::pair<std::string, std::string>;

    void Add(const std::string& heard, const std::string& reply, uint64_t now) {
        Expire(now);
        if (heard.empty() || reply.empty()) return;
        if (pairs_.size() == kMaxPairs) pairs_.pop_front();
        pairs_.emplace_back(Truncate(heard), Truncate(reply));
        last_ = now;
    }
    const std::deque<Pair>& Read(uint64_t now) {
        Expire(now);
        return pairs_;
    }
    void Clear() { pairs_.clear(); last_ = 0; }

private:
    static std::string Truncate(const std::string& text) {
        if (text.size() <= kMaxTextBytes) return text;
        auto end = kMaxTextBytes;
        while (end && (static_cast<unsigned char>(text[end]) & 0xC0) == 0x80) --end;
        return text.substr(0, end);
    }
    void Expire(uint64_t now) {
        if (now < last_ || now - last_ >= kTtlMs) Clear();
    }
    std::deque<Pair> pairs_;
    uint64_t last_{};
};
}
