"""Measure the Piper PCM path with local model weights. Never uses the network."""
import argparse
import importlib.util
import json
import math
from pathlib import Path
import struct
from time import perf_counter


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, type=Path)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location(
        "neural", Path(__file__).resolve().parents[1] / "api" / "neural.py"
    )
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    load_start = perf_counter()
    api.voice = api.PiperVoice.load(str(args.model.resolve()))
    print(json.dumps({"loadMs": round((perf_counter() - load_start) * 1000)}), flush=True)
    phrases = json.loads(Path(__file__).with_name("tts-phrases.json").read_text(encoding="utf-8"))
    for phrase in phrases:
        start = perf_counter()
        pcm = api.synthesize(phrase)
        ms = round((perf_counter() - start) * 1000)
        assert pcm and len(pcm) % 2 == 0
        samples = tuple(sample for (sample,) in struct.iter_unpack("<h", pcm))
        print(json.dumps({"text": phrase, "ms": ms, "pcmMs": round(len(samples) / 22.05),
                          "peak": max(map(abs, samples)),
                          "clipped": sum(abs(n) >= 32767 for n in samples),
                          "rms": round(math.sqrt(sum(n*n for n in samples) / len(samples)))},
                         ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
