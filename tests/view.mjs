// Browser checks for the paired home page and the sharing site.
// Everything is simulated: a made-up box, a made-up service, one synthetic chirp.
// Requires @playwright/test and Python. Run with `node tests/view.mjs`.
import assert from "node:assert/strict";
import { execFileSync, spawnSync } from "node:child_process";
import { createHash, createHmac } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { extname, join } from "node:path";
import { fileURLToPath } from "node:url";

const { chromium, expect } = createRequire(import.meta.url)("@playwright/test");
const repo = fileURLToPath(new URL("..", import.meta.url));
const at = (...parts) => join(repo, ...parts);
const shots = process.env.VIEW_SCREENSHOTS;

// The protocol page holds the only copy of the shared examples and test values.
const protocol = readFileSync(at("docs/protocol.md"), "utf8");
const example = (name) => {
  const found = protocol.match(new RegExp(`<!-- example: ${name} -->\\s*\`\`\`json\\n([^]*?)\`\`\``));
  assert(found, "No example named " + name);
  return JSON.parse(found[1]);
};
const CARD = protocol.match(/\| Card code \| `([^`]+)`/)[1];
const PROOF = protocol.match(/\| Proof \| `([^`]+)`/)[1];
const NONCE = protocol.match(/\| Nonce \| `([^`]+)`/)[1];
const HEADER = Buffer.from(protocol.match(/`(52494646[0-9a-f]+)`/)[1], "hex");
const chirp = Buffer.concat([HEADER, Buffer.alloc(192000)]);
for (let n = 0; n < 96000; n++)
  chirp.writeInt16LE(Math.round(6000 * Math.sin(n * (0.4 + 0.2 * Math.sin(n / 3000)))), 44 + n * 2);

const { sha256, hmac, hex } = await import("../web/view/sha256.js");
let tests = 0;
const only = process.env.VIEW_ONLY;
async function check(name, work) {
  if (only && !name.includes(only)) return;
  const start = performance.now();
  await work();
  tests++;
  console.log(`ok - ${name} (${((performance.now() - start) / 1000).toFixed(1)} s)`);
}
// Each check has its own browser context, so a few can share one browser.
const waiting = [];
const later = (name, work) => waiting.push(() => check(name, work));
async function runAll(lanes) {
  await Promise.all(
    Array.from({ length: lanes }, async () => {
      while (waiting.length) await waiting.shift()();
    }),
  );
}

await check("SHA-256 and HMAC match the published values", () => {
  // FIPS 180-4 examples, then RFC 4231 cases 1, 2, 3 and 6.
  const digests = [
    ["", "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"],
    ["abc", "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"],
    ["abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq", "248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1"],
    ["a".repeat(1000000), "cdc76e5c9914fb9281a1c7e284d73e67f1809a48a497200e046d39ccc7112cd0"],
  ];
  for (const [text, digest] of digests) assert.equal(hex(sha256(text)), digest);
  const fill = (byte, count) => new Uint8Array(count).fill(byte);
  const macs = [
    [fill(0x0b, 20), "Hi There", "b0344c61d8db38535ca8afceaf0bf12b881dc200c9833da726e9376c2e32cff7"],
    ["Jefe", "what do ya want for nothing?", "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"],
    [fill(0xaa, 20), fill(0xdd, 50), "773ea91e36800e46854db8ebd09181a72959098b3ef8c122d9635514ced565fe"],
    [fill(0xaa, 131), "Test Using Larger Than Block-Size Key - Hash Key First", "60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54"],
  ];
  for (const [key, text, mac] of macs) assert.equal(hex(hmac(key, text)), mac);
  assert.equal(hex(hmac(CARD.replaceAll("-", ""), ["yc-home-1", "pair-owner", NONCE, "Kitchen tablet"].join("\n"))), PROOF);
  for (let n = 0; n < 200; n++) {
    const data = Buffer.alloc(n, n);
    assert.equal(hex(sha256(data)), createHash("sha256").update(data).digest("hex"));
  }
});

const HOME = "http://192.168.7.20:8780";
const SITE = "https://sharing.test";
const SERVICE = "https://service.test";
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".jpg": "image/jpeg" };
// The rules this page needs. The home door must send nothing looser.
const HOME_RULES =
  "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'";

const dist = mkdtempSync(join(tmpdir(), "yard-chorus-site-"));
const make = (...args) => spawnSync("python3", [at("cloud/site/build.py"), "--out", dist, ...args], { encoding: "utf8" });

await check("The site is built with the publishable key only", () => {
  const old = (role) => `eyJhbGciOiJIUzI1NiJ9.${Buffer.from(JSON.stringify({ role })).toString("base64url")}.c2ln`;
  for (const key of ["sb_secret_example", old("service_role"), "anything"])
    assert.notEqual(make("--service", SERVICE, "--key", key).status, 0, "Built with " + key);
  for (const service of ["http://service.test", SERVICE + "/path", "https://a.test; script-src *"])
    assert.notEqual(make("--service", service, "--key", "sb_publishable_x").status, 0, "Built with " + service);
  assert.equal(make("--service", SERVICE, "--key", old("anon")).status, 0);
});
execFileSync("python3", [at("cloud/site/build.py"), "--out", dist, "--service", SERVICE, "--key", "sb_publishable_example"]);
const siteRules = Object.fromEntries(
  JSON.parse(readFileSync(join(dist, "vercel.json"))).headers[0].headers.map((h) => [h.key, h.value]),
);

const browser = await chromium.launch({
  channel: process.env.BROWSER_CHANNEL,
  args: ["--mute-audio"],
});

/** Opens a page whose every request is recorded and answered here. */
async function open({ width = 390, height = 800, answer, clock = true, init } = {}) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: "reduce" });
  const page = await context.newPage();
  page.setDefaultTimeout(5000);
  const problems = [];
  const requests = [];
  page.on("pageerror", (error) => problems.push(error.message));
  page.on("console", (line) => {
    // Refused requests are part of these checks. Anything else is a mistake.
    if (line.type() === "error" && !/Failed to load resource/.test(line.text())) problems.push(line.text());
  });
  if (init) await page.addInitScript(init);
  if (clock) await page.clock.install({ time: new Date("2026-06-01T12:00:00Z") });
  await context.route("**/*", async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    requests.push({
      method: request.method(),
      url: request.url(),
      path: url.pathname,
      origin: url.origin,
      headers: request.headers(),
      body: request.postData() ?? "",
    });
    if (![HOME, SITE, SERVICE].includes(url.origin)) {
      problems.push("Request to another site: " + url.origin);
      return route.abort();
    }
    const reply = await answer({ request, url, body: request.postData() ? request.postDataJSON() : null });
    if (reply) return route.fulfill(reply);
    const folder = url.origin === HOME ? null : dist;
    let name = url.pathname === "/" ? "/index.html" : url.pathname;
    if (name === "/link") name = "/link.html";
    const shared = /^\/guide(\.js|\/)/.test(name);
    const path = folder ? join(folder, name) : at(shared ? "web" : "web/view", name);
    return route.fulfill({
      body: readFileSync(path),
      contentType: TYPES[extname(path)],
      headers: folder ? siteRules : { "Content-Security-Policy": HOME_RULES },
    });
  });
  const press = async (target) => {
    // Reaches the control the way someone without a pointer would.
    await expect(target).toBeVisible();
    for (let n = 0; n < 200; n++) {
      if (await target.evaluate((node) => node === document.activeElement)) {
        await page.keyboard.press("Enter");
        return;
      }
      await page.keyboard.press("Tab");
    }
    throw new Error("Not reachable by keyboard: " + target);
  };
  return {
    page,
    requests,
    problems,
    press,
    button: (name, exact = true) => page.getByRole("button", { name, exact }),
    async close() {
      assert.deepEqual(problems, []);
      await context.close();
    },
  };
}
const fail = (status, code, wait) => ({
  status,
  json: { v: 1, error: { code, ...(wait ? { retry_after_s: wait } : {}) } },
});
const ID = (n) => createHash("sha256").update("sighting " + n).digest("hex").slice(0, 32);

/** A made-up box that follows the protocol's home part. */
function box() {
  const state = {
    paired: true,
    role: "owner",
    feed: example("feed"),
    settings: example("settings"),
    clip: chirp,
    actions: [],
    pairs: [],
    clips: 0,
    down: false,
    nonce: 0,
    nonces: new Set(),
  };
  state.settings.sharing = { state: "off", clips: "off", waiting: 0 };
  const act = ({ action, arg }) => {
    const s = state.settings;
    if (action === "pair-owner") Object.assign(state, { paired: true, role: "owner" });
    if (action === "add-viewer") return { v: 1, code: "40718236", expires_s: 600 };
    if (action === "remove-device") s.devices = s.devices.filter((d) => String(d.device) !== arg);
    if (action === "remove-all") state.role = null;
    if (action === "home-clips") s.home_clips = arg === "on";
    if (action === "near-screen") s.near_screen = arg === "on";
    if (action === "share" && arg === "on") {
      const { user_code, verify_url, expires_s } = example("link-start-reply");
      s.sharing = { state: "linking", clips: "off", user_code, verify_url, expires_s };
      return { v: 1, user_code, verify_url, expires_s };
    }
    if ((action === "share" && arg === "off") || action === "share-erase") s.sharing = { state: "off", clips: "off" };
    if (action === "share-confirm") s.sharing = { ...example("settings").sharing };
    if (action === "share-clips") s.sharing.clips = arg === "off" ? "off" : "on";
    return null;
  };
  state.answer = async ({ request, url, body }) => {
    if (url.origin !== HOME || !url.pathname.startsWith("/v1/")) return null;
    if (state.down) return fail(503, "unavailable");
    const what = request.method() + " " + url.pathname;
    if (what === "GET /v1/status") return { json: { v: 1, pairing: state.paired ? "paired" : "setup" } };
    if (what === "POST /v1/challenge") {
      const nonce = state.nonce++ ? ID("nonce" + state.nonce) : NONCE;
      state.nonces.add(nonce);
      return { json: { v: 1, nonce, expires_s: 60 } };
    }
    if (what === "POST /v1/pair") {
      state.pairs.push(body);
      if (body.code !== "40718236") return fail(401, "bad_proof");
      state.role = "viewer";
      return { status: 204 };
    }
    if (what === "POST /v1/owner") {
      const right = createHmac("sha256", CARD.replaceAll("-", ""))
        .update(["yc-home-1", body.action, body.nonce, body.arg].join("\n"))
        .digest("hex");
      if (!state.nonces.delete(body.nonce) || body.proof !== right) return fail(401, "bad_proof");
      state.actions.push(body);
      const reply = act(body);
      return reply ? { json: reply } : { status: 204 };
    }
    if (!state.role) return fail(401, "not_paired");
    if (what === "GET /v1/feed") return { json: state.feed };
    if (what === "GET /v1/listening") return fail(403, "not_allowed"); // as when started by hand
    if (what === "GET /v1/settings") return state.role === "owner" ? { json: state.settings } : fail(403, "not_allowed");
    if (what === "DELETE /v1/pass") {
      state.role = null;
      return { status: 204 };
    }
    if (url.pathname.startsWith("/v1/clips/")) {
      state.clips++;
      await state.hold;
      if (state.busy) return fail(429, "slow_down", 20);
      return { body: state.clip, contentType: "audio/wav" };
    }
    return fail(404, "not_found");
  };
  return state;
}

try {
  later("The example feed is drawn with ages from the station's clock", async () => {
    const station = box();
    // This device believes it is 2001. The ages must not change.
    const init = () => {
      const Real = Date;
      globalThis.Date = class extends Real {
        constructor(...args) {
          super(...(args.length ? args : [980000000000]));
        }
        static now() {
          return 980000000000;
        }
      };
    };
    for (const wrong of [undefined, init]) {
      const t = await open({ answer: station.answer, clock: !wrong, init: wrong });
      await t.page.goto(HOME + "/");
      await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Garden");
      await expect(t.page.locator(".state")).toHaveText("Listening");
      await expect(t.page.locator(".hero h2")).toHaveText("Carolina Wren");
      await expect(t.page.locator(".name")).toHaveText(["Carolina Wren", "Northern Cardinal"]);
      await expect(t.page.locator(".age")).toHaveText(["Just now", "1 min ago"]);
      await expect(t.page.getByText("predictions from sound")).toBeVisible();
      await expect(t.page.locator(".credit")).toContainText("Reference photo: ");
      assert.equal(await t.page.evaluate(() => isSecureContext), false);
      await t.close();
    }
  });

  later("Names with HTML are shown as text", async () => {
    const station = box();
    const evil = '<img src=x onerror="document.title=1"><b>Wren</b>';
    station.feed.station.name = evil;
    station.feed.sightings[0].species = evil;
    station.feed.sightings[1].name = evil;
    station.feed.sightings[1].species = "__proto__";
    station.settings.devices[1].label = evil;
    station.settings.sharing = { state: "confirm", account_hint: evil, station_id: evil };
    const t = await open({ answer: station.answer });
    await t.page.goto(HOME + "/");
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText(evil);
    await expect(t.page.locator(".hero h2")).toHaveText(evil);
    await t.press(t.page.locator(".bird").nth(1));
    await expect(t.page.locator(".latin")).toHaveText(evil);
    await t.press(t.button("Settings"));
    await expect(t.page.locator(".plain li").nth(1)).toContainText(evil);
    await expect(t.page.locator("strong")).toHaveText(evil);
    assert.equal(await t.page.locator("b, img[src='x']").count(), 0);
    assert.equal(await t.page.title(), "Yard Chorus");
    await t.close();
  });

  later("A deleted sighting disappears and its sound is dropped", async () => {
    const station = box();
    const t = await open({ answer: station.answer });
    await t.page.goto(HOME + "/");
    await t.press(t.button("Play Northern Cardinal", false));
    await expect(t.button("Stop sound")).toBeVisible();
    assert.equal(station.clips, 1);
    // Playing it again uses the copy already here.
    await t.press(t.button("Stop sound"));
    await t.press(t.button("Play sound"));
    await expect(t.button("Stop sound")).toBeVisible();
    assert.equal(station.clips, 1);
    const [cardinal] = station.feed.sightings.splice(0, 1);
    await t.page.clock.runFor(5100);
    await expect(t.page.locator(".name")).toHaveText(["Carolina Wren"]);
    await expect(t.button("Stop sound")).toBeHidden();
    // If it could come back, the sound would have to be fetched again.
    station.feed.sightings.unshift(cardinal);
    await t.page.clock.runFor(5100);
    await t.press(t.button("Play Northern Cardinal", false));
    await expect(t.button("Stop sound")).toBeVisible();
    assert.equal(station.clips, 2);
    // Turning clips off removes every way to play and the copy as well.
    station.feed.clips_enabled = false;
    await t.page.clock.runFor(5100);
    await expect(t.page.getByRole("button", { name: /Play|Stop/ })).toHaveCount(0);
    station.feed.clips_enabled = true;
    // A clip deleted while it is on its way must not play.
    let release;
    station.hold = new Promise((resolve) => (release = resolve));
    await t.page.clock.runFor(5100);
    await t.press(t.button("Play Northern Cardinal", false));
    await expect(t.button("Loading…")).toBeVisible();
    station.feed.sightings[0].clip = "removed";
    await t.page.clock.runFor(5100);
    release();
    await expect(t.page.getByRole("button", { name: /Play|Stop|Loading/ })).toHaveCount(0);
    // A file that is not exactly a clip is refused.
    station.feed.sightings[0].clip = "ready";
    station.hold = null;
    station.clip = Buffer.concat([chirp, Buffer.alloc(2)]);
    await t.page.clock.runFor(5100);
    await t.press(t.button("Play Northern Cardinal", false));
    await expect(t.page.locator(".sound")).toHaveText("The sound could not be played.");
    station.busy = true;
    await t.press(t.button("Play sound"));
    await expect(t.page.locator(".sound")).toContainText("Wait a moment");
    await t.close();
  });

  later("The page asks at most every five seconds and stops while hidden", async () => {
    const station = box();
    const t = await open({ answer: station.answer });
    await t.page.goto(HOME + "/");
    await expect(t.page.locator(".name")).toHaveCount(2);
    const asked = () => t.requests.filter((r) => r.path === "/v1/feed").length;
    const start = asked();
    for (let n = 0; n < 20; n++) await t.page.clock.runFor(1000);
    assert(asked() - start >= 3 && asked() - start <= 4, "Asked " + (asked() - start));
    const hide = (hidden) =>
      t.page.evaluate((value) => {
        Object.defineProperty(document, "hidden", { configurable: true, value });
        document.dispatchEvent(new Event("visibilitychange"));
      }, hidden);
    await hide(true);
    await t.page.waitForTimeout(200); // let a request already on its way be counted
    const before = asked();
    await t.page.clock.runFor(60000);
    assert.equal(asked(), before);
    station.down = true;
    await hide(false);
    await expect(t.page.locator(".state")).toContainText("No connection. Last update 1 min ago");
    // The birds already here stay on the screen.
    await expect(t.page.locator(".name")).toHaveCount(2);
    await t.page.waitForTimeout(200);
    const failed = asked();
    await t.page.clock.runFor(9000);
    assert.equal(asked(), failed);
    await t.close();
  });

  later("The card code leaves the address and is never sent", async () => {
    const station = box();
    Object.assign(station, { paired: false, role: null });
    const t = await open({ answer: station.answer });
    await t.page.goto(HOME + "/#" + CARD);
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Set up your box");
    assert.equal(t.page.url(), HOME + "/");
    assert.equal(await t.page.evaluate(() => history.length), 2);
    await t.page.getByLabel("A name for this device").fill("Kitchen tablet");
    await t.press(t.button("Connect"));
    await expect(t.page.locator(".name")).toHaveCount(2);
    assert.deepEqual(station.actions, [example("owner-action")]);
    // The card is forgotten after pairing. A typed code works in lower case with look-alikes.
    await t.press(t.button("Settings"));
    await t.press(t.button("Pause while playing"));
    await t.page.getByRole("textbox", { name: "Card code" }).fill(" yc7k-3m9q t2rv-8xhd ");
    await t.page.keyboard.press("Enter");
    await expect(t.button("Stop pausing")).toBeVisible();
    // It is held for five minutes at most.
    await t.page.clock.runFor(5 * 60000 + 1000);
    await t.press(t.button("Stop pausing"));
    await expect(t.page.getByRole("textbox", { name: "Card code" })).toBeVisible();
    await t.page.getByRole("textbox", { name: "Card code" }).fill("0000-0000-0000-0000");
    await t.page.keyboard.press("Enter");
    await expect(t.page.locator(".error")).toContainText("did not match");
    const forms = [CARD, CARD.replaceAll("-", ""), "yc7k-3m9q t2rv-8xhd"].flatMap((code) => [
      code.toLowerCase(),
      encodeURIComponent(code).toLowerCase(),
      Buffer.from(code).toString("base64").toLowerCase(),
      Buffer.from(code).toString("hex"),
    ]);
    const sent = JSON.stringify(t.requests).toLowerCase();
    for (const form of forms) assert(!sent.includes(form), "The card code was sent");
    assert.deepEqual(
      await t.page.evaluate(() => [localStorage.length, sessionStorage.length, document.cookie]),
      [0, 0, ""],
    );
    await t.close();
  });

  later("A second screen joins with an eight-digit code and can only watch", async () => {
    const station = box();
    station.role = null;
    const t = await open({ answer: station.answer, width: 1280, height: 800 });
    await t.page.goto(HOME + "/#40718236");
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Connect this device");
    assert.equal(t.page.url(), HOME + "/");
    await t.page.getByLabel("A name for this device").fill("Living room tablet");
    await t.press(t.button("Connect"));
    await expect(t.page.locator(".name")).toHaveCount(2);
    assert.deepEqual(station.pairs, [example("pair")]);
    await t.press(t.button("Settings"));
    await expect(t.button("Pause listening")).toHaveCount(0);
    await expect(t.page.getByText("This device can watch and play sounds. Connect it")).toBeVisible();
    await t.press(t.button("Disconnect this device"));
    await t.press(t.button("Disconnect"));
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Connect this device");
    await t.page.getByLabel("Eight-digit code").fill("1111 2222");
    await t.page.getByLabel("A name for this device").fill("Phone");
    await t.press(t.button("Connect"));
    await expect(t.page.locator(".error")).not.toBeEmpty();
    await t.press(t.button("I have the card"));
    await expect(t.page.getByRole("textbox", { name: "Card code" })).toBeVisible();
    await t.close();
  });

  later("Every home setting works by keyboard", async () => {
    const station = box();
    const t = await open({ answer: station.answer });
    await t.page.goto(HOME + "/");
    await t.press(t.button("Settings"));
    await t.press(t.button("Add a screen"));
    await t.page.getByRole("textbox", { name: "Card code" }).fill(CARD);
    await t.page.keyboard.press("Enter");
    await expect(t.page.locator(".big")).toHaveText("4071 8236");
    // This drawing was read back once with a separate QR reader.
    const drawing = await t.page.locator(".qr path").getAttribute("d");
    if (process.env.VIEW_QR) await t.page.locator(".qr").screenshot({ path: process.env.VIEW_QR });
    assert.equal(createHash("sha256").update(drawing).digest("hex"), "376925f8b9ddc8f19cf9f7d3b448f67dcc42c5f54a3731f4e9aabb935901c673");
    await t.press(t.button("Done"));

    await t.press(t.button("Turn on sound at home"));
    await expect(t.page.getByRole("dialog")).toContainText("not encrypted");
    await expect(t.page.getByRole("dialog")).toContainText("voices");
    await t.page.keyboard.press("Escape");
    assert(!station.actions.some((a) => a.action === "home-clips"));
    await t.press(t.button("Turn on sound at home"));
    await t.press(t.button("Turn on"));
    await t.press(t.button("Turn off sound at home"));
    await expect(t.button("Turn on sound at home")).toBeVisible();
    await t.press(t.button("Pause while playing"));
    await t.press(t.button("Remove").nth(1));
    await t.press(t.page.getByRole("dialog").getByRole("button", { name: "Remove" }));
    await expect(t.page.locator(".plain li")).toHaveCount(1);

    await t.press(t.button("Turn on sharing"));
    await expect(t.page.getByRole("dialog")).toContainText("address or a surname");
    await t.press(t.page.getByRole("dialog").getByRole("button", { name: "Turn on sharing" }));
    await expect(t.page.locator(".big")).toHaveText(example("link-start-reply").user_code);
    const { station_id, account_hint } = example("link-poll-reply");
    station.settings.sharing = { state: "confirm", account_hint, station_id };
    await t.page.clock.runFor(5100);
    await expect(t.page.getByText("Nothing is sent until you confirm")).toBeVisible();
    await expect(t.page.locator("strong")).toHaveText(account_hint);
    await t.press(t.button("This is my account"));
    await t.press(t.button("Turn on sound clips"));
    const words = t.page.getByRole("dialog");
    for (const part of ["can contain the voices", "can miss voices", "not been tested on real ones", "save them and pass them on", "person who runs the service could hear", "7 days"])
      await expect(words).toContainText(part);
    await t.press(t.button("Share clips"));
    await t.press(t.button("Turn off sound clips"));
    await expect(t.page.locator(".error")).toContainText("clips already shared");
    await t.press(t.button("Turn off sharing"));
    await expect(t.button("Turn on sharing")).toBeVisible();
    station.settings.sharing = { ...example("settings").sharing };
    await t.press(t.button("Back to the birds"));
    await t.press(t.button("Settings"));
    await t.press(t.button("Stop and delete everything shared"));
    await t.press(t.button("Delete"));
    await t.page.getByRole("textbox", { name: "Card code" }).fill(CARD);
    await t.page.keyboard.press("Enter");
    await expect(t.button("Turn on sharing")).toBeVisible();
    await t.press(t.button("Remove every device"));
    await t.press(t.button("Remove all"));
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Connect this device");
    assert.deepEqual(
      station.actions.map((a) => [a.action, a.arg]),
      [
        ["add-viewer", ""],
        ["home-clips", "on"],
        ["home-clips", "off"],
        ["near-screen", "on"],
        ["remove-device", "2"],
        ["share", "on"],
        ["share-confirm", station_id],
        ["share-clips", "2026-12-draft-1"],
        ["share-clips", "off"],
        ["share", "off"],
        ["share-erase", ""],
        ["remove-all", ""],
      ],
    );
    await t.close();
  });

  later("Settings say why sharing stopped and what the box still keeps", async () => {
    const station = box();
    station.paired = true;
    station.role = "owner";
    const t = await open({ answer: station.answer });
    await t.page.goto(HOME + "/");
    const part = t.page.locator("#sharing");
    const show = async (change) => {
      station.settings.sharing = { ...example("settings").sharing, state: "off", account_hint: null, ...change };
      await t.press(t.button("Settings"));
    };
    const back = () => t.press(t.button("Back to the birds"));

    const { user_code, verify_url, expires_s } = example("link-start-reply");
    await show({ state: "linking", user_code, verify_url, expires_s });
    await expect(part.locator(".big")).toHaveText(user_code);
    await t.page.reload();
    await t.press(t.button("Settings"));
    await expect(part.locator(".big")).toHaveText(user_code);
    await expect(part.getByRole("link")).toHaveAttribute("href", verify_url);
    await back();
    const evil = "<b>Closing</b> on 1 June";
    await show({ state: "ended", problem: "sharing_ended", notice: evil });
    await expect(part.locator(".notice")).toHaveText("Message from the sharing service: " + evil);
    await expect(part.locator(".why")).toHaveText("The sharing service ended sharing for this box.");
    await expect(t.button("Turn off sharing")).toBeVisible();
    await expect(t.button("Stop and delete everything shared")).toHaveCount(0);
    await back();
    await show({ problem: "constructor" });
    await expect(part.locator(".why")).toHaveText("The sharing service refused something (constructor).");
    await back();
    await show({ state: "ended", problem: "update_needed", account_hint: "r…@example.com" });
    await expect(part.locator(".why")).toContainText("unless you turn sharing off");
    for (const name of ["Turn on sharing", "Turn off sharing", "Stop and delete everything shared"])
      await expect(t.button(name)).toBeVisible();
    await back();
    await show({ unsaved: true });
    await expect(part.locator(".why")).toContainText("could not save it yet");
    await back();
    await show({ problem: "not_saved" });
    await expect(part.locator(".why")).toContainText("started with sharing and sound clips off");
    await expect(part).toContainText("No birds or sounds are sent");
    await expect(part).not.toContainText("Nothing leaves your home");
    await back();
    await show({ problem: "not_saved", erasing: true });
    await expect(part.locator(".why")).toContainText("could not read or save its sharing settings");
    await expect(part).toContainText("still has to be done or confirmed");
    await expect(part).not.toContainText("Nothing leaves your home");
    await expect(part.getByRole("button")).toHaveCount(0);
    await back();
    await show({ erasing: true, problem: "update_needed" });
    await expect(part.locator(".why")).toContainText("until the box has an update");
    await back();
    await show({ erasing: true });
    await expect(part).toContainText("has not confirmed it yet");
    await expect(part.getByRole("button")).toHaveCount(0);
    await back();
    await show({ account_hint: "r…@example.com" });
    await expect(part).toContainText("Turning sharing on again needs a new code");
    await expect(t.button("Stop and delete everything shared")).toBeVisible();
    await back();
    await show({ state: "on", account_hint: "r…@example.com" });
    await expect(part).toContainText("keeps its key only so that you can delete everything later");
    await back();
    await show({});
    await expect(part).toContainText("Nothing leaves your home");
    await expect(part.getByRole("button")).toHaveCount(1);
    await t.close();
  });

  /** A made-up service with one box, seen by its owner or by an invited viewer. */
  function cloud(role) {
    const state = {
      calls: [],
      feed: example("feed"),
      role,
      token: "first",
      people: [{ email: "friend@example.com", invited: false }],
      gone: false,
    };
    const { station_id } = example("link-poll-reply");
    state.answer = async ({ request, url, body }) => {
      if (url.origin !== SERVICE) return null;
      const cors = { "Access-Control-Allow-Origin": SITE, "Access-Control-Allow-Headers": "*, authorization, apikey, content-type" };
      const say = (json, status = 200) => ({ status, json, headers: cors });
      if (request.method() === "OPTIONS") return { status: 204, headers: cors };
      const headers = request.headers();
      assert.equal(headers.apikey, "sb_publishable_example");
      const path = url.pathname;
      const note = () => state.calls.push([path.replace(/^.*\//, ""), body]);
      if (!/^\/(rest|storage)/.test(path)) note();
      const session = (token) => ({ access_token: token, refresh_token: "again", user: { email: "owner@example.com" } });
      if (path === "/functions/v1/sign-in") return say({ v: 1 });
      if (path === "/auth/v1/verify")
        return body.token === "123456" ? say(session("first")) : say({ code: 403, msg: "Token has expired or is invalid" }, 403);
      if (path === "/auth/v1/token") {
        state.token = "second";
        return say(session("second"));
      }
      if (headers.authorization !== "Bearer " + state.token) return say({ message: "JWT expired" }, 401);
      note();
      if (path === "/auth/v1/logout") return { status: 204, headers: cors };
      if (path.startsWith("/storage/")) {
        assert.equal(path, `/storage/v1/object/authenticated/clips/${station_id}/${state.feed.sightings[0].id}.wav`);
        return { body: chirp, contentType: "audio/wav", headers: cors };
      }
      const done = { status: 204, headers: cors };
      switch (path.replace("/rest/v1/rpc/", "")) {
        case "accept_invitations":
          return say(0);
        case "my_stations":
          return say(state.gone ? [] : [{ station_id, name: "Garden", role: state.role }]);
        case "feed":
          return state.gone ? say({ code: "PT404", message: "not_found" }, 404) : say(state.feed);
        case "people":
          return say(state.people);
        case "invite":
          state.people.push({ email: body.email, invited: true });
          return done;
        case "remove_person":
          state.people = state.people.filter((p) => p.email !== body.email);
          return done;
        case "delete_station":
          state.gone = true;
          return done;
        case "answer_link":
          return body.code === "BCDFGHJK" ? done : say({ code: "PT404", message: "not_found" }, 404);
        case "delete_clip":
        case "delete_clips":
        case "delete_sighting":
          return done;
      }
      throw new Error("Unexpected call: " + path);
    };
    return state;
  }
  async function signedIn(service, options = {}) {
    const t = await open({ answer: service.answer, ...options });
    await t.page.goto(SITE + (options.path ?? "/"));
    await t.page.getByLabel("Email address").fill(" Owner@Example.com ");
    await t.press(t.button("Email me a code"));
    await t.page.getByLabel("Six-digit code").fill("000000");
    await t.press(t.button("Sign in"));
    await expect(t.page.locator(".error")).not.toBeEmpty();
    await t.page.getByLabel("Six-digit code").fill("123 456");
    await t.press(t.button("Sign in"));
    return t;
  }

  later("The sharing site works by keyboard for an owner", async () => {
    const service = cloud("owner");
    const { station_id } = example("link-poll-reply");
    const t = await signedIn(service);
    await expect(t.page.locator(".name")).toHaveText(["Carolina Wren", "Northern Cardinal"]);
    await t.press(t.button("Play Northern Cardinal", false));
    await expect(t.button("Stop sound")).toBeVisible();
    // The service says the sign-in is old. It is renewed once, without a new code.
    service.token = "second";
    await t.press(t.button("Delete sound"));
    await t.press(t.button("Delete"));
    await expect(t.page.getByRole("button", { name: /Play|Stop/ })).toHaveCount(0);
    assert.equal(service.calls.filter(([name]) => name === "token").length, 1);
    await t.press(t.button("Delete sighting"));
    await t.press(t.button("Delete"));
    await expect(t.page.locator(".name")).toHaveText(["Carolina Wren"]);
    await t.press(t.button("People and deleting"));
    await expect(t.page.getByText("save them and pass them on")).toBeVisible();
    await t.page.getByLabel("Email address to invite").fill("Neighbor@example.com");
    await t.press(t.button("Invite"));
    await expect(t.page.locator(".plain li")).toHaveCount(2);
    await expect(t.page.locator(".plain li").nth(1)).toContainText("neighbor@example.com (invited)");
    await t.press(t.button("Remove").first());
    await t.press(t.page.getByRole("dialog").getByRole("button", { name: "Remove" }));
    await expect(t.page.locator(".plain li")).toHaveCount(1);
    await t.press(t.button("Delete all sound clips"));
    await t.press(t.button("Delete"));
    await expect(t.page.locator(".error").first()).toHaveText("All clips were deleted.");
    await t.press(t.button("Delete this box from the site"));
    await t.press(t.button("Delete"));
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("No boxes yet");
    const station = station_id;
    const sighting = example("feed").sightings[0].id;
    const deletes = service.calls.filter(([name]) => name.startsWith("delete") || name === "remove_person");
    assert.deepEqual(deletes, [
      ["delete_clip", { station, sighting }],
      ["delete_sighting", { station, sighting }],
      ["remove_person", { station, email: "friend@example.com" }],
      ["delete_clips", { station }],
      ["delete_station", { station }],
    ]);
    await t.press(t.button("Sign out"));
    await expect(t.page.getByLabel("Email address")).toBeVisible();
    assert.equal(await t.page.evaluate(() => localStorage.length), 0);
    await t.close();
  });

  later("A viewer on the sharing site has no owner controls", async () => {
    const service = cloud("viewer");
    const t = await signedIn(service, { width: 800, height: 1200 });
    await expect(t.page.locator(".name")).toHaveCount(2);
    await expect(t.page.getByRole("button", { name: /Delete|People/ })).toHaveCount(0);
    // A viewer who is removed loses the birds at the next request.
    service.gone = true;
    await t.page.clock.runFor(30100);
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("No boxes yet");
    await t.close();
  });

  later("A box's code is approved on the link page", async () => {
    const service = cloud("owner");
    const t = await signedIn(service, { path: "/link" });
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Link a box");
    await expect(t.page.getByText("signed in as owner@example.com")).toBeVisible();
    await t.page.getByRole("textbox", { name: "Code" }).fill("zzzz-zzzz");
    await t.press(t.button("Link this box"));
    await expect(t.page.locator(".error")).toContainText("not found");
    await t.page.getByRole("textbox", { name: "Code" }).fill("bcdf-ghjk");
    await t.press(t.button("Link this box"));
    await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("One step left");
    await t.close();
  });

  later("Phones and tablets fit, upright and sideways", async () => {
    const station = box();
    station.feed.sightings = Array.from({ length: 150 }, (_, n) => ({
      id: ID(n),
      at: station.feed.now - (150 - n) * 300,
      species: n % 3 ? "Cardinalis cardinalis" : "Troglodytes aedon parkmanii",
      name: n % 3 ? "Northern Cardinal" : "A bird with a remarkably long common name, northern form",
      clip: n % 2 ? "ready" : "none",
    }));
    for (const [width, height] of [[360, 740], [740, 360], [800, 1280], [1280, 800], [1024, 600]]) {
      const t = await open({ answer: station.answer, width, height });
      const fits = async (name) => {
        const wide = await t.page.evaluate(() => document.documentElement.scrollWidth);
        assert(wide <= width, `${name} is ${wide} wide at ${width}x${height}`);
        const small = await t.page.locator("button:visible").evaluateAll((all) =>
          all.map((b) => b.getBoundingClientRect()).filter((r) => r.height < 44 || r.width < 44).length,
        );
        assert.equal(small, 0, `${name} has small buttons at ${width}x${height}`);
        if (shots) await t.page.screenshot({ path: join(shots, `${name}-${width}x${height}.png`) });
      };
      await t.page.goto(HOME + "/");
      await expect(t.page.locator(".name")).toHaveCount(150);
      await t.page.locator(".hero img").evaluate((img) => img.hidden || img.decode());
      await fits("birds");
      await t.button("Settings").click();
      await expect(t.page.getByRole("heading", { level: 1 })).toHaveText("Settings");
      await fits("settings");
      await t.button("Turn on sharing").click();
      await fits("consent");
      await t.close();
    }
  });
  await runAll(Number(process.env.VIEW_LANES ?? 3));
} finally {
  await browser.close();
  rmSync(dist, { recursive: true, force: true });
}
console.log(`${tests} viewing checks passed`);
