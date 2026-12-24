import assert from "node:assert/strict";
import { test } from "node:test";
import { parseVoiceIntent } from "../lib/voice-intents.js";

test("explicit autonomous start only",()=>{
  assert.equal(parseVoiceIntent("Tự hành")?.kind,"auto_start");
  for(const phrase of ["Đừng tự hành","Tự hành được không?","Tự hành rồi lùi"]) assert.notEqual(parseVoiceIntent(phrase)?.kind,"auto_start");
});

test("compact spoken duration and throttle", () => {
  for(const phrase of ["Xoay trái 3s 100%","Xoay trái 100% 3 giây","Xoay trái ba giây 100%"]) {
    const result=parseVoiceIntent(phrase);assert.equal(result?.action,"left");assert.equal(result?.durationMs,3000);assert.equal(result?.throttle,100);
  }
  assert.equal(parseVoiceIntent("Xoay phải 11s 100%")?.kind,"invalid_parameters");
  assert.notEqual(parseVoiceIntent("Đừng xoay trái 3s 100%")?.kind,"drive");
});

test("explicit follow-up duration", () => {
  assert.deepEqual(parseVoiceIntent("Chạy thêm hai giây"),{kind:"repeat_drive",durationMs:2000});
  assert.equal(parseVoiceIntent("Chạy lại 11 giây")?.kind,"invalid_parameters");
  assert.notEqual(parseVoiceIntent("Đừng chạy thêm hai giây")?.kind,"repeat_drive");
  assert.notEqual(parseVoiceIntent("Tiếp tục")?.kind,"repeat_drive");
});

test("natural Vietnamese turning requests", () => {
  for(const [phrase,action] of [["Quẹo qua trái", "left"],["Điều khiển xe sang phải", "right"],["Lái xe quẹo bên trái đi", "left"],["Cho nó quay qua phải một giây", "right"]]) {
    assert.equal(parseVoiceIntent(phrase)?.action,action,phrase);
  }
  for(const phrase of ["Đừng quẹo qua trái", "Điều khiển xe sang phải được không?", "Quẹo qua trái rồi tiến"]) assert.notEqual(parseVoiceIntent(phrase)?.kind,"drive",phrase);
});

test("mode requests must be standalone and unambiguous", () => {
  for (const phrase of ["Chuyển sang chế độ AI", "Bật chế độ AI", "Bạn ơi, chuyển sang AI nhé"]) {
    assert.equal(parseVoiceIntent(phrase)?.kind, "mode_ai", phrase);
  }
  for (const phrase of ["Chuyển sang điều khiển thủ công", "Chuyển sang chế độ thủ công", "Bật chế độ thủ công"]) {
    assert.equal(parseVoiceIntent(phrase)?.kind, "mode_manual", phrase);
  }
  for (const phrase of ["Đừng chuyển sang AI", "Có nên chuyển sang AI không?", "Chuyển sang AI rồi tiến", "Chuyển sang thủ công và lùi"]) {
    assert.notEqual(parseVoiceIntent(phrase)?.kind, "mode_ai", phrase);
    assert.notEqual(parseVoiceIntent(phrase)?.kind, "mode_manual", phrase);
  }
});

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
  assert.equal(parseVoiceIntent("Tiến ga 20% trong 4 giây")?.durationMs, 4000);
  assert.equal(parseVoiceIntent("Tiến 10 giây")?.durationMs, 10000);
  assert.equal(parseVoiceIntent("Tiến 11 giây")?.kind, "invalid_parameters");
  assert.equal(parseVoiceIntent("ga mặc định")?.throttle, 15);
  assert.equal(parseVoiceIntent("về ga ban đầu")?.throttle, 15);
});


test("speaker volume requests and negative phrases", () => {
  for (const phrase of ["tăng âm lượng", "tăng âm lượng lên", "nói to lên", "giúp tôi tăng âm lượng"]) {
    assert.equal(parseVoiceIntent(phrase)?.kind, "volume_up", phrase);
  }
  for (const phrase of ["giảm âm lượng", "giảm âm lượng xuống", "nói nhỏ lại", "làm ơn giảm âm lượng"]) {
    assert.equal(parseVoiceIntent(phrase)?.kind, "volume_down", phrase);
  }
  for (const phrase of ["đừng tăng âm lượng", "không giảm âm lượng", "tăng âm lượng được không?"]) {
    assert.notEqual(parseVoiceIntent(phrase)?.kind, "volume_up", phrase);
    assert.notEqual(parseVoiceIntent(phrase)?.kind, "volume_down", phrase);
  }
});
