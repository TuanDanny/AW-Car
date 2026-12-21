#pragma once

#include <cstddef>
#include <cstdint>
#include <vector>

namespace voice {

// A complete mono reply has no state to carry between utterances.
inline bool UpsampleSpeech(std::vector<int16_t>& pcm, int input_rate, int output_rate) {
    if (pcm.empty() || input_rate <= 0 || output_rate < input_rate || output_rate > 65535 ||
        pcm.size() > static_cast<size_t>(input_rate) * 5) {
        return false;
    }
    if (input_rate == output_rate) return true;

    const size_t last_source = pcm.size() - 1;
    const size_t output_samples = (uint64_t(pcm.size()) * output_rate + input_rate - 1) / input_rate;
    pcm.resize(output_samples);

    // Work backward so each output sample is written after its inputs are read.
    const uint64_t last_phase = uint64_t(output_samples - 1) * input_rate;
    size_t source = last_phase / output_rate;
    int fraction = last_phase % output_rate;
    for (size_t dst = output_samples; dst > 0;) {
        --dst;
        const int32_t first = pcm[source];
        const int32_t next = source < last_source ? pcm[source + 1] : first;
        pcm[dst] = (first * (output_rate - fraction) + next * fraction) / output_rate;
        if (dst == 0) break;
        if (fraction < input_rate) {
            --source;
            fraction += output_rate;
        }
        fraction -= input_rate;
    }
    return true;
}

}  // namespace voice
