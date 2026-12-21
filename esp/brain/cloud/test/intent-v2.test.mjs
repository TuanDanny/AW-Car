import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { parseVoiceIntent } from "../lib/voice-intents.js";
import { POST } from "../api/voice-turn.ts";
import { pcmFixture } from "./wav-fixtures.mjs";

const directions = [
  ["tiến thẳng", "forward"], ["bò tới", "forward"], ["de lại", "backward"],
  ["thụt lại", "backward"], ["rẽ trái", "left"], ["cua trái", "left"],
  ["quẹo phải", "right"], ["ngoặt phải", "right"], ["tiến quẹo trái", "forward_left"],
  ["tiến chéo trái", "forward_left"], ["tiến quẹo phải", "forward_right"],
  ["tiến chéo phải", "forward_right"], ["lùi cho đầu xe xoay trái", "backward_left"],
  ["lùi và cho đầu xe sang trái", "backward_left"], ["de quẹo phải", "backward_right"],
  ["lùi và cho đầu xe sang phải", "backward_right"], ["quay quanh bánh trái", "pivot_left"],
  ["giữ bánh trái và quay", "pivot_left"], ["quay quanh bánh phải", "pivot_right"],
  ["xoay quanh bên phải", "pivot_right"],
];

test("handwritten holdout and systematic grammar checks", () => {
  const rows = readFileSync(new URL("./intent-evaluation.tsv", import.meta.url), "utf8").trimEnd().split(/\r?\n/u);
  const matrix = {};
  let marked = 0, truePositive = 0, falsePositive = 0, falseNegative = 0;
  for (const row of rows.slice(1)) {
    const [phrase, kind, action, throttle, duration, delta] = row.split("\t");
    const found = parseVoiceIntent(phrase);
    const label = action && kind === "drive" ? action : "none";
    const predicted = found?.kind === "drive" ? found.action : "none";
    (matrix[label] ??= {})[predicted] = (matrix[label][predicted] ?? 0) + 1;
    if (label !== "none") {
      truePositive += Number(predicted === label);
      falseNegative += Number(predicted !== label);
    } else falsePositive += Number(predicted !== "none");
    assert.equal(found?.kind ?? "", kind ?? "", phrase);
    assert.equal(found?.action ?? "", action ?? "", phrase);
    assert.equal(found?.throttle, throttle ? Number(throttle) : undefined, phrase);
    assert.equal(found?.durationMs, duration ? Number(duration) : undefined, phrase);
    assert.equal(found?.delta, delta ? Number(delta) : undefined, phrase);
    marked++;
  }
  const positives = new Set(), negatives = new Set();
  const start = performance.now();
  for (const [text, action] of directions) for (const pre of ["", "Bạn ơi, ", "Giúp tui ", "Cho xe ", "Làm ơn "])
    for (const post of ["", " nha", " đi", " nhé"])
      for (const time of ["", " 500 ms", " một giây", " trong vòng hai giây"])
        for (const gas of ["", " ga 25%", " với ga 30%"]) {
          const phrase = pre + text + time + gas + post;
          assert.equal(parseVoiceIntent(phrase)?.action, action, phrase);
          positives.add(phrase);
          for (const negative of ["Đừng " + phrase, "Hôm qua " + phrase, "Nếu " + phrase + " thì sao?",
            phrase + " được không?", "Tại sao không " + phrase + "?", "Bạn vừa nói “" + phrase + "” à? ",
            phrase + " rồi lùi lại"]) {
            assert.notEqual(parseVoiceIntent(negative)?.kind, "drive", negative);
            negatives.add(negative);
          }
        }
  console.log(JSON.stringify({ handwritten: marked, matrix, truePositive, falsePositive, falseNegative,
    generatedPositive: positives.size, generatedNegative: negatives.size,
    generatedMs: Math.round(performance.now() - start) }));
});

test("Groq multi-turn contract and legacy compatibility", async t => {
  Object.assign(process.env, { BRAIN_DEVICE_TOKEN: "v2-test", GROQ_API_KEY: "v2-test" });
  let heard, lowConfidence, upstreamCalls = 0, gptCalls = 0, gptHistory;
  t.mock.method(globalThis, "fetch", async (url, options) => {
    upstreamCalls++;
    if (url.endsWith("/audio/transcriptions")) return Response.json({
      text: heard, segments: [{ avg_logprob: lowConfidence ? -1.5 : -0.1, no_speech_prob: 0.02, compression_ratio: 1 }],
    });
    assert.ok(url.endsWith("/chat/completions"));
    gptCalls++;
    gptHistory = JSON.parse(JSON.parse(options.body).messages.at(-1).content).history;
    return Response.json({ choices: [{ message: { content:
      '{"reply":"Dựa vào câu trước để giải thích.","action":"forward","intent":"confirm","pending_action":"right"}' } }] });
  });
  let serial = 0;
  async function turn(phrase, { history, legacy = false, badAuth = false, uncertain = false } = {}) {
    heard = phrase;
    lowConfidence = uncertain;
    const headers = { authorization: "Bearer " + (badAuth ? "wrong" : "v2-test") };
    if (!legacy) Object.assign(headers, { "x-brain-voice-version": "2", "x-brain-request": "voice-" + ++serial });
    if (history !== undefined) headers["x-brain-context"] = Buffer.from(JSON.stringify(history)).toString("base64");
    const response = await POST(new Request("https://test.invalid/api/voice-turn", {
      method: "POST", headers, body: pcmFixture("tone"),
    }));
    assert.equal(response.status, badAuth ? 401 : 200);
    if (!legacy) assert.equal(response.headers.get("x-brain-request"), headers["x-brain-request"]);
    return response.json();
  }
  const first = await turn("De lại");
  assert.equal(first.action, "backward");
  assert.equal(first.intent, undefined);
  const wanting = await turn("Muốn");
  assert.equal(wanting.action, "none");
  assert.equal(wanting.intent, "confirm");
  assert.match(wanting.reply, /chưa có lệnh chờ/);
  const prepared = await turn("Chuẩn bị quẹo trái trong một giây");
  assert.equal(prepared.action, "none");
  assert.equal(prepared.intent, "defer");
  assert.equal(prepared.pending_action, "left");
  assert.equal(prepared.duration_ms, 1000);
  assert.equal((await turn("Có", { uncertain: true })).intent, undefined);
  assert.equal((await turn("Đừng chạy về trước")).action, "none");
  assert.equal((await turn("Đổi chủ đề")).intent, "reset_dialogue");
  assert.equal((await turn("Nói nhỏ lại")).intent, "volume_down");
  assert.equal(gptCalls, 0);

  const pair = [["ESP32-S3 là gì?", "Đó là vi điều khiển có Wi-Fi."]];
  const follow = await turn("Nó có tác dụng gì?", { history: pair });
  assert.deepEqual(gptHistory, pair);
  assert.equal(follow.action, "none");
  assert.equal(follow.intent, undefined);
  assert.equal(follow.remember, true);
  await turn("Giải thích thêm", { history: [["x".repeat(201), "Y"]] });
  assert.deepEqual(gptHistory, []);
  await turn("Giải thích thêm");
  assert.deepEqual(gptHistory, []);
  await turn("Giải thích thêm", { legacy: true, history: pair });
  assert.deepEqual(gptHistory, []);
  const old = await turn("De lại", { legacy: true });
  assert.deepEqual(Object.keys(old).sort(), ["action", "heard", "reply", "speed_mode"]);
  const before = upstreamCalls;
  await turn("Lùi", { badAuth: true });
  assert.equal(upstreamCalls, before);
});

test("overlapping clients keep separate history and abort stays local to one turn", async t => {
  Object.assign(process.env, { BRAIN_DEVICE_TOKEN: "overlap", GROQ_API_KEY: "mock" });
  const sizes = [12000, 13000, 14000].map(frames => pcmFixture("tone", 16000, frames));
  let waiting;
  const asrStarted = new Promise(resolve => { waiting = resolve; });
  const replies = [];
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url.endsWith("/audio/transcriptions")) {
      const size = options.body.get("file").size;
      if (size === sizes[2].length) {
        waiting();
        await new Promise((resolve, reject) => {
          if (options.signal.aborted) reject(options.signal.reason);
          else options.signal.addEventListener("abort", () => reject(options.signal.reason), { once: true });
        });
      }
      return Response.json({ text: size === sizes[0].length ? "Nó dùng làm gì?" : "Cái đó ra sao?",
        segments: [{ avg_logprob: -0.1, no_speech_prob: 0.01, compression_ratio: 1 }] });
    }
    const context = JSON.parse(JSON.parse(options.body).messages.at(-1).content);
    const [topic] = context.history[0];
    replies.push(topic);
    return Response.json({ choices: [{ message: { content: JSON.stringify({ reply: topic }) } }] });
  });
  function request(index, topic, signal) {
    return POST(new Request("https://local.invalid/api/voice-turn", {
      method: "POST", body: sizes[index], signal,
      headers: { authorization: "Bearer overlap", "x-brain-voice-version": "2",
        "x-brain-request": "voice-" + index,
        "x-brain-context": Buffer.from(JSON.stringify([[topic, "Câu trả lời cũ"]])).toString("base64") },
    }));
  }
  const controller = new AbortController();
  const canceled = request(2, "Phiên đã hủy", controller.signal);
  const first = request(0, "Chủ đề ESP32");
  const second = request(1, "Chủ đề OLED");
  await asrStarted;
  controller.abort();
  assert.equal((await canceled).status, 499);
  const [one, two] = await Promise.all([first, second]);
  assert.equal(one.headers.get("x-brain-request"), "voice-0");
  assert.equal(two.headers.get("x-brain-request"), "voice-1");
  assert.equal((await one.json()).reply, "Chủ đề ESP32");
  assert.equal((await two.json()).reply, "Chủ đề OLED");
  assert.deepEqual(replies.sort(), ["Chủ đề ESP32", "Chủ đề OLED"]);
});
