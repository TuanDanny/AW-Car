import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { POST } from "../api/speak.ts";

process.env.BRAIN_DEVICE_TOKEN = "tts-offline-test";
delete process.env.BRAIN_NEURAL_ORIGIN;
delete process.env.VERCEL_URL;
const phrases = JSON.parse(readFileSync(new URL("./tts-phrases.json", import.meta.url), "utf8"));
for (const text of phrases) {
  const start = performance.now();
  const response = await POST(new Request("https://local.invalid/api/speak", {
    method: "POST", body: text, headers: { authorization: "Bearer tts-offline-test" },
  }));
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("x-brain-voice"), "espeak-vi");
  const pcm = Buffer.from(await response.arrayBuffer());
  const ms = Math.round(performance.now() - start);
  let peak = 0, clipped = 0, squares = 0;
  for (let i = 0; i < pcm.length; i += 2) {
    const sample = pcm.readInt16LE(i);
    peak = Math.max(peak, Math.abs(sample));
    clipped += Number(Math.abs(sample) >= 32767);
    squares += sample * sample;
  }
  console.log(JSON.stringify({ text, ms, pcmMs: Math.round(pcm.length / 44.1),
    peak, clipped, rms: Math.round(Math.sqrt(squares / (pcm.length / 2))) }));
}
