#include <cassert>
#include <chrono>
#include <cstdint>
#include <iostream>
#include <vector>

#include "audio/speech_resampler.hpp"
#include "audio/voice_input_level.hpp"

int main() {
    using namespace std::chrono;
    constexpr int sourceRate = 22050, outputRate = 48000;
    for (const int turns : {20, 50, 100}) {
        const auto start = steady_clock::now();
        for (int turn = 0; turn < turns; ++turn) {
            const int samples = 1600 + (128000 - 1600) * (turn % 5) / 4;
            std::vector<char> input(samples * sizeof(int16_t), 0);
            for (int i = 0; i < samples; ++i) {
                const auto sample = static_cast<uint16_t>((i % 61 - 30) * 15);
                input[2 * i] = static_cast<char>(sample);
                input[2 * i + 1] = static_cast<char>(sample >> 8);
            }
            const auto level = voice::LevelWavPcm(input.data(), samples);
            assert(level.peak == 450 && level.clipped == 0 && level.gain_q8 > 256);

            std::vector<int16_t> source(sourceRate * (1 + turn % 5));
            for (size_t i = 0; i < source.size(); ++i)
                source[i] = static_cast<int16_t>((i % 127) * 511 - 32768);
            auto reply = source;
            assert(voice::UpsampleSpeech(reply, sourceRate, outputRate));
            assert(reply.size() == static_cast<size_t>(outputRate * (1 + turn % 5)));
            for (size_t i = 0; i < reply.size(); ++i) {
                const auto scaled = uint64_t(i) * sourceRate;
                const auto index = scaled / outputRate;
                const auto next = index + 1 < source.size() ? index + 1 : index;
                const auto offset = static_cast<int32_t>(scaled % outputRate);
                assert(reply[i] == (source[index] * (outputRate - offset) +
                                    source[next] * offset) / outputRate);
            }
        }
        std::cout << "PASS " << turns << " audio turns in "
                  << duration_cast<milliseconds>(steady_clock::now() - start).count() << " ms\n";
    }
    std::vector<int16_t> tooLong(sourceRate * 5 + 1);
    assert(!voice::UpsampleSpeech(tooLong, sourceRate, outputRate));
}
