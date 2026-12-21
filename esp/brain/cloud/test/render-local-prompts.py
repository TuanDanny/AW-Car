"""Render the fixed Brain prompts as 16 kHz PCM16 using the pinned local Piper model."""
import argparse
import audioop
import importlib.util
from pathlib import Path

PROMPTS = {
    "repeat": "Mình chưa nghe rõ. Bạn nói lại nhé.",
    "motion": "Chưa có phản hồi từ Motion, Brain chưa gửi lệnh chạy.",
    "cancel": "Mình đã hủy yêu cầu.",
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    spec = importlib.util.spec_from_file_location(
        "neural", Path(__file__).resolve().parents[1] / "api" / "neural.py"
    )
    api = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(api)
    api.voice = api.PiperVoice.load(str(args.model.resolve()))
    args.output.mkdir(parents=True, exist_ok=True)
    for key, phrase in PROMPTS.items():
        source = api.synthesize(phrase)
        pcm, _ = audioop.ratecv(source, 2, 1, 22050, 16000, None)
        if not pcm or len(pcm) > 96000 or audioop.max(pcm, 2) >= 32767:
            raise ValueError(f"Unexpected PCM for {key}")
        path = args.output / f"{key}.pcm"
        path.write_bytes(pcm)
        print(f"{path.name}: {len(pcm)} bytes")


if __name__ == "__main__":
    main()
