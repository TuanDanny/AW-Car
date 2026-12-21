import assert from "node:assert/strict";
import { POST } from "../api/voice-turn.ts";
import { pcmFixture } from "./wav-fixtures.mjs";

const corpus = [
  ["De lại", "backward", "backward"], ["Tiến quẹo phải", "forward_right", "forward_right"],
  ["Đừng quẹo phải", "none", "none"], ["Hôm nay thứ mấy?", "none", "none"],
  ["Xin chào", "none", "none"], ["Nó có tác dụng gì?", "none", "none"],
  ["Bạn ơi cho xe tiến lên hai giây nha", "none", "forward"],
  ["Giúp tui de lại với ga 30%", "none", "backward"],
  ["Chuẩn bị quẹo trái", "none", "none"], ["Có", "none", "none"],
  ["Đừng bò tới", "none", "none"], [null, "none", "none"],
];
Object.assign(process.env, { BRAIN_DEVICE_TOKEN: "mock", GROQ_API_KEY: "mock" });
let current, asr, gpt;
globalThis.fetch = async url => {
  if (url.endsWith("/audio/transcriptions")) {
    asr++;
    return Response.json({ text: current, segments: [{ avg_logprob: -.1, no_speech_prob: .01, compression_ratio: 1 }] });
  }
  assert.ok(url.endsWith("/chat/completions"));
  gpt++;
  return Response.json({ choices: [{ message: { content: '{"reply":"Mình nghe rồi.","action":"forward"}' } }] });
};
const tone = pcmFixture("tone", 16000, 48000);
const silence = pcmFixture("silence", 16000, 48000);
const history = Buffer.from(JSON.stringify([["ESP32 là gì?", "Một vi điều khiển."]])).toString("base64");
for (const version of ["legacy", "v2"]) {
  const times = [];
  asr = 0;
  gpt = 0;
  global.gc?.();
  const before = process.memoryUsage().heapUsed;
  let peak = before;
  for (let i = 0; i < 1000; i++) {
    const [text, legacyAction, v2Action] = corpus[i % corpus.length];
    current = text;
    const headers = { authorization: "Bearer mock" };
    if (version === "v2") Object.assign(headers, { "x-brain-voice-version": "2",
      "x-brain-request": "voice-" + i, "x-brain-context": history });
    const response = await POST(new Request("https://local.invalid/api/voice-turn", {
      method: "POST", headers, body: text ? tone : silence,
    }));
    assert.equal(response.status, 200);
    const data = await response.json();
    assert.equal(data.action, version === "legacy" ? legacyAction : v2Action, text);
    times.push(Number(/total;dur=([\d.]+)/.exec(response.headers.get("server-timing"))[1]));
    peak = Math.max(peak, process.memoryUsage().heapUsed);
  }
  times.sort((a, b) => a - b);
  global.gc?.();
  console.log(JSON.stringify({ version, passed: times.length, asr, gpt,
    p50Ms: times[499], p95Ms: times[949], maxMs: times.at(-1),
    heapBefore: before, heapPeak: peak, heapAfter: process.memoryUsage().heapUsed }));
}
