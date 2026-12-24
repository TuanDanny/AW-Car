import { parseDrivingCommand } from "./driving-commands.js";

const aliases = new Map(Object.entries({
  "chạy về trước": "tiến", "tiến về phía trước": "tiến", "bò tới": "tiến",
  "dè lại": "de lại", "chạy về sau": "lùi", "thụt lại": "lùi", "thối lui": "lùi",
  "cua trái": "quẹo trái", "đánh lái trái": "quẹo trái", "chuyển hướng trái": "quẹo trái",
  "ngoặt trái": "quẹo trái", "bẻ lái sang trái": "quẹo trái",
  "cua phải": "quẹo phải", "đánh lái phải": "quẹo phải", "chuyển hướng phải": "quẹo phải",
  "ngoặt phải": "quẹo phải", "bẻ lái sang phải": "quẹo phải",
  "tiến chéo trái": "tiến quẹo trái", "tiến về phía trước bên trái": "tiến quẹo trái",
  "tiến chéo phải": "tiến quẹo phải", "tiến về phía trước bên phải": "tiến quẹo phải",
  "lùi và cho đầu xe sang trái": "lùi cho đầu xe xoay trái",
  "lùi và cho đầu xe sang phải": "lùi cho đầu xe xoay phải",
  "vừa lùi vừa hướng đầu xe sang trái": "lùi cho đầu xe xoay trái",
  "vừa lùi vừa hướng đầu xe sang phải": "lùi cho đầu xe xoay phải",
  "xoay tại chỗ sang trái": "quay trái tại chỗ", "xoay tại chỗ về bên trái": "quay trái tại chỗ",
  "xoay tại chỗ sang phải": "quay phải tại chỗ", "xoay tại chỗ về bên phải": "quay phải tại chỗ",
  "xoay trái không tiến lùi": "quay trái tại chỗ", "xoay phải không tiến lùi": "quay phải tại chỗ",
  "xoay quanh bên trái": "quay quanh bên trái", "xoay quanh bên phải": "quay quanh bên phải",
  "ngừng chạy": "dừng", "thôi chạy": "dừng", "không chạy nữa": "dừng", "dừng liền": "dừng",
  "stop ngay": "dừng", "dừng khẩn cấp": "dừng",
  "lên ga": "tăng ga", "nhanh hơn": "tăng ga", "chạy nhanh lên": "tăng ga",
  "chậm hơn": "giảm ga", "chạy chậm thôi": "giảm ga", "nhẹ ga lại": "giảm ga",
}));

const volumePhrases = new Map([
  ...["nói to lên", "tăng âm lượng", "tăng âm lượng lên", "tăng âm lượng loa", "mở loa to hơn"].map(text => [text, "volume_up"]),
  ...["nói nhỏ lại", "giảm âm lượng", "giảm âm lượng xuống", "giảm âm lượng loa", "vặn loa nhỏ lại"].map(text => [text, "volume_down"]),
]);

// Exact, standalone requests only: never interpret a combined driving command
// or a question as permission to change control mode.
const modePhrases = new Map([
  ...["chuyển sang chế độ ai", "chuyển sang ai", "bật chế độ ai"].map(text => [text, "mode_ai"]),
  ...["chuyển sang chế độ thủ công", "chuyển sang thủ công", "chuyển sang điều khiển thủ công", "bật chế độ thủ công"].map(text => [text, "mode_manual"]),
]);

const dialogue = new Map([
  ...["có", "muốn", "đúng rồi", "ừ"].map(text => [text, "confirm"]),
  ...["không", "thôi", "hủy đi", "thôi khỏi", "không cần nữa", "bỏ lệnh vừa rồi",
    "khoan chạy", "chờ chút", "đợi một tí", "không phải cái đó"].map(text => [text, "cancel"]),
  ...["nhắc lại", "nói lại"].map(text => [text, "repeat"]),
  ["nói to lên", "volume_up"], ["nói nhỏ lại", "volume_down"],
  ["ngừng nói", "cancel"], ["hủy câu trả lời", "cancel"], ["đổi chủ đề", "reset_dialogue"],
]);

function number(text) {
  if (/^\d{1,4}(?:[.,]\d{1,2})?$/u.test(text)) return Number(text.replace(",", "."));
  const words = {"một": 1, "hai": 2, "ba": 3, "bốn": 4, "năm": 5, "nửa": 0.5,
    "một phẩy năm": 1.5, "hai phẩy năm": 2.5, "không phẩy năm": 0.5,
    "mười": 10, "hai mươi": 20, "ba mươi": 30, "bốn mươi": 40, "năm mươi": 50,
    "sáu mươi": 60, "bảy mươi": 70, "tám mươi": 80, "chín mươi": 90, "một trăm": 100};
  return Object.hasOwn(words, text) ? words[text] : NaN;
}

const numberText = "(\\d{1,4}(?:[.,]\\d{1,2})?|một phẩy năm|hai phẩy năm|không phẩy năm|một trăm|(?:hai|ba|bốn|năm|sáu|bảy|tám|chín) mươi|một|hai|ba|bốn|năm|nửa|mười)";
const kMaxVoiceDurationMs = 10000;
const duration = new RegExp(" (?:trong vòng |trong )?" + numberText + " *(mili giây|giây|ms|s)$", "u");
const throttle = new RegExp(" (?:chạy với |với )?(?:mức )?ga " + numberText + " *(?:%|phần trăm)$", "u");
const reversedThrottle = new RegExp(" (?:với )?" + numberText + " *(?:%|phần trăm) ga$", "u");
const shortThrottle = new RegExp(" " + numberText + " *%$", "u");
const adjust = new RegExp("^(?:(?:chỉnh|đặt) )?ga " + numberText + " *(?:%|phần trăm)$", "u");
const delta = new RegExp("^(tăng|giảm) ga (?:thêm )?" + numberText + " *(?:điểm phần trăm|%)$", "u");
const prefix = /^(?:(?:xe|bạn|brain|ai) ơi|ê xe),? /u;
const requestPrefix = /^(?:bạn hãy|hãy|làm ơn|phiền bạn|giúp (?:tôi|tui|mình)|cho xe(?: mình| tôi)?|điều khiển xe|lái xe|cho nó) /u;
const suffix = / (?:đi (?:nha|nhé|nhe)|nha|nhé|nhe|đi|nào|với|coi|thử xem|(?:đi )?(?:giúp|giùm) (?:tui|tôi|mình))$/u;

export function isDeclinedVoiceIntent(transcript) {
  const match = /^(?:đừng|chớ|không được)\s+(.+)$/u.exec(transcript.normalize("NFC").toLocaleLowerCase("vi").trim());
  return !!match && parseVoiceIntent(match[1])?.kind === "drive";
}

/** @returns {{kind: string, action?: string, speedMode?: string, durationMs?: number, throttle?: number, delta?: number} | undefined} */
export function parseVoiceIntent(transcript) {
  let text = transcript.normalize("NFC").toLocaleLowerCase("vi").trim().replace(/\s+/gu, " ")
    .replace(/[.!]$/u, "");
  if (/[?;:“”"…]/u.test(text)) return;
  const modeIntent = modePhrases.get(text.replace(prefix, "").replace(requestPrefix, "").replace(suffix, ""));
  if (modeIntent) return { kind: modeIntent };
  if (/^(?:tự hành|bắt đầu tự hành|cho xe tự hành|bật tự hành|tự chạy né vật cản)$/u.test(text)) return {kind:"auto_start"};
  const audioIntent = volumePhrases.get(text.replace(prefix, "").replace(requestPrefix, "").replace(suffix, ""));
  if (audioIntent) return { kind: audioIntent };
  const social = dialogue.get(text);
  if (social) return { kind: social };
  if (/^(?:làm lại|tiếp tục|chạy lại như lúc nãy|chạy như lúc nãy)$/u.test(text)) return { kind: "repeat_command" };
  const repeatDuration = new RegExp("^(?:chạy thêm|chạy lại|tiếp tục chạy) " + numberText + " *(giây|mili giây|ms)$", "u").exec(text);
  if (repeatDuration) {
    const ms=number(repeatDuration[1])*(repeatDuration[2]==="giây"?1000:1);
    return Number.isInteger(ms) && ms>=100 && ms<=kMaxVoiceDurationMs ? {kind:"repeat_drive",durationMs:ms} : {kind:"invalid_parameters"};
  }

  const prepare = /^(?:chuẩn bị|ý tôi là|ý tui là) /u.exec(text);
  const defer = Boolean(prepare);
  if (prepare) text = text.slice(prepare[0].length);
  const direct = parseDrivingCommand(text);
  if (direct) return classifyMove(direct, defer);

  text = text.replace(prefix, "").replace(requestPrefix, "").replace(suffix, "");
  if (!defer) {
    const absolute = adjust.exec(text);
    if (absolute || /^(?:ga mặc định|về ga ban đầu)$/u.test(text)) {
      // Match the default throttle selected by the Brain firmware.
      const value = absolute ? number(absolute[1]) : 15;
      return validThrottle(value) ? { kind: "drive", action: "adjust_speed", speedMode: "default", throttle: value }
        : { kind: "invalid_parameters" };
    }
    const relative = delta.exec(text);
    if (relative || /^(?:tăng|giảm) (?:ga )?một mức$/u.test(text)) {
      const value = relative ? number(relative[2]) : 10;
      if (!validThrottle(value)) return { kind: "invalid_parameters" };
      return { kind: "drive", action: "adjust_speed",
        speedMode: text.startsWith("tăng") ? "faster" : "slower", delta: value };
    }
  }

  let durationMs, throttlePercent;
  // Two distinct optional clauses, in either order.
  for (let i = 0; i < 2; i++) {
    const durationMatch = duration.exec(text);
    const throttleMatch = throttle.exec(text) ?? reversedThrottle.exec(text) ?? shortThrottle.exec(text);
    if (durationMatch && durationMs === undefined) {
      durationMs = number(durationMatch[1]) * (["giây","s"].includes(durationMatch[2]) ? 1000 : 1);
      text = text.slice(0, durationMatch.index).replace(/,$/u, "");
    } else if (throttleMatch && throttlePercent === undefined) {
      throttlePercent = number(throttleMatch[1]);
      text = text.slice(0, throttleMatch.index).replace(/,$/u, "");
    } else break;
  }
  const core = parseDrivingCommand(aliases.get(text) ?? text);
  if (!core) return;
  if (durationMs !== undefined && (!Number.isInteger(durationMs) || durationMs < 100 || durationMs > kMaxVoiceDurationMs) ||
      throttlePercent !== undefined && (!validThrottle(throttlePercent) || core.speedMode !== "default")) {
    return { kind: "invalid_parameters" };
  }
  if ((durationMs !== undefined || throttlePercent !== undefined) &&
      (core.action === "stop" || core.action === "adjust_speed")) return { kind: "invalid_parameters" };
  return classifyMove(core, defer, durationMs, throttlePercent);
}

function validThrottle(value) {
  return Number.isInteger(value) && value >= 1 && value <= 100;
}

function classifyMove({ action, speedMode }, defer, durationMs, throttle) {
  if (defer && (action === "stop" || action === "adjust_speed")) return;
  return { kind: defer ? "defer" : "drive", action, speedMode, durationMs, throttle };
}
