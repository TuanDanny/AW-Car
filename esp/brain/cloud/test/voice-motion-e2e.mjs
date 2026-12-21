import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { POST } from "../api/voice-turn.ts";
import { pcmFixture } from "./wav-fixtures.mjs";

const [simulator, ...args] = process.argv.slice(2);
if (!simulator) throw new Error("Pass the path to motion_sim or wsl.exe and its arguments");

Object.assign(process.env, { BRAIN_DEVICE_TOKEN: "local-test", GROQ_API_KEY: "local-test" });
const cases = [
  ["De lại", "ai", "backward"],
  ["Dê lại", "ai", "backward"],
  ["Tiến quẹo phải", "ai", "forward_right"],
  ["Chạy thẳng ga tối đa", "ai", "forward"],
  ["Dừng lại", "manual", "stop"],
  ["Đừng quẹo phải", "ai", "none"],
  ["Không được lùi lại", "ai", "none"],
  ["Tiến hay lùi?", "ai", "none"],
  ["Hôm nay thứ mấy?", "ai", "none"],
  ["Gia Lãi", "ai", "none"],
  ["", "ai", "none"],
  ["Tiến", "manual", "none"],
  ["Tiến", "missing", "none"],
  ["Tiến", "stale", "none"],
  ["Tiến", "late", "none"],
  ["Bạn ơi cho xe tiến lên hai giây nha", "ai", "forward", 0, 2000],
  ["Giúp tui de lại với ga 30%", "ai", "backward", 30, 0],
  ["Tiến chéo phải ga 45% 500 ms", "ai", "forward_right", 45, 500],
  ["Chuẩn bị quẹo trái", "ai", "none"],
  ["Có", "ai", "none"],
  ["Không được bò tới", "ai", "none"],
  ["Tiến 4 giây", "ai", "none"],
];
let transcript = "";
globalThis.fetch = async url => {
  if (url.endsWith("/audio/transcriptions")) {
    return Response.json({ text: transcript, segments: [
      { avg_logprob: -0.2, no_speech_prob: 0.01, compression_ratio: 1 },
    ] });
  }
  assert.ok(url.endsWith("/chat/completions"));
  return Response.json({ choices: [{ message: {
    content: '{"reply":"Mình nghe rồi.","action":"forward"}',
  } }] });
};
const voice = pcmFixture("tone");
const silence = pcmFixture("silence");
const input = [];
for (const [heard, scenario, expected, throttle = 0, duration = 0] of cases) {
  transcript = heard;
  const response = await POST(new Request("https://local.invalid/api/voice-turn", {
    method: "POST",
    headers: { authorization: "Bearer local-test", "x-brain-voice-version": "2",
      "x-brain-request": "voice-" + input.length },
    body: heard ? voice : silence,
  }));
  assert.equal(response.status, 200);
  const result = await response.json();
  assert.equal(result.throttle ?? 0, throttle, heard);
  assert.equal(result.duration_ms ?? 0, duration, heard);
  input.push([result.action, result.speed_mode, scenario, expected, throttle, duration].join(" "));
}
const run = spawnSync(simulator, [...args, "--api"], { input: input.join("\n") + "\n", encoding: "utf8" });
if (run.error) throw run.error;
assert.equal(run.status, 0, run.stderr);
process.stdout.write(run.stdout);
