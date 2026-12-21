import assert from "node:assert/strict";
import { test } from "node:test";
import { POST } from "../api/speak.ts";

test("a fixed Piper phrase can be reused within one worker; personal text cannot", async t => {
  Object.assign(process.env, { BRAIN_DEVICE_TOKEN: "speak-mock", VERCEL_URL: "brain-preview.vercel.app" });
  delete process.env.BRAIN_NEURAL_ORIGIN;
  let calls = 0;
  const pcm = new Uint8Array(44100);
  t.mock.method(globalThis, "fetch", async (url, options) => {
    calls++;
    assert.equal(String(url), "https://brain-preview.vercel.app/api/neural");
    assert.equal(options.redirect, "error");
    assert.equal(options.headers.authorization, "Bearer speak-mock");
    return new Response(pcm, { headers: { "x-brain-voice": "piper-vi" } });
  });
  const staticText = "Mình chưa nghe rõ. Bạn nói lại nhé.";
  function speak(text, token = "speak-mock") {
    return POST(new Request("https://untrusted-request-host.invalid/api/speak", {
      method: "POST", body: text, headers: { authorization: "Bearer " + token },
    }));
  }
  const durations = [];
  for (let i = 0; i < 30; i++) {
    const started = performance.now();
    const response = await speak(staticText);
    assert.equal(response.status, 200);
    const bytes = await response.arrayBuffer();
    durations.push(performance.now() - started);
    assert.equal(response.headers.get("x-brain-tts-cache"), i === 0 ? "miss" : "hit");
    assert.equal(bytes.byteLength, pcm.length);
  }
  assert.equal(calls, 1);
  const personal = "Chuỗi hội thoại bất kỳ với tên riêng";
  assert.equal((await speak(personal)).headers.get("x-brain-tts-cache"), "miss");
  assert.equal((await speak(personal)).headers.get("x-brain-tts-cache"), "miss");
  assert.equal((await speak(staticText, "invalid")).status, 401);
  assert.equal((await speak("x".repeat(2049))).status, 400);
  assert.equal(calls, 3);
  const sorted = durations.slice(1).sort((a, b) => a - b);
  console.log(JSON.stringify({ warmHits: 29, mockedPiperCalls: 1, coldMockMs: durations[0],
    hitMedianMs: sorted[14], hitP95Ms: sorted[27] }));
});
