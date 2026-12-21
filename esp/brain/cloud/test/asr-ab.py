"""Compare fixed PCM variants on local Vietnamese Whisper. Never uploads WAVs."""
import argparse
import csv
import json
from pathlib import Path
import re
from time import perf_counter
import unicodedata
import wave

import numpy as np
from faster_whisper import WhisperModel


def words(text):
    return re.findall(r"\w+", unicodedata.normalize("NFC", text).casefold())


def edit_distance(reference, hypothesis):
    previous = list(range(len(hypothesis) + 1))
    for i, word in enumerate(reference, start=1):
        row = [i]
        for j, candidate in enumerate(hypothesis, start=1):
            row.append(min(previous[j] + 1, row[j - 1] + 1, previous[j - 1] + (word != candidate)))
        previous = row
    return previous[-1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", required=True, help="Local faster-whisper model directory")
    parser.add_argument("--manifest", type=Path, help="TSV with file, spoken and expected_action columns")
    parser.add_argument("wav", nargs="+", type=Path)
    args = parser.parse_args()
    labels = {}
    if args.manifest:
        with args.manifest.open(encoding="utf-8-sig", newline="") as manifest:
            labels = {row["file"]: row for row in csv.DictReader(manifest, delimiter="\t")}

    model = WhisperModel(args.model, device="cpu", compute_type="int8", cpu_threads=4,
                         local_files_only=True)
    for path in args.wav:
        with wave.open(str(path), "rb") as recording:
            if (recording.getframerate(), recording.getsampwidth(), recording.getnchannels()) != (16000, 2, 1):
                parser.error(f"Expected 16 kHz mono PCM16 in {path}")
            source = np.frombuffer(recording.readframes(recording.getnframes()), dtype="<i2")
        audio = source.astype(np.float32) / 32768
        centered = audio - audio.mean()
        scale = min(2.0, 0.70 / max(1e-6, float(np.max(np.abs(centered)))))
        for name, samples, vad in [
            ("raw", audio, False),
            ("dc_removed", centered, False),
            ("peak", centered * scale, False),
            ("vad", audio, True),
        ]:
            start = perf_counter()
            segments, _ = model.transcribe(samples, language="vi", beam_size=3,
                                           vad_filter=vad, condition_on_previous_text=False)
            segments = list(segments)
            inference_ms = round(1000 * (perf_counter() - start))
            transcript = " ".join(s.text.strip() for s in segments)
            result = {"file": path.name, "variant": name, "transcript": transcript,
                      "rmsDbfs": round(20 * np.log10(max(1e-9, float(np.sqrt(np.mean(samples ** 2))))), 2),
                      "inferenceMs": inference_ms}
            if path.name in labels:
                label = labels[path.name]
                expected = words(label["spoken"])
                observed = words(transcript)
                expected_chars = "".join(expected)
                observed_chars = "".join(observed)
                result.update(referenceWords=len(expected),
                              wordErrors=edit_distance(expected, observed),
                              referenceChars=len(expected_chars),
                              charErrors=edit_distance(expected_chars, observed_chars),
                              expectedAction=label["expected_action"])
            print(json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()
