// The functions with made-up settings and a made-up database, without Docker.
// node --test cloud/tests/functions.test.mjs
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";
import { example } from "./shared.mjs";

const settings = { SUPABASE_URL: "http://service.test", SUPABASE_SECRET_KEY: "sb_secret_made_up" };
let handler, waiting, asked, answers;
globalThis.Deno = { env: { get: (name) => settings[name] }, serve: (work) => (handler = work) };
globalThis.EdgeRuntime = { waitUntil: (work) => waiting.push(work) };
globalThis.fetch = async (address, init) => {
  const path = new URL(address).pathname;
  const body = JSON.parse(init.body);
  asked.push([path, body]);
  const answer = Object.entries(answers).find(([end]) => path.endsWith(end))?.[1] ?? null;
  const made = typeof answer === "function" ? answer(body) : answer;
  return made instanceof Response ? made : Response.json(made);
};
const load = async (name) => {
  await import(`../supabase/functions/${name}/index.ts`);
  return handler;
};
const box = await load("box");
const signIn = await load("sign-in");
console.error = () => {};

const post = (work, path, body, headers = {}) =>
  work(new Request("http://false.test" + path, { method: "POST", headers: { "Content-Type": "application/json", ...headers }, body: JSON.stringify(body) }));
const hello = () => post(box, "/box/v1/box/hello", example("hello"));
const start = (headers) => post(box, "/box/v1/link/start", { v: 1 }, headers);
const ask = async (headers) => {
  const reply = await post(signIn, "/sign-in", { v: 1, email: "anna@example.com" }, headers);
  await Promise.all(waiting);
  return reply;
};
const sent = (end) => asked.filter(([path]) => path.endsWith(end)).map(([, body]) => body);
const unavailable = async (reply) => {
  assert.equal(reply.status, 503);
  assert.equal((await reply.json()).error.code, "unavailable");
};

beforeEach(() => {
  [waiting, asked, answers] = [[], [], {}];
  Object.assign(settings, { SERVICE_HOST: "sharing.example.org", HASH_KEY: "k".repeat(32), SENDER_HEADER: "x-sender" });
});

test("without a usable SERVICE_HOST there is no proof", async () => {
  answers["/box_hash"] = "ea866a757e4c38babfa8127cbe9a409d3e1f93a00ff1488ff735fcf917afffd0";
  assert.deepEqual(await (await hello()).json(), example("hello-reply"));
  for (const host of [undefined, "", "Sharing.example.org", "https://sharing.example.org", "a.example, b.example"]) {
    settings.SERVICE_HOST = host;
    await unavailable(await hello());
  }
});

test("without a usable HASH_KEY no code is given out", async () => {
  for (const key of [undefined, "", "short"]) {
    settings.HASH_KEY = key;
    await unavailable(await start({ "X-Sender": "203.0.113.7" }));
    await unavailable(await ask({ "X-Sender": "203.0.113.7" }));
    assert.deepEqual(asked, []);
  }
});

test("requests without a usable sender address share one limit", async () => {
  const bad = [{}, { "X-Sender": "203.0.113.7, 198.51.100.1" }, { "X-Sender": "unknown" }];
  for (const headers of [...bad, { "X-Sender": "203.0.113.7" }]) {
    assert.equal((await start(headers)).status, 200);
    assert.equal((await ask(headers)).status, 200);
  }
  for (const senders of [sent("/box_link_start").map((x) => x.sender), sent("/count_ask").map((x) => x.sender)]) {
    assert.equal(senders.length, 4);
    for (const sender of senders) assert.match(sender, /^\\x[0-9a-f]{64}$/);
    assert.equal(new Set(senders.slice(0, 3)).size, 1);
    assert.notEqual(senders[0], senders[3]);
  }
  // Without the setting nobody is told apart, as the README says.
  settings.SENDER_HEADER = undefined;
  await start({ "X-Sender": "203.0.113.7" });
  assert.equal(sent("/box_link_start").at(-1).sender, null);
});

test("a code that could not be sent does not block the next one", async () => {
  const lost = () => {
    throw new TypeError("The network is down");
  };
  let live = false;
  answers["/claim_code"] = () => !live && (live = true);
  answers["/release_code"] = () => ((live = false), null);
  for (const [path, answer] of [["/auth/v1/otp", lost], ["/auth/v1/admin/users", lost], ["/auth/v1/otp", () => new Response(null, { status: 500 })]]) {
    answers[path] = answer;
    assert.equal((await ask()).status, 200);
    assert.equal(live, false, path);
    delete answers[path];
  }
  assert.equal((await ask()).status, 200);
  assert.equal(live, true);
  // A refused claim belongs to a code that still works, so it is left alone.
  const before = sent("/release_code").length;
  await ask();
  answers["/claim_code"] = lost;
  await ask();
  assert.equal(sent("/release_code").length, before);
});
