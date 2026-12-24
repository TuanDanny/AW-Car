const directionPhrases = {
  forward: [
    "tiến", "tiến lên", "tiến tới", "tiến thẳng", "đi tới", "đi thẳng",
    "chạy tới", "chạy thẳng", "chạy thảng", "lái thẳng", "chạy về phía trước", "đi về phía trước",
    "nhích tới", "nhích lên", "nhích tới trước", "lăn bánh tới",
  ],
  backward: [
    "lùi", "lùi lại", "lùi ra", "lùi về sau", "lùi về phía sau", "lùi thẳng",
    "đi lùi", "chạy lùi", "lui lại", "de", "de lại", "de xe", "de ra", "de về sau", "nhích lùi",
  ],
  left: [
    "qua trái", "sang trái", "quẹo qua trái", "rẽ qua trái", "quay qua trái", "quẹo bên trái", "rẽ bên trái",
    "quẹo trái", "quẹo sang trái", "rẽ trái", "rẽ sang trái", "quay trái", "quay sang trái",
    "xoay trái", "xoay sang trái", "đổi hướng sang trái", "quay trái tại chỗ",
    "xoay trái tại chỗ", "quay tại chỗ sang trái",
  ],
  right: [
    "qua phải", "sang phải", "quẹo qua phải", "rẽ qua phải", "quay qua phải", "quẹo bên phải", "rẽ bên phải",
    "quẹo phải", "quẹo sang phải", "rẽ phải", "rẽ sang phải", "quay phải", "quay sang phải",
    "xoay phải", "xoay sang phải", "đổi hướng sang phải", "quay phải tại chỗ",
    "xoay phải tại chỗ", "quay tại chỗ sang phải",
  ],
  forward_left: [
    "tiến rẽ trái", "tiến quẹo trái", "tiến cong trái", "vừa tiến vừa rẽ trái",
    "vừa tiến vừa quẹo trái", "đi tới rẽ trái", "chạy tới quẹo trái",
  ],
  forward_right: [
    "tiến rẽ phải", "tiến quẹo phải", "tiến cong phải", "vừa tiến vừa rẽ phải",
    "vừa tiến vừa quẹo phải", "đi tới rẽ phải", "chạy tới quẹo phải",
  ],
  backward_left: [
    "lùi rẽ trái", "lùi quẹo trái", "lùi cong trái", "de quẹo trái", "de rẽ trái",
    "lùi đầu xe sang trái", "lùi cho đầu xe xoay trái",
  ],
  backward_right: [
    "lùi rẽ phải", "lùi quẹo phải", "lùi cong phải", "de quẹo phải", "de rẽ phải",
    "lùi đầu xe sang phải", "lùi cho đầu xe xoay phải",
  ],
  pivot_left: [
    "quay quanh bánh trái", "xoay quanh bánh trái", "quay quanh bên trái",
    "quay trái một bên", "giữ bánh trái và quay",
  ],
  pivot_right: [
    "quay quanh bánh phải", "xoay quanh bánh phải", "quay quanh bên phải",
    "quay phải một bên", "giữ bánh phải và quay",
  ],
};

const directions = new Map();
for (const [action, phrases] of Object.entries(directionPhrases)) {
  for (const phrase of phrases) directions.set(phrase, action);
}

const stopPhrases = new Set([
  "dừng", "dừng lại", "dừng xe", "dừng xe lại", "dừng ngay", "dừng lại ngay",
  "ngừng", "ngừng lại", "ngừng xe", "đứng yên", "đứng lại", "thắng lại", "phanh lại",
  "thắng xe", "phanh xe", "stop",
]);
const fasterPhrases = new Set(["tăng ga", "tăng ga lên", "tăng tốc", "chạy nhanh hơn", "đi nhanh hơn", "nhanh hơn chút"]);
const slowerPhrases = new Set(["giảm ga", "hạ ga", "giảm tốc", "chạy chậm hơn", "đi chậm hơn", "chậm lại"]);

export function isDeclinedDrivingCommand(transcript) {
  const match = /^(?:đừng|chớ|không được)\s+(.+)$/u.exec(transcript.normalize("NFC").toLocaleLowerCase("vi").trim());
  return !!match && !!parseDrivingCommand(match[1]);
}

export function parseDrivingCommand(transcript) {
  const phrase = transcript.normalize("NFC").toLocaleLowerCase("vi").trim().replace(/\s+/gu, " ")
    .replace(/[.!]$/u, "")
    .replace(/^xe ơi,? /u, "")
    .replace(/^(?:bạn hãy|hãy|xin hãy|cho xe mình|cho xe tôi|cho xe) /u, "")
    .replace(/ (?:đi nhé|đi nha|(?:đi )?(?:giúp|giùm) (?:mình|tôi|tui)|đi|nhé|nha|ạ)$/u, "");

  if (stopPhrases.has(phrase)) return { action: "stop", speedMode: "default" };
  if (fasterPhrases.has(phrase)) return { action: "adjust_speed", speedMode: "faster" };
  if (slowerPhrases.has(phrase)) return { action: "adjust_speed", speedMode: "slower" };
  // Whisper repeatedly transcribed the driver's "de lại" as "dê lại".
  if (phrase === "dê lại") return { action: "backward", speedMode: "default" };

  // Whole-phrase lookup leaves questions, negation, and combined commands unmatched.
  const explicitMax = / (?:hết ga|ga tối đa)$/u;
  const action = directions.get(phrase.replace(explicitMax, ""));
  if (action) return { action, speedMode: explicitMax.test(phrase) ? "max" : "default" };
}
