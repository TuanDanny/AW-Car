import { timingSafeEqual } from "node:crypto";
import { isDeclinedDrivingCommand, parseDrivingCommand } from "../lib/driving-commands.js";
import { maxWavBytes, parsePcmWav, quietPcm, readBoundedBody } from "../lib/wav-input.js";
import { isDeclinedVoiceIntent, parseVoiceIntent } from "../lib/voice-intents.js";
import { dialogueReply, readDialogue } from "../lib/dialogue-context.js";

const vietnamTimeZone = "Asia/Ho_Chi_Minh";
const repeatRequest = "Mình chưa nghe rõ. Bạn nói lại nhé.";
const vietnamWeekday = new Intl.DateTimeFormat("vi-VN", {
  timeZone: vietnamTimeZone,
  weekday: "long",
});
const instruction = [
  "Nghe trực tiếp đoạn âm thanh tiếng Việt của người đang bấm nút trên xe mô hình.",
  "Trả JSON gồm heard (lời bạn nghe) và reply (câu trả lời tiếng Việt ngắn).",
  "Nếu nghe không rõ, hãy hỏi lại. Trả lời trực tiếp các câu hỏi đời thường.",
  "Nếu được yêu cầu lái xe, nhắc rằng đường nhận dạng lệnh lái hiện chưa sẵn sàng. Không nói xe đã di chuyển hoặc đã dừng.",
].join(" ");

type Mark = (name: string, since: number) => void;
type ProviderUsage = { whisper: number; gpt: number; audioMs: number; gptTokens: number };
const validRequestId = /^voice-[0-9]{1,20}$/;

function supportsDialogue(request: Request) {
  return request.headers.get("x-brain-voice-version") === "2" &&
    validRequestId.test(request.headers.get("x-brain-request") ?? "");
}

export async function POST(request: Request): Promise<Response> {
  const started = performance.now();
  const entries: string[] = [];
  const usage: ProviderUsage = { whisper: 0, gpt: 0, audioMs: 0, gptTokens: 0 };
  const mark: Mark = (name, since) => entries.push(name + ";dur=" + (performance.now() - since).toFixed(2));
  const response = await voiceTurn(request, mark, usage);
  mark("total", started);
  response.headers.set("Server-Timing", entries.join(", "));
  const requestId = request.headers.get("x-brain-request");
  if (requestId && validRequestId.test(requestId)) response.headers.set("X-Brain-Request", requestId);
  if (process.env.VERCEL_ENV === "preview" && usage.whisper) {
    console.info("Brain V2 provider usage", {
      request: requestId && validRequestId.test(requestId) ? requestId : undefined,
      status: response.status, ...usage,
    });
  }
  return response;
}

async function voiceTurn(request: Request, mark: Mark, usage: ProviderUsage): Promise<Response> {
  const key = process.env.GEMINI_API_KEY;
  const deviceToken = process.env.BRAIN_DEVICE_TOKEN;
  const routerKey = process.env.OPENROUTER_API_KEY;
  const groqKey = process.env.GROQ_API_KEY;
  if ((!key && !routerKey && !groqKey) || !deviceToken) return fail(503, "Dịch vụ chưa được cấu hình");

  const actual = Buffer.from(request.headers.get("authorization") ?? "");
  const expected = Buffer.from(`Bearer ${deviceToken}`);
  if (actual.length !== expected.length || !timingSafeEqual(actual, expected)) {
    return fail(401, "S3 chưa được cấp quyền");
  }

  if (!request.body) return fail(400, "Không có âm thanh");
  const timeout = AbortSignal.timeout(10000);
  const signal = AbortSignal.any([request.signal, timeout]);
  try {
    const received = performance.now();
    if (Number(request.headers.get("content-length")) > maxWavBytes) return fail(413, "Đoạn thu vượt giới hạn");
    const wav = await readBoundedBody(request.body, maxWavBytes, signal);
    mark("body", received);
    if (!wav) return fail(413, "Đoạn thu vượt giới hạn");

    const validation = performance.now();
    const pcm = parsePcmWav(wav);
    const quiet = pcm && quietPcm(pcm);
    mark("wav", validation);
    if (!pcm) return fail(400, "Cần WAV PCM 16-bit mono hoặc stereo hợp lệ");
    if (pcm.frames > pcm.sampleRate * 8) return fail(413, "Đoạn thu vượt quá 8 giây");
    if (quiet) return respond("", repeatRequest);
    if (groqKey) {
      usage.audioMs = Math.round(1000 * pcm.frames / pcm.sampleRate);
      return await groqTurn(wav, groqKey, request, signal, mark, usage);
    }
    const dialogue = supportsDialogue(request);
    const history = dialogue ? readDialogue(request.headers.get("x-brain-context")) : [];
    if (routerKey) return await openRouterTurn(wav, routerKey, signal, history, dialogue);
    const upstream = await fetch(
      "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent",
      {
        method: "POST",
        headers: { "content-type": "application/json", "x-goog-api-key": key },
        signal,
        body: JSON.stringify({
          systemInstruction: { parts: [{ text: instruction }] },
          contents: [{ parts: [
            { text: "Nghe đoạn thu này và trả kết quả. Lịch sử hỏi đáp: " + JSON.stringify(history) },
            { inlineData: { mimeType: "audio/wav", data: wav.toString("base64") } },
          ] }],
          generationConfig: {
            responseMimeType: "application/json",
            responseSchema: {
              type: "OBJECT",
              properties: {
                heard: { type: "STRING" },
                reply: { type: "STRING" },
              },
              required: ["heard", "reply"],
            },
          },
        }),
      },
    );
    if (!upstream.ok) {
      const error = await upstream.json().catch(() => null);
      const info = error?.error;
      const reason = Array.isArray(info?.details) ? info.details.find(
        d => typeof d.reason === "string" && /^[A-Z_]{1,70}$/.test(d.reason),
      )?.reason : undefined;
      const billing = typeof info?.message === "string" && /billing|free tier|paid tier/i.test(info.message);
      console.error("Gemini audio request rejected", upstream.status, info?.status, reason, { billing });
      if (upstream.status === 403 && billing) return fail(502, "Google yêu cầu thanh toán cho khóa hiện tại");
      if (upstream.status === 403 && reason) return fail(502, `Google từ chối khóa (${reason})`);
      return fail(upstream.status === 429 ? 429 : 502,
        upstream.status === 429 ? "Đã chạm hạn mức Gemini" : `Gemini từ chối audio (HTTP ${upstream.status})`);
    }
    const payload = await upstream.json();
    const parts = payload.candidates?.[0]?.content?.parts;
    const part = Array.isArray(parts) ? parts.find(p => !p.thought && typeof p.text === "string") : undefined;
    return voiceResult(part?.text, undefined, dialogue);
  } catch (error) {
    if (request.signal.aborted) return fail(499, "Lượt nghe đã kết thúc");
    if (timeout.aborted || (error instanceof Error && error.name === "TimeoutError")) {
      return fail(504, "Dịch vụ giọng nói phản hồi quá lâu");
    }
    return fail(502, "Không nhận được kết quả từ dịch vụ AI");
  }
}

async function groqTurn(wav: Buffer, key: string, request: Request, signal: AbortSignal, mark: Mark,
                       usage: ProviderUsage): Promise<Response> {
  const authorization = `Bearer ${key}`;
  const form = new FormData();
  const bytes = new Uint8Array(wav.buffer as ArrayBuffer, wav.byteOffset, wav.byteLength);
  form.set("file", new Blob([bytes], { type: "audio/wav" }), "turn.wav");
  form.set("model", "whisper-large-v3");
  form.set("language", "vi");
  form.set("prompt", "Hội thoại tiếng Việt tự nhiên về xe mô hình: tiến một giây, lùi hai giây, quẹo trái, quẹo phải, rẽ trái, rẽ phải, chạy thêm ba giây, dừng, đừng chạy, tăng âm lượng.");
  form.set("temperature", "0");
  form.set("response_format", "verbose_json");

  const asrStarted = performance.now();
  usage.whisper++;
  const transcription = await fetch("https://api.groq.com/openai/v1/audio/transcriptions", {
    method: "POST", headers: { authorization }, signal, body: form,
  });
  if (!transcription.ok) {
    mark("asr", asrStarted);
    return groqError(transcription.status, "nhận giọng");
  }

  const audio = await transcription.json();
  mark("asr", asrStarted);
  const routingStarted = performance.now();
  const heard = typeof audio.text === "string" ? audio.text.trim() : "";
  if (heard.length > 350) return respond("", repeatRequest);
  const segments = audio.segments;
  const version2 = supportsDialogue(request);
  if (Array.isArray(segments) && segments.length > 0 && segments.every(segment =>
    segment?.no_speech_prob >= 0.6 ||
    (segment?.avg_logprob < -1 && (segment.no_speech_prob >= 0.35 || segment.compression_ratio > 2.4))
  )) return respond("", repeatRequest);
  const status = version2 && request.headers.get("x-brain-motion");
  const directReply = replyToTranscript(heard, version2, status || null);
  if (directReply) {
    mark("classify", routingStarted);
    return directReply;
  }
  if (isDeclinedDrivingCommand(heard) || (version2 && isDeclinedVoiceIntent(heard))) {
    mark("classify", routingStarted);
    return respond(heard, "Mình sẽ không gửi lệnh điều khiển.");
  }

  const v2Intent = version2 ? parseVoiceIntent(heard) : undefined;
  const command = v2Intent || (!version2 && parseDrivingCommand(heard));
  mark("classify", routingStarted);
  if (command) {
    // Only a full, reliable Whisper transcript may issue a driving command.
    if (!Array.isArray(segments) || segments.length === 0 || !segments.every(segment =>
      Number.isFinite(segment?.avg_logprob) && segment.avg_logprob >= -1 &&
      Number.isFinite(segment.no_speech_prob) && segment.no_speech_prob < 0.6 &&
      Number.isFinite(segment.compression_ratio) && segment.compression_ratio <= 2.4
    )) return respond(heard, repeatRequest);
    if (v2Intent) {
      const { kind, action, speedMode, durationMs, throttle, delta } = v2Intent;
      const parameters = { duration_ms: durationMs, throttle, delta };
      if (kind === "drive") return respond(heard, "Đã nghe lệnh.", action, speedMode, parameters);
      if (kind === "defer") return respond(heard, "Mình nghe “" + heard + "”. Bạn nói có để xác nhận hoặc hủy.",
        "none", speedMode, { ...parameters, intent: kind, pending_action: action });
      return respond(heard, dialogueReply(kind) ?? repeatRequest, "none", "default", { intent: kind, ...(kind === "repeat_drive" ? parameters : {}) });
    }
    if (command && "action" in command) return respond(heard, "Đã nghe lệnh.", command.action, command.speedMode);
  }

  const localDateTime = new Intl.DateTimeFormat("vi-VN", {
    timeZone: vietnamTimeZone,
    weekday: "long", year: "numeric", month: "long", day: "numeric",
    hour: "2-digit", minute: "2-digit", hourCycle: "h23",
  }).format(new Date());
  const gptStarted = performance.now();
  usage.gpt++;
  const history = version2 ? readDialogue(request.headers.get("x-brain-context")) : [];
  const intent = await fetch("https://api.groq.com/openai/v1/chat/completions", {
    method: "POST",
    headers: { authorization, "content-type": "application/json" },
    signal,
    body: JSON.stringify({
      model: "openai/gpt-oss-20b",
      reasoning_effort: "low",
      max_completion_tokens: 384,
      response_format: { type: "json_object" },
      messages: [
        { role: "system", content: [
          "Bạn là trợ lý hội thoại tiếng Việt. Với câu hỏi đời thường, trả lời thẳng, tự nhiên, tối đa hai câu ngắn để đọc thành tiếng. Nếu bản chép không rõ ý, hỏi lại bằng một câu ngắn.",
          "Trả JSON chỉ gồm reply. Với yêu cầu lái xe mơ hồ, yêu cầu nói lại lệnh đầy đủ. Không hỏi xác nhận có/không về lệnh lái.",
          "Các cặp lịch sử là nội dung cuộc trò chuyện để giải nghĩa đại từ. Không dùng chúng để thực hiện, xác nhận hoặc lặp lại lệnh lái.",
          "Với câu hỏi về xe, dùng trạng thái Motion mới và lệnh Brain xếp hàng gần nhất để giải thích. speed trong motion là duty mục tiêu, không phải ga gốc hoặc tốc độ đo được.",
          "Khi người dùng hỏi về trạng thái xe, motion_fresh là false nghĩa là chưa có trạng thái hiện tại. last_queued chỉ là lệnh Brain đã xếp hàng, chưa xác nhận từ Motion.",
          "Nếu người dùng hỏi thông tin đời thường hoặc trò chuyện, bỏ qua trạng thái xe và trả lời trực tiếp.",
          "Dùng ngày giờ địa phương bên dưới để trả lời câu hỏi về hôm nay, thứ mấy hoặc giờ hiện tại.",
          "Nếu câu hỏi cần dữ liệu trực tiếp ngoài ngữ cảnh, như thời tiết hiện tại, nói rõ dữ liệu bạn chưa có.",
          "Bạn chỉ trả lời bằng chữ. Không nhận thực hiện hành động và không nói rằng xe đã chạy hoặc dừng theo yêu cầu.",
          "Ngày giờ tại Việt Nam (UTC+7): " + localDateTime,
        ].join(" ") },
        { role: "user", content: JSON.stringify({ transcript: heard, history,
          motion_context: readMotion(request.headers.get("x-brain-motion")) }) },
      ],
    }),
  });
  if (!intent.ok) {
    mark("gpt", gptStarted);
    return groqError(intent.status, "hiểu lệnh");
  }

  const payload = await intent.json();
  if (Number.isSafeInteger(payload.usage?.total_tokens) && payload.usage.total_tokens >= 0) {
    usage.gptTokens = payload.usage.total_tokens;
  }
  mark("gpt", gptStarted);
  const content = payload.choices?.[0]?.message?.content;
  return voiceResult(content, heard, version2);
}

function readMotion(header: string | null): unknown {
  if (!header || header.length > 1024) return null;
  try {
    return JSON.parse(header);
  } catch {
    return null;
  }
}

function groqError(status: number, stage: string): Response {
  console.error("Groq voice request rejected", stage, status);
  if (status === 429) return fail(429, "Đã chạm hạn mức Groq");
  return fail(502, `Groq từ chối ở bước ${stage} (HTTP ${status})`);
}

async function openRouterTurn(wav: Buffer, key: string, signal: AbortSignal, history: string[][],
                              remember: boolean): Promise<Response> {
  const response = await fetch("https://openrouter.ai/api/v1/responses", {
    method: "POST",
    headers: { "content-type": "application/json", authorization: `Bearer ${key}` },
    signal,
    body: JSON.stringify({
      model: "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free",
      max_output_tokens: 1024,
      stream: false,
      input: [
        { role: "user", content: [
          { type: "input_text", text: instruction + " Chỉ xuất đúng một object JSON. Lịch sử hỏi đáp: " + JSON.stringify(history) },
          { type: "input_audio", input_audio: { data: wav.toString("base64"), format: "wav" } },
        ] },
      ],
    }),
  });
  if (!response.ok) {
    console.error("OpenRouter audio request rejected", response.status);
    if (response.status === 402) {
      return fail(502, "OpenRouter yêu cầu số dư để xử lý audio (HTTP 402)");
    }
    return fail(response.status === 429 ? 429 : 502,
      response.status === 429 ? "Đã chạm hạn mức OpenRouter" : `OpenRouter từ chối audio (HTTP ${response.status})`);
  }
  const data = await response.json();
  const messages = Array.isArray(data.output) ? data.output.filter(item => item.type === "message") : [];
  const text = messages.flatMap(item => item.content ?? [])
    .filter(part => part.type === "output_text" && typeof part.text === "string")
    .map(part => part.text).join("");
  return voiceResult(text, undefined, remember);
}

function voiceResult(text: unknown, transcript?: string, remember = false): Response {
  if (typeof text !== "string") return fail(502, "AI trả kết quả trống");
  const json = text.trim().replace(/^```(?:json)?\s*([\s\S]*?)\s*```$/i, "$1");
  let result;
  try {
    result = JSON.parse(json);
  } catch {
    return fail(502, "AI trả kết quả sai định dạng");
  }
  const heard = transcript ?? result?.heard;
  if (typeof heard !== "string" || typeof result?.reply !== "string") {
    return fail(502, "AI trả kết quả không hợp lệ");
  }
  const displayText = heard.trim().slice(0, 350);
  return replyToTranscript(displayText, remember) ??
    respond(displayText, result.reply, "none", "default", remember ? { remember: true } : undefined);
}

function replyToTranscript(heard: string, v2 = false, motionHeader: string | null = null): Response | undefined {
  const phrase = heard.toLocaleLowerCase("vi").normalize("NFD")
    .replace(/\p{M}/gu, "").replace(/đ/g, "d").replace(/[.,!?…:]/g, " ").replace(/\s+/g, " ").trim();
  // These stock video outros appeared in recordings of unrelated questions.
  const subscriptionOutro = /^(?:(?:cac ban|moi nguoi)\s+)?(?:hay\s+)?(?:subscribe|dang ky)\s+(?:cho\s+)?kenh\b.*\b(?:la la school|de khong bo lo (?:nhung |cac )?video|de ung ho kenh cua minh)\b/;
  const farewellOutro = /^(?:cam on (?:cac ban|moi nguoi) da theo doi (?:va )?hen gap lai(?: (?:trong|o) (?:nhung |cac )?video tiep theo)?|hen gap lai (?:cac ban|moi nguoi) (?:trong|o) (?:nhung |cac )?video tiep theo)$/;
  if (!phrase || subscriptionOutro.test(phrase) || farewellOutro.test(phrase)) {
    return respond("", repeatRequest);
  }
  if (/^(?:cho (?:minh|toi) hoi )?(?:hom nay (?:la )?thu may|thu may roi)(?: vay| roi| nhi| a)?$/.test(phrase)) {
    return respond(heard, "Hôm nay là " + vietnamWeekday.format(new Date()).toLocaleLowerCase("vi") + ".",
      "none", "default", v2 ? { remember: true } : undefined);
  }
  if (/^(?:kiem tra lo(?:a)?|thu lo(?:a)?(?: chuan)?)(?: di| nhe| giup minh)?$/.test(phrase)) {
    return respond(heard, "Mẫu kiểm tra loa. Bạn sẽ nghe đếm một, hai, ba bằng tiếng Anh.");
  }
  if (v2) {
    const context = readMotion(motionHeader) as Record<string, unknown> | null;
    let reply;
    if (/^(?:xin chao|chao (?:ban|brain|xe)|hello)$/.test(phrase)) reply = "Chào bạn. Bạn muốn hỏi gì?";
    if (/^(?:bay gio may gio|gio la may gio|may gio roi)$/.test(phrase)) {
      const time = new Intl.DateTimeFormat("vi-VN", { timeZone: vietnamTimeZone,
        hour: "numeric", minute: "2-digit", hourCycle: "h23" }).format(new Date());
      reply = "Bây giờ là " + time.replace(":", " giờ ") + " phút.";
    }
    if (/^(?:huong dan|co the noi lenh gi|cac lenh ho tro)$/.test(phrase))
      reply = "Bạn có thể nói tiến, lùi, quẹo trái, quẹo phải hoặc dừng. Ví dụ, tiến trong một giây.";
    if (/^(?:motion co ket noi khong|trang thai motion|ga hien tai)$/.test(phrase)) {
      reply = "Mình chưa có trạng thái Motion mới.";
      if (context?.motion_fresh === true) {
        if (phrase !== "ga hien tai") reply = "Brain đang nhận trạng thái từ Motion.";
        else if (typeof context.speed === "number" && Number.isInteger(context.speed) &&
                 context.speed >= 0 && context.speed <= 100) reply = "Motion báo mức điều khiển " + context.speed + "%, chưa có số ga gốc.";
      }
    }
    if (/^(?:wifi the nao|trang thai wifi|brain co san sang khong)$/.test(phrase))
      reply = "Brain vừa kết nối được dịch vụ giọng nói.";
    if (/^(?:am luong hien tai|loa dang bao nhieu)$/.test(phrase) &&
        typeof context?.volume === "number" && Number.isInteger(context.volume) &&
        context.volume >= 0 && context.volume <= 100)
      reply = "Mức âm lượng cài đặt là " + context.volume + "%.";
    if (reply) return respond(heard, reply, "none", "default", { remember: true });
  }
}

function respond(heard: string, reply: string, action = "none", speedMode = "default", fields?: object): Response {
  return Response.json({
    heard,
    action,
    speed_mode: ["max", "faster", "slower"].includes(speedMode) ? speedMode : "default",
    reply: reply.trim().slice(0, 350),
    ...fields,
  }, { headers: { "cache-control": "no-store" } });
}

function fail(status: number, error: string): Response {
  return Response.json({ error }, { status, headers: { "cache-control": "no-store" } });
}
