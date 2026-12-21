import { timingSafeEqual } from "node:crypto";
import { speakerCheckPcm } from "../lib/speaker-check.js";
import { readBoundedBody } from "../lib/wav-input.js";

const sampleRateHz = 22050;
const maxSamples = sampleRateHz * 5;
const cutoffHz = 3600;
type CreateEspeak = typeof import("@spelling-creator/spellophone").createEspeak;
let engine: ReturnType<CreateEspeak> | undefined;

const stock = new Set([
  "Đã nghe lệnh.", "Mình chưa nghe rõ. Bạn nói lại nhé.", "Mình đã hủy yêu cầu.",
  "Chưa có phản hồi từ Motion, Brain chưa gửi lệnh chạy.",
  "Mình sẽ không gửi lệnh điều khiển.",
  "Bạn có muốn xác nhận lệnh vừa nói không?",
]);
const piperCache = new Map<string, Buffer>();
const cacheLimit = 384 * 1024;
let cachedBytes = 0;

function piperResponse(pcm: Buffer, hit: boolean) {
  return new Response(Uint8Array.from(pcm), { headers: {
    "content-type": "application/octet-stream", "cache-control": "no-store",
    "x-brain-voice": "piper-vi", "x-brain-tts-cache": hit ? "hit" : "miss",
  } });
}

function neuralEndpoint() {
  const allowed = process.env.BRAIN_NEURAL_ORIGIN;
  const deployment = process.env.VERCEL_URL;
  const origin = allowed ?? (deployment && /^[a-z0-9-]+\.vercel\.app$/i.test(deployment) ? "https://" + deployment : "");
  if (!origin) return;
  const url = new URL(origin);
  if (url.protocol === "https:" && !url.username && !url.password) {
    return new URL("/api/neural", url.origin);
  }
}

export async function POST(request: Request): Promise<Response> {
  const secret = process.env.BRAIN_DEVICE_TOKEN;
  if (!secret) return new Response(null, { status: 503 });
  const actual = Buffer.from(request.headers.get("authorization") ?? "");
  const expected = Buffer.from(`Bearer ${secret}`);
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) {
    return new Response(null, { status: 401 });
  }
  const length = Number(request.headers.get("content-length"));
  if (!request.body || length > 2048) {
    return new Response(null, { status: 400 });
  }
  const raw = await readBoundedBody(request.body, 2048, request.signal).catch(() => null);
  if (!raw) return new Response(null, { status: 400 });
  const text = raw.toString("utf8").trim().normalize("NFC");
  if (!text) return new Response(null, { status: 400 });
  if (text === "Mẫu kiểm tra loa. Bạn sẽ nghe đếm một, hai, ba bằng tiếng Anh.") {
    return new Response(Uint8Array.from(speakerCheckPcm()), {
      headers: { "content-type": "application/octet-stream", "cache-control": "no-store" },
    });
  }
  const words = text.slice(0, 160);
  const short = words.length < text.length ? words.slice(0, Math.max(words.lastIndexOf(" "), 1)) : words;
  const cached = piperCache.get(short);
  if (cached) return piperResponse(cached, true);
  try {
    const endpoint = neuralEndpoint();
    if (endpoint) {
      const signal = AbortSignal.any([request.signal, AbortSignal.timeout(3700)]);
      const headers = { authorization: `Bearer ${secret}`, "content-type": "text/plain; charset=utf-8" };
      const protection = process.env.VERCEL_AUTOMATION_BYPASS_SECRET;
      if (protection && endpoint.hostname === process.env.VERCEL_URL) {
        headers["x-vercel-protection-bypass"] = protection;
      }
      const neural = await fetch(endpoint, {
        method: "POST",
        headers,
        body: short,
        signal,
        redirect: "error",
      });
      if (neural.ok && neural.headers.get("x-brain-voice") === "piper-vi") {
        const pcm = neural.body && await readBoundedBody(neural.body, maxSamples * 2, signal);
        if (pcm?.byteLength && pcm.byteLength % 2 === 0) {
          if (stock.has(short) && !piperCache.has(short) && cachedBytes + pcm.length <= cacheLimit) {
            piperCache.set(short, pcm);
            cachedBytes += pcm.length;
          }
          return piperResponse(pcm, false);
        }
      }
      console.warn("Neural voice unavailable", neural.status);
    }
  } catch (error) {
    console.warn("Neural voice unavailable", error instanceof Error ? error.name : "unknown error");
  }

  if (request.signal.aborted) return new Response(null, { status: 499 });
  try {
    const synth = await (engine ??= import("@spelling-creator/spellophone").then(({ createEspeak }) => createEspeak()).catch(error => {
      engine = undefined;
      throw error;
    }));
    synth.setVoice("vi");
    const { samples, sampleRate } = synth.synthesize(short);
    if (sampleRate !== sampleRateHz || !samples.length) return new Response(null, { status: 502 });

    const count = Math.min(samples.length, maxSamples);
    const pcm = new Uint8Array(count * 2);
    const view = new DataView(pcm.buffer);
    // Butterworth low pass: soften sharp synthetic harmonics without changing
    // the nominal volume or the PCM format expected by the S3.
    const angle = 2 * Math.PI * cutoffHz / sampleRateHz;
    const cosine = Math.cos(angle);
    const a0 = 1 + Math.sin(angle) / Math.SQRT2;
    const b0 = (1 - cosine) / (2 * a0);
    const b1 = 2 * b0;
    const a1 = -2 * cosine / a0;
    const a2 = 2 / a0 - 1;
    let delay1 = 0;
    let delay2 = 0;
    const fadeSamples = Math.round(sampleRateHz * 0.01);
    for (let i = 0; i < count; i++) {
      const sample = samples[i];
      const filtered = b0 * sample + delay1;
      delay1 = b1 * sample - a1 * filtered + delay2;
      delay2 = b0 * sample - a2 * filtered;
      const fade = Math.min(1, i / fadeSamples, (count - 1 - i) / fadeSamples);
      const scaled = Math.round(filtered * fade);
      view.setInt16(i * 2, Math.max(-32768, Math.min(32767, scaled)), true);
    }
    return new Response(pcm, {
      headers: {
        "content-type": "application/octet-stream", "cache-control": "no-store",
        "x-brain-voice": "espeak-vi",
      },
    });
  } catch (error) {
    console.error("Vietnamese synthesis failed", error instanceof Error ? error.name : "unknown error");
    return new Response(null, { status: 502 });
  }
}
