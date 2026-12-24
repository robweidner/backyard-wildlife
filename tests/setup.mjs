// The whole first setup in a browser, on a phone and on the box's own screen.
// The box is a pretend one from tools/setup.py: real pages, real setup code and a
// real home door, with a made-up microphone, model download and birds.
// Requires @playwright/test and Python. Run with `node tests/setup.mjs`.
// SETUP_SCREENSHOTS=FOLDER keeps a picture of each step.
import assert from "node:assert/strict";
import { execFileSync, spawn } from "node:child_process";
import { existsSync, mkdirSync, readFileSync } from "node:fs";
import http from "node:http";
import { createRequire } from "node:module";
import { join } from "node:path";
import { createInterface } from "node:readline";
import { fileURLToPath } from "node:url";

const { chromium, expect } = createRequire(import.meta.url)("@playwright/test");
const repo = fileURLToPath(new URL("..", import.meta.url));
const shots = process.env.SETUP_SCREENSHOTS;
if (shots) mkdirSync(shots, { recursive: true });
const PHONE = { width: 390, height: 844 };
const SCREEN = { width: 1280, height: 800 };
const FOUND = "Philadelphia, Pennsylvania, US";
const only = process.env.SETUP_ONLY;

/** Starts a pretend box and talks to it, one line at a time. */
async function startBox() {
  const run = spawn(process.env.PYTHON ?? "python3", ["-m", "tools.setup", "--machine"], { cwd: repo, stdio: ["pipe", "pipe", "inherit"] });
  const lines = createInterface({ input: run.stdout })[Symbol.asyncIterator]();
  const next = async () => {
    const late = new Promise((_, fail) => setTimeout(fail, 30000, Error("The pretend box did not answer")).unref());
    const { value, done } = await Promise.race([lines.next(), late]);
    assert(!done, "The pretend box stopped");
    return JSON.parse(value);
  };
  const ready = await next();
  assert.equal(ready.kind, "ready");
  const say = async (word) => {
    run.stdin.write(word + "\n");
    return next();
  };
  return {
    ...ready,
    say,
    opened: async () => (await say("opened")).times,
    shown: () => JSON.parse(readFileSync(join(ready.state, "screen.json"), "utf8")),
    file: (name) => readFileSync(join(ready.state, name), "utf8"),
    async end() {
      const last = await say("end");
      assert.deepEqual(last.outside, [], "Something tried to leave this computer");
    },
    kill: () => run.kill(),
  };
}

const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL, args: ["--mute-audio"] });
let tests = 0;
const waiting = [];
const later = (name, work) => waiting.push([name, work]);
async function check(name, work) {
  if (only && !name.includes(only)) return;
  const start = performance.now();
  const box = await startBox();
  const contexts = [];
  const errors = [];
  /** A separate device: its own cookies, and a list of everything it sends. */
  const device = async (viewport = PHONE, more = {}) => {
    const context = await browser.newContext({ viewport, reducedMotion: "reduce", timezoneId: "America/New_York", locale: "en-US", hasTouch: viewport === PHONE, ...more });
    contexts.push(context);
    const page = await context.newPage();
    page.setDefaultTimeout(8000);
    page.sent = [];
    page.on("pageerror", (error) => errors.push(error.message));
    page.on("request", (request) => {
      page.sent.push(request.url() + " " + (request.postData() ?? ""));
      if (!request.url().startsWith("file:") && new URL(request.url()).hostname !== "127.0.0.1") errors.push("Request to " + request.url());
    });
    return page;
  };
  try {
    await work(box, device);
    assert.deepEqual(errors, []);
    await box.end();
  } catch (error) {
    if (shots) for (const [n, context] of contexts.entries()) await context.pages()[0]?.screenshot({ path: join(shots, `failed-${tests}-${n}.png`), fullPage: true }).catch(() => {});
    error.message = name + ": " + error.message;
    throw error;
  } finally {
    await Promise.all(contexts.map((context) => context.close()));
    box.kill();
  }
  tests++;
  console.log(`ok - ${name} (${((performance.now() - start) / 1000).toFixed(1)} s)`);
}

/** Opens what the station wants on its screen through the launcher's own first page. */
async function openAsScreen(page, box) {
  const file = join(box.state, "screen.html");
  execFileSync(process.env.PYTHON ?? "python3", ["-c", "import sys; from pathlib import Path; from backyard import screen; f = Path(sys.argv[1]); f.write_bytes(screen.page(screen.wanted(f.parent)))", file], { cwd: repo });
  await page.goto("file://" + file);
}
const button = (page, name) => page.getByRole("button", { name, exact: true });
const title = (page, text) => expect(page.getByRole("heading", { level: 1, name: text, exact: true })).toBeVisible();
const scan = (page, box) => page.goto(box.home + "#" + box.card);
const PICTURES = "connect consent place place-found place-confirm model microphone microphone-test microphone-works finish done birds settings wrong-code no-clock no-microphone silent-microphone new-card not-saved both-cards same-name paused-watcher paused-birds".split(" ");
const shoot = async (page, name) => {
  if (!shots) return;
  await page.screenshot({ path: join(shots, `${String(PICTURES.indexOf(name) + 1).padStart(2, "0")}-${name}.png`), fullPage: true });
};
/** Nothing may stick out sideways, and every control must be big enough to tap. */
async function fits(page) {
  const wrong = await page.evaluate(() => {
    const out = [];
    if (document.documentElement.scrollWidth > innerWidth) out.push("The page scrolls sideways");
    for (const one of document.querySelectorAll("button, input:not([type=radio]), select, summary")) {
      const { width, height } = one.getBoundingClientRect();
      if (width && (height < 40 || width < 40)) out.push(`${one.textContent || one.name} is ${Math.round(width)} by ${Math.round(height)}`);
    }
    return out;
  });
  assert.deepEqual(wrong, []);
}

// How a person gives each answer: with a finger or mouse, or with keys only.
const tap = (page, name) => button(page, name).click();
async function keys(page, name) {
  const wanted = button(page, name);
  await expect(wanted).toBeEnabled();
  for (let n = 0; n < 60; n++) {
    if (await wanted.evaluate((node) => node === document.activeElement)) return page.keyboard.press("Enter");
    await page.keyboard.press("Tab");
  }
  throw Error("The keyboard cannot reach " + name);
}

/** Pauses from Settings, which must not ask for the card. */
async function pause(page) {
  await tap(page, "Pause listening");
  await expect(page.locator("dialog").getByText("someone needs the code from the box's card")).toBeVisible();
  await fits(page);
  await tap(page, "Pause");
  await expect(page.locator("main").getByText("Listening is paused. The microphone is off.")).toBeVisible();
  await expect(page.locator("dialog")).toHaveCount(0);
}
async function consent(page, press = tap) {
  await title(page, "Before it listens");
  await press(page, "Everyone here agrees");
}
async function place(page, press = tap, seen = async () => {}) {
  await title(page, "Where is the box?");
  await seen("place");
  if (press === keys) {
    for (let n = 0; n < 9 && !(await page.getByLabel("Town or US ZIP code").evaluate((node) => node === document.activeElement)); n++) await page.keyboard.press("Tab");
    await page.keyboard.type("Philadelphia, PA");
    await page.keyboard.press("Enter");
  } else {
    await page.getByLabel("Town or US ZIP code").fill("Philadelphia, PA");
    await press(page, "Find");
  }
  await expect(button(page, FOUND)).toBeVisible();
  await seen("place-found");
  await press(page, FOUND);
  await title(page, "Is this right?");
  await expect(page.getByText("Near " + FOUND)).toBeVisible();
  await expect(page.getByLabel("Time zone")).toHaveValue("America/New_York");
  await seen("place-confirm");
  await press(page, "Yes, this is right");
}
async function microphone(page, press = tap, seen = async () => {}) {
  await title(page, "Test the microphone");
  await expect(page.getByText("USB PnP Sound Device")).toBeVisible();
  await seen("microphone");
  await press(page, "Test microphone");
  await expect(page.getByText(/It hears you/)).toBeVisible();
  await seen("microphone-test");
  await expect(page.getByText("The microphone works. The test is over.")).toBeVisible();
  await seen("microphone-works");
  await press(page, "Use this microphone");
}
async function answers(page, press = tap, seen = async () => {}) {
  await seen("consent");
  await consent(page, press);
  await place(page, press, seen);
  await title(page, "Get the bird model");
  await seen("model");
  await press(page, "Agree and download");
  await microphone(page, press, seen);
  await title(page, "Almost done");
  await expect(button(page, "Finish and watch on phones")).toBeEnabled();
  await seen("finish");
}
const birds = (page) => expect(page.locator("#menu").getByRole("button", { name: "Settings" })).toBeVisible({ timeout: 15000 });

later("A phone sets up a box that has no screen", async (box, device) => {
  const page = await device();
  await scan(page, box);
  assert.equal(new URL(page.url()).hash, "", "The code stays in the address bar");
  await title(page, "Set up your box");
  await fits(page);
  await shoot(page, "connect");
  await tap(page, "Connect");
  await title(page, "Before it listens");
  assert.equal(await box.opened(), 0);
  await answers(page, tap, async (name) => {
    await fits(page);
    await shoot(page, name);
    if (!name.startsWith("microphone-") && name !== "finish") assert.equal(await box.opened(), 0, "The microphone opened too early");
  });
  assert.equal(await box.opened(), 1);
  await tap(page, "Finish and watch on phones");
  await title(page, "All done");
  await shoot(page, "done");
  await birds(page);
  await expect(page.getByText("Carolina Wren").first()).toBeVisible({ timeout: 15000 });
  await shoot(page, "birds");
  // The code itself never went over the network, in any form.
  const code = box.card.replaceAll("-", "");
  assert(!page.sent.some((line) => line.includes(code) || line.includes(box.card)));
  // Setup is over, and sharing and sound at home are still off.
  assert.equal(await page.evaluate(async () => (await fetch("/v1/setup")).status), 404);
  const now = await page.evaluate(async () => (await fetch("/v1/settings")).json());
  assert.deepEqual([now.home_clips, now.sharing.state, now.devices.length], [false, "off", 1]);
  const saved = JSON.parse(box.file("settings.json"));
  assert.deepEqual([saved.latitude, saved.longitude, saved.zone, saved.home, saved.ready], [40, -75.1, "America/New_York", true, true]);
  assert(!saved.clips && !saved.weather && !saved.bats);
  await tap(page, "Settings");
  await fits(page);
  await shoot(page, "settings");
});

later("The keyboard alone is enough, on a phone-sized page", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await title(page, "Set up your box");
  await keys(page, "Connect");
  await answers(page, keys);
  await keys(page, "Finish and watch on phones");
  await birds(page);
});

later("The keyboard alone is enough on the box's own screen", async (box, device) => {
  await box.say("screen");
  const page = await device(SCREEN);
  await page.goto(box.screen);
  await answers(page, keys, () => fits(page));
  await keys(page, "Finish without phones");
  await title(page, "All done");
  // The screen then shows the station's own display, and phones stay out.
  await expect.poll(() => box.shown().url ?? "").toMatch(/^http:\/\/127\.0\.0\.1:\d+\/#[\w-]{43}$/);
  await openAsScreen(page, box);
  await expect(button(page, "Settings")).toBeVisible();
  await expect(page.locator("#bird")).toHaveText(/Wren|Cardinal/, { timeout: 15000 });
  assert.equal(new URL(page.url()).hash, "");
  const [popup] = await Promise.all([page.context().waitForEvent("page"), tap(page, "Settings")]);
  await expect(popup.getByRole("heading", { level: 1 })).toBeVisible();
  assert.equal(await popup.evaluate(() => fetch("/v1/feed").then((r) => r.status)), 401, "The screen stayed connected");
  await Promise.all([popup.waitForEvent("close"), tap(popup, "Close")]);
});

later("The box's screen explains a missing microphone and offers Settings", async (box, device) => {
  await box.say("screen");
  const page = await device(SCREEN);
  await openAsScreen(page, box);
  await answers(page);
  await tap(page, "Finish and watch on phones");
  await expect.poll(() => box.shown().url ?? "").toMatch(/#[\w-]{43}$/);
  await box.say("unplug");
  await expect.poll(() => box.shown().title, { timeout: 15000 }).toBe("The microphone is not connected");
  await openAsScreen(page, box);
  await title(page, "The microphone is not connected");
  const [popup] = await Promise.all([page.context().waitForEvent("page"), page.getByRole("link", { name: "Settings" }).click()]);
  // The screen's own pass ended with setup, so here it needs the card like any device.
  await title(popup, "Connect with the card");
  await popup.getByRole("textbox", { name: "Card code" }).fill(box.card);
  await tap(popup, "Connect");
  await tap(popup, "Settings");
  await expect(popup.getByText("The microphone is not connected. Plug it back in")).toBeVisible();
});

later("The box's screen hands setup to one phone", async (box, device) => {
  await box.say("screen");
  const screen = await device(SCREEN);
  await screen.goto(box.screen);
  await title(screen, "Before it listens");
  await tap(screen, "Use a phone instead");
  await title(screen, "Scan this with your phone");
  await fits(screen);
  const lent = (await screen.locator(".big").textContent()).trim();
  assert.notEqual(lent, box.card);

  const phone = await device();
  await phone.goto(box.home + "#" + lent);
  await tap(phone, "Connect");
  await title(phone, "Before it listens");
  await title(screen, "Setup goes on on your phone");
  // A second phone cannot use the same code.
  const second = await device();
  await second.goto(box.home + "#" + lent);
  await tap(second, "Connect");
  await expect(second.getByText("That card code did not match")).toBeVisible();
  await answers(phone);
  await expect(phone.getByText("Take a photo of it")).toBeVisible();
  await tap(phone, "Finish and watch on phones");
  await birds(phone);
  // The lent code ended with setup: a change now needs the real card.
  await tap(phone, "Settings");
  await pause(phone);
  await tap(phone, "Turn listening on again");
  await phone.getByRole("textbox", { name: "Card code" }).fill(lent);
  await tap(phone, "Continue");
  await expect(phone.getByText("That card code did not match")).toBeVisible();
  await expect(phone.locator("#box").getByText("Listening is paused")).toBeVisible();
  await tap(phone, "Turn listening on again");
  await phone.getByRole("textbox", { name: "Card code" }).fill(box.card);
  await tap(phone, "Continue");
  await expect(phone.getByText("Listening is on.")).toBeVisible();
});

later("A touchscreen on the box brings its own keyboard", async (box, device) => {
  await box.say("screen");
  const page = await device(SCREEN, { hasTouch: true });
  await page.goto(box.screen);
  await consent(page);
  const board = page.locator("#keys");
  await expect(board).toBeHidden();
  const town = page.getByLabel("Town or US ZIP code");
  await town.tap();
  for (const key of ["1", "9", "1", "0", "4", "⌫", "3"]) await board.getByRole("button", { name: key, exact: true }).tap();
  await expect(town).toHaveValue("19103");
  await expect(town).toBeFocused();
  await board.getByRole("button", { name: "Enter" }).tap();
  await expect(button(page, FOUND)).toBeVisible();
  await expect(board).toBeHidden();
});

later("The printed card and the page draw the same picture", async (box, device) => {
  const page = await device();
  await page.goto(box.home);
  for (const text of ["http://yardchorus-ab12.local:8780/#YC7K3M9QT2RV8XHD", "http://192.168.100.200:8780/#40718236", "x"]) {
    const drawn = await page.evaluate(async (text) => (await import("/home.js")).qr(text).querySelector("path").getAttribute("d"), text);
    const printed = execFileSync(process.env.PYTHON ?? "python3", ["-c", "import sys; from backyard.card import path; print(path(sys.argv[1]))", text], { cwd: repo, encoding: "utf8" });
    assert.equal(printed.trim(), drawn);
  }
});

later("A wrong code is refused, and a used proof does not work again", async (box, device) => {
  const page = await device();
  await page.goto(box.home);
  await page.getByRole("textbox", { name: "Card code" }).fill("0000-0000-0000-0000");
  await tap(page, "Connect");
  await expect(page.getByText("That card code did not match")).toBeVisible();
  await fits(page);
  await shoot(page, "wrong-code");
  await page.getByRole("textbox", { name: "Card code" }).fill(box.card.toLowerCase());
  await tap(page, "Connect");
  await consent(page);
  await title(page, "Where is the box?");
  const used = page.sent.map((line) => line.split(" ").slice(1).join(" ")).filter((line) => line.includes('"proof"'));
  for (const body of used.slice(-2)) {
    const status = await page.evaluate(async (body) => (await fetch("/v1/owner", { method: "POST", headers: { "Content-Type": "application/json" }, body })).status, body);
    assert.equal(status, 401, "A used proof worked again");
  }
});

later("Another site cannot reach the box through the browser", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await title(page, "Before it listens");
  const body = page.sent.at(-1);
  assert(body);
  // The same browser, with the pass in its cookies, opens a page from elsewhere.
  const other = http.createServer((_, reply) => reply.end("<!doctype html><title>Elsewhere</title>")).listen(0, "127.0.0.1");
  await new Promise((done) => other.once("listening", done));
  try {
    const tab = await page.context().newPage();
    await tab.goto(`http://127.0.0.1:${other.address().port}/`);
    const seen = await tab.evaluate(async (home) => {
      const out = [];
      for (const [path, options] of [["v1/setup", { credentials: "include" }], ["v1/challenge", { method: "POST", credentials: "include" }]])
        out.push(await fetch(home + path, options).then(() => "readable", () => "blocked"));
      return out;
    }, box.home);
    assert.deepEqual(seen, ["blocked", "blocked"]);
    // Even without the browser's help, the box refuses another origin or name.
    const { port } = new URL(box.home);
    const ask = (method, path, headers) => new Promise((done, fail) => http.request({ host: "127.0.0.1", port, method, path, headers }, (r) => (r.resume(), done(r.statusCode))).on("error", fail).end());
    const host = "127.0.0.1:" + port;
    assert.equal(await ask("POST", "/v1/challenge", { host, origin: "http://elsewhere.test", "content-length": 0 }), 403);
    assert.equal(await ask("POST", "/v1/challenge", { host, "content-length": 0 }), 403);
    assert.equal(await ask("GET", "/v1/setup", { host: "elsewhere.test:" + port }), 403);
    assert.equal(await ask("GET", "/v1/setup", { host }), 401);
  } finally {
    other.close();
  }
});

later("A removed device is out at once, during setup and after it", async (box, device) => {
  const first = await device();
  await scan(first, box);
  await tap(first, "Connect");
  await title(first, "Before it listens");
  const second = await device();
  await second.goto(box.home + "#" + box.card);
  await second.getByLabel("A name for this device").fill("Second phone");
  await tap(second, "Connect");
  await answers(second);
  await second.evaluate(async () => (await fetch("/v1/pass", { method: "DELETE" })).status);
  await expect(second.getByRole("heading", { level: 1, name: "Connect this device" })).toBeVisible();
  assert.equal(await second.evaluate(async () => (await fetch("/v1/setup")).status), 401);
  await title(first, "Almost done");
  await tap(first, "Finish and watch on phones");
  await birds(first);
  // The owner can also remove a phone that was lost.
  await second.goto(box.home + "#" + box.card);
  // The page draws itself again for the scanned address. Type only after that.
  await title(second, "Connect with the card");
  await second.getByLabel("A name for this device").fill("Lost phone");
  await tap(second, "Connect");
  await birds(second);
  await tap(first, "Settings");
  await first.getByRole("listitem").filter({ hasText: "Lost phone" }).getByRole("button", { name: "Remove" }).click();
  await first.locator("dialog").getByRole("button", { name: "Remove" }).click();
  await first.getByRole("textbox", { name: "Card code" }).fill(box.card);
  await tap(first, "Continue");
  await expect(first.getByText("Lost phone")).toHaveCount(0);
  await expect(second.getByRole("heading", { level: 1, name: "Connect this device" })).toBeVisible({ timeout: 10000 });
});

later("Setup goes on at the same step after a closed page and a power cut", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await consent(page);
  await place(page);
  await title(page, "Get the bird model");
  await page.goto("about:blank");
  await box.say("restart");
  await page.goto(box.home);
  await title(page, "Get the bird model");
  await tap(page, "Agree and download");
  // The page forgot the card, so it asks for it once.
  await page.getByRole("textbox", { name: "Card code" }).fill(box.card);
  await tap(page, "Continue");
  await title(page, "Test the microphone");
  await box.say("restart");
  await microphone(page);
  await title(page, "Almost done");
  await tap(page, "Finish and watch on phones");
  await birds(page);
  await box.say("restart");
  await expect(page.getByText("Carolina Wren").first()).toBeVisible({ timeout: 20000 });
});

later("Trouble is explained: clock, microphone, silence and the download", async (box, device) => {
  await box.say("late");
  await box.say("unplug");
  await box.say("offline");
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await expect(page.getByText("still setting its clock")).toBeVisible();
  await tap(page, "Everyone here agrees");
  await expect(page.getByText("The box does not know the time yet")).toBeVisible();
  await shoot(page, "no-clock");
  await box.say("ontime");
  await tap(page, "Everyone here agrees");
  // A place without a listed town, by its numbers.
  await title(page, "Where is the box?");
  await page.getByLabel("Town or US ZIP code").fill("Nowhereatall");
  await tap(page, "Find");
  await expect(page.getByText("Nothing found")).toBeVisible();
  await page.getByText("Type coordinates instead").click();
  await page.getByLabel("Latitude", { exact: true }).fill("95");
  await page.getByLabel("Longitude", { exact: true }).fill("75");
  await tap(page, "Use these");
  await expect(page.getByText("Those numbers do not fit")).toBeVisible();
  await page.getByLabel("Latitude", { exact: true }).fill("40");
  await tap(page, "Use these");
  await title(page, "Is this right?");
  await tap(page, "Yes, this is right");
  await tap(page, "Agree and download");
  await expect(page.getByText("The download stopped")).toBeVisible();
  await expect(page.getByText("No microphone found")).toBeVisible();
  await fits(page);
  await shoot(page, "no-microphone");
  await box.say("online");
  await tap(page, "Try the download again");
  await box.say("plug");
  await box.say("quiet");
  await tap(page, "Test microphone");
  await expect(page.getByText("It heard almost nothing")).toBeVisible();
  await shoot(page, "silent-microphone");
  await box.say("loud");
  await tap(page, "Test again");
  await expect(page.getByText("The microphone works")).toBeVisible();
});

later("An owner can pause, change setup, replace the card and erase the box", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await answers(page);
  await tap(page, "Finish and watch on phones");
  await birds(page);
  const openSettings = async () => {
    await tap(page, "Settings");
    await title(page, "Settings");
  };
  const card = async (code) => {
    await page.getByRole("textbox", { name: "Card code" }).fill(code);
    await tap(page, "Continue");
  };
  await openSettings();
  await pause(page);
  await tap(page, "Turn listening on again");
  await card(box.card);
  await expect(page.getByText("Listening is on.")).toBeVisible();

  await tap(page, "Change setup");
  await page.locator("dialog").getByRole("button", { name: "Change setup" }).click();
  await title(page, "Almost done");
  await page.getByRole("button", { name: "Change place" }).click();
  await title(page, "Is this right?");
  await tap(page, "Yes, this is right");
  await expect(button(page, "Finish and watch on phones")).toBeEnabled();
  await tap(page, "Finish and watch on phones");
  await birds(page);

  await openSettings();
  await tap(page, "Make a new card code");
  await tap(page, "Make a new code");
  await card(box.card);
  await title(page, "Your new card");
  await fits(page);
  await shoot(page, "new-card");
  const fresh = (await page.locator(".big").textContent()).trim();
  assert.equal(box.file("card.code").trim(), fresh, "Both sides must work out the same code");
  assert(!page.sent.some((line) => line.includes(fresh.replaceAll("-", ""))));
  await tap(page, "I have saved it");
  await birds(page);

  await openSettings();
  await tap(page, "Erase this box");
  await tap(page, "Erase everything");
  await card(fresh);
  await title(page, "The box is erased");
  const last = (await page.locator(".big").textContent()).trim();
  assert.equal(box.file("card.code").trim(), last);
  await expect.poll(async () => page.evaluate(async () => (await (await fetch("/v1/status")).json()).pairing).catch(() => null), { timeout: 15000 }).toBe("setup");
  // The files go as soon as listening has ended.
  await expect.poll(() => ["settings.json", "history.json", "sighting.key", "erase.wanted"].filter((name) => existsSync(join(box.state, name)))).toEqual([]);
  // Neither older card opens it now.
  for (const old of [box.card, fresh]) {
    await page.goto("about:blank");
    await page.goto(box.home + "#" + old);
    await tap(page, "Connect");
    await expect(page.getByText("That card code did not match")).toBeVisible();
  }
});

later("A phone that can only watch pauses the box, and needs the card to start it", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await answers(page);
  await tap(page, "Finish and watch on phones");
  await birds(page);
  await tap(page, "Settings");
  await tap(page, "Add a screen");
  await page.getByRole("textbox", { name: "Card code" }).fill(box.card);
  await tap(page, "Continue");
  const code = (await page.locator("dialog .big").textContent()).replace(/\s/g, "");
  await tap(page, "Done");
  await tap(page, "Back to the birds");

  const watcher = await device();
  await watcher.goto(box.home + "#" + code);
  await watcher.getByLabel("A name for this device").fill("Hall tablet");
  await tap(watcher, "Connect");
  await birds(watcher);
  await expect(watcher.locator("#paused")).toBeHidden();
  await tap(watcher, "Settings");
  await expect(watcher.getByText("it can pause listening")).toBeVisible();
  const before = watcher.sent.length;
  await tap(watcher, "Pause listening");
  await tap(watcher, "Cancel");
  assert(!watcher.sent.slice(before).some((line) => line.includes("/v1/pause")));
  await pause(watcher);
  assert(existsSync(join(box.state, "PAUSE")));
  await fits(watcher);
  await shoot(watcher, "paused-watcher");
  await expect(button(watcher, "Turn listening on again")).toHaveCount(0);
  assert(!watcher.sent.some((line) => line.includes("/v1/owner")));
  // Both phones say it above the birds, and it goes when listening starts again.
  await tap(watcher, "Back to the birds");
  for (const one of [watcher, page]) await expect(one.locator("#paused")).toHaveText(/To start it again you need the code from the box's card. Paused by: Hall tablet\.$/, { timeout: 12000 });
  await fits(watcher);
  await shoot(watcher, "paused-birds");
  await tap(page, "Settings");
  await expect(page.locator("#paused")).toBeHidden();
  await expect(page.locator("#box").getByText("Paused by: Hall tablet.")).toBeVisible();
  await tap(page, "Turn listening on again");
  if (await page.locator("dialog").count()) {
    await page.getByRole("textbox", { name: "Card code" }).fill(box.card);
    await tap(page, "Continue");
  }
  await expect(page.getByText("Listening is on.")).toBeVisible();
  await expect(watcher.locator("#paused")).toBeHidden({ timeout: 12000 });
});

later("A full memory card is said, and nothing is lost by it", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await answers(page);
  await tap(page, "Finish and watch on phones");
  await birds(page);
  await tap(page, "Settings");
  await title(page, "Settings");
  await box.say("full");
  await pause(page);
  await expect(page.getByText("the box could not save it")).toBeVisible();
  assert(!existsSync(join(box.state, "PAUSE")));
  await fits(page);
  await shoot(page, "not-saved");
  // An erase that could not start: the page shows both ways on.
  await tap(page, "Erase this box");
  await tap(page, "Erase everything");
  await page.getByRole("textbox", { name: "Card code" }).fill(box.card);
  await tap(page, "Continue");
  await title(page, "Keep both cards for now");
  await expect(page.locator(".big")).toHaveText(/^\w{4}(-\w{4}){3}$/);
  assert.notEqual((await page.locator(".big").textContent()).trim(), box.card);
  assert.equal(box.file("card.code").trim(), box.card.trim());
  await fits(page);
  await shoot(page, "both-cards");
  await box.say("free");
});

later("Another device with the box's name is a warning", async (box, device) => {
  const page = await device();
  await scan(page, box);
  await tap(page, "Connect");
  await title(page, "Before it listens");
  const warning = page.getByText("another device on your Wi-Fi also answers");
  await expect(warning).toHaveCount(0);
  await box.say("rival");
  await expect(warning).toBeVisible({ timeout: 10000 });
  await fits(page);
  await shoot(page, "same-name");
  await answers(page);
});

later("Agreeing again says what it turns off", async (box, device) => {
  const page = await device();
  const again = page.getByText("Agreeing here again turns off");
  await scan(page, box);
  await tap(page, "Connect");
  await title(page, "Before it listens");
  await expect(again).toHaveCount(0);
  await consent(page);
  await title(page, "Where is the box?");
  await tap(page, "Back");
  await expect(again).toBeVisible();
});

const failed = [];
await Promise.all(
  Array.from({ length: Number(process.env.SETUP_LANES ?? 3) }, async () => {
    while (waiting.length) await check(...waiting.shift()).catch((error) => failed.push(error.stack));
  }),
);
await browser.close();
console.log(`${tests} setup checks passed`);
if (failed.length) {
  console.error(failed.join("\n\n"));
  process.exit(1);
}
