import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { POST } from "../api/voice-turn.ts";
import { pcmFixture } from "./wav-fixtures.mjs";
import { parsePcmWav } from "../lib/wav-input.js";

function percentile(values, p) {
  const sorted = [...values].sort((a, b) => a - b);
  return Number(sorted[Math.max(0, Math.ceil(p * sorted.length) - 1)].toFixed(3));
}

function levels(wav) {
  const { data, frames, sampleRate, channels } = parsePcmWav(wav);
  const samples = data.length / 2;
  let sum = 0, squares = 0, peak = 0, clipped = 0;
  for (let i = 0; i < data.length; i += 2) {
    const value = data.readInt16LE(i);
    sum += value;
    squares += value * value;
    peak = Math.max(peak, Math.abs(value));
    if (value <= -32768 || value >= 32767) clipped++;
  }
  return { frames, sampleRate, channels, ms: Math.round(1000 * frames / sampleRate),
    dc: Math.round(sum / samples), rms: Math.round(Math.sqrt(squares / samples)), peak, clipped };
}

const recordings = process.argv.slice(2);
for (const path of recordings) console.log(JSON.stringify({ path, ...levels(readFileSync(path)) }));

Object.assign(process.env, {
  BRAIN_DEVICE_TOKEN: "local-mock", GROQ_API_KEY: "local-mock",
  OPENROUTER_API_KEY: "", GEMINI_API_KEY: "",
});
const cases = [
  { heard: "De lại", action: "backward" },
  { heard: "Tiến quẹo phải", action: "forward_right" },
  { heard: "Đừng quẹo phải", action: "none" },
  { heard: "Hôm nay thứ mấy?", action: "none" },
  { heard: "Cho mình hỏi bạn khỏe không?", action: "none", chat: true },
  { heard: "Đăng ký kênh YouTube", action: "none", lowConfidence: true, noise: true },
  { heard: "", action: "none", silence: true },
];
const bodies = { tone: pcmFixture("tone"), noise: pcmFixture("noise"), silence: pcmFixture("silence") };
const recorded = recordings.map(path => readFileSync(path));
let current;
let asr = 0, chat = 0;
globalThis.fetch = async url => {
  if (url.endsWith("/audio/transcriptions")) {
    asr++;
    return Response.json({
      text: current.heard,
      segments: [{ avg_logprob: current.lowConfidence ? -1.3 : -0.2,
        no_speech_prob: current.lowConfidence ? 0.7 : 0.01, compression_ratio: 1 }],
    });
  }
  if (url.endsWith("/chat/completions")) {
    chat++;
    return Response.json({ choices: [{ message: { content: '{"reply":"Mình nghe rồi.","action":"forward"}' } }] });
  }
  throw new Error("Unexpected mock URL");
};

for (const count of [20, 50, 100]) {
  const latencies = {};
  asr = 0;
  chat = 0;
  let expectedAsr = 0, expectedChat = 0;
  global.gc?.();
  const before = process.memoryUsage();
  let peakHeap = before.heapUsed;
  for (let i = 0; i < count; i++) {
    current = cases[i % cases.length];
    const body = current.silence ? bodies.silence : current.noise ? bodies.noise
      : recorded.length ? recorded[i % recorded.length] : bodies.tone;
    const response = await POST(new Request("https://local.invalid/api/voice-turn", {
      method: "POST", headers: { authorization: "Bearer local-mock" }, body,
    }));
    assert.equal(response.status, 200);
    assert.equal((await response.json()).action, current.action);
    expectedAsr += Number(!current.silence);
    expectedChat += Number(Boolean(current.chat));
    for (const entry of response.headers.get("Server-Timing").split(", ")) {
      const [name, duration] = entry.split(";dur=");
      (latencies[name] ??= []).push(Number(duration));
    }
    peakHeap = Math.max(peakHeap, process.memoryUsage().heapUsed);
  }
  assert.equal(asr, expectedAsr);
  assert.equal(chat, expectedChat);
  global.gc?.();
  const after = process.memoryUsage();
  console.log(JSON.stringify({
    turns: count, passed: count, asr, chat,
    timingMs: Object.fromEntries(Object.entries(latencies).map(([name, samples]) =>
      [name, { n: samples.length, median: percentile(samples, 0.5), p95: percentile(samples, 0.95) }])),
    heapBytes: { before: before.heapUsed, peak: peakHeap, after: after.heapUsed },
    rssBytes: { before: before.rss, after: after.rss },
  }));
}
