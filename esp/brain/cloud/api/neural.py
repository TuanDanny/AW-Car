import hmac
import logging
import os
import shutil
import threading
import unicodedata
from pathlib import Path
from urllib.request import urlopen

from fastapi import FastAPI, Request, Response
from piper import PiperVoice, SynthesisConfig
from starlette.concurrency import run_in_threadpool

app = FastAPI()
MODEL_NAME = "vi_VN-vais1000-medium.onnx"
MODEL_ROOT = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/vi/vi_VN/vais1000/medium/"
MAX_PCM_BYTES = 22050 * 5 * 2
LOCK = threading.Lock()
voice = None


def load_voice():
    global voice
    if voice is None:
        folder = Path("/tmp/brain-piper-v1")
        folder.mkdir(exist_ok=True)
        for filename in (MODEL_NAME, MODEL_NAME + ".json"):
            path = folder / filename
            if not path.exists():
                temporary = path.with_suffix(path.suffix + ".part")
                with urlopen(MODEL_ROOT + filename, timeout=15) as source, temporary.open("wb") as target:
                    shutil.copyfileobj(source, target)
                temporary.replace(path)
        voice = PiperVoice.load(folder / MODEL_NAME)
    return voice


def synthesize(text):
    with LOCK:
        output = bytearray()
        model = load_voice()
        for chunk in model.synthesize(text, syn_config=SynthesisConfig(volume=0.65)):
            if chunk.sample_rate != 22050 or chunk.sample_width != 2 or chunk.sample_channels != 1:
                raise ValueError("Unexpected Piper audio format")
            remaining = MAX_PCM_BYTES - len(output)
            output.extend(chunk.audio_int16_bytes[:remaining])
            if len(output) >= MAX_PCM_BYTES:
                break
    for i in range(min(220, len(output) // 2)):
        offset = len(output) - 2 * (i + 1)
        value = int.from_bytes(output[offset:offset + 2], "little", signed=True)
        output[offset:offset + 2] = int(value * i / 220).to_bytes(2, "little", signed=True)
    return bytes(output)


@app.post("/api/neural")
async def neural(request: Request):
    token = os.environ.get("BRAIN_DEVICE_TOKEN")
    auth = request.headers.get("authorization", "")
    if not token or not hmac.compare_digest(auth.encode(), ("Bearer " + token).encode()):
        return Response(status_code=401)
    try:
        raw = bytearray()
        async for chunk in request.stream():
            if len(raw) + len(chunk) > 1024:
                return Response(status_code=400)
            raw.extend(chunk)
        if not raw:
            return Response(status_code=400)
        text = unicodedata.normalize("NFC", raw.decode("utf-8")).strip()
        if not text or len(text) > 160:
            return Response(status_code=400)
        pcm = await run_in_threadpool(synthesize, text)
        if not pcm:
            return Response(status_code=502)
        return Response(pcm, media_type="application/octet-stream", headers={
            "Cache-Control": "no-store",
            "X-Brain-Voice": "piper-vi",
        })
    except UnicodeDecodeError:
        return Response(status_code=400)
    except Exception:
        logging.exception("Vietnamese Piper synthesis failed")
        return Response(status_code=502)
