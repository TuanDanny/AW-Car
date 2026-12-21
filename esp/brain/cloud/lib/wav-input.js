export const maxWavBytes = 44 + 16000 * 2 * 8;

// Read incrementally so a missing or inaccurate Content-Length cannot bypass the limit.
export async function readBoundedBody(stream, limit, signal) {
  signal?.throwIfAborted();
  const reader = stream.getReader();
  const cancel = () => { void reader.cancel().catch(() => {}); };
  signal?.addEventListener("abort", cancel, { once: true });
  const chunks = [];
  let size = 0;
  try {
    for (;;) {
      const { done, value } = await reader.read();
      signal?.throwIfAborted();
      if (done) return Buffer.concat(chunks, size);
      size += value.byteLength;
      if (size > limit) {
        cancel();
        return null;
      }
      chunks.push(value);
    }
  } finally {
    signal?.removeEventListener("abort", cancel);
    reader.releaseLock();
  }
}

export function parsePcmWav(wav) {
  if (wav.length < 44 || wav.toString("ascii", 0, 4) !== "RIFF" ||
      wav.toString("ascii", 8, 12) !== "WAVE" ||
      wav.readUInt32LE(4) !== wav.length - 8) return undefined;

  let format;
  let data;
  let offset = 12;
  while (offset + 8 <= wav.length) {
    const name = wav.toString("ascii", offset, offset + 4);
    const size = wav.readUInt32LE(offset + 4);
    const start = offset + 8;
    const end = start + size;
    offset = end + (size & 1);
    if (offset > wav.length) return undefined;
    if (name === "fmt ") {
      if (format || size < 16 || wav.readUInt16LE(start) !== 1) return undefined;
      const channels = wav.readUInt16LE(start + 2);
      const sampleRate = wav.readUInt32LE(start + 4);
      const bytesPerFrame = channels * 2;
      if (channels < 1 || channels > 2 || sampleRate < 8000 || sampleRate > 48000 ||
          wav.readUInt16LE(start + 14) !== 16 ||
          wav.readUInt16LE(start + 12) !== bytesPerFrame ||
          wav.readUInt32LE(start + 8) !== sampleRate * bytesPerFrame) return undefined;
      format = { channels, sampleRate, bytesPerFrame };
    } else if (name === "data") {
      if (data || size === 0) return undefined;
      data = wav.subarray(start, end);
    }
  }
  if (!format || !data || offset !== wav.length || data.length % format.bytesPerFrame) return undefined;
  return { ...format, data, frames: data.length / format.bytesPerFrame };
}

export function quietPcm(wav) {
  const { channels, data, sampleRate, frames } = wav;
  const min = Array(channels).fill(32767);
  const max = Array(channels).fill(-32768);
  if (frames < sampleRate / 10) return true;
  for (let i = 0; i < data.length; i += 2) {
    const channel = (i / 2) % channels;
    const sample = data.readInt16LE(i);
    min[channel] = Math.min(min[channel], sample);
    max[channel] = Math.max(max[channel], sample);
    if (max[channel] - min[channel] > 32) return false;
  }
  return true;
}
