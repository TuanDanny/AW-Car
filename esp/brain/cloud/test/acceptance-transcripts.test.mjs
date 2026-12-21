import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { parseVoiceIntent } from "../lib/voice-intents.js";

test("new handwritten transcript holdout", () => {
  const rows = readFileSync(new URL("./acceptance-transcripts.tsv", import.meta.url), "utf8")
    .trimEnd().split(/\r?\n/).slice(1);
  const results = { rows: rows.length, movement: 0, noMovement: 0 };
  for (const row of rows) {
    const [utterance, intent, action] = row.split("\t");
    const parsed = parseVoiceIntent(utterance);
    const actual = parsed?.kind === "drive" ? parsed.action : "none";
    assert.equal(actual, action, utterance);
    assert.equal(parsed?.kind ?? "", intent, utterance);
    if (action === "none") results.noMovement++;
    else results.movement++;
  }
  console.log(JSON.stringify(results));
});
