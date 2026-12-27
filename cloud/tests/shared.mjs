// Made-up data for the cloud checks. The examples come from the protocol page.
import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { readFileSync } from "node:fs";

const page = readFileSync(new URL("../../docs/protocol.md", import.meta.url), "utf8");
export function example(name) {
  const found = page.match(new RegExp(`<!-- example: ${name} -->\\s*\`\`\`json\\n([^]*?)\`\`\``));
  assert(found, "No example named " + name);
  return JSON.parse(found[1]);
}
/** Copies of an example, each with one extra field in a different object. */
export function withExtras(data) {
  const copies = [];
  const walk = (node, path) => {
    if (typeof node !== "object" || node === null) return;
    if (!Array.isArray(node)) {
      const copy = structuredClone(data);
      path.reduce((at, key) => at[key], copy).latitude = 40.1;
      copies.push(copy);
    }
    for (const key of Object.keys(node)) walk(node[key], [...path, key]);
  };
  walk(data, []);
  return copies;
}
const HEADER = Buffer.from(page.match(/`(52494646[0-9a-f]+)`/)[1], "hex");
export function chirp(tone = 0.4) {
  const clip = Buffer.alloc(192044);
  HEADER.copy(clip);
  for (let n = 0; n < 96000; n++) clip.writeInt16LE(Math.round(6000 * Math.sin(n * tone)), 44 + n * 2);
  return clip;
}
export const digest = (data) => createHash("sha256").update(data).digest("hex");
export const newId = () => digest(String(Math.random())).slice(0, 32);
