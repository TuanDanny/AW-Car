import assert from "node:assert/strict";
import { test } from "node:test";
import { POST } from "../api/voice-turn.ts";
import { pcmFixture } from "./wav-fixtures.mjs";

const wav = pcmFixture("tone");
const confident = [{ avg_logprob: -0.2, no_speech_prob: 0.01, compression_ratio: 1.3 }];

test("only a confident full driving phrase can control the vehicle", async (t) => {
  const overrides = {
    BRAIN_DEVICE_TOKEN: "test-device",
    GROQ_API_KEY: "test-groq",
    OPENROUTER_API_KEY: "",
    GEMINI_API_KEY: "test-gemini",
  };
  const previous = Object.keys(overrides).map(key => [key, process.env[key]] as const);
  Object.assign(process.env, overrides);
  t.after(() => {
    for (const [key, value] of previous) {
      if (value === undefined) delete process.env[key];
      else process.env[key] = value;
    }
  });

  async function request(heard: string, segments = confident) {
    const calls: string[] = [];
    t.mock.method(globalThis, "fetch", async (url: string) => {
      if (url.endsWith("/audio/transcriptions")) {
        calls.push("whisper");
        return Response.json({ text: heard, segments });
      }
      if (url.endsWith("/chat/completions")) {
        calls.push("chat");
        return Response.json({
          choices: [{ message: { content: JSON.stringify({
            reply: "Bạn muốn hỏi thêm gì?",
            heard: "Chạy thẳng",
            action: "forward",
            speed_mode: "max",
          }) } }],
        });
      }
      if (url.includes("generativelanguage.googleapis.com")) {
        calls.push("gemini");
        return Response.json({
          candidates: [{ content: { parts: [{ text: JSON.stringify({
            heard,
            reply: "Dịch vụ hỏi đáp.",
            action: "forward",
          }) }] } }],
        });
      }
      throw new Error("Unexpected request: " + url);
    });
    const response = await POST(new Request("https://test.invalid/api/voice-turn", {
      method: "POST",
      headers: { authorization: "Bearer test-device" },
      body: wav,
    }));
    assert.equal(response.status, 200);
    return { ...await response.json(), calls };
  }

  for (const [said, action, speedMode = "default"] of [
    ["Chạy thẳng!", "forward"],
    ["Xe ơi, cho xe mình đi thẳng nha.", "forward"],
    ["chạy thảng", "forward"],
    ["Tiến thẳng".normalize("NFD"), "forward"],
    ["De lại giùm tui.", "backward"],
    ["Dê lại.", "backward"],
    ["Quẹo trái", "left"],
    ["Bạn hãy quay phải tại chỗ.", "right"],
    ["Vừa tiến vừa rẽ trái", "forward_left"],
    ["Tiến quẹo phải", "forward_right"],
    ["Lùi cho đầu xe xoay trái", "backward_left"],
    ["De quẹo phải", "backward_right"],
    ["Quay quanh bánh trái", "pivot_left"],
    ["Quay quanh bánh phải", "pivot_right"],
    ["Dừng xe lại đi nhé!", "stop"],
    ["Tăng ga lên", "adjust_speed", "faster"],
    ["Chậm lại", "adjust_speed", "slower"],
    ["Chạy thẳng ga tối đa", "forward", "max"],
  ]) {
    const result = await request(said);
    assert.equal(result.action, action, said);
    assert.equal(result.speed_mode, speedMode, said);
    assert.deepEqual(result.calls, ["whisper"], said);
  }

  for (const said of [
    "Chưa dừng xe", "Dê lại hết ga",
    "Xe quẹo phải được không?", "Quẹo phải?", "Tăng ga được không",
    "Hồi nãy tôi bảo quẹo trái", "Nếu trời mưa thì chạy thẳng",
    "Tiến rồi quẹo phải", "Quẹo trái, quẹo phải", "Có lúc nó tự chạy thẳng",
    "Bạn ăn cơm chưa?", "Chạy thẳng... à lùi lại", "Tien queo phai",
    "Tại sao xe không chạy tới?", "Nếu xe tiến lên thì sao?", "Đừng quẹo phải hay lùi lại?",
    "Tiến hay lùi?", "Xe có thể quay trái không?", "Rồi lại", "Gia lại", "Gie lại", "Tiếng quẹo phải",
  ]) {
    const result = await request(said);
    assert.equal(result.heard, said);
    assert.equal(result.action, "none", said);
    assert.equal(result.speed_mode, "default", said);
    assert.deepEqual(result.calls, ["whisper", "chat"], said);
  }

  for (const said of ["Đừng quẹo phải", "Không được chạy thẳng", "Đừng dê lại",
    "Không được lùi lại", "Chớ dừng lại nhé"]) {
    const result = await request(said);
    assert.equal(result.action, "none", said);
    assert.match(result.reply, /không gửi lệnh/);
    assert.deepEqual(result.calls, ["whisper"], said);
  }

  for (const said of ["Hẹn gặp lại các bạn trong những video tiếp theo."]) {
    const result = await request(said);
    assert.equal(result.action, "none", said);
    assert.match(result.reply, /nói lại/);
    assert.deepEqual(result.calls, ["whisper"], said);
  }

  for (const segments of [[], [{ ...confident[0], avg_logprob: -1.25 }],
    [{ ...confident[0], compression_ratio: 2.5 }]]) {
    const result = await request("Chạy thẳng", segments);
    assert.equal(result.action, "none");
    assert.match(result.reply, /nói lại/);
    assert.deepEqual(result.calls, ["whisper"]);
  }

  let providerCalls = 0;
  t.mock.method(globalThis, "fetch", async () => {
    providerCalls++;
    return new Response(null, { status: 500 });
  });
  for (const [body, expected, token] of [
    [wav, 401, "incorrect"],
    [wav.subarray(0, 40), 400, "test-device"],
    [pcmFixture("silence"), 200, "test-device"],
    [pcmFixture("dc"), 200, "test-device"],
    [Buffer.alloc(256045), 413, "test-device"],
  ] as const) {
    const response = await POST(new Request("https://test.invalid/api/voice-turn", {
      method: "POST", body, headers: { authorization: "Bearer " + token },
    }));
    assert.equal(response.status, expected);
    assert.match(response.headers.get("server-timing") ?? "", /total;dur=/);
    if (expected === 200) assert.equal((await response.json()).action, "none");
  }
  assert.equal(providerCalls, 0);

  const weekday = await request("Hôm nay thứ mấy?");
  assert.equal(weekday.action, "none");
  assert.match(weekday.reply, /^Hôm nay là (thứ|chủ nhật)/i);
  assert.deepEqual(weekday.calls, ["whisper"]);

  function apiRequest(signal?: AbortSignal) {
    return new Request("https://test.invalid/api/voice-turn", {
      method: "POST", body: wav, signal, headers: { authorization: "Bearer test-device" },
    });
  }
  for (const [upstream, expected] of [[401, 502], [429, 429], [503, 502]]) {
    t.mock.method(globalThis, "fetch", async () => new Response(null, { status: upstream }));
    const result = await POST(apiRequest());
    assert.equal(result.status, expected);
    assert.equal((await result.json()).action, undefined);
  }
  t.mock.method(globalThis, "fetch", async () => new Response("{invalid"));
  assert.equal((await POST(apiRequest())).status, 502);
  t.mock.method(globalThis, "fetch", async () => { throw new DOMException("Simulated timeout", "TimeoutError"); });
  assert.equal((await POST(apiRequest())).status, 504);
  const controller = new AbortController();
  controller.abort();
  assert.equal((await POST(apiRequest(controller.signal))).status, 499);
  const recovered = await request("Tiến quẹo phải");
  assert.equal(recovered.action, "forward_right");
  assert.deepEqual(recovered.calls, ["whisper"]);

  process.env.GROQ_API_KEY = "";
  const fallback = await request("Chạy thẳng");
  assert.equal(fallback.action, "none");
  assert.deepEqual(fallback.calls, ["gemini"]);
});
