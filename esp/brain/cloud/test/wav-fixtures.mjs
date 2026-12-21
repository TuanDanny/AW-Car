import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

export function pcmFixture(kind, sampleRate = 16000, frames = sampleRate / 4, channels = 1) {
  const wav = Buffer.alloc(44 + frames * channels * 2);
  wav.write("RIFF", 0);
  wav.writeUInt32LE(wav.length - 8, 4);
  wav.write("WAVEfmt ", 8);
  wav.writeUInt32LE(16, 16);
  wav.writeUInt16LE(1, 20);
  wav.writeUInt16LE(channels, 22);
  wav.writeUInt32LE(sampleRate, 24);
  wav.writeUInt32LE(sampleRate * channels * 2, 28);
  wav.writeUInt16LE(channels * 2, 32);
  wav.writeUInt16LE(16, 34);
  wav.write("data", 36);
  wav.writeUInt32LE(frames * channels * 2, 40);
  let random = 42;
  for (let frame = 0; frame < frames; frame++) {
    random = (Math.imul(1664525, random) + 1013904223) >>> 0;
    const sample = {
      silence: 0,
      dc: 1000,
      noise: (random >>> 24) - 128,
      tone: Math.round(2048 * Math.sin(frame * 440 * 2 * Math.PI / sampleRate)),
    }[kind];
    for (let channel = 0; channel < channels; channel++) {
      wav.writeInt16LE(sample, 44 + (frame * channels + channel) * 2);
    }
  }
  return wav;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const output = process.argv[2];
  if (!output) throw new Error("Usage: node cloud/test/wav-fixtures.mjs <output-directory>");
  mkdirSync(output, { recursive: true });
  for (const kind of ["silence", "dc", "noise", "tone"]) {
    writeFileSync(join(output, kind + ".wav"), pcmFixture(kind), { flag: "wx" });
  }
}
