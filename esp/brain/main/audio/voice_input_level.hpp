#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>

namespace voice {

struct InputLevel {
    uint32_t peak = 0;
    uint64_t square_sum = 0;
    uint32_t clipped = 0;
    uint32_t gain_q8 = 256;
};

inline InputLevel LevelWavPcm(char* pcm, size_t sample_count) {
    constexpr uint32_t kUnityGain = 256;
    constexpr uint32_t kMaxGain = 16 * kUnityGain;
    constexpr uint32_t kMinimumPeak = 64;
    constexpr uint32_t kTargetPeak = 16000;
    auto* bytes = reinterpret_cast<uint8_t*>(pcm);
    auto read = [bytes](size_t offset) -> int32_t {
        return static_cast<int16_t>(bytes[offset] | (uint16_t(bytes[offset + 1]) << 8));
    };

    InputLevel level;
    for (size_t i = 0; i < sample_count * 2; i += 2) {
        const int32_t sample = read(i);
        const uint32_t magnitude = sample < 0 ? -sample : sample;
        level.peak = std::max(level.peak, magnitude);
        level.square_sum += sample * sample;
        level.clipped += magnitude >= 32767;
    }

    if (level.peak < kMinimumPeak || level.peak >= kTargetPeak) return level;
    level.gain_q8 = std::min(kMaxGain, kTargetPeak * kUnityGain / level.peak);
    for (size_t i = 0; i < sample_count * 2; i += 2) {
        const auto scaled = static_cast<uint16_t>(read(i) * int32_t(level.gain_q8) / int32_t(kUnityGain));
        bytes[i] = static_cast<uint8_t>(scaled);
        bytes[i + 1] = static_cast<uint8_t>(scaled >> 8);
    }
    return level;
}

}  // namespace voice
