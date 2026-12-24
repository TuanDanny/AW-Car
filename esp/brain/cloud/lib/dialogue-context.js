const maxContextHeader = 2800;

export function readDialogue(header) {
  if (!header || header.length > maxContextHeader || !/^[A-Za-z0-9+/]+=*$/u.test(header)) return [];
  try {
    const pairs = JSON.parse(Buffer.from(header, "base64").toString("utf8"));
    if (!Array.isArray(pairs) || pairs.length > 5) return [];
    return pairs.filter(pair => Array.isArray(pair) && pair.length === 2 && pair.every(
      value => typeof value === "string" && value.length > 0 && Buffer.byteLength(value) <= 200,
    ));
  } catch {
    return [];
  }
}

const dialogueReplies = new Map(Object.entries({
  confirm: "Mình chưa có lệnh chờ xác nhận. Bạn nói lại lệnh đầy đủ nhé.",
  cancel: "Mình đã hủy yêu cầu.",
  repeat: "Chưa có câu trả lời để nhắc lại.",
  repeat_command: "Bạn nói lại đầy đủ hướng và mức ga muốn dùng nhé.",
  repeat_drive: "Mình sẽ kiểm tra lệnh di chuyển gần nhất.",
  volume_up: "Mình sẽ tăng âm lượng.",
  volume_down: "Mình sẽ giảm âm lượng.",
  mode_ai: "Đang yêu cầu chuyển sang chế độ AI.",
  auto_start: "Đang yêu cầu tự hành.",
  mode_manual: "Đang yêu cầu chuyển sang chế độ thủ công.",
  reset_dialogue: "Được, mình bắt đầu chủ đề mới.",
  invalid_parameters: "Bạn dùng ga từ 1 đến 100% và thời lượng từ 100 đến 10.000 mili giây nhé.",
}));

export function dialogueReply(kind) {
  return dialogueReplies.get(kind);
}
