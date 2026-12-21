import assert from "node:assert/strict";
import { test } from "node:test";
import { parseVoiceIntent } from "../lib/voice-intents.js";

test("full-phrase grammar accepts controlled parameter order and rejects contradictions", () => {
  for (const phrase of [
    "Cho xe chạy thẳng với 20% ga trong 2 giây.",
    "Tiến lên ga 20% trong hai giây.",
    "Chạy tới hai giây với ga 20%.",
    "Cho xe tiến trong vòng 2 giây, ga 20%.",
    "Giúp tui chạy thẳng với mức ga hai mươi phần trăm trong hai giây nha.",
  ]) {
    const result = parseVoiceIntent(phrase);
    assert.equal(result?.action, "forward", phrase);
    assert.equal(result?.throttle, 20, phrase);
    assert.equal(result?.durationMs, 2000, phrase);
  }
  for (const phrase of [
    "Đừng chạy thẳng với 20% ga trong 2 giây",
    "Xe chạy thẳng với 20% ga trong 2 giây được không?",
    "Tiến với 20% ga ga 30% trong 2 giây",
    "Tiến 2 giây trong 1 giây ga 20%",
    "Tiến ga 20% rồi lùi trong 2 giây",
  ]) assert.notEqual(parseVoiceIntent(phrase)?.kind, "drive", phrase);
  assert.equal(parseVoiceIntent("Tiến ga 20% trong 4 giây")?.kind, "invalid_parameters");
  assert.equal(parseVoiceIntent("ga mặc định")?.throttle, 1);
  assert.equal(parseVoiceIntent("về ga ban đầu")?.throttle, 1);
});
